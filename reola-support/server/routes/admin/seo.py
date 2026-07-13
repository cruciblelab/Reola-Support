"""Site-wide SEO & site-identity admin settings for the public support
portal (server/routes/portal.py) — search-engine verification codes,
analytics injection, a custom robots.txt override, and the favicon/apple
touch icon/theme color used to build the portal's PWA manifest.

Kept as its own file (not folded into content.py's update_site_settings)
since this is now a sizable, distinct feature area — same reasoning as
templates.py/announcements.py getting their own files instead of living
in content.py.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException
from typing import Any, Dict

from ...clock import utcnow
from ...database import Agent, Setting
from ...auth import require_permission

from ._base import router, _audit
from ._schemas import SeoSettingsUpdate

_SEO_KEYS = (
    "seo_site_description", "seo_og_image_url", "seo_twitter_card", "seo_org_name",
    "seo_google_verification", "seo_bing_verification", "seo_analytics_code",
    "seo_robots_txt_custom", "seo_favicon_url", "seo_apple_touch_icon_url", "seo_theme_color",
)


def _safe_url(value: str) -> str:
    """Same restriction as content.py's _safe_branding_url — these are
    rendered as <img src>/<link href>, so reject anything but http(s)."""
    value = value.strip()
    if value and not (value.startswith("http://") or value.startswith("https://")):
        raise HTTPException(400, "URL must start with http:// or https://")
    return value


@router.get("/seo/settings")
def get_seo_settings(admin: Agent = Depends(require_permission("manage_settings"))):
    rows = {s.key: s.value for s in Setting.select().where(Setting.key.in_(_SEO_KEYS))}
    return {key: rows.get(key, "") for key in _SEO_KEYS}


@router.put("/seo/settings")
def update_seo_settings(req: SeoSettingsUpdate, admin: Agent = Depends(require_permission("manage_settings"))):
    data: Dict[str, Any] = {}
    if req.seo_site_description is not None:
        data["seo_site_description"] = req.seo_site_description
    if req.seo_og_image_url is not None:
        data["seo_og_image_url"] = _safe_url(req.seo_og_image_url)
    if req.seo_twitter_card is not None:
        data["seo_twitter_card"] = "summary_large_image" if req.seo_twitter_card == "summary_large_image" else "summary"
    if req.seo_org_name is not None:
        data["seo_org_name"] = req.seo_org_name
    if req.seo_google_verification is not None:
        data["seo_google_verification"] = req.seo_google_verification.strip()
    if req.seo_bing_verification is not None:
        data["seo_bing_verification"] = req.seo_bing_verification.strip()
    if req.seo_analytics_code is not None:
        data["seo_analytics_code"] = req.seo_analytics_code
    if req.seo_robots_txt_custom is not None:
        data["seo_robots_txt_custom"] = req.seo_robots_txt_custom

    identity_fields = (req.seo_favicon_url, req.seo_apple_touch_icon_url, req.seo_theme_color)
    if any(f is not None for f in identity_fields):
        if req.seo_favicon_url is not None:
            data["seo_favicon_url"] = _safe_url(req.seo_favicon_url)
        if req.seo_apple_touch_icon_url is not None:
            data["seo_apple_touch_icon_url"] = _safe_url(req.seo_apple_touch_icon_url)
        if req.seo_theme_color is not None:
            data["seo_theme_color"] = req.seo_theme_color.strip()[:20]

    for key, value in data.items():
        (Setting.insert(key=key, value=str(value), updated_at=utcnow())
         .on_conflict(conflict_target=[Setting.key],
                      update={Setting.value: str(value), Setting.updated_at: utcnow()})
         .execute())
    from ...settings_cache import invalidate as _invalidate_settings
    _invalidate_settings()
    _audit(admin.display_name or admin.username, "seo_settings_update", "settings", None, "")
    return {key: data.get(key, "") for key in _SEO_KEYS}
