from dataclasses import dataclass
from datetime import time
import os


@dataclass(frozen=True)
class ImmutableRiskPolicy:
    """Absolute Python-enforced risk limits. AI cannot mutate or override these."""
    EXECUTION_MODE: str = "PAPER_ONLY"  # Live execution route does not exist
    COMBINED_INTRADAY_OPTIONS_DAILY_RISK: float = 3000.0
    DAILY_LOSS_WARNING_THRESHOLD: float = 2400.0
    SWING_MAX_RISK_PER_TRADE: float = 3000.0
    SWING_MIN_RR: float = 2.0
    SWING_MAX_RR: float = 3.0
    SWING_SUGGESTED_TARGET_MIN: float = 6000.0
    SWING_SUGGESTED_TARGET_MAX: float = 9000.0
    DEFAULT_MAX_AGGREGATE_SWING_RISK: float = 3000.0
    INTRADAY_ENTRY_CUTOFF: time = time(14, 50)
    INTRADAY_FORCE_SQUAREOFF: time = time(15, 0)
    MAX_DATA_STALENESS_SECONDS: int = 15
    DEFAULT_VIRTUAL_CAPITAL: float = 100000.0
    MAX_ENTRY_PRICE_DEVIATION_PCT: float = 0.02


RISK_POLICY = ImmutableRiskPolicy()
APP_VERSION = "5.0.0"

# Older announcements and institutional flows say nothing about today. Both limits span a long weekend.
NEWS_MAX_AGE_HOURS = 72
FII_DII_MAX_AGE_DAYS = 5


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        sqlite_path = os.getenv("SQLITE_PATH", "stockyari_v4_ledger.db")
        return f"sqlite:///{sqlite_path}"
    if url.startswith("postgres://"):
        url = "postgresql+psycopg2://" + url[len("postgres://"):]
    elif url.startswith("postgresql://") and "+psycopg2" not in url:
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


STOCKYARI_ENV = os.getenv("STOCKYARI_ENV", "development").strip().lower()
DATABASE_URL = get_database_url()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_NOTIFICATIONS_ENABLED = os.getenv("TELEGRAM_NOTIFICATIONS_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
KOTAK_CONSUMER_KEY = os.getenv("KOTAK_CONSUMER_KEY", "")
KOTAK_MOBILE_NUMBER = os.getenv("KOTAK_MOBILE_NUMBER", "")
KOTAK_UCC = os.getenv("KOTAK_UCC", "")
KOTAK_MPIN = os.getenv("KOTAK_MPIN", "")
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "")
OPENALGO_HOST = os.getenv("OPENALGO_HOST", "")
OPENALGO_API_KEY = os.getenv("OPENALGO_API_KEY", "")
