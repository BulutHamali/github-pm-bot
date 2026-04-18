"""
GitHub scanner — reads your repos, READMEs, issues, and detects what needs work.
"""

import os
import logging
from datetime import datetime, timezone

from github import Github, Auth

logger = logging.getLogger(__name__)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")


def _get_client() -> Github:
    auth = Auth.Token(GITHUB_TOKEN)
    return Github(auth=auth)


def scan_all_repos() -> list[dict]:
    """Scan all user repos and return structured project info."""
    if not GITHUB_TOKEN:
        return []

    g = _get_client()
    user = g.get_user()
    projects = []

    for repo in user.get_repos(affiliation="owner", sort="updated"):
        if repo.archived or repo.fork:
            continue

        project = {
            "name": repo.name,
            "full_name": repo.full_name,
            "url": repo.html_url,
            "description": repo.description or "No description",
            "language": repo.language or "Unknown",
            "stars": repo.stargazers_count,
            "created": repo.created_at.isoformat(),
            "updated": repo.updated_at.isoformat(),
            "days_since_update": (datetime.now(timezone.utc) - repo.updated_at).days,
            "has_readme": False,
            "readme_snippet": "",
            "open_issues_count": repo.open_issues_count,
            "open_issues": [],
            "topics": repo.topics,
            "is_empty": False,
            "completeness_signals": [],
        }

        # Check README
        try:
            readme = repo.get_readme()
            content = readme.decoded_content.decode("utf-8", errors="replace")
            project["has_readme"] = True
            project["readme_snippet"] = content[:500]

            # Detect TODO/WIP markers in README
            lower = content.lower()
            if "todo" in lower or "wip" in lower or "coming soon" in lower:
                project["completeness_signals"].append("README has TODO/WIP markers")
            if "[ ]" in content:
                unchecked = content.count("[ ]")
                checked = content.count("[x]") + content.count("[X]")
                project["completeness_signals"].append(
                    f"README checklist: {checked}/{checked + unchecked} done"
                )
        except Exception:
            project["completeness_signals"].append("No README file")

        # Check open issues
        try:
            issues = repo.get_issues(state="open")
            for issue in issues[:5]:  # Limit to 5 per repo
                if issue.pull_request is None:  # Skip PRs
                    project["open_issues"].append({
                        "title": issue.title,
                        "number": issue.number,
                        "labels": [l.name for l in issue.labels],
                        "created": issue.created_at.isoformat(),
                    })
        except Exception:
            pass

        # Check if repo looks empty or minimal
        try:
            contents = repo.get_contents("")
            file_names = [c.name for c in contents]
            if len(file_names) <= 2:
                project["completeness_signals"].append(
                    f"Very few files ({len(file_names)})"
                )
            if "requirements.txt" not in file_names and "package.json" not in file_names:
                if project["language"] in ("Python", "JavaScript", "TypeScript"):
                    project["completeness_signals"].append("No dependency file")
        except Exception:
            project["is_empty"] = True
            project["completeness_signals"].append("Repository appears empty")

        # Staleness signal
        if project["days_since_update"] > 30:
            project["completeness_signals"].append(
                f"Not updated in {project['days_since_update']} days"
            )

        projects.append(project)

    g.close()
    return projects


def get_repo_summary(projects: list[dict]) -> str:
    """Create a text summary of all projects for the AI to analyze."""
    if not projects:
        return "No repositories found."

    lines = []
    for p in projects:
        signals = ", ".join(p["completeness_signals"]) if p["completeness_signals"] else "Looks complete"
        issues = f", {p['open_issues_count']} open issues" if p["open_issues_count"] > 0 else ""
        lines.append(
            f"- {p['name']} ({p['language']}): {p['description']}. "
            f"Last updated {p['days_since_update']} days ago{issues}. "
            f"Signals: [{signals}]"
        )
    return "\n".join(lines)


def create_issue(repo_name: str, title: str, body: str = "") -> str:
    """Create a GitHub issue on a repo."""
    if not GITHUB_TOKEN:
        return "GitHub token not configured."

    try:
        g = _get_client()
        user = g.get_user()
        repo = g.get_repo(f"{user.login}/{repo_name}")
        issue = repo.create_issue(title=title, body=body)
        g.close()
        return f"Created issue #{issue.number}: {title}\n{issue.html_url}"
    except Exception as e:
        return f"Failed to create issue: {e}"
