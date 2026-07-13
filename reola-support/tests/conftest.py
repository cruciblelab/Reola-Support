"""
Shared pytest configuration.

Inserts the project directory onto sys.path so `from server import ...`
resolves regardless of how pytest is invoked. `python -m pytest` happens to
add the current directory to sys.path automatically, but the bare `pytest`
entry point (what CI and most editors use) does not — without this, the
whole suite fails at collection with ModuleNotFoundError: No module named
'server' the moment it's run any way other than `python -m pytest`.

Also sets the environment BEFORE any `server.*` module is imported, so the
whole suite runs against a throwaway SQLite DB with a fixed secret and never
touches a real Postgres/Redis. Redis is left unconfigured, so every
shared-state path exercises its in-memory fallback — the default a
contributor runs locally.
"""
import os
import sys
import tempfile
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

# A disposable SQLite file. DATABASE_URL wins over config.yml, so this forces
# the test DB regardless of the project's own configuration.
_DB = pathlib.Path(tempfile.gettempdir()) / "reola_support_pytest.db"
os.environ.setdefault("DATABASE_URL", f"sqlite:////{str(_DB).lstrip('/')}")
os.environ.setdefault("SECRET_KEY", "pytest-secret-not-for-production")
# No REDIS_URL → redis_bus.get_client() returns None → in-memory fallbacks.


def _reset_db_file():
    try:
        if _DB.exists():
            _DB.unlink()
    except Exception:
        pass


# Start each test session from a clean DB file.
_reset_db_file()


# The whole suite drives the app from a single "testclient" IP inside one
# rolling minute, so the global per-IP flood throttle (server/main.py) would
# otherwise accumulate every HTTP test's requests into one bucket and start
# returning 429s in unrelated tests as the suite grows. Default it effectively
# off here; the throttle's own test (tests/test_global_throttle.py) lowers it
# explicitly and restores it, which is the only place its behaviour matters.
def _disable_global_throttle_by_default():
    try:
        from server.config import config
        config.rate_limits.global_ip_max = 10_000_000
    except Exception:
        pass


_disable_global_throttle_by_default()


# department_cache and sla's policy cache (server/ref_cache.py) are
# module-level, process-lifetime caches — without this, a row a test deletes
# or creates directly via the ORM (bypassing the admin routes that call
# invalidate()) would leak into, or be invisible to, whichever test happens
# to read the cache next, including across test files in the same session.
@pytest.fixture(autouse=True)
def _reset_ref_caches():
    from server import department_cache, sla
    department_cache.invalidate()
    sla.invalidate_policy_cache()
    yield
