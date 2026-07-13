"""Site settings admin endpoints (core — always shipped).

Canned responses, tags, work schedule, webhooks and the Telegram channel
admin UI used to live in this file; they've been split into their own
per-feature module files (canned_responses.py, tags.py, work_schedule.py,
webhooks.py, telegram.py) for organization. See routes/admin/__init__.py.
"""
from __future__ import annotations
from typing import Any, Dict
from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, Setting
from ...auth import require_permission

from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


def _safe_branding_url(value: str) -> str:
    """Branding URLs are rendered as <img src> / login-page links — restrict
    to http(s) so a stray javascript: or data: scheme can't be pasted into
    an admin field (img src ignores javascript: anyway, but reject at the
    door rather than relying on that)."""
    value = value.strip()
    if value and not (value.startswith("http://") or value.startswith("https://")):
        raise HTTPException(400, "Branding URL must start with http:// or https://")
    return value[:1024]


# ── Site Settings ─────────────────────────────────────────────────────────────

@router.get("/settings")
def get_site_settings(admin: Agent = Depends(require_permission("manage_settings"))):
    return {s.key: s.value for s in Setting.select()}


@router.put("/settings")
async def update_site_settings(req: AppSettingsUpdate, admin: Agent = Depends(require_permission("manage_settings"))):
    data: Dict[str, Any] = {}
    if req.site_name is not None:
        data["site_name"] = req.site_name
    if req.widget_color is not None:
        data["widget_color"] = req.widget_color
    if req.welcome_message is not None:
        data["welcome_message"] = req.welcome_message
    if req.offline_message is not None:
        data["offline_message"] = req.offline_message
    if req.proactive_delay_seconds is not None:
        data["proactive_delay_seconds"] = str(req.proactive_delay_seconds)
    if req.notification_sound is not None:
        data["notification_sound"] = "true" if req.notification_sound else "false"
    if req.widget_width is not None:
        # clamp to 280–560 px
        data["widget_width"] = str(max(280, min(560, req.widget_width)))
    if req.proactive_bubbles is not None:
        data["proactive_bubbles"] = req.proactive_bubbles
    if req.widget_position is not None:
        data["widget_position"] = "left" if req.widget_position == "left" else "right"
    if req.language is not None:
        from ... import language_manager
        lang = (req.language or "").strip().lower()
        data["language"] = lang if language_manager.is_allowed_lang(lang) else "en"
    if req.widget_icon is not None:
        data["widget_icon"] = req.widget_icon[:8]
    if req.widget_radius is not None:
        data["widget_radius"] = str(max(0, min(28, req.widget_radius)))
    if req.widget_size_mode is not None:
        data["widget_size_mode"] = req.widget_size_mode if req.widget_size_mode in ("mini", "medium", "full", "manual") else "mini"
    if req.widget_texts is not None:
        data["widget_texts"] = req.widget_texts
    if req.bubble_dismiss_days is not None:
        data["bubble_dismiss_days"] = str(max(0, req.bubble_dismiss_days))
    if req.require_info_form is not None:
        data["require_info_form"] = "true" if req.require_info_form else "false"
    if req.require_chat_email_verification is not None:
        data["require_chat_email_verification"] = "true" if req.require_chat_email_verification else "false"
    if req.restrict_uploads_until_verified is not None:
        data["restrict_uploads_until_verified"] = "true" if req.restrict_uploads_until_verified else "false"
    if req.widget_logo_url is not None:
        data["widget_logo_url"] = _safe_branding_url(req.widget_logo_url)
    if req.brand_name is not None or req.brand_logo_url is not None:
        if req.brand_name is not None:
            data["brand_name"] = req.brand_name[:128]
        if req.brand_logo_url is not None:
            data["brand_logo_url"] = _safe_branding_url(req.brand_logo_url)
    if req.home_tab_enabled is not None:
        data["home_tab_enabled"] = "true" if req.home_tab_enabled else "false"
    if req.home_articles_count is not None:
        data["home_articles_count"] = str(max(1, min(20, req.home_articles_count)))
    if req.kb_feedback_enabled is not None:
        data["kb_feedback_enabled"] = "true" if req.kb_feedback_enabled else "false"
    if req.kb_feedback_position is not None:
        data["kb_feedback_position"] = "top" if req.kb_feedback_position == "top" else "bottom"
    if req.kb_view_tracking_mode is not None:
        data["kb_view_tracking_mode"] = "identity" if req.kb_view_tracking_mode == "identity" else "ip"
    if req.home_show_notifications is not None:
        data["home_show_notifications"] = "true" if req.home_show_notifications else "false"
    if req.home_show_news is not None:
        data["home_show_news"] = "true" if req.home_show_news else "false"
    if req.home_show_articles is not None:
        data["home_show_articles"] = "true" if req.home_show_articles else "false"
    if req.kb_portal_enabled is not None:
        data["kb_portal_enabled"] = "true" if req.kb_portal_enabled else "false"
    for key, value in data.items():
        (Setting.insert(key=key, value=str(value), updated_at=utcnow())
         .on_conflict(conflict_target=[Setting.key],
                      update={Setting.value: str(value), Setting.updated_at: utcnow()})
         .execute())
    from ...settings_cache import invalidate as _invalidate_settings
    _invalidate_settings()
    # Notify all connected agents so their UI reflects new settings immediately
    from ...ws_manager import manager as _ws_manager
    from ...settings_cache import get_settings as _get_settings
    updated = _get_settings()
    await _ws_manager.broadcast_to_agents({
        "type": "settings_changed",
        "settings": {
            "widget_color": updated.get("widget_color", ""),
            "welcome_message": updated.get("welcome_message", ""),
            "site_name": updated.get("site_name", ""),
            "widget_position": updated.get("widget_position", "right"),
            "language": updated.get("language", "en"),
            "brand_name": updated.get("brand_name", ""),
            "brand_logo_url": updated.get("brand_logo_url", ""),
        }
    })
    # Notify all connected visitors so widget applies new color/name live
    await _ws_manager.broadcast_to_visitors({
        "type": "settings_changed",
        "config": {
            "color": updated.get("widget_color", ""),
            "site_name": updated.get("site_name", ""),
            "welcome_message": updated.get("welcome_message", ""),
            "widget_logo_url": updated.get("widget_logo_url", ""),
            "widget_size_mode": updated.get("widget_size_mode", ""),
        }
    })
    return {"ok": True}
