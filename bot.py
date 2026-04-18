"""
GitHub Project Manager Bot for Telegram
Scans your repos daily and tells you what to work on.
"""

import os
import logging
from datetime import time

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
)

from planner import (
    init_db,
    generate_daily_plan,
    analyze_project,
    get_projects,
    get_recent_tasks,
    get_project_stats,
    mark_task_done,
    log_task,
)
from scanner import create_issue

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
DAILY_HOUR = int(os.environ.get("DAILY_HOUR", "9"))
TIMEZONE = os.environ.get("TIMEZONE", "US/Eastern")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
async def start(update: Update, context):
    chat_id = update.effective_chat.id
    context.bot_data["chat_id"] = chat_id

    await update.message.reply_text(
        "Hey! I'm your GitHub project manager.\n\n"
        "I scan your repos and tell you what to work on each day.\n\n"
        "Commands:\n"
        "/today — get today's task suggestion\n"
        "/repos — list all your projects\n"
        "/analyze <repo> — deep-dive into a project\n"
        "/done — mark today's task as completed\n"
        "/stats — see your project activity\n"
        "/scan — force refresh repo data\n"
        "/issue <repo> <title> — create a GitHub issue\n"
        "/help — show this message"
    )


async def today_cmd(update: Update, context):
    """Generate today's task suggestion."""
    await update.message.reply_text("Scanning your repos and thinking...")
    plan = generate_daily_plan()

    keyboard = [
        [
            InlineKeyboardButton("✅ On it!", callback_data="task_accepted"),
            InlineKeyboardButton("🔄 Different task", callback_data="task_reroll"),
            InlineKeyboardButton("⏭ Skip today", callback_data="task_skip"),
        ]
    ]

    await update.message.reply_text(plan, reply_markup=InlineKeyboardMarkup(keyboard))


async def repos_cmd(update: Update, context):
    """List all repos with status indicators."""
    projects = get_projects()

    if not projects:
        await update.message.reply_text(
            "No repos found. Make sure GITHUB_TOKEN is set with 'repo' scope."
        )
        return

    lines = []
    for p in projects:
        # Status indicator
        if p["is_empty"]:
            icon = "⚪"
        elif p["completeness_signals"]:
            icon = "🟡"
        else:
            icon = "🟢"

        stale = f" ({p['days_since_update']}d ago)" if p["days_since_update"] > 7 else ""
        issues = f" [{p['open_issues_count']} issues]" if p["open_issues_count"] > 0 else ""
        lines.append(f"{icon} {p['name']}{stale}{issues}")

    header = f"Your repos ({len(projects)} total):\n🟢 = looks good  🟡 = needs work  ⚪ = empty\n\n"
    await update.message.reply_text(header + "\n".join(lines))


async def analyze_cmd(update: Update, context):
    """Deep analysis of a specific repo."""
    if not context.args:
        await update.message.reply_text("Usage: /analyze <repo_name>")
        return

    repo_name = " ".join(context.args)
    await update.message.reply_text(f"Analyzing {repo_name}...")
    analysis = analyze_project(repo_name)
    await update.message.reply_text(analysis)


async def done_cmd(update: Update, context):
    """Mark today's task as completed."""
    recent = get_recent_tasks(1)
    today_tasks = [t for t in recent if t["status"] == "suggested"]

    if today_tasks:
        project = today_tasks[0]["project"]
        mark_task_done(project)
        await update.message.reply_text(
            f"Marked {project} task as done! Nice work.\n"
            "Tell me what you did if you want to log details."
        )
    else:
        await update.message.reply_text("No pending task for today. Use /today to get one.")


async def stats_cmd(update: Update, context):
    """Show project activity stats."""
    stats = get_project_stats()
    recent = get_recent_tasks(30)

    completed = stats.get("completed", {})
    skipped = stats.get("skipped", {})

    lines = ["📊 Last 30 days:\n"]

    if completed:
        lines.append("Completed tasks:")
        for proj, count in sorted(completed.items(), key=lambda x: -x[1]):
            lines.append(f"  ✅ {proj}: {count}")

    if skipped:
        lines.append("\nSkipped/pending:")
        for proj, count in sorted(skipped.items(), key=lambda x: -x[1]):
            lines.append(f"  ⏭ {proj}: {count}")

    total_done = sum(completed.values()) if completed else 0
    total_skip = sum(skipped.values()) if skipped else 0
    if total_done + total_skip > 0:
        rate = round(total_done / (total_done + total_skip) * 100)
        lines.append(f"\nCompletion rate: {rate}%")

    await update.message.reply_text("\n".join(lines) if len(lines) > 1 else "No activity yet. Use /today to start!")


