"""Application configuration and domain constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional fallback if dotenv isn't installed
    def load_dotenv(*args, **kwargs):  # type: ignore[misc]
        return False


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "ridewise.db"
DATA_DICT_PATH = DATA_DIR / "data_dictionary.md"
POLICIES_DIR = DATA_DIR / "policies"

# Timezone constants: SQLite timestamps are stored in UTC; policy cutoffs use IST (+05:30).
UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# Policy v2 effective timestamp: 1 July 2026, 00:00 IST (2026-06-30 18:30:00 UTC)
POLICY_V2_CUTOFF_IST = datetime(2026, 7, 1, 0, 0, 0, tzinfo=IST)
POLICY_V2_CUTOFF_UTC = POLICY_V2_CUTOFF_IST.astimezone(UTC)

# Financial & operational constants from RideWise policy documents
GST_RATE = 0.18
MIN_BOOKING_HOURS = 2
NO_SHOW_GRACE_MINUTES = 60
GOLD_LATE_GRACE_MINUTES = 30
LATE_FEE_MULTIPLIER = 1.5
EV_LOW_BATTERY_THRESHOLD_PCT = 10
EV_LOW_BATTERY_FLAT_FEE = 150.0

SECURITY_DEPOSIT_BIKE = 1000.0
SECURITY_DEPOSIT_SCOOTER_24H = 500.0
SCOOTER_DEPOSIT_MIN_HOURS = 24

# Known RideWise Bengaluru hubs (RW-POL-01 §3.1)
RIDEWISE_HUBS = (
    "Koramangala",
    "Indiranagar",
    "Jayanagar",
    "HSR Layout",
    "Electronic City",
    "Whitefield",
    "Hebbal",
)

# City normalization map for messy customer.city values observed in ridewise.db
CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mysuru": "Mysuru",
    "mysore": "Mysuru",
    "chennai": "Chennai",
    "hyderabad": "Hyderabad",
    "mangaluru": "Mangaluru",
    "mangalore": "Mangaluru",
    "pune": "Pune",
}


def normalize_city(raw_city: str | None) -> str:
    """Normalize city names (e.g., 'bangalore ', 'BLR' -> 'Bengaluru')."""
    if not raw_city:
        return ""
    cleaned = raw_city.strip().lower()
    return CITY_ALIASES.get(cleaned, raw_city.strip())


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna"
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "").strip()
    flask_host: str = os.getenv("FLASK_HOST", "127.0.0.1").strip() or "127.0.0.1"
    flask_port: int = int(os.getenv("FLASK_PORT", "5000"))
    flask_debug: bool = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    llm_timeout_seconds: int = int(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    llm_max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "2"))
    max_tool_rounds: int = 5
    max_sql_rows: int = 50


def get_settings() -> Settings:
    """Return a fresh Settings snapshot from current environment variables."""
    return Settings(
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna",
        openai_base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
        flask_host=os.getenv("FLASK_HOST", "127.0.0.1").strip() or "127.0.0.1",
        flask_port=int(os.getenv("FLASK_PORT", "5000")),
        flask_debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
        llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "45")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
    )
