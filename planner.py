"""
AI Planner — uses Claude to analyze your GitHub repos and suggest daily tasks.
Tables: pm_task_log, pm_project_cache
"""

import os
import json
import logging
from datetime import date, datetime, timedelta

import anthropic

from scanner import get_repo_summary, scan_all_repos
from db_config import execute_query, init_tables

logger = logging.getLogger(__name__)

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

_TABLES = [
    """
    CREATE TABLE IF NOT EXISTS pm_task_log (
        id SERIAL PRIMARY KEY,
        log_date TEXT NOT NULL,
        project_name TEXT,
        task_description TEXT,
        status TEXT DEFAULT 'suggested',
        timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pm_project_cache (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        scan_data TEXT,
        last_scanned TEXT
    )
    """,
]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def init_db():
    init_tables(_TABLES)
    execute_query(
        "INSERT INTO pm_project_cache (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )


def log_task(project: str, task: str, status: str = "suggested"):
    execute_query(
        "INSERT INTO pm_task_log (log_date, project_name, task_description, status) "
        "VALUES (%s, %s, %s, %s)",
        (str(date.today()), project, task, status),
    )


def mark_task_done(project: str):
    """Mark today's task for a project as done."""
    execute_query(
        "UPDATE pm_task_log SET status = 'done' "
        "WHERE project_name = %s AND log_date = %s AND status = 'suggested'",
        (project, str(date.today())),
    )


def get_recent_tasks(days: int = 14) -> list[dict]:
    cutoff = str(date.today() - timedelta(days=days))
    rows = execute_query(
        "SELECT log_date, project_name, task_description, status FROM pm_task_log "
        "WHERE log_date >= %s ORDER BY timestamp DESC",
        (cutoff,),
        fetch="all",
    )
    return [{"date": r[0], "project": r[1], "task": r[2], "status": r[3]} for r in (rows or [])]


def get_project_stats() -> dict:
    """Get stats about which projects have been worked on."""
    rows = execute_query(
        "SELECT project_name, COUNT(*) FROM pm_task_log WHERE status = 'done' "
        "GROUP BY project_name ORDER BY COUNT(*) DESC",
        fetch="all",
    )
    done_counts = {r[0]: r[1] for r in (rows or [])}

    rows = execute_query(
        "SELECT project_name, COUNT(*) FROM pm_task_log "
        "WHERE status = 'suggested' AND log_date < %s GROUP BY project_name",
        (str(date.today()),),
        fetch="all",
    )
    skipped_counts = {r[0]: r[1] for r in (rows or [])}

    return {"completed": done_counts, "skipped": skipped_counts}


# ---------------------------------------------------------------------------
# Cached scanning (don't hit GitHub API too often)
# ---------------------------------------------------------------------------
def get_projects(force_refresh: bool = False) -> list[dict]:
    """Get projects, using cache if scanned within last 6 hours."""
    row = execute_query(
        "SELECT scan_data, last_scanned FROM pm_project_cache WHERE id = 1",
        fetch="one",
    )

    if not force_refresh and row and row[0] and row[1]:
        last = datetime.fromisoformat(row[1])
        if (datetime.now() - last).total_seconds() < 21600:  # 6 hours
            return json.loads(row[0])

    # Fresh scan
    projects = scan_all_repos()
    execute_query(
        "UPDATE pm_project_cache SET scan_data = %s, last_scanned = %s WHERE id = 1",
        (json.dumps(projects, default=str), datetime.now().isoformat()),
    )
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
