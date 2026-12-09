"""Password hashing (PBKDF2-SHA256) and signed bearer tokens (HMAC-SHA256)."""
import base64
import hashlib
import hmac
import json
import secrets
import time

from .config import SECRET_KEY, TOKEN_TTL_SECONDS

_ITER = 310_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITER)
    return f"pbkdf2_sha256${_ITER}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt_b64, dk_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt_b64), int(it))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def create_token(user_id: int, org_id: int, version: int = 0) -> str:
    """`version` is the user's token_version: bumping it (password change, reset, deactivation) voids old tokens."""
    payload = _b64(json.dumps({"uid": user_id, "org": org_id, "v": version,
                               "exp": int(time.time()) + TOKEN_TTL_SECONDS}).encode())
    sig = _b64(hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_token(token: str) -> dict | None:
    try:
        payload, sig = token.split(".")
        good = _b64(hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(payload))
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


# ---------- reversible password copy, so the administrator can look a password up
# Stream cipher from HMAC-SHA256 in counter mode (encrypt-then-MAC), keys derived from SECRET_KEY.
_ENC_KEY = hmac.new(SECRET_KEY.encode(), b"qrsys-password-enc", hashlib.sha256).digest()
_MAC_KEY = hmac.new(SECRET_KEY.encode(), b"qrsys-password-mac", hashlib.sha256).digest()


def _keystream(nonce: bytes, n: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < n:
        out += hmac.new(_ENC_KEY, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:n]


def seal(text: str) -> str:
    nonce = secrets.token_bytes(16)
    data = text.encode()
    ct = bytes(a ^ b for a, b in zip(data, _keystream(nonce, len(data))))
    tag = hmac.new(_MAC_KEY, nonce + ct, hashlib.sha256).digest()[:16]
    return "v1." + _b64(nonce + tag + ct)


def key_id() -> str:
    return hmac.new(SECRET_KEY.encode(), b"qrsys-key-id", hashlib.sha256).hexdigest()[:10]


def unseal(token: str | None) -> str | None:
    if not token or not token.startswith("v1."):
        return None
    try:
        raw = _unb64(token[3:])
    except Exception:
        return None
    nonce, tag, ct = raw[:16], raw[16:32], raw[32:]
    if not hmac.compare_digest(tag, hmac.new(_MAC_KEY, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    return bytes(a ^ b for a, b in zip(ct, _keystream(nonce, len(ct)))).decode()
