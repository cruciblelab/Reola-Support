"""
Tests for server/canned_pack_manager.py — the built-in local pack catalog,
install/uninstall round-trips, the full-overwrite _sync_canned_responses
behavior (an agent-authored reply must survive install/uninstall of an
unrelated pack untouched), and update_available()'s permanently-False
behavior now that there's no remote catalog to diff against. No unlock-key
tests here — this category has no paid tier.
"""
import asyncio
import hashlib
import json

import pytest

from server import database as db
from server import canned_pack_manager as cpm
from server.builtin_canned_packs import BUILTIN_CANNED_PACKS


@pytest.fixture(autouse=True)
def _setup():
    db.init_db()
    db.InstalledCannedResponsePack.delete().execute()
    db.CannedResponse.delete().execute()
    yield
    db.InstalledCannedResponsePack.delete().execute()
    db.CannedResponse.delete().execute()


# ── get_catalog: built-in local data, no network involved ───────────────────

def test_get_catalog_returns_all_three_builtin_packs():
    result = asyncio.run(cpm.get_catalog())
    assert len(result["packs"]) == 3
    assert result["packs"] == BUILTIN_CANNED_PACKS


def test_get_catalog_includes_expected_keys():
    result = asyncio.run(cpm.get_catalog())
    keys = {p["key"] for p in result["packs"]}
    assert keys == {"ecommerce", "saas_support", "real_estate"}


def test_get_catalog_force_refresh_still_returns_same_data():
    result = asyncio.run(cpm.get_catalog(force_refresh=True))
    assert len(result["packs"]) == 3


# ── list_installed ───────────────────────────────────────────────────────────

def test_list_installed_empty_when_none():
    assert cpm.list_installed() == []


def test_list_installed_includes_expected_fields():
    db.InstalledCannedResponsePack.create(
        pack_key="ecommerce", name="E-commerce", category="Retail",
        version=1, version_sha256="abc",
    )
    installed = cpm.list_installed()
    assert len(installed) == 1
    assert installed[0]["pack_key"] == "ecommerce"
    assert installed[0]["version"] == 1


# ── install / uninstall ──────────────────────────────────────────────────────

def test_install_creates_canned_responses_tagged_with_pack_source():
    result = asyncio.run(cpm.install("ecommerce"))
    assert result["item_count"] == 5

    rows = list(db.CannedResponse.select().where(db.CannedResponse.pack_source == "ecommerce"))
    assert len(rows) == 5

    installed = db.InstalledCannedResponsePack.get(db.InstalledCannedResponsePack.pack_key == "ecommerce")
    assert installed.version == 1
    expected_sha = hashlib.sha256(
        json.dumps(next(p for p in BUILTIN_CANNED_PACKS if p["key"] == "ecommerce")["items"], sort_keys=True).encode("utf-8")
    ).hexdigest()
    assert installed.version_sha256 == expected_sha


def test_install_unknown_key_raises():
    with pytest.raises(cpm.CannedPackError):
        asyncio.run(cpm.install("does-not-exist"))
    assert db.InstalledCannedResponsePack.select().count() == 0


def test_install_is_additive_not_singleton():
    """Unlike templates/language packs, multiple packs can be installed at
    once -- this is the core architectural difference documented on
    InstalledCannedResponsePack."""
    asyncio.run(cpm.install("ecommerce"))
    asyncio.run(cpm.install("saas_support"))
    assert db.InstalledCannedResponsePack.select().count() == 2
    assert db.CannedResponse.select().count() == 10


def test_reinstall_replaces_only_that_packs_rows_not_agent_authored_ones():
    """The critical safety property of the full-overwrite sync: an agent's
    manually-authored canned reply (pack_source="") must never be touched by
    installing/updating/uninstalling an unrelated pack."""
    agent_reply = db.CannedResponse.create(title="My own reply", content="Hi there", shortcut="hi")

    asyncio.run(cpm.install("ecommerce"))
    pack_rows_v1 = list(db.CannedResponse.select().where(db.CannedResponse.pack_source == "ecommerce"))
    assert len(pack_rows_v1) == 5

    # Reinstalling (e.g. re-run after an app upgrade changed the built-in
    # content) must fully replace the pack's own rows, not duplicate them.
    asyncio.run(cpm.install("ecommerce"))
    pack_rows_v2 = list(db.CannedResponse.select().where(db.CannedResponse.pack_source == "ecommerce"))
    assert len(pack_rows_v2) == 5

    # The agent-authored row is completely untouched.
    still_there = db.CannedResponse.get_or_none(db.CannedResponse.id == agent_reply.id)
    assert still_there is not None
    assert still_there.title == "My own reply"
    assert still_there.pack_source == ""


def test_uninstall_removes_pack_rows_and_installed_row_but_not_agent_authored():
    db.CannedResponse.create(title="Manual", content="hand-written", shortcut="m")

    asyncio.run(cpm.install("ecommerce"))
    assert db.CannedResponse.select().count() == 6

    cpm.uninstall("ecommerce")
    assert db.InstalledCannedResponsePack.select().count() == 0
    remaining = list(db.CannedResponse.select())
    assert len(remaining) == 1
    assert remaining[0].title == "Manual"


def test_uninstall_noop_when_not_installed():
    cpm.uninstall("nonexistent")  # must not raise


# ── update_available ──────────────────────────────────────────────────────────
# Static local data has no separate upstream version to drift behind, so
# this is always False now regardless of what's installed.

def test_update_available_always_false():
    assert cpm.update_available("ecommerce") is False
    db.InstalledCannedResponsePack.create(pack_key="ecommerce", name="E-commerce", version_sha256="abc")
    assert cpm.update_available("ecommerce") is False
