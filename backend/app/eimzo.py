"""E-IMZO (Uzbekistan qualified e-signature) integration.

Signing happens in the user's browser through the locally installed E-IMZO app (see frontend/js/eimzo.js):
the browser receives the canonical payload from /api/documents/{id}/sign-payload, E-IMZO asks the user for
the key password in its own window and returns an attached PKCS#7 (base64). The server never sees the key
or the password.

Verification is delegated to an E-IMZO server (the REST service supplied with E-IMZO for organizations).
Configure it with EIMZO_SERVER_URL; the verify endpoint path can be overridden with EIMZO_VERIFY_PATH.
The JSON field names below follow the e-imzo-server "pkcs7/verify/attached" response; confirm them against
the server version you deploy (keep `_extract` as the single place to adjust).
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

SIGNATURE_MODE = os.getenv("SIGNATURE_MODE", "internal")          # internal | eimzo
EIMZO_SERVER_URL = os.getenv("EIMZO_SERVER_URL", "").rstrip("/")
EIMZO_VERIFY_PATH = os.getenv("EIMZO_VERIFY_PATH", "/backend/pkcs7/verify/attached")
EIMZO_TIMEOUT = float(os.getenv("EIMZO_TIMEOUT", "15"))
# Per-domain API keys for the E-IMZO browser client, "domain:key,domain2:key2" (issued by E-IMZO for your domain)
EIMZO_API_KEYS = [tuple(p.split(":", 1)) for p in os.getenv("EIMZO_API_KEYS", "").split(",") if ":" in p]


class EimzoError(Exception):
    def __init__(self, code: str, params: dict | None = None):
        super().__init__(code)
        self.code, self.params = code, params or {}


def public_config() -> dict:
    return {"mode": SIGNATURE_MODE, "api_keys": [list(k) for k in EIMZO_API_KEYS],
            "server_configured": bool(EIMZO_SERVER_URL)}


def verify_attached(pkcs7_b64: str, expected_payload: str, client_ip: str | None) -> dict:
    """Verify an attached PKCS#7 with the E-IMZO server; return signer info. Raises EimzoError."""
    if not EIMZO_SERVER_URL:
        raise EimzoError("eimzo_server_not_configured")
    try:
        base64.b64decode(pkcs7_b64, validate=True)
    except Exception as exc:
        raise EimzoError("bad_pkcs7") from exc
    req = urllib.request.Request(
        EIMZO_SERVER_URL + EIMZO_VERIFY_PATH, data=pkcs7_b64.encode(), method="POST",
        headers={"Content-Type": "text/plain", "X-Real-IP": client_ip or "127.0.0.1"})
    try:
        with urllib.request.urlopen(req, timeout=EIMZO_TIMEOUT) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise EimzoError("eimzo_server_unreachable") from exc
    info = _extract(body)
    if not info["valid"]:
        raise EimzoError("signature_invalid", {"reason": info.get("reason")})
    if info["content"] is not None and info["content"] != expected_payload:
        raise EimzoError("signed_content_mismatch")
    return info


def _extract(body: dict) -> dict:
    """Map the E-IMZO server response to {valid, content, signer:{name,tin,pinfl,serial,valid_to}, reason}."""
    status_ok = body.get("status") == 1 or body.get("success") is True
    p7 = body.get("pkcs7Info") or {}
    signers = p7.get("signers") or []
    s0 = signers[0] if signers else {}
    chain = s0.get("certificate") or []
    cert = chain[0] if chain else {}
    subj = cert.get("subjectInfo") or cert.get("subjectName") or {}
    content_b64 = p7.get("documentBase64")
    content = base64.b64decode(content_b64).decode("utf-8") if content_b64 else None
    valid = bool(status_ok and s0 and s0.get("verified", True) and s0.get("certificateVerified", True))
    return {
        "valid": valid,
        "content": content,
        "reason": body.get("message") or body.get("reason"),
        "signer": {
            "name": subj.get("CN") or subj.get("cn"),
            "tin": subj.get("UID") or subj.get("1.2.860.3.16.1.1") or subj.get("tin"),
            "pinfl": subj.get("1.2.860.3.16.1.2") or subj.get("pinfl"),
            "serial": cert.get("serialNumber"),
            "valid_to": (cert.get("validTo") or cert.get("validto")),
            "signed_at": s0.get("signingTime"),
        },
    }
