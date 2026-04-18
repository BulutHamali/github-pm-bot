# GitHub Project Manager Bot

A Telegram bot that scans your GitHub repos and tells you what to work on every day. Built with Python, PyGithub, and Claude API.

## What It Does

**Every morning at 9 AM**, the bot scans your GitHub repos and sends you ONE specific task — prioritized by what will have the most portfolio impact.

It detects:
- Repos with no README
- TODOs and WIP markers in your code
- Open issues that need attention
- Stale projects that haven't been updated
- Empty or minimal repos that need content
- Missing dependency files

Then Claude analyzes all of this and picks the highest-impact task for today.

## Commands

| Command | What it does |
|---------|-------------|
| `/today` | Get today's suggested task |
| `/repos` | List all repos with status (🟢 good / 🟡 needs work / ⚪ empty) |
| `/analyze <repo>` | AI deep-dive on a specific project |
| `/done` | Mark today's task as completed |
| `/stats` | See your completion rate and project activity |
| `/scan` | Force refresh your repo data |
| `/issue <repo> <title>` | Create a GitHub issue from Telegram |

## Setup (10 minutes)

### 1. Create a Telegram Bot

Message @BotFather on Telegram, send `/newbot`, pick a name like "GitHub PM". Copy the token.

### 2. Get a GitHub Personal Access Token

1. Go to https://github.com/settings/tokens
2. Click "Generate new token (classic)"
3. Select the `repo` scope (full control of private repositories)
4. Copy the token

### 3. Set Up CockroachDB (optional — falls back to SQLite)

This bot shares a CockroachDB database with the Accountability Coach Bot and LinkedIn Strategist Bot.

1. Create a free cluster at [cockroachlabs.com](https://cockroachlabs.com)
2. Copy the connection string from the CockroachDB Cloud console
3. Set it as `DATABASE_URL` (see below)

If `DATABASE_URL` is not set, the bot automatically falls back to a local SQLite file — no setup needed for development.

### 4. Install and Run

```bash
git clone https://github.com/BulutHamali/github-pm-bot.git
cd github-pm-bot

python -m venv venv
source venv/bin/activate

pip install -r requirements.txt

# Required
export TELEGRAM_BOT_TOKEN="your_token"
export TELEGRAM_CHAT_ID="your_chat_id"
export GITHUB_TOKEN="your_github_token"
export ANTHROPIC_API_KEY="your_api_key"

# Optional — omit to use local SQLite
export DATABASE_URL="postgresql://user:pass@host:26257/defaultdb?sslmode=verify-full"

python bot.py
```

Startup output will confirm your database mode:
```
Connected to CockroachDB       ← cloud DB active
Tables confirmed: 2 table(s) in database
GitHub PM Bot running. Press Ctrl+C to stop.
```
or:
```
Using local SQLite (fallback)  ← no DATABASE_URL set
```

### 5. Message Your Bot

Send `/start` to register, then `/repos` to see your projects, then `/today` to get your first task.

## How It Prioritizes

The AI considers (in order):
1. Projects with open GitHub issues
2. Projects with TODO/WIP markers in README
3. Stale projects not updated in 30+ days
4. Empty or minimal repos
5. Portfolio impact (READMEs, tests, documentation)

It also rotates between projects so you don't get stuck on one, and tracks which tasks you complete vs skip to learn your preferences.

## Running Both Bots Together

You can run this alongside the accountability coach bot. They're separate Telegram bots with separate tokens but share the same CockroachDB cluster:

```bash
# Terminal 1: Accountability coach
cd accountability-bot-telegram && python bot.py

# Terminal 2: GitHub PM
cd github-pm-bot && python bot.py
```

Or deploy both on the same server using systemd services.

## Project Structure

```
github-pm-bot/
├── bot.py          # Telegram bot: commands, buttons, scheduler
├── scanner.py      # GitHub API: scans repos, READMEs, issues
├── planner.py      # Claude AI: analyzes and prioritizes tasks + DB
├── db_config.py    # Shared DB layer: CockroachDB pool, retry logic, SQLite fallback
├── requirements.txt
├── .env.template
└── README.md
```

## Database Architecture

All three bots share a single CockroachDB cluster with prefixed tables to avoid collisions:

| Bot | Tables |
|-----|--------|
| Accountability Coach | `coach_daily_logs`, `coach_streaks` |
| GitHub PM Bot | `pm_task_log`, `pm_project_cache` |
| LinkedIn Strategist | `li_posts`, `li_settings` |

The shared `db_config.py` handles connection pooling (psycopg2, min=1 max=5), automatic retries on CockroachDB serialization failures, and transparent fallback to SQLite for local development.

## License

MIT
