from __future__ import annotations
import yaml
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional

_CONFIG_PATH = os.environ.get("REOLA_SUPPORT_CONFIG", "config.yml")


@dataclass
class SiteConfig:
    name: str = "Reola Support"
    domain: str = "reola.dev"
    logo_url: str = ""
    language: str = "en"


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8000
    secret_key: str = ""
    cors_origins: List[str] = field(default_factory=lambda: ["*"])
    redis_url: str = ""  # e.g. redis://localhost:6379/0 — enables shared
    # state (rate limits now, WS backplane next). Empty = in-memory only.


@dataclass
class AdminConfig:
    default_username: str = "admin"
    default_password: str = ""
    session_hours: int = 24


@dataclass
class DatabaseConfig:
    type: str = "sqlite"
    path: str = "./data/support.db"
    host: str = "localhost"
    port: int = 5432
    name: str = "reola_support"
    username: str = ""
    password: str = ""


@dataclass
class ChatConfig:
    widget_color: str = "#2563eb"
    welcome_message: str = "Hello! How can I help you?"
    # DEAD: round-tripped through GET /api/config (main.py) and editable in
    # Site Settings, but widget.js never renders either value anywhere — the
    # "leave a message while offline" UI that used to display offline_message
    # was disabled (see widget.js's showOfflineForm cluster). Kept as config
    # only; wire one up to a visible banner, or remove both, if revisited.
    offline_message: str = "We're offline right now. Leave a message and we'll get back to you."
    response_time_text: str = "Usually replies within a few minutes"
    notification_sound: bool = True


@dataclass
class LimitsConfig:
    max_file_size_mb: int = 10
    max_image_size_mb: int = 5
    allowed_file_types: List[str] = field(
        default_factory=lambda: ["jpg", "jpeg", "png", "gif", "pdf", "doc", "docx", "txt", "zip"]
    )
    max_message_length: int = 4000
    conversations_per_page: int = 20
    # Caps concurrent visitor WebSocket connections from a single IP. The
    # per-connection frame-rate guard in chat.py only throttles an already-open
    # socket; without this, a script can still open unlimited sockets (each
    # under a different fake visitor_id) from one IP and multiply its effective
    # message budget. 30 is generous for real users (multiple tabs/devices
    # behind NAT) while still bounding a single-IP flood.
    max_ws_connections_per_ip: int = 30
    # Bounds how many visitor WS connections can be mid-setup (accept + DB
    # lookups + history fetch) at the same instant. This is a generic,
    # self-hosted project that has to survive on whatever hardware someone
    # points it at — a connection burst (e.g. every open tab reconnecting at
    # once after a restart) costs real CPU per connection on a single event
    # loop; without a cap that cost lands on every arrival at once, which is
    # fine on a beefy box but can bog down a small VPS. Excess arrivals queue
    # on this semaphore (FIFO) instead of all racing the loop simultaneously —
    # already-open conversations are untouched, since the cap only wraps the
    # setup phase, not the connection's whole lifetime.
    max_concurrent_ws_setups: int = 50


@dataclass
class RateLimitsConfig:
    # Per-connection WebSocket flood guard (chat.py). nginx limit_req can't see
    # individual WS frames, so message-rate abuse is capped here in code.
    ws_flood_window_seconds: float = 5.0
    ws_flood_max_frames: int = 40          # ~8/s sustained
    # Admin login lockout (auth.py).
    login_max_attempts: int = 5
    login_lockout_seconds: int = 900       # 15 min
    # Public, unauthenticated endpoints — capped per IP (ratelimit.py).
    form_submit_max: int = 15
    form_submit_window_seconds: int = 600
    upload_max: int = 20
    upload_window_seconds: int = 600
    offline_message_max: int = 10
    offline_message_window_seconds: int = 600
    rating_max: int = 20
    rating_window_seconds: int = 600
    ban_appeal_max: int = 5
    ban_appeal_window_seconds: int = 3600
    # Knowledge-base like/dislike voting (routes/kb.py) — capped per IP since
    # it's an unauthenticated write, same shape as rating_max above.
    kb_feedback_max: int = 30
    kb_feedback_window_seconds: int = 600
    # Public REST API (routes/public_api.py) — per API key, not per IP, since
    # callers are authenticated integrations rather than anonymous visitors.
    api_key_max: int = 120
    api_key_window_seconds: int = 60
    # Public e-mail signup (routes/email_public.py) — capped per IP. Tighter
    # than form_submit: each accepted signup can trigger an outbound SMTP
    # send (the verification e-mail), so this also bounds how fast a single
    # IP can make the server dial out.
    email_subscribe_max: int = 8
    email_subscribe_window_seconds: int = 600
    # Chat e-mail verification (routes/chat.py visitor_ws) — caps how many
    # verification e-mails a single IP can trigger by rotating visitor_id/
    # email pairs. The per-recipient limit in emailer.py only protects one
    # target address at a time; this is what stops a single sender from
    # bombarding many different addresses.
    chat_email_verify_ip_max: int = 5
    chat_email_verify_ip_window_seconds: int = 600
    # Blanket per-IP request flood throttle (main.py global middleware) — a
    # cap across EVERY HTTP endpoint, layered on top of the per-endpoint
    # limits above. It's the DDoS/abuse backstop: a path with no specific
    # limit, a client stuck in a retry loop, a buggy integration, or even an
    # authenticated admin hammering the API can't push one IP past this.
    # Cheap static/asset/health/metrics paths are exempt (see main.py), so
    # this counts dynamic requests only. The default is deliberately generous
    # — a shared-NAT office of several agents polling the dashboard stays well
    # under it, while a single-IP flood (hundreds/sec) is cut off. Lower it
    # for stricter protection, raise it for very large shared-NAT deployments.
    # This only ever protects THIS instance; it never touches the host or any
    # other site running alongside it. Distributed (many-IP) floods still need
    # an upstream nginx/CDN/cloud layer — a per-IP cap can't see those.
    global_ip_max: int = 600
    global_ip_window_seconds: int = 60


