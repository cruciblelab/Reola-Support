"""Language-pack admin surface: import a 3rd-party translation pack, or
revert to the built-in locale files. See server/language_manager.py for the
actual logic — this module is just the HTTP layer over it.

English, Turkish, and German ship as normal built-in locale files (see
server/static/locales/) rather than as a marketplace an admin browses and
applies from here — there is no more catalog/apply flow.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...database import Agent
from ...auth import require_permission
from ... import language_manager
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/languages")
def list_languages(admin: Agent = Depends(require_permission("manage_languages"))):
    return {"installed": language_manager.get_installed()}


@router.post("/languages/import")
async def import_language(req: LanguageImportRequest,
                           admin: Agent = Depends(require_permission("manage_languages"))):
    if req.acknowledged_warning is not True:
        raise HTTPException(400, "You must acknowledge the 3rd-party language pack warning before importing.")
    try:
        installed = await language_manager.import_third_party(
            lang_key=req.lang_key, strings_json=req.strings_json, name=req.name,
        )
    except language_manager.LanguageError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "language_import", "language", None, req.name or req.lang_key)
    return installed


@router.delete("/languages/installed")
def revert_language(admin: Agent = Depends(require_permission("manage_languages"))):
    language_manager.revert_to_default()
    _audit(admin.display_name or admin.username, "language_revert", "language", None, "")
    return {"ok": True}
