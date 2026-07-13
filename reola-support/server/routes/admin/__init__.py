"""Admin API package.

Split out of the former monolithic admin.py. Every submodule registers its
endpoints on the single shared ``router`` defined in ``_base``; importing the
submodules here is what wires those routes up.

Modules are split into a core set that always ships and an optional set
that's simply organized into its own file per feature area. Optional
modules are imported only when their file is physically present on disk.
"""
import importlib
from pathlib import Path

from ._base import router

_CORE_MODULES = [
    "auth",
    "custom_roles",
    "onboarding",
    "conversations",
    "departments",
    "realtime",   # currently empty; future admin SSE/push endpoints go here
    "content",
    "seo",
    "static_pages",
    "moderation",
    "insights",
    "cookies",
    "backup",
    "email",
    "docs",
]

_OPTIONAL_MODULES = [
    "kb",
    "bots",
    "forms",
    "departments_manage",
    "audit_log",
    "export_data",
    "visitor_lookup",
    "bulk_data",
    "canned_responses",
    "tags",
    "work_schedule",
    "webhooks",
    "telegram",
    "discord",
    "sla",
    "api_keys",
    "contacts",
    "teams",
    "automation",
    "proactive",
    "announcements",
    "whatsapp",
    "messenger",
    "instagram",
    "line",
    "email_channel",
    "analytics",
    "templates",
    "languages",
    "external_auth",
    "seo_tools",
    "status_page",
    "web_push",
    "compliance",
    "legal_consents",
]

_pkg_dir = Path(__file__).parent

for _name in _CORE_MODULES:
    importlib.import_module(f".{_name}", __name__)

for _name in _OPTIONAL_MODULES:
    if (_pkg_dir / f"{_name}.py").is_file():
        importlib.import_module(f".{_name}", __name__)

__all__ = ["router"]
