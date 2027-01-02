import base64
import hashlib
import hmac
import json
import logging
import os
from typing import Any, Dict, Optional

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


_DEV_SESSION_FALLBACK = "stockyari-dev-only-session-secret"
_WARNED_DEV_SECRET = False


def get_session_secret_status() -> Dict[str, Any]:
    """Return non-secret configuration diagnostics for shared API/worker session encryption."""
    configured = bool(os.getenv("STOCKYARI_SESSION_SECRET", "").strip())
    prod = is_production_env()
    return {
        "configured": configured,
        "production": prod,
        "derived_from_api_key": False,
        "ready": configured or not prod,
        "error": (
            "STOCKYARI_SESSION_SECRET is missing in production; set the exact same secret on both API and worker services."
            if (prod and not configured)
            else None
        ),
    }


def _get_session_master_bytes() -> tuple[Optional[bytes], Optional[str]]:
    configured = os.getenv("STOCKYARI_SESSION_SECRET", "").strip()
    if configured:
        return configured.encode("utf-8"), None
    if is_production_env():
        return None, "MISSING_SESSION_SECRET"
    global _WARNED_DEV_SECRET
    if not _WARNED_DEV_SECRET:
        logger.warning(
            "STOCKYARI_SESSION_SECRET is unset in non-production mode; using deterministic dev fallback (never used in production)."
        )
        _WARNED_DEV_SECRET = True
    return _DEV_SESSION_FALLBACK.encode("utf-8"), None


def _session_keys(nonce: bytes) -> tuple[Optional[bytes], Optional[bytes], Optional[str]]:
    master, err = _get_session_master_bytes()
    if master is None:
        return None, None, err
    enc_key = hashlib.sha256(b"enc:" + master + b":" + nonce).digest()
    mac_key = hashlib.sha256(b"mac:" + master + b":" + nonce).digest()
    return enc_key, mac_key, None


def _xor_keystream(data: bytes, enc_key: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + counter.to_bytes(4, "big")).digest()
        take = min(len(block), len(data) - offset)
        for i in range(take):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += take
        counter += 1
    return bytes(out)


def encrypt_session_payload(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    nonce = os.urandom(16)
    enc_key, mac_key, err = _session_keys(nonce)
    if enc_key is None or mac_key is None:
        raise RuntimeError(
            "STOCKYARI_SESSION_SECRET must be set in production to encrypt shared broker sessions."
        )
    ciphertext = _xor_keystream(raw, enc_key)
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_session_payload_with_error(token: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Decrypt a shared session token and return (payload, safe_error_code)."""
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
    except Exception:
        logger.error("Shared broker session decryption failed: invalid base64 token.")
        return None, "INVALID_BASE64"
    if len(blob) < 48:
        logger.error("Shared broker session decryption failed: token shorter than 48 bytes.")
        return None, "TOKEN_TOO_SHORT"
    nonce, tag, ciphertext = blob[:16], blob[16:48], blob[48:]
    enc_key, mac_key, key_err = _session_keys(nonce)
    if enc_key is None or mac_key is None:
        logger.error(
            "Shared broker session decryption failed: STOCKYARI_SESSION_SECRET is missing in production."
        )
        return None, key_err or "MISSING_SESSION_SECRET"
    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        logger.error(
            "Shared broker session decryption failed: HMAC mismatch — API and worker may have different STOCKYARI_SESSION_SECRET values."
        )
        return None, "HMAC_MISMATCH_SECRET_DRIFT"
    try:
        plain = _xor_keystream(ciphertext, enc_key)
        parsed = json.loads(plain.decode("utf-8"))
    except Exception:
        logger.error("Shared broker session decryption failed: corrupted JSON payload.")
        return None, "INVALID_JSON_PAYLOAD"
    if not isinstance(parsed, dict):
        logger.error("Shared broker session decryption failed: decrypted payload is not a JSON object.")
        return None, "INVALID_JSON_PAYLOAD"
    return parsed, None


def decrypt_session_payload(token: str) -> Optional[Dict[str, Any]]:
    payload, _ = decrypt_session_payload_with_error(token)
    return payload

