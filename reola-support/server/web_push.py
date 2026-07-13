"""Web Push notifications for agents (Faz 5.4) -- reaches an agent's browser
even when the admin panel tab isn't open, unlike the existing in-page
Notification API used by showBrowserNotif() in app.core.js (which only fires
while a tab is actually loaded and connected).

Built on py-vapid (VAPID key generation/signing) + pywebpush (RFC8291
message encryption and delivery) rather than hand-rolled ECDH/HKDF/
AES128GCM -- that's exactly the kind of crypto code where a subtle bug fails
silently (the push service accepts the request, the browser just never
manages to decrypt it) with nothing short of a live round-trip able to catch
it. Both are pure-Python-plus-cryptography, no native crypto reimplemented
here.

VAPID keys are generated once, lazily, on first use and persisted as two
Setting rows: the public key is a base64url-encoded raw EC point (exactly
what the browser's PushManager.subscribe({applicationServerKey}) needs, see
GET /api/admin/web-push/vapid-public-key), the private key is the
32-byte raw scalar in the same encoding (what pywebpush.webpush() accepts
directly via Vapid.from_string) and is encrypted at rest like any other
channel secret -- see key_rotation.py's ENCRYPTED_SETTING_KEYS.

Subscriptions are additive per agent (PushSubscription, see its docstring)
-- notify_agent() fans out to every device an agent has opted in on.
notify_agent_if_offline() is the one this codebase's own trigger point
(a new visitor message on an assigned conversation) should call: pushing to
an agent who already has the tab open would just duplicate the in-app
real-time update they're already seeing.
"""
from __future__ import annotations
import asyncio
import base64
import json
import logging

from py_vapid import Vapid
from pywebpush import webpush, WebPushException

from .crypto import encrypt, decrypt
from .config import config

_log = logging.getLogger("reola_support")

_PRIVATE_KEY_SETTING = "webpush_vapid_private_key"
_PUBLIC_KEY_SETTING = "webpush_vapid_public_key"


def _raw_public_b64(vapid: Vapid) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    raw = vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _raw_private_b64(vapid: Vapid) -> str:
    raw = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def get_or_create_vapid_keys() -> tuple[str, str]:
    """(private_b64, public_b64), generating and persisting a keypair on
    first call. Safe to call repeatedly -- returns the same pair once one
    exists."""
    from .database import Setting

    priv_row = Setting.get_or_none(Setting.key == _PRIVATE_KEY_SETTING)
    pub_row = Setting.get_or_none(Setting.key == _PUBLIC_KEY_SETTING)
    if priv_row and pub_row:
        return decrypt(priv_row.value), pub_row.value

    vapid = Vapid()
    vapid.generate_keys()
    priv_b64 = _raw_private_b64(vapid)
    pub_b64 = _raw_public_b64(vapid)

    from . import clock
    (Setting.insert(key=_PRIVATE_KEY_SETTING, value=encrypt(priv_b64), updated_at=clock.utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: encrypt(priv_b64), Setting.updated_at: clock.utcnow()})
     .execute())
    (Setting.insert(key=_PUBLIC_KEY_SETTING, value=pub_b64, updated_at=clock.utcnow())
     .on_conflict(conflict_target=[Setting.key],
                  update={Setting.value: pub_b64, Setting.updated_at: clock.utcnow()})
     .execute())
    return priv_b64, pub_b64


def vapid_public_key() -> str:
    """The applicationServerKey the browser's pushManager.subscribe() call
    needs -- a base64url-encoded raw P-256 point, not PEM."""
    _, pub = get_or_create_vapid_keys()
    return pub


def _vapid_subject() -> str:
    domain = (config.site.domain or "").strip()
    if domain.startswith("http://") or domain.startswith("https://"):
        from urllib.parse import urlparse
        host = urlparse(domain).netloc or "localhost"
    else:
        host = domain or "localhost"
    return f"mailto:admin@{host}"


def send_notification(subscription, title: str, body: str, url: str = "") -> bool:
    """Blocking (network I/O via pywebpush/requests) -- callers on the event
    loop must wrap this in asyncio.to_thread(). Returns True on success.
    A 404/410 from the push service means the browser dropped this
    registration (uninstalled, cleared storage, expired) -- that's expected
    housekeeping, not a failure, so the dead row is removed rather than
    retried forever."""
    from .database import PushSubscription

    priv_b64, _ = get_or_create_vapid_keys()
    payload = json.dumps({"title": title, "body": body, "url": url})
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=payload,
            vapid_private_key=priv_b64,
            vapid_claims={"sub": _vapid_subject()},
        )
        return True
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            PushSubscription.delete().where(PushSubscription.id == subscription.id).execute()
        else:
            _log.warning("web push delivery failed (status=%s): %s", status, e)
        return False
    except Exception as e:
        _log.warning("web push delivery failed: %s", e)
        return False


def notify_agent(agent_id: int, title: str, body: str, url: str = "") -> int:
    """Blocking -- fans out to every subscription this agent has registered
    (multiple devices), best-effort (one dead/failed subscription doesn't
    stop the others). Returns how many succeeded."""
    from .database import PushSubscription

    sent = 0
    for sub in list(PushSubscription.select().where(PushSubscription.agent == agent_id)):
        if send_notification(sub, title, body, url):
            sent += 1
    return sent


async def notify_agent_if_offline(agent_id: int, title: str, body: str, url: str = "") -> None:
    """Skips agents who already have the admin panel open in some tab --
    they're already seeing the equivalent real-time WS update, so a push on
    top of that would just be a duplicate/redundant OS notification."""
    from . import ws_manager

    if agent_id in ws_manager.manager.online_agents():
        return
    try:
        await asyncio.to_thread(notify_agent, agent_id, title, body, url)
    except Exception as e:
        _log.warning("notify_agent_if_offline failed for agent %s: %s", agent_id, e)
