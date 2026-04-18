"""
AI Planner — uses Claude to analyze your GitHub repos and suggest daily tasks.
"""

import os
import json
import sqlite3
import logging
from datetime import date, timedelta

import anthropic

from scanner import get_repo_summary, scan_all_repos

logger = logging.getLogger(__name__)

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
DB_PATH = "projects.db"


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS task_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date TEXT NOT NULL,
            project_name TEXT,
            task_description TEXT,
            status TEXT DEFAULT 'suggested',
            timestamp TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS project_cache (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            scan_data TEXT,
            last_scanned TEXT
        )
    """)

    c.execute("INSERT OR IGNORE INTO project_cache (id) VALUES (1)")
    conn.commit()
    conn.close()


def log_task(project: str, task: str, status: str = "suggested"):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "INSERT INTO task_log (log_date, project_name, task_description, status) VALUES (?, ?, ?, ?)",
        (str(date.today()), project, task, status),
    )
    conn.commit()
    conn.close()


def mark_task_done(project: str):
    """Mark today's task for a project as done."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "UPDATE task_log SET status = 'done' WHERE project_name = ? AND log_date = ? AND status = 'suggested'",
        (project, str(date.today())),
    )
    conn.commit()
    conn.close()


def get_recent_tasks(days: int = 14) -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    cutoff = str(date.today() - timedelta(days=days))
    c.execute(
        "SELECT log_date, project_name, task_description, status FROM task_log WHERE log_date >= ? ORDER BY timestamp DESC",
        (cutoff,),
    )
    rows = c.fetchall()
    conn.close()
    return [{"date": r[0], "project": r[1], "task": r[2], "status": r[3]} for r in rows]


def get_project_stats() -> dict:
    """Get stats about which projects have been worked on."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute(
        "SELECT project_name, COUNT(*) FROM task_log WHERE status = 'done' GROUP BY project_name ORDER BY COUNT(*) DESC"
    )
    done_counts = {r[0]: r[1] for r in c.fetchall()}

    c.execute(
        "SELECT project_name, COUNT(*) FROM task_log WHERE status = 'suggested' AND log_date < ? GROUP BY project_name",
        (str(date.today()),),
    )
    skipped_counts = {r[0]: r[1] for r in c.fetchall()}

    conn.close()
    return {"completed": done_counts, "skipped": skipped_counts}


# ---------------------------------------------------------------------------
# Cached scanning (don't hit GitHub API too often)
# ---------------------------------------------------------------------------
def get_projects(force_refresh: bool = False) -> list[dict]:
    """Get projects, using cache if scanned within last 6 hours."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT scan_data, last_scanned FROM project_cache WHERE id = 1")
    row = c.fetchone()
    conn.close()

    if not force_refresh and row and row[0] and row[1]:
        from datetime import datetime
        last = datetime.fromisoformat(row[1])
        if (datetime.now() - last).total_seconds() < 21600:  # 6 hours
            return json.loads(row[0])

    # Fresh scan
    projects = scan_all_repos()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "UPDATE project_cache SET scan_data = ?, last_scanned = ? WHERE id = 1",
        (json.dumps(projects, default=str), datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()
    return projects


# ---------------------------------------------------------------------------
# AI Planning
# ---------------------------------------------------------------------------
def generate_daily_plan() -> str:
    """Have Claude analyze repos and suggest today's focus."""
    if not ANTHROPIC_API_KEY:
        return "Set ANTHROPIC_API_KEY to enable AI planning."

    projects = get_projects()
    summary = get_repo_summary(projects)
    recent = get_recent_tasks(14)
    stats = get_project_stats()

    recent_text = "\n".join(
        f"  [{t['date']}] {t['project']}: {t['task']} ({t['status']})"
        for t in recent[:15]
    ) or "  No previous tasks."

    stats_text = json.dumps(stats, indent=2)

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=600,
        system=f"""You are a personal project manager AI. You scan the user's GitHub repos and suggest ONE specific task to work on today.

YOUR GITHUB REPOS:
{summary}

RECENT TASK HISTORY:
{recent_text}

PROJECT STATS (completed vs skipped tasks):
{stats_text}

RULES:
- Suggest exactly ONE project and ONE specific task for today
- Prioritize: (1) projects with open issues, (2) projects with TODO/WIP signals, (3) stale projects that need a push, (4) empty/minimal repos that need content
- Rotate between projects — don't suggest the same one 3 days in a row
- If a project was skipped multiple times, either deprioritize it or ask why
- Be specific: "Add error handling to the API endpoint in bot.py" not "work on the bot"
- Include the repo name, the task, and estimated time (15min / 30min / 1hr)
- Format: start with the project name and task, then a brief "why" (1 sentence)
- Keep total response under 400 characters for Telegram readability
- For portfolio impact, prioritize: adding READMEs, fixing visible bugs, adding tests""",
        messages=[{"role": "user", "content": "What should I work on today?"}],
    )

    response = message.content[0].text

    # Try to extract project name for logging
    for p in projects:
        if p["name"].lower() in response.lower():
            log_task(p["name"], response[:200])
            break

    return response


def analyze_project(project_name: str) -> str:
    """Deep-dive analysis of a specific project."""
    if not ANTHROPIC_API_KEY:
        return "Set ANTHROPIC_API_KEY."

    projects = get_projects()
    target = None
    for p in projects:
        if p["name"].lower() == project_name.lower():
            target = p
            break

    if not target:
        return f"Repository '{project_name}' not found. Use /repos to see your list."

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=800,
        system="""You are a project manager analyzing a GitHub repository. Give a brief assessment and actionable next steps. Keep it under 600 characters.""",
        messages=[{
            "role": "user",
            "content": f"""Analyze this repo:
Name: {target['name']}
Language: {target['language']}
Description: {target['description']}
Last updated: {target['days_since_update']} days ago
Open issues: {json.dumps(target['open_issues'])}
Completeness signals: {target['completeness_signals']}
README excerpt: {target['readme_snippet'][:300]}

What are the top 3 things to do to make this portfolio-ready?"""
        }],
    )

    return message.content[0].text
