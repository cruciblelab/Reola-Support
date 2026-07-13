"""Customer-side Canned Response Packs: a built-in local catalog (see
server/builtin_canned_packs.py) an admin browses and installs/uninstalls
into the local CannedResponse table.

Used to be a marketplace that fetched its catalog and each pack's content
over HTTP from reola_license_server (TTL + Setting-blob + Redis-version-
stamp caching) -- that fetch/cache layer is gone now that the catalog is
plain local Python data.

No 3rd-party import here (unlike templates/language packs) and no paid/
unlock-key tier — packs are purely additive (several can be installed at
once, see InstalledCannedResponsePack's docstring), so this manages a set
of rows keyed by pack_key instead of a single row replaced on every apply.
"""
from __future__ import annotations
import hashlib
import json

from .clock import utcnow
from .builtin_canned_packs import BUILTIN_CANNED_PACKS


class CannedPackError(ValueError):
    pass


async def get_catalog(force_refresh: bool = False) -> dict:
    """The built-in canned-pack catalog. Kept async (and force_refresh,
    unused, for signature compatibility with callers) since it used to be a
    network fetch -- it's just static local data now."""
    return {"packs": BUILTIN_CANNED_PACKS}


def list_installed() -> list[dict]:
    from .database import InstalledCannedResponsePack
    return [
        {
            "pack_key": row.pack_key, "name": row.name, "category": row.category,
            "version": row.version, "version_sha256": row.version_sha256,
            "installed_at": row.installed_at.isoformat() if row.installed_at else None,
        }
        for row in InstalledCannedResponsePack.select()
    ]


def _sync_canned_responses(pack_key: str, items: list) -> int:
    """Replaces every CannedResponse row tagged with this pack_key with a
    fresh set built from items — the same full-overwrite-not-merge approach
    used elsewhere in this codebase (e.g. agent_routing.set_agent_skills):
    simple and safe since these rows are always meant to mirror the pack's
    current content exactly. An agent who has since edited one of these
    replies loses that edit on update — documented in the admin UI, the
    same trade-off template/language pack updates already make."""
    from .database import CannedResponse, database
    with database.atomic():
        CannedResponse.delete().where(CannedResponse.pack_source == pack_key).execute()
        for item in items:
            CannedResponse.create(
                title=item.get("title", ""), content=item.get("body", ""),
                shortcut=item.get("shortcut", ""), pack_source=pack_key,
            )
    return len(items)


async def install(key: str) -> dict:
    """Looks `key` up in the built-in catalog and copies its items into
    CannedResponse (tagged pack_source=key), recording/refreshing the
    InstalledCannedResponsePack row. Safe to call again later to pick up an
    update — see _sync_canned_responses's full-overwrite note."""
    from .database import InstalledCannedResponsePack

    pack = next((p for p in BUILTIN_CANNED_PACKS if p["key"] == key), None)
    if pack is None:
        raise CannedPackError(f"Unknown pack: {key}")

    items = pack.get("items") or []
    if not items:
        raise CannedPackError("This pack has no canned replies to install.")

    item_count = _sync_canned_responses(key, items)
    version_sha256 = hashlib.sha256(json.dumps(items, sort_keys=True).encode("utf-8")).hexdigest()

    (InstalledCannedResponsePack.insert(
        pack_key=key, name=pack.get("name") or key, category=pack.get("category") or "",
        version=1, version_sha256=version_sha256,
        installed_at=utcnow(),
    ).on_conflict(
        conflict_target=[InstalledCannedResponsePack.pack_key],
        update={
            InstalledCannedResponsePack.name: pack.get("name") or key,
            InstalledCannedResponsePack.category: pack.get("category") or "",
            InstalledCannedResponsePack.version: 1,
            InstalledCannedResponsePack.version_sha256: version_sha256,
            InstalledCannedResponsePack.installed_at: utcnow(),
        },
    ).execute())
    return {"pack_key": key, "name": pack.get("name") or key, "item_count": item_count}


def uninstall(key: str) -> None:
    """Removes the installed-pack row AND every CannedResponse it created —
    an agent-authored reply is never touched since it never carries this
    pack_source value."""
    from .database import InstalledCannedResponsePack, CannedResponse, database
    with database.atomic():
        CannedResponse.delete().where(CannedResponse.pack_source == key).execute()
        InstalledCannedResponsePack.delete().where(InstalledCannedResponsePack.pack_key == key).execute()


def update_available(key: str) -> bool:
    """Always False: the catalog is static local Python data shipped with
    the product itself, so there is no separate upstream version for an
    installed pack to ever drift behind."""
    return False
