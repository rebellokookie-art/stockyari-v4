import hmac
import logging
import os

logger = logging.getLogger("stockyari.security")


def is_production_env() -> bool:
    env = os.getenv("STOCKYARI_ENV", "").strip().lower()
    return env == "production" or os.getenv("RENDER", "").strip().lower() == "true"


def get_api_secret() -> str:
    configured = os.getenv("STOCKYARI_API_KEY", "").strip()
    if configured:
        return configured
    if is_production_env():
        logger.error("STOCKYARI_API_KEY is not set in production; rejecting all authenticated requests.")
        return ""
    return "stockyari-v3-dev-key"


def is_authorized_api_key(provided_key: str) -> bool:
    expected = get_api_secret()
    if not provided_key or not expected:
        return False
    return hmac.compare_digest(provided_key.encode("utf-8"), expected.encode("utf-8"))
