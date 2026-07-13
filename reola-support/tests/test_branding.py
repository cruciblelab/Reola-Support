"""Tests for white-label branding settings.

The public /api/config endpoint surfaces whatever is currently stored,
same as every other site setting."""
import asyncio

import pytest
from fastapi import HTTPException

from server import database as db
from server.routes.admin import content
from server.routes.admin._schemas import AppSettingsUpdate


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _db():
    from server import settings_cache
    db.init_db()
    db.Setting.delete().execute()  # tests share one SQLite file for the session
    settings_cache.invalidate()
    yield


def test_unrelated_fields_save_normally():
    req = AppSettingsUpdate(site_name="Acme Co")
    _run(content.update_site_settings(req, admin=None))
    stored = {s.key: s.value for s in db.Setting.select()}
    assert stored["site_name"] == "Acme Co"


def test_branding_fields_persist():
    req = AppSettingsUpdate(
        widget_logo_url="https://example.com/widget.png",
        brand_name="Acme Support",
        brand_logo_url="https://example.com/brand.png",
    )
    _run(content.update_site_settings(req, admin=None))
    stored = {s.key: s.value for s in db.Setting.select()}
    assert stored["widget_logo_url"] == "https://example.com/widget.png"
    assert stored["brand_name"] == "Acme Support"
    assert stored["brand_logo_url"] == "https://example.com/brand.png"


def test_branding_url_rejects_non_http_scheme():
    req = AppSettingsUpdate(widget_logo_url="javascript:alert(1)")
    with pytest.raises(HTTPException) as exc:
        _run(content.update_site_settings(req, admin=None))
    assert exc.value.status_code == 400


def test_branding_url_can_be_cleared():
    _run(content.update_site_settings(AppSettingsUpdate(brand_name="Acme"), admin=None))
    _run(content.update_site_settings(AppSettingsUpdate(brand_name=""), admin=None))
    stored = {s.key: s.value for s in db.Setting.select()}
    assert stored["brand_name"] == ""


def test_public_config_exposes_branding_fields():
    import server.main as m
    req = AppSettingsUpdate(widget_logo_url="https://example.com/w.png", brand_name="Acme")
    _run(content.update_site_settings(req, admin=None))
    cfg = m.public_config()
    assert cfg["widget_logo_url"] == "https://example.com/w.png"
    assert cfg["brand_name"] == "Acme"


def test_public_config_branding_fields_default_empty():
    import server.main as m
    cfg = m.public_config()
    assert cfg["widget_logo_url"] == ""
    assert cfg["brand_name"] == ""
    assert cfg["brand_logo_url"] == ""
