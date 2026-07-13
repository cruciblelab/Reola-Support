"""
Widget size-tier setting (mini | medium | full | manual): the admin settings
route validates/clamps it, and /api/config (public_config) surfaces it so the
widget can pick its CSS size class. Mirrors tests/test_branding.py's pattern
(direct route call + public_config read). widget_size_mode needs no license
feature — it's a plain appearance setting, so no monkeypatch of has_feature.
"""
import asyncio

import pytest

from server import database as db
from server.routes.admin import content
from server.routes.admin._schemas import AppSettingsUpdate


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _db():
    from server import settings_cache
    db.init_db()
    db.Setting.delete().execute()
    settings_cache.invalidate()
    yield


@pytest.mark.parametrize("mode", ["mini", "medium", "full", "manual"])
def test_valid_size_modes_round_trip_to_public_config(mode):
    import server.main as m
    _run(content.update_site_settings(AppSettingsUpdate(widget_size_mode=mode), admin=None))
    assert m.public_config()["widget_size_mode"] == mode


def test_invalid_size_mode_clamps_to_mini_on_write():
    import server.main as m
    _run(content.update_site_settings(AppSettingsUpdate(widget_size_mode="gigantic"), admin=None))
    # The write side coerces anything off the whitelist to "mini" rather than
    # persisting junk that the widget would then have to defend against.
    assert m.public_config()["widget_size_mode"] == "mini"


def test_public_config_defaults_to_mini_when_never_set():
    import server.main as m
    assert m.public_config()["widget_size_mode"] == "mini"


def test_public_config_hardens_a_bad_stored_value():
    """Even if a bad value reached the Setting row some other way (older
    build, manual DB edit), public_config() must still hand the widget a safe
    value rather than a class name that doesn't exist."""
    import server.main as m
    from server import settings_cache
    db.Setting.create(key="widget_size_mode", value="bogus")
    settings_cache.invalidate()
    assert m.public_config()["widget_size_mode"] == "mini"
