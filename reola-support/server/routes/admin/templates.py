"""Widget-template admin surface: browse the built-in template catalog,
apply/update an official template, or import a 3rd-party one. See
server/template_manager.py for the actual fetch/cache/apply logic — this
module is just the HTTP layer over it.
"""
from __future__ import annotations
from fastapi import Depends, File, Form, HTTPException, UploadFile

from ...database import Agent
from ...auth import require_permission
from ... import template_manager
from ._base import router, _audit
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/templates")
async def list_templates(admin: Agent = Depends(require_permission("manage_templates"))):
    catalog = await template_manager.get_catalog()
    return {
        "templates": catalog.get("templates", []),
        "catalog_error": catalog.get("error"),
        "installed": template_manager.get_installed(),
        "update_available": template_manager.update_available(),
    }


@router.post("/templates/{key}/apply")
async def apply_template(key: str, req: TemplateApplyRequest,
                          admin: Agent = Depends(require_permission("manage_templates"))):
    try:
        installed = await template_manager.apply_template(key, req.unlock_key)
    except template_manager.TemplateError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "template_apply", "template", None, key)
    return installed


@router.post("/templates/import")
async def import_template(source_url: str = Form(default="", max_length=2_048),
                           name: str = Form(default="", max_length=128),
                           acknowledged_warning: bool = Form(default=False),
                           file: UploadFile | None = File(default=None),
                           admin: Agent = Depends(require_permission("manage_templates"))):
    if acknowledged_warning is not True:
        raise HTTPException(400, "You must acknowledge the 3rd-party template warning before importing.")
    zip_bytes = await file.read() if file is not None else b""
    try:
        installed = await template_manager.import_third_party(
            source_url=source_url, zip_bytes=zip_bytes, name=name,
        )
    except template_manager.TemplateError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "template_import", "template", None, name or source_url)
    return installed


@router.delete("/templates/installed")
def revert_template(admin: Agent = Depends(require_permission("manage_templates"))):
    template_manager.revert_to_default()
    _audit(admin.display_name or admin.username, "template_revert", "template", None, "")
    return {"ok": True}