@dataclass
class AIConfig:
    enabled: bool = False
    provider: str = "openai"
    api_key: str = ""
    model: str = "gpt-3.5-turbo"
    system_prompt: str = "You are a customer support assistant. Be polite and helpful."
    auto_reply: bool = True
    handoff_message: str = "Connecting you to a support agent, please wait."
    confidence_threshold: float = 0.7


@dataclass
class AppConfig:
    site: SiteConfig = field(default_factory=SiteConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    admin: AdminConfig = field(default_factory=AdminConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    chat: ChatConfig = field(default_factory=ChatConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    rate_limits: RateLimitsConfig = field(default_factory=RateLimitsConfig)
    ai: AIConfig = field(default_factory=AIConfig)


def _apply(dataclass_obj, data: dict):
    for key, val in data.items():
        if hasattr(dataclass_obj, key):
            setattr(dataclass_obj, key, val)


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines into os.environ (no overwrite).
    Keeps secrets out of config.yml / version control."""
    env_file = Path(os.environ.get("REOLA_SUPPORT_ENV", path))
    if not env_file.exists():
        return
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


def _apply_env_overrides(cfg: AppConfig) -> None:
    """Secrets and a few operational values may come from the environment.
    Environment always wins over config.yml so secrets never live in YAML."""
    env = os.environ
    if env.get("SECRET_KEY"):
        cfg.server.secret_key = env["SECRET_KEY"]
    if env.get("ADMIN_PASSWORD"):
        cfg.admin.default_password = env["ADMIN_PASSWORD"]
    if env.get("AI_API_KEY"):
        cfg.ai.api_key = env["AI_API_KEY"]
    if env.get("REOLA_SUPPORT_PORT"):
        try:
            cfg.server.port = int(env["REOLA_SUPPORT_PORT"])
        except ValueError:
            pass

    # ── Redis (shared-state backplane) ────────────────────────────────────────
    if env.get("REDIS_URL"):
        cfg.server.redis_url = env["REDIS_URL"]

    # ── Database ──────────────────────────────────────────────────────────────
    # A single DATABASE_URL wins (12-factor style), e.g.
    #   postgres://user:pass@host:5432/dbname   or   sqlite:///./data/support.db
    # Falls back to discrete DB_* vars, then to config.yml defaults. Keeping DB
    # creds in env (not YAML) is what makes the same image deployable to many
    # servers pointing at one shared Postgres.
    db_url = env.get("DATABASE_URL", "").strip()
    if db_url:
        _apply_database_url(cfg, db_url)
    else:
        if env.get("DB_TYPE"):
            cfg.database.type = env["DB_TYPE"]
        if env.get("DB_HOST"):
            cfg.database.host = env["DB_HOST"]
        if env.get("DB_PORT"):
            try:
                cfg.database.port = int(env["DB_PORT"])
            except ValueError:
                pass
        if env.get("DB_NAME"):
            cfg.database.name = env["DB_NAME"]
        if env.get("DB_USER"):
            cfg.database.username = env["DB_USER"]
        if env.get("DB_PASSWORD"):
            cfg.database.password = env["DB_PASSWORD"]


def _apply_database_url(cfg: AppConfig, url: str) -> None:
    """Parse a DATABASE_URL into the discrete database config fields so the
    rest of the code path (database._make_db) stays unchanged."""
    from urllib.parse import urlparse, unquote
    p = urlparse(url)
    scheme = (p.scheme or "").lower()
    if scheme.startswith("sqlite"):
        # sqlite:///relative/path  or  sqlite:////absolute/path
        cfg.database.type = "sqlite"
        path = (p.path or "").lstrip("/")
        if url.startswith("sqlite:////"):
            path = "/" + path  # absolute
        cfg.database.path = path or cfg.database.path
        return
    if scheme.startswith("postgres") or scheme.startswith("postgresql"):
        cfg.database.type = "postgres"
    elif scheme.startswith("mysql"):
        cfg.database.type = "mysql"
    else:
        cfg.database.type = scheme or cfg.database.type
    if p.hostname:
        cfg.database.host = p.hostname
    if p.port:
        cfg.database.port = p.port
    if p.username:
        cfg.database.username = unquote(p.username)
    if p.password:
        cfg.database.password = unquote(p.password)
    dbname = (p.path or "").lstrip("/")
    if dbname:
        cfg.database.name = dbname


def load_config(path: str = _CONFIG_PATH) -> AppConfig:
    _load_dotenv()
    cfg = AppConfig()
    config_file = Path(path)
    if config_file.exists():
        with open(config_file, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        if "site" in raw:
            _apply(cfg.site, raw["site"])
        if "server" in raw:
            _apply(cfg.server, raw["server"])
        if "admin" in raw:
            _apply(cfg.admin, raw["admin"])
        if "database" in raw:
            _apply(cfg.database, raw["database"])
        if "chat" in raw:
            _apply(cfg.chat, raw["chat"])
        if "limits" in raw:
            _apply(cfg.limits, raw["limits"])
        if "rate_limits" in raw:
            _apply(cfg.rate_limits, raw["rate_limits"])
        if "ai" in raw:
            _apply(cfg.ai, raw["ai"])
    _apply_env_overrides(cfg)
    return cfg


config: AppConfig = load_config()
