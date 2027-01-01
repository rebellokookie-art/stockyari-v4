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


def _session_keys(nonce: bytes) -> tuple[bytes, bytes]:
    master = (os.getenv("STOCKYARI_SESSION_SECRET") or get_api_secret() or "stockyari-local-session-key").encode("utf-8")
    enc_key = hashlib.sha256(b"enc:" + master + b":" + nonce).digest()
    mac_key = hashlib.sha256(b"mac:" + master + b":" + nonce).digest()
    return enc_key, mac_key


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
    enc_key, mac_key = _session_keys(nonce)
    ciphertext = _xor_keystream(raw, enc_key)
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_session_payload(token: str) -> Optional[Dict[str, Any]]:
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        if len(blob) < 48:
            return None
        nonce, tag, ciphertext = blob[:16], blob[16:48], blob[48:]
        enc_key, mac_key = _session_keys(nonce)
        expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            return None
        plain = _xor_keystream(ciphertext, enc_key)
        parsed = json.loads(plain.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None

