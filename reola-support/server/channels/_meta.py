"""Shared Meta Graph API webhook-verification helpers.

WhatsApp, Messenger, and Instagram all sit on Meta's same webhook
subscription model: a GET handshake that echoes back hub.challenge after
checking hub.verify_token, and a POST delivery signed with
X-Hub-Signature-256 (an HMAC-SHA256 over the raw body, keyed by the
customer's own Meta App secret). Extracted here because all three channels'
verify_webhook_get/verify_webhook_post would otherwise be byte-for-byte
copies of this exact, security-sensitive logic.
"""
from __future__ import annotations
import hashlib
import hmac


def verify_handshake(query_params: dict, expected_verify_token: str) -> str | None:
    if query_params.get("hub.mode") != "subscribe":
        return None
    provided = query_params.get("hub.verify_token", "")
    if not expected_verify_token or not hmac.compare_digest(provided, expected_verify_token):
        return None
    return query_params.get("hub.challenge")


def verify_signature(headers, raw_body: bytes, app_secret: str) -> bool:
    if not app_secret:
        return False
    signature = headers.get("x-hub-signature-256", "")
    if not signature.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)
