"""Configuration for Electronic Schedule Bot."""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "schedule.db"

# Recommended: set BOT_TOKEN through environment variable.
# Example (PowerShell): $env:BOT_TOKEN="123456:ABC-DEF..."
BOT_TOKEN = os.getenv("BOT_TOKEN", "8716047785:AAErvlY4kv-WZPqK1GZ9XhH6pOOC0aehlIU")

# Telegram user ID of the administrator.
# Example (PowerShell): $env:ADMIN_ID="123456789"
_raw_admin_id = os.getenv("ADMIN_ID", "7857525046")
try:
    ADMIN_ID = int(_raw_admin_id)
except ValueError:
    ADMIN_ID = 0

# Bot timezone for /today and /tomorrow commands.
TIMEZONE = os.getenv("BOT_TIMEZONE", "Europe/Kyiv")