async def scan_cmd(update: Update, context):
    """Force refresh repo data."""
    await update.message.reply_text("Scanning GitHub...")
    projects = get_projects(force_refresh=True)
    incomplete = sum(1 for p in projects if p["completeness_signals"])
    await update.message.reply_text(
        f"Scanned {len(projects)} repos.\n"
        f"🟡 {incomplete} need attention.\n"
        f"🟢 {len(projects) - incomplete} look good."
    )


async def issue_cmd(update: Update, context):
    """Create a GitHub issue. Usage: /issue repo_name Issue title here"""
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /issue <repo_name> <issue title>")
        return

    repo_name = context.args[0]
    title = " ".join(context.args[1:])
    result = create_issue(repo_name, title)
    await update.message.reply_text(result)


async def help_cmd(update: Update, context):
    await start(update, context)


# ---------------------------------------------------------------------------
# Inline button callbacks
# ---------------------------------------------------------------------------
async def button_callback(update: Update, context):
    query = update.callback_query
    await query.answer()

    if query.data == "task_accepted":
        await query.edit_message_text(
            query.message.text + "\n\n✅ Let's go! Message me when you're done."
        )
    elif query.data == "task_reroll":
        await query.edit_message_text("Thinking of something else...")
        plan = generate_daily_plan()
        keyboard = [
            [
                InlineKeyboardButton("✅ On it!", callback_data="task_accepted"),
                InlineKeyboardButton("⏭ Skip today", callback_data="task_skip"),
            ]
        ]
        await query.message.reply_text(plan, reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data == "task_skip":
        await query.edit_message_text(
            query.message.text + "\n\n⏭ No worries. Rest is part of the process."
        )


# ---------------------------------------------------------------------------
# Free-form messages
# ---------------------------------------------------------------------------
async def handle_message(update: Update, context):
    """Handle any text as a project update."""
    text = update.message.text.strip()
    context.bot_data["chat_id"] = update.effective_chat.id

    # Log as completed work
    log_task("general", text[:200], status="done")

    await update.message.reply_text(
        "Logged! That's progress.\n"
        "Use /done to mark a specific suggested task as complete, "
        "or /today for your next task."
    )


# ---------------------------------------------------------------------------
# Daily scheduled message
# ---------------------------------------------------------------------------
async def daily_task_message(context):
    """Send the daily task suggestion."""
    chat_id = context.bot_data.get("chat_id", CHAT_ID)
    if not chat_id:
        return

    plan = generate_daily_plan()

    keyboard = [
        [
            InlineKeyboardButton("✅ On it!", callback_data="task_accepted"),
            InlineKeyboardButton("🔄 Different", callback_data="task_reroll"),
            InlineKeyboardButton("⏭ Skip", callback_data="task_skip"),
        ]
    ]

    await context.bot.send_message(
        chat_id=int(chat_id),
        text=f"Good morning! Here's your project task for today:\n\n{plan}",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    logger.info("Daily task sent.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    if not TELEGRAM_BOT_TOKEN:
        print("ERROR: Set TELEGRAM_BOT_TOKEN.")
        return

    init_db()

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    if CHAT_ID:
        app.bot_data["chat_id"] = CHAT_ID

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("today", today_cmd))
    app.add_handler(CommandHandler("repos", repos_cmd))
    app.add_handler(CommandHandler("analyze", analyze_cmd))
    app.add_handler(CommandHandler("done", done_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("scan", scan_cmd))
    app.add_handler(CommandHandler("issue", issue_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Daily task at 9 AM
    import pytz
    tz = pytz.timezone(TIMEZONE)
    app.job_queue.run_daily(
        daily_task_message,
        time=time(hour=DAILY_HOUR, minute=0, tzinfo=tz),
        name="daily_task",
    )
    logger.info(f"Daily task scheduled at {DAILY_HOUR}:00 ({TIMEZONE})")

    print("GitHub PM Bot running. Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
