"""All settings come from environment variables, so Docker, tests and the eval can each set their own."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://leads:leads@localhost:5432/leads")

# Model: any OpenAI-compatible endpoint (Ollama by default) or Anthropic. See app/llm.py.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")

# Email: Mailpit catches every message, and its API is how "email sent" claims are checked.
SMTP_HOST = os.getenv("SMTP_HOST", "localhost")
SMTP_PORT = int(os.getenv("SMTP_PORT", "1025"))
MAILPIT_API = os.getenv("MAILPIT_API", "http://localhost:8025")

# The (fictional) business the agents work for.
SALES_EMAIL = os.getenv("SALES_EMAIL", "sam@tidewell.example")
SALES_NAME = os.getenv("SALES_NAME", "Sam Okafor")
COMPANY_NAME = "Tidewell Automation"

# Real mode (your own accounts; see app/real_backends.py). Default: Mailpit + the local calendar table.
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "mailpit")        # mailpit | gmail
CALENDAR_BACKEND = os.getenv("CALENDAR_BACKEND", "local")    # local | google
if EMAIL_BACKEND == "gmail":
    SALES_EMAIL = os.getenv("GMAIL_USER", SALES_EMAIL)

CALENDAR_TZ = ZoneInfo(os.getenv("CALENDAR_TZ", "Europe/London"))
MEETING_MINUTES = 30


def now() -> datetime:
    """Current time. CLOCK_NOW pins it (the eval and tests need the same calendar every run); CLOCK_OFFSET
    (seconds) shifts the real clock, so demo data can have a history while time still passes."""
    fixed = os.getenv("CLOCK_NOW")
    if fixed:
        dt = datetime.fromisoformat(fixed)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) + timedelta(seconds=float(os.getenv("CLOCK_OFFSET") or 0))


def as_utc(dt: datetime) -> datetime:
    """SQLite drops tzinfo; Postgres keeps it. Treat naive values as UTC either way."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
