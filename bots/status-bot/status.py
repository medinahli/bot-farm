import os
import sys
import subprocess
import psutil
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

load_dotenv(Path(__file__).parent.parent.parent / "config" / ".env")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reply with system and bot status."""
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage('/')

    # Check bot services
    services = ["polymarket-scanner", "whale-tracker", "status-bot"]
    bot_status = []
    for svc in services:
        result = subprocess.run(
            ["systemctl", "is-active", svc],
            capture_output=True, text=True
        )
        state = result.stdout.strip()
        if state == "active":
            bot_status.append(f"  ✅ {svc}")
        else:
            bot_status.append(f"  ❌ {svc} ({state})")

    bots_text = "\n".join(bot_status)

    # Check recent log activity
    log_file = Path("/home/botrunner/bot-farm/logs/polymarket-stdout.log")
    last_scan = "Unknown"
    if log_file.exists():
        content = log_file.read_text().strip()
        lines = content.split("\n")
        for line in reversed(lines):
            if "Starting Polymarket scan" in line:
                last_scan = line[:30]
                break

    msg = (
        f"📊 Bot Farm Status\n\n"
        f"CPU: {cpu}%\n"
        f"RAM: {mem.percent}% ({mem.used // 1024 // 1024}MB / {mem.total // 1024 // 1024}MB)\n"
        f"Disk: {disk.percent}%\n\n"
        f"🤖 Bots:\n{bots_text}\n\n"
        f"Last scan: {last_scan}"
    )
    await update.message.reply_text(msg)

async def logs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show last few lines of scanner log."""
    log_file = Path("/home/botrunner/bot-farm/logs/polymarket-stdout.log")
    if log_file.exists():
        content = log_file.read_text().strip()
        lines = content.split("\n")
        last_lines = "\n".join(lines[-15:])
        await update.message.reply_text(f"📋 Recent logs:\n\n{last_lines[:3000]}")
    else:
        await update.message.reply_text("No logs found yet.")

async def restart_scanner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Restart the polymarket scanner."""
    chat_id = str(update.message.chat_id)
    if chat_id != TELEGRAM_CHAT_ID:
        await update.message.reply_text("Unauthorized.")
        return

    subprocess.run(["sudo", "systemctl", "restart", "polymarket-scanner"])
    await update.message.reply_text("🔄 Polymarket scanner restarted!")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show available commands."""
    msg = (
        "🤖 Bot Farm Commands:\n\n"
        "/status - Server & bot status\n"
        "/logs - Recent scanner logs\n"
        "/restart - Restart scanner\n"
        "/help - This message"
    )
    await update.message.reply_text(msg)

if __name__ == "__main__":
    if not TELEGRAM_TOKEN:
        print("ERROR: No TELEGRAM_BOT_TOKEN in .env")
        sys.exit(1)

    print(f"Status bot starting at {datetime.now()}...")
    print("Commands: /status /logs /restart /help")

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("logs", logs))
    app.add_handler(CommandHandler("restart", restart_scanner))
    app.add_handler(CommandHandler("help", help_cmd))

    print("Status bot running. Send /status in Telegram.")
    app.run_polling()
