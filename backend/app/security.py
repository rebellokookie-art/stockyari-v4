import hmac
import os


def get_api_secret() -> str:
    return os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")


def is_authorized_api_key(provided_key: str) -> bool:
    expected = get_api_secret()
    if not provided_key or not expected:
        return False
    return hmac.compare_digest(provided_key.encode("utf-8"), expected.encode("utf-8"))
