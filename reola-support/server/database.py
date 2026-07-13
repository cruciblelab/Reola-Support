from __future__ import annotations
import copy
import os
from pathlib import Path
from peewee import (
    Model, SqliteDatabase, PostgresqlDatabase, MySQLDatabase,
    CharField, TextField, IntegerField, BooleanField,
    DateTimeField, ForeignKeyField, AutoField
)
from playhouse.pool import PooledPostgresqlDatabase, PooledMySQLDatabase
from datetime import datetime
from .config import config
from .crypto import encrypt as _encrypt, decrypt as _decrypt
from .clock import utcnow

db_cfg = config.database

# Performance-oriented SQLite pragmas:
#   wal           — concurrent readers don't block the single writer
#   synchronous   — NORMAL is safe under WAL and far faster than FULL
#   cache_size    — negative value = KiB; ~64MB page cache
#   busy_timeout  — wait instead of erroring when the DB is briefly locked
#   mmap_size     — memory-map up to 256MB for faster reads
#   temp_store    — keep temp tables/indexes in memory
_SQLITE_PRAGMAS = {
    "journal_mode": "wal",
    "foreign_keys": 1,
    "synchronous": 1,          # NORMAL
    "cache_size": -64000,      # ~64MB
    "busy_timeout": 5000,      # 5s
    "mmap_size": 268435456,    # 256MB
    "temp_store": 2,           # MEMORY
}


class CompatPooledMySQLDatabase(PooledMySQLDatabase):
    """MySQL rejects Postgres/SQLite-style explicit conflict targets
    (peewee raises ValueError), but its ON DUPLICATE KEY UPDATE fires on
    ANY unique-key collision — which covers every on_conflict(
    conflict_target=..., update=...) call site in this codebase, since each
    names a unique key of its table. Dropping the target here lets the same
    upsert call sites run unchanged on all three supported backends instead
    of crashing on the first settings write under MySQL. Conflict WHERE
    clauses are deliberately NOT dropped: silently ignoring one would change
    semantics, so those still raise loudly."""
    def conflict_update(self, on_conflict, query):
        if on_conflict._conflict_target or on_conflict._conflict_constraint:
            on_conflict = copy.copy(on_conflict)
            on_conflict._conflict_target = None
            on_conflict._conflict_constraint = None
        return super().conflict_update(on_conflict, query)


def _make_db():
    t = db_cfg.type.lower()
    if t == "sqlite":
        Path(db_cfg.path).parent.mkdir(parents=True, exist_ok=True)
        return SqliteDatabase(db_cfg.path, pragmas=_SQLITE_PRAGMAS)
    if t in ("postgres", "postgresql"):
        # Pooled: FastAPI runs sync handlers in a threadpool, so each worker
        # thread gets its own connection from the pool instead of opening a
        # fresh one per query (or sharing one unsafely across threads).
        # max_connections caps load on the DB; stale_timeout recycles idle
        # connections so they don't pile up. For very high concurrency put a
        # pgbouncer in front and point DATABASE_URL at it.
        return PooledPostgresqlDatabase(
            db_cfg.name, user=db_cfg.username, password=db_cfg.password,
            host=db_cfg.host, port=db_cfg.port,
            max_connections=int(os.environ.get("DB_POOL_MAX", "32")),
            stale_timeout=int(os.environ.get("DB_POOL_STALE", "300")),
            timeout=int(os.environ.get("DB_POOL_TIMEOUT", "10")),
        )
    if t == "mysql":
        return CompatPooledMySQLDatabase(
            db_cfg.name, user=db_cfg.username, password=db_cfg.password,
            host=db_cfg.host, port=db_cfg.port,
            max_connections=int(os.environ.get("DB_POOL_MAX", "32")),
            stale_timeout=int(os.environ.get("DB_POOL_STALE", "300")),
        )
    raise ValueError(f"Unsupported database type: {t}")


database = _make_db()


class BaseModel(Model):
    class Meta:
        database = database


class EncryptedTextField(TextField):
    """TextField that transparently encrypts on write and decrypts on read."""
    def db_value(self, value):
        return _encrypt(value) if value is not None else None

    def python_value(self, value):
        return _decrypt(value) if value is not None else None


class EncryptedCharField(TextField):
    """Encrypted short-text field.

    Declared with a max_length in the models for documentation, but stored as
    TEXT, NOT VARCHAR(n): Fernet ciphertext is much longer than the plaintext,
    and Postgres/MySQL *enforce* VARCHAR length limits (SQLite silently ignores
    them) — so a VARCHAR(512) column would reject the encrypted value and every
    insert would fail on those engines. TEXT has no such cap. max_length is
    accepted and ignored to keep the model definitions unchanged.
    """
    def __init__(self, *args, max_length=None, **kwargs):
        kwargs.pop("max_length", None)
        super().__init__(*args, **kwargs)

    def db_value(self, value):
        return _encrypt(value) if value is not None else None

    def python_value(self, value):
        return _decrypt(value) if value is not None else None


class Department(BaseModel):
    id = AutoField()
    name = CharField(max_length=64, unique=True)
    description = CharField(max_length=256, default="")
    color = CharField(max_length=20, default="#6366f1")
    icon = CharField(max_length=8, default="💼")
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "departments"


class CustomRole(BaseModel):
    """A reusable, named permission set an admin can create once and assign
    to any number of agents — e.g. "Supervisor" with a fixed set of 6
    permissions, instead of re-ticking the same boxes on every agent's own
    individual permissions list.

    Deliberately additive, not exclusive: an agent's effective permissions
    are this role's set UNION its own permissions list (see
    auth.agent_permissions) — mirroring the reola_license_server's own Tier +
    per-license features_add pattern, so an admin can still grant one extra
    permission to a single agent without needing a whole new role for it.
    role=admin agents ignore this entirely (they already get every
    permission)."""
    id = AutoField()
    key = CharField(unique=True, max_length=32)
    name = CharField(max_length=64)
    permissions_json = TextField(default="[]")
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "custom_roles"


class Agent(BaseModel):
    id = AutoField()
    username = CharField(unique=True, max_length=64)
    password_hash = CharField(max_length=256)
    display_name = CharField(max_length=128, default="")
    role = CharField(max_length=16, default="agent")  # admin | agent
    permissions = TextField(default="[]")  # JSON list of permission keys (admin = hepsi)
    # Optional reusable named role (see CustomRole docstring) — additive on
    # top of the permissions list above, not a replacement for it.
    custom_role = ForeignKeyField(CustomRole, null=True, backref="agents", on_delete="SET NULL")
    is_active = BooleanField(default=True)
    is_online = BooleanField(default=False)
    avatar_color = CharField(max_length=20, default="#6366f1")
    department = ForeignKeyField(Department, null=True, backref="agents", on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    # Two-factor auth (TOTP). Opt-in per account — never forced on. Gates
    # access to the backup feature (see auth.require_admin_2fa) on top of
    # the existing admin-role check.
    totp_secret = EncryptedCharField(max_length=128, null=True)
    totp_enabled = BooleanField(default=False)
    totp_backup_codes = TextField(default="[]")  # JSON list of bcrypt-hashed one-time codes
    # Discord slash-command authorization: this agent's Discord user id, once
    # linked via a one-time code (see server/discord_link.py). Not unique at
    # the DB level (default "" would collide across every unlinked row) —
    # discord_link.py checks uniqueness itself before writing.
    discord_user_id = CharField(max_length=32, default="")

    class Meta:
        table_name = "agents"


class Contact(BaseModel):
    """Cross-channel identity for a real person, layered above the bare
    visitor_id anchor (see ContactIdentity). Starts 1:1 with a visitor_id and
    only becomes many-to-one via an explicit admin merge — there is no
    automatic matching (an unverified visitor_email is not a safe signal)."""
    id = AutoField()
    name = EncryptedCharField(max_length=512, default="")
    email = EncryptedCharField(max_length=512, default="")
    phone = EncryptedCharField(max_length=128, default="")
    notes = EncryptedTextField(default="")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    # Soft-merge marker: a merged-away Contact row is never deleted (old
    # exports/audit entries may still reference its id), just stamped so
    # stale references redirect to the survivor via contacts.resolve().
    merged_into = ForeignKeyField("self", null=True, backref="merged_from", on_delete="SET NULL")
    # Channel-provided public profile bits (Discord today). Not encrypted:
    # avatar_url is a public CDN link and roles are guild role NAMES —
    # display metadata, not identity or secrets.
    avatar_url = CharField(max_length=1024, default="")
    discord_roles_json = TextField(default="[]")
    class Meta:
        table_name = "contacts"


class ContactIdentity(BaseModel):
    """Join layer resolving 'which Contact owns this visitor_id'. visitor_id
    keeps its existing meaning everywhere else (Conversation, VisitorField,
    VisitorPageView, OfflineMessage, CookieConsentLog) — this table is purely
    additive on top, never a replacement for it."""
    id = AutoField()
    contact = ForeignKeyField(Contact, backref="identities", on_delete="CASCADE")
    visitor_id = CharField(max_length=64, unique=True)
    channel = CharField(max_length=16, default="website")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "contact_identities"


class Team(BaseModel):
    id = AutoField()
    name = CharField(max_length=64, unique=True)
    description = CharField(max_length=256, default="")
    color = CharField(max_length=20, default="#6366f1")
    is_enabled = BooleanField(default=True)
    # Round-robin cursor for teams.auto_assign — persisted on the row (not in
    # process memory) so it survives restarts and stays correct across
    # multiple workers.
    last_assigned_agent = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "teams"


class TeamMember(BaseModel):
    id = AutoField()
    team = ForeignKeyField(Team, backref="members", on_delete="CASCADE")
    agent = ForeignKeyField(Agent, backref="team_memberships", on_delete="CASCADE")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "team_members"
        indexes = ((("team", "agent"), True),)


class SLAPolicy(BaseModel):
    id = AutoField()
    name = CharField(max_length=128)
    # None = applies to any department/priority (a wildcard dimension).
    # Matching always picks the most specific applicable policy — see
    # server/sla.py:match_policy.
    department = ForeignKeyField(Department, null=True, backref="sla_policies", on_delete="CASCADE")
    priority = CharField(max_length=16, null=True)  # low | normal | high | None=any
    first_response_minutes = IntegerField(null=True)  # None = no target for this leg
    resolution_minutes = IntegerField(null=True)
    is_enabled = BooleanField(default=True)
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "sla_policies"


class Conversation(BaseModel):
    id = AutoField()
    visitor_id = CharField(max_length=64)
    visitor_name = EncryptedCharField(max_length=512, default="Visitor")
    visitor_email = EncryptedCharField(max_length=512, default="")
    status = CharField(max_length=16, default="open")  # open | assigned | closed
    assigned_to = ForeignKeyField(Agent, null=True, backref="conversations", on_delete="SET NULL")
    # contact = cross-channel identity (see Contact); team = which team's
    # queue this belongs to. Both nullable/additive, independent of
    # assigned_to (personal) and department (routing/SLA dimension).
    contact = ForeignKeyField(Contact, null=True, backref="conversations", on_delete="SET NULL")
    team = ForeignKeyField(Team, null=True, backref="conversations", on_delete="SET NULL")
    site_name = CharField(max_length=128, default="")
    page_url = CharField(max_length=1024, default="")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    closed_at = DateTimeField(null=True)
    # Security / tracking metadata
    ip_address = CharField(max_length=64, default="")
    user_agent = CharField(max_length=512, default="")
    country = CharField(max_length=64, default="")
    city = CharField(max_length=128, default="")
    language = CharField(max_length=16, default="")
    priority = CharField(max_length=16, default="normal")  # low | normal | high
    # Department routing
    department = ForeignKeyField(Department, null=True, backref="conversations", on_delete="SET NULL")
    # Where this conversation came from. "website" (the JS widget, talking
    # over the visitor WebSocket) or "telegram" (no WS — visitor_id encodes
    # the chat as "telegram:<chat_id>" and replies go out via the Bot API).
    channel = CharField(max_length=16, default="website")
    # First human agent reply (bot auto-replies never set this — see
    # send_message in routes/admin/conversations.py). Drives the SLA
    # first-response leg in server/sla.py.
    first_response_at = DateTimeField(null=True)
    # Dedup flags so the background SLA loop (main.py:_sla_check_loop) fires
    # the "sla_breach" webhook exactly once per breach, not on every poll.
    sla_first_response_breached = BooleanField(default=False)
    sla_resolution_breached = BooleanField(default=False)
    # Set by an automation rule's "set_sla_policy" action to pin this one
    # conversation to a specific policy regardless of its department/priority.
    # See server/sla.py:match_policy_for_conversation, which checks this
    # before falling back to the normal department/priority match.
    sla_policy_override = ForeignKeyField(SLAPolicy, null=True, backref="overriding_conversations", on_delete="SET NULL")
    # Optional chat-access e-mail confirmation (Site Settings >
    # require_chat_email_verification — off by default). Entirely separate
    # from EmailContact/the marketing opt-in list: confirming here never
    # subscribes anyone to anything, it only marks this one conversation's
    # address as confirmed. Chat itself is never blocked on this — see
    # routes/chat.py — only (optionally) file uploads, via
    # restrict_uploads_until_verified.
    visitor_email_verified = BooleanField(default=False)
    visitor_email_verify_token = CharField(max_length=64, default="")
    # Email channel threading: the latest inbound message's Subject and
    # Message-ID, so outbound replies can set In-Reply-To/References and a
    # "Re: <subject>" line. Updated by background_tasks._email_poll_loop.
    email_subject = CharField(max_length=255, default="")
    email_message_id = CharField(max_length=255, default="")
    # Discord ticket bridge: the private ticket channel this conversation
    # mirrors, plus the per-channel webhook agent replies go out through.
    # visitor_id is "discord:<user_id>" (the person), so outbound needs the
    # channel snowflake separately. The webhook token is a bearer credential
    # (anyone holding it can post as the webhook) — encrypted at rest like
    # every other channel secret.
    discord_channel_id = CharField(max_length=32, default="")
    discord_webhook_id = CharField(max_length=32, default="")
    discord_webhook_token = EncryptedCharField(max_length=512, default="")

    class Meta:
        table_name = "conversations"


class ApiKey(BaseModel):
    id = AutoField()
    name = CharField(max_length=128)
    # Short, non-secret prefix of the raw key shown in the UI so an admin can
    # tell keys apart without the full secret ever being displayed again
    # after creation — see server/api_keys.py:generate_key.
    key_prefix = CharField(max_length=16, default="")
    # SHA-256 hex digest of the full raw secret, not bcrypt: the secret is a
    # high-entropy random token (secrets.token_urlsafe), not a human-chosen
    # password, so a fast indexed-lookup hash is both safe and necessary —
    # this column is looked up on every public-API request.
    key_hash = CharField(max_length=64, unique=True)
    scopes = TextField(default='["read"]')  # JSON list: "read" and/or "write"
    is_enabled = BooleanField(default=True)
    created_by = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    last_used_at = DateTimeField(null=True)

    class Meta:
        table_name = "api_keys"


class Message(BaseModel):
    id = AutoField()
    conversation = ForeignKeyField(Conversation, backref="messages", on_delete="CASCADE")
    sender_type = CharField(max_length=16)  # visitor | agent | bot | system
    sender_id = CharField(max_length=64, default="")
    sender_name = CharField(max_length=128, default="")
    content = EncryptedTextField(default="")
    file_url = CharField(max_length=1024, default="")
    file_name = CharField(max_length=256, default="")
    file_size = IntegerField(default=0)
    is_read = BooleanField(default=False)
    is_delivered = BooleanField(default=False)
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "messages"


class CannedResponse(BaseModel):
    id = AutoField()
    title = CharField(max_length=128)
    content = TextField()
    shortcut = CharField(max_length=32, default="")
    created_by = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    # Blank = agent-authored (the default, unaffected by anything below).
    # Non-blank = this row was copied in by installing a marketplace Canned
    # Response Pack (see canned_pack_manager.py) — holds that pack's key, so
    # updating/uninstalling the pack can find and replace/remove exactly its
    # own rows without touching anything an agent wrote by hand.
    pack_source = CharField(max_length=64, default="")

    class Meta:
        table_name = "canned_responses"


class Tag(BaseModel):
    id = AutoField()
    name = CharField(max_length=64, unique=True)
    color = CharField(max_length=16, default="#6366f1")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "tags"


class ConversationTag(BaseModel):
    conversation = ForeignKeyField(Conversation, backref="conv_tags", on_delete="CASCADE")
    tag = ForeignKeyField(Tag, backref="conv_tags", on_delete="CASCADE")
    class Meta:
        table_name = "conversation_tags"
        indexes = ((("conversation", "tag"), True),)


class AgentSkill(BaseModel):
    """Marks agent as having skill/topic tag — reuses the existing Tag model
    rather than a separate "Skill" concept, so admins manage one set of named
    labels (Tags admin page) instead of two. Used by
    agent_routing.find_best_agent()'s required_skill_ids filter for
    skill-based automation routing (see automation_actions.py's
    assign_by_skill action and teams.auto_assign's required_skill_ids)."""
    agent = ForeignKeyField(Agent, backref="skills", on_delete="CASCADE")
    tag = ForeignKeyField(Tag, backref="agent_skills", on_delete="CASCADE")
    class Meta:
        table_name = "agent_skills"
        indexes = ((("agent", "tag"), True),)


class BlacklistedIP(BaseModel):
    id = AutoField()
    ip = CharField(max_length=64, unique=True)  # IP address or visitor ID
    kind = CharField(max_length=16, default="ip")  # ip | visitor
    reason = CharField(max_length=256, default="")
    blocked_by = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "blacklisted_ips"


class BanAppeal(BaseModel):
    id = AutoField()
    ip = CharField(max_length=64, default="")
    visitor_id = CharField(max_length=64, default="")
    message = TextField(default="")
    status = CharField(max_length=16, default="pending")  # pending | accepted | rejected
    created_at = DateTimeField(default=utcnow)
    reviewed_by = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    reviewed_at = DateTimeField(null=True)
    class Meta:
        table_name = "ban_appeals"


class Rating(BaseModel):
    id = AutoField()
    conversation = ForeignKeyField(Conversation, unique=True, backref="rating", on_delete="CASCADE")
    score = IntegerField()  # 1-5
    comment = EncryptedTextField(default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "ratings"


class WorkSchedule(BaseModel):
    id = AutoField()
    agent = ForeignKeyField(Agent, unique=True, backref="schedule", on_delete="CASCADE")
    # JSON: {"mon": {"start": "09:00", "end": "18:00", "active": true}, "tue": {...}, ...}
    schedule_json = TextField(default="{}")
    timezone = CharField(max_length=64, default="Europe/Istanbul")
    class Meta:
        table_name = "work_schedules"


class BotFlow(BaseModel):
    """Deprecated — superseded by Bot/BotRule. Kept only so init_db() can
    migrate any existing row into the new schema on upgrade."""
    id = AutoField()
    name = CharField(max_length=128, default="Main Flow")
    greeting = TextField(default="Hello! How can I help you?")
    options_json = TextField(default="[]")
    is_active = BooleanField(default=False)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "bot_flows"


class Bot(BaseModel):
    id = AutoField()
    name = CharField(max_length=128, default="Bot")
    is_enabled = BooleanField(default=True)
    is_default = BooleanField(default=False)  # greets every new conversation
    greeting = TextField(default="")
    # First-contact menu, shown alongside the greeting: [{"label":"...", "reply":"...", "department_id":...}]
    options_json = TextField(default="[]")
    similarity_threshold = IntegerField(null=True)  # 0-100; null = use global Setting default
    priority = IntegerField(default=0)  # tie-break across bots when match scores are equal
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "bots"


class BotRule(BaseModel):
    id = AutoField()
    bot = ForeignKeyField(Bot, backref="rules", on_delete="CASCADE")
    triggers_json = TextField(default="[]")  # JSON list of trigger phrases
    reply = TextField(default="")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    is_enabled = BooleanField(default=True)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "bot_rules"


class Setting(BaseModel):
    key = CharField(unique=True, max_length=64, primary_key=True)
    value = TextField(default="")
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "settings"


class Note(BaseModel):
    id = AutoField()
    conversation = ForeignKeyField(Conversation, backref="notes", on_delete="CASCADE")
    agent = ForeignKeyField(Agent, null=True, on_delete="SET NULL")
    agent_name = CharField(max_length=128, default="")
    content = EncryptedTextField()
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "notes"

class WebhookConfig(BaseModel):
    id = AutoField()
    name = CharField(max_length=64, default="Webhook")
    type = CharField(max_length=32)  # slack | discord | telegram | generic
    url = CharField(max_length=1024)
    telegram_chat_id = CharField(max_length=64, default="")
    events_json = TextField(default='["new_conversation","new_message","offline_message"]')
    # Signing key for the "generic" type's outbound X-Webhook-Signature header
    # (HMAC-SHA256 over the raw JSON body) — lets a receiver confirm a POST
    # genuinely came from this instance. Optional: blank means unsigned,
    # exactly like before this field existed.
    secret = EncryptedCharField(max_length=256, default="")
    is_enabled = BooleanField(default=True)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "webhook_configs"


class AutomationRule(BaseModel):
    """Conditional routing/action engine, additive alongside (not replacing)
    BotRule: BotRule is fuzzy-keyword text matching, this is discrete
    predicate matching (department/priority/channel/time/etc). Conditions
    form a recursive AND/OR tree — JSON-blob-on-a-flat-row, same established
    pattern as BotRule.triggers_json/Bot.options_json/WebhookConfig.events_json,
    since the access pattern is always 'read the whole rule'."""
    id = AutoField()
    name = CharField(max_length=128)
    is_enabled = BooleanField(default=True)
    # new_message | new_conversation | time_based (the latter is evaluated by
    # the polling background_tasks._automation_time_check_loop rather than
    # fired inline from routes/chat.py, since it has no single triggering
    # event — see AutomationRuleFire for its fire-once-per-conversation dedup).
    trigger = CharField(max_length=32, default="new_message")
    conditions_json = TextField(default='{"op":"and","rules":[]}')
    actions_json = TextField(default="[]")
    priority = IntegerField(default=0)
    stop_on_match = BooleanField(default=False)
    # Analytics: incremented once per match in automation_actions.run_actions,
    # surfaced by routes/admin/analytics.py as a rule hit-count.
    match_count = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "automation_rules"


class AutomationRuleFire(BaseModel):
    """Fire-once-ever record for a (rule, conversation) pair. Needed only for
    the time_based trigger: a condition like 'no reply in 30 minutes' stays
    true on every poll tick once crossed, so without this a rule would re-run
    its actions (e.g. re-send a campaign email) forever. new_message/
    new_conversation triggers fire inline from an event and need no such
    table - they only ever see a context once."""
    id = AutoField()
    rule = ForeignKeyField(AutomationRule, backref="fires", on_delete="CASCADE")
    conversation = ForeignKeyField(Conversation, backref="automation_fires", on_delete="CASCADE")
    fired_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "automation_rule_fires"
        indexes = ((("rule", "conversation"), True),)


class ProactiveTrigger(BaseModel):
    """Page+dwell-time proactive bot message: fires a notification bubble once
    a visitor has spent time_on_page_seconds on a URL matching url_pattern
    (glob-style, '*' wildcard, matched against location.pathname client-side
    since the widget has no open WebSocket for idle visitors to evaluate this
    server-side). Delivery and one-time-per-visitor dedup both live in
    widget.js (localStorage) — this row is just the admin-authored rule."""
    id = AutoField()
    name = CharField(max_length=128)
    is_enabled = BooleanField(default=True)
    url_pattern = CharField(max_length=512, default="*")
    time_on_page_seconds = IntegerField(default=10)
    message_text = TextField(default="")
    sender_name = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "proactive_triggers"


class Announcement(BaseModel):
    """Visitor-facing News/Notification item shown in the widget's Home tab
    list and, optionally, as a floating bubble (separate mechanism and
    separate localStorage dedup key from ProactiveTrigger — these are
    admin-authored content items, not page/dwell-time outreach messages).

    display_rule governs the *bubble* re-show behavior only (client-side,
    widget.js): "always" = no client throttling, "once" = never show again
    once fired, "throttle" = re-eligible after throttle_hours since last
    shown. The Home tab list itself ignores display_rule entirely — it's
    just a feed of all currently published+in-window items.
    """
    id = AutoField()
    kind = CharField(max_length=16, default="news")  # "news" | "notification"
    title = CharField(max_length=200)
    body = TextField(default="")
    icon_emoji = CharField(max_length=8, default="📣")
    is_published = BooleanField(default=True)
    show_as_bubble = BooleanField(default=True)
    url_pattern = CharField(max_length=512, default="*")
    time_on_page_seconds = IntegerField(default=0)
    display_rule = CharField(max_length=16, default="throttle")  # always | once | throttle
    throttle_hours = IntegerField(default=24)
    sort_order = IntegerField(default=0)
    starts_at = DateTimeField(null=True)
    ends_at = DateTimeField(null=True)
    created_by = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "announcements"


class InstalledTemplate(BaseModel):
    """The single widget-appearance template currently applied to this
    instance. Singleton by convention (enforced at the write side in
    template_manager.py — apply_template/import_third_party always delete
    any existing row before creating the new one, never insert alongside
    it), not by a DB constraint, since peewee/sqlite have no clean
    "exactly one row" constraint to express that directly.

    source distinguishes a template fetched from the license server
    ("official") from one pasted/fetched in directly by an admin
    ("third_party") - import_third_party() must never be able to write
    "official" here, since that's the trust boundary the marketplace UI's
    badges and warnings are built on. widget_js/admin_js are executed as
    real <script> elements (see widget.js and app.core.js's
    applyInstalledTemplateAdminJs()) - full page-context script execution,
    not a sandboxed subset, so importing a 3rd-party template with JS is
    gated behind an explicit, non-dismissable warning naming script
    execution (not just styling) in the import UI."""
    id = AutoField()
    template_key = CharField(max_length=64, default="")
    name = CharField(max_length=128, default="")
    source = CharField(max_length=16, default="official")  # "official" | "third_party"
    is_paid = BooleanField(default=False)
    version_label = CharField(max_length=64, default="")
    version_sha256 = CharField(max_length=64, default="")
    widget_css = TextField(default="")
    admin_css = TextField(default="")
    widget_js = TextField(default="")
    admin_js = TextField(default="")
    applied_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "installed_templates"


class InstalledLanguagePack(BaseModel):
    """The single language-pack override currently applied to this instance.
    Singleton by convention, exact same shape/invariant as InstalledTemplate
    (enforced at the write side in language_manager.py, not by a DB
    constraint) — the product only ever has one active site language at a
    time (Settings.language), so at most one marketplace override matters.

    lang_key can be a brand-new code (e.g. "de", adding a language the
    product doesn't ship) or one of the built-in codes ("en"/"tr", replacing
    the built-in translation with this one) — get_locale() in main.py checks
    this table before falling back to the static locale JSON files."""
    id = AutoField()
    lang_key = CharField(max_length=16, default="")
    name = CharField(max_length=128, default="")
    source = CharField(max_length=16, default="official")  # "official" | "third_party"
    is_paid = BooleanField(default=False)
    version_label = CharField(max_length=64, default="")
    version_sha256 = CharField(max_length=64, default="")
    strings_json = TextField(default="{}")
    applied_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "installed_language_packs"


class InstalledCannedResponsePack(BaseModel):
    """One installed Canned Response Pack. Unlike InstalledTemplate/
    InstalledLanguagePack, this is NOT a singleton — several packs can be
    installed at once, since they're purely additive (unlike a widget
    template or the site's one active language, there's no "the current
    one" concept to replace). pack_key is unique per row and doubles as
    CannedResponse.pack_source, so installing/updating/uninstalling a pack
    can always find exactly the rows it owns."""
    id = AutoField()
    pack_key = CharField(unique=True, max_length=64)
    name = CharField(max_length=128, default="")
    category = CharField(max_length=64, default="")
    version = IntegerField(default=1)
    version_sha256 = CharField(max_length=64, default="")
    installed_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "installed_canned_response_packs"


class PushSubscription(BaseModel):
    """One browser's Web Push registration for one agent. Additive, not
    singleton (same reasoning as InstalledCannedResponsePack) -- an agent
    may have the admin panel open on a laptop and a phone at once, and each
    is registered separately with its own endpoint/keys, so a message
    reaches every device they've opted in on rather than just the last one.

    endpoint/p256dh/auth come verbatim from the browser's PushSubscription
    object (see the Push API) -- p256dh/auth are the subscriber's public key
    and auth secret used to encrypt each message per RFC8291, not application
    secrets of ours, so they're stored plain like a webhook URL would be."""
    id = AutoField()
    agent = ForeignKeyField(Agent, backref="push_subscriptions", on_delete="CASCADE")
    endpoint = CharField(max_length=1024, unique=True)
    p256dh = CharField(max_length=255, default="")
    auth = CharField(max_length=255, default="")
    user_agent = CharField(max_length=512, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "push_subscriptions"


class EmailSettings(BaseModel):
    """Singleton row (id=1): SMTP transport config plus the public signup
    page's editable content (title/body/footer/links/consent label).

    Kept in its own table rather than the generic Setting key/value store:
    GET /api/admin/settings dumps every Setting row to anyone holding the
    broad manage_settings permission, which would leak smtp_password. This
    table is reachable only through the dedicated manage_email_marketing
    routes, and the password itself is encrypted at rest on top of that."""
    id = AutoField()
    enabled = BooleanField(default=False)  # master toggle: public signup page + outbound sends
    smtp_host = CharField(max_length=255, default="")
    smtp_port = IntegerField(default=587)
    smtp_username = CharField(max_length=255, default="")
    smtp_password = EncryptedCharField(max_length=512, default="")
    use_tls = BooleanField(default=True)
    use_ssl = BooleanField(default=False)
    from_address = CharField(max_length=255, default="")
    from_name = CharField(max_length=128, default="")
    page_title = CharField(max_length=200, default="Stay in the loop")
    page_body = TextField(default="Sign up to hear about news and updates from us.")
    page_footer = TextField(default="")
    page_links_json = TextField(default="[]")  # [{label, url}, ...]
    consent_label = CharField(max_length=512,
                               default="I agree to receive marketing e-mail and can unsubscribe at any time.")
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "email_settings"


class EmailContact(BaseModel):
    """A visitor who opted in via the public signup page (GET /mail). The
    only source of addresses this server may ever e-mail — unlike
    reola_license_server, nothing here merges in addresses from elsewhere
    (conversations, forms); the marketing list is opt-in only, end to end."""
    id = AutoField()
    email = CharField(max_length=255, unique=True)
    name = CharField(max_length=128, default="")
    verify_token = CharField(max_length=64, unique=True)
    unsubscribe_token = CharField(max_length=64, unique=True)
    verified = BooleanField(default=False)
    verified_at = DateTimeField(null=True)
    unsubscribed = BooleanField(default=False)
    consent_given = BooleanField(default=False)
    consent_at = DateTimeField(null=True)
    consent_ip = CharField(max_length=64, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "email_contacts"


class EmailMessage(BaseModel):
    """Append-only outbound-mail log — every attempt that reached the send
    gate, including failures, for the admin log view and abuse forensics."""
    id = AutoField()
    to_email = CharField(max_length=255)
    subject = CharField(max_length=255, default="")
    kind = CharField(max_length=32, default="broadcast")   # transactional | verification | broadcast | test
    category = CharField(max_length=32, default="")        # advertisement | product_announcement | acceptance | other
    status = CharField(max_length=16, default="sent")       # sent | failed
    error = TextField(default="")
    sent_by = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "email_messages"


class EmailBroadcastJob(BaseModel):
    """One admin-initiated "Send Campaign" click. The admin route only
    creates this row + one EmailQueueItem per recipient (see below) and
    returns immediately — background_tasks._email_broadcast_worker_loop is
    what actually walks the queue and calls emailer.send() one recipient at
    a time, so a large recipient list never ties up the admin's HTTP
    request/thread the way the old synchronous send-in-request loop did.
    """
    id = AutoField()
    subject = CharField(max_length=255)
    body_text = TextField()
    category = CharField(max_length=32, default="")
    created_by = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    total = IntegerField(default=0)
    sent = IntegerField(default=0)
    failed = IntegerField(default=0)
    status = CharField(max_length=16, default="running")   # running | done
    class Meta:
        table_name = "email_broadcast_jobs"


class EmailQueueItem(BaseModel):
    """One recipient within an EmailBroadcastJob. contact_id is a plain int
    (not a ForeignKey to EmailContact) so a contact deleted mid-send doesn't
    cascade-delete queue history — the worker simply skips a since-deleted
    contact as a permanent failure. status="pending" rows are what the
    worker claims each tick; a rate-limited send is left "pending" (not
    "failed") so it's retried on a later tick instead of being given up on."""
    id = AutoField()
    job = ForeignKeyField(EmailBroadcastJob, backref="items", on_delete="CASCADE")
    contact_id = IntegerField()
    status = CharField(max_length=16, default="pending")   # pending | sent | failed
    error = TextField(default="")
    processed_at = DateTimeField(null=True)
    class Meta:
        table_name = "email_queue_items"


class VisitorPageView(BaseModel):
    id = AutoField()
    visitor_id = CharField(max_length=64, index=True)
    url = CharField(max_length=1024, default="")
    title = CharField(max_length=256, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "visitor_page_views"

class VisitorField(BaseModel):
    id = AutoField()
    visitor_id = CharField(max_length=64)
    key = CharField(max_length=64)
    value = TextField(default="")
    class Meta:
        table_name = "visitor_fields"
        indexes = ((("visitor_id", "key"), True),)

class AuditLog(BaseModel):
    id = AutoField()
    agent_name = CharField(max_length=128, default="System")
    action = CharField(max_length=64)
    target_type = CharField(max_length=32, default="")
    target_id = IntegerField(null=True)
    details = TextField(default="")
    created_at = DateTimeField(default=utcnow)
    # Tamper-evidence: each new row is chained to the previous one with a
    # SHA-256 link (prev_hash = previous row's entry_hash; entry_hash =
    # H(prev_hash + this row's content)). Editing or deleting any past row
    # breaks the chain at that point, which audit_chain.verify() detects.
    # Computed in save() below so EVERY creation path is covered, not just
    # the _audit() helper. Legacy rows written before this existed keep empty
    # hashes and are reported as "legacy", never as tampered.
    prev_hash = CharField(max_length=64, default="")
    entry_hash = CharField(max_length=64, default="")

    class Meta:
        table_name = "audit_logs"

    def save(self, *args, **kwargs):
        # Only stamp the chain link once, at first insert (pk still unset and
        # not yet hashed). Updates/re-saves never rewrite it — audit rows are
        # append-only by design.
        if self.id is None and not self.entry_hash:
            from . import audit_chain
            audit_chain.assign_hashes(self)
        return super().save(*args, **kwargs)


class KnownDevice(BaseModel):
    """A device/browser fingerprint an account has authenticated from before.

    Drives new-device detection on login (server/fingerprint.py): the first
    time an account logs in from a fingerprint it has never used, a security
    event + audit entry are raised so an operator can spot a stolen-credential
    login from an unfamiliar device/network. The fingerprint is a one-way hash
    of IP-prefix + User-Agent — no new reversible PII is stored; the raw
    ip/user_agent kept here are only the most-recent values, for operator
    context when reviewing a flagged login."""
    id = AutoField()
    agent = ForeignKeyField(Agent, backref="devices", on_delete="CASCADE")
    fingerprint = CharField(max_length=64, index=True)
    ip_address = CharField(max_length=64, default="")
    user_agent = CharField(max_length=512, default="")
    label = CharField(max_length=64, default="")
    first_seen = DateTimeField(default=utcnow)
    last_seen = DateTimeField(default=utcnow)
    login_count = IntegerField(default=1)
    is_trusted = BooleanField(default=True)

    class Meta:
        table_name = "known_devices"
        # One row per (account, fingerprint) — record_login() upserts on it.
        indexes = ((("agent", "fingerprint"), True),)


class TicketTranscript(BaseModel):
    """A point-in-time snapshot of a Discord ticket's full message history,
    taken whenever the conversation closes (panel close button, /ticket-close,
    or an auto-close from /blacklist add). No unique constraint on
    conversation — a reopened-then-reclosed ticket (a member messaging an
    old ticket channel again) produces a fresh snapshot each time, which
    doubles as an audit trail of the ticket's full lifecycle rather than
    just its final state."""
    id = AutoField()
    conversation = ForeignKeyField(Conversation, backref="transcripts", on_delete="CASCADE")
    visitor_name = CharField(max_length=255, default="")
    discord_channel_id = CharField(max_length=32, default="")
    content = TextField(default="")
    message_count = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "ticket_transcripts"


class DiscordLinkCode(BaseModel):
    """A one-time, short-lived code proving 'whoever runs /link with this
    code in Discord is the same person logged into this agent's admin-panel
    session' — see server/discord_link.py. Only ever generated by an
    authenticated agent for themselves and consumed once."""
    id = AutoField()
    agent = ForeignKeyField(Agent, backref="discord_link_codes", on_delete="CASCADE")
    code = CharField(max_length=16, unique=True)
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "discord_link_codes"


class OfflineMessage(BaseModel):
    id = AutoField()
    visitor_id = CharField(max_length=64, default="")
    visitor_name = EncryptedCharField(max_length=512, default="")
    visitor_email = EncryptedCharField(max_length=512, default="")
    message = EncryptedTextField()
    page_url = CharField(max_length=1024, default="")
    is_read = BooleanField(default=False)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "offline_messages"


class Form(BaseModel):
    id = AutoField()
    name = CharField(max_length=128)
    description = CharField(max_length=256, default="")
    welcome_text = CharField(max_length=512, default="Please fill out the form below.")
    submit_text = CharField(max_length=128, default="Submit")
    is_active = BooleanField(default=False)
    department = ForeignKeyField(Department, null=True, backref="forms", on_delete="SET NULL")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "forms"


class FormField(BaseModel):
    id = AutoField()
    form = ForeignKeyField(Form, backref="fields", on_delete="CASCADE")
    order = IntegerField(default=0)
    label = CharField(max_length=256)
    field_type = CharField(max_length=16, default="text")  # text|email|phone|select|textarea|rating|number
    required = BooleanField(default=True)
    placeholder = CharField(max_length=128, default="")
    # For select/radio: [{"label":"...", "reply":"..."}]
    options_json = TextField(default="[]")
    class Meta:
        table_name = "form_fields"


class FormSubmission(BaseModel):
    id = AutoField()
    form = ForeignKeyField(Form, backref="submissions", on_delete="CASCADE")
    conversation = ForeignKeyField(Conversation, null=True, backref="form_submissions", on_delete="SET NULL")
    visitor_id = CharField(max_length=64, default="")
    answers_json = TextField(default="{}")  # {field_id_str: answer_str}
    submitted_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "form_submissions"


class KBCategory(BaseModel):
    id = AutoField()
    name = CharField(max_length=120)
    icon = CharField(max_length=8, default="📁")
    order = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "kb_categories"


class KBArticle(BaseModel):
    id = AutoField()
    category = ForeignKeyField(KBCategory, null=True, backref="articles", on_delete="SET NULL")
    title = CharField(max_length=200)
    body = TextField(default="")
    is_published = BooleanField(default=True)
    order = IntegerField(default=0)
    view_count = IntegerField(default=0)
    # Auto-generated once from the title (server/kb_slugs.py) the first time
    # an article is saved with none yet — never silently regenerated on later
    # title edits, so a public /kb/{slug} URL stays stable once it's live.
    slug = CharField(max_length=80, default="")
    # Per-article SEO overrides (server/routes/portal.py) — blank means "use
    # the article title / an auto-generated excerpt of the body" respectively.
    meta_title = CharField(max_length=200, default="")
    meta_description = CharField(max_length=300, default="")
    noindex = BooleanField(default=False)
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "kb_articles"


class KBArticleView(BaseModel):
    """One row per (article, visitor) unique view, for the admin dashboard's
    unique-view counts. KBArticle.view_count above is left untouched as a
    raw, undeduped hit counter — this table is additive, not a replacement.

    dedup_key is a truncated SHA-256 of either the visitor's IP or their
    email (whichever server.kb_analytics.tracking_mode() selects), mirroring
    server/fingerprint.py's hash-don't-store-raw convention — never the
    plaintext IP/email itself."""
    id = AutoField()
    article = ForeignKeyField(KBArticle, backref="views", on_delete="CASCADE")
    dedup_key = CharField(max_length=64)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "kb_article_views"
        indexes = ((("article", "dedup_key"), True),)


class KBArticleFeedback(BaseModel):
    """One row per (article, visitor) helpful/not-helpful vote — a second
    vote from the same dedup_key updates the existing row rather than
    inserting a new one, so a visitor can change their mind."""
    id = AutoField()
    article = ForeignKeyField(KBArticle, backref="feedback", on_delete="CASCADE")
    dedup_key = CharField(max_length=64)
    is_helpful = BooleanField()
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "kb_article_feedback"
        indexes = ((("article", "dedup_key"), True),)


class StaticPage(BaseModel):
    """Standalone public pages (Privacy Policy, Terms of Service, About Us,
    etc.) served at /p/{slug} by server/routes/portal.py — separate from
    KBArticle since these aren't help-center content and don't belong in
    the KB's category tree, but reuse the same slug/SEO-field shape for
    consistency (server/kb_slugs.py's slugify() is reused here too)."""
    id = AutoField()
    # Not DB-unique on purpose — same reasoning as KBArticle.slug: several
    # rows can transiently share "" before create_static_page() assigns each
    # a resolved, collision-checked slug (server/routes/admin/static_pages.py).
    slug = CharField(max_length=80, default="")
    title = CharField(max_length=200)
    body = TextField(default="")
    is_published = BooleanField(default=True)
    meta_title = CharField(max_length=200, default="")
    meta_description = CharField(max_length=300, default="")
    noindex = BooleanField(default=False)
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "static_pages"


class Redirect(BaseModel):
    """A single 301/302 URL redirect for the public support portal, part of
    the optional SEO Tools feature (server/redirects_store.py + the redirect
    middleware). Only consulted at all while SEO Tools is switched on
    (Setting 'seo_tools_enabled'); when the feature is off the whole table is
    ignored, so nothing here can change public behaviour unless an operator
    has explicitly turned the feature on.

    from_path is the incoming request path (leading slash, no query string,
    e.g. '/kb/old-slug'); to_path is where the visitor is sent (a local path
    or an absolute URL). The pair keeps an old inbound link — a shared KB
    article URL, a search result — from 404ing after a slug or page is moved,
    preserving both the visitor and the SEO link-equity a hard 404 discards.
    Rows are created by hand from the SEO Tools tab or automatically when a
    published article's slug changes. hits counts how often the rule fired."""
    id = AutoField()
    from_path = CharField(unique=True, max_length=512)
    to_path = CharField(max_length=1024)
    status_code = IntegerField(default=301)   # 301 permanent | 302 temporary
    is_active = BooleanField(default=True)
    hits = IntegerField(default=0)
    note = TextField(default="")
    created_by = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "redirects"


class SeoActivityLog(BaseModel):
    """Append-only activity trail for the optional SEO Tools feature, surfaced
    in the tab's "Activity" sub-tab so an operator can see — and keep — a record
    of everything the feature did: when it was switched on/off (with the exact
    steps taken), every redirect created (by hand OR auto-created on a slug
    change), updated or deleted, and every external-link check run.

    summary is the one-line headline shown collapsed; detail is the longer,
    multi-line body revealed when the row is expanded. Kept as its own table
    (not the global AuditLog) so the tab can show just its own history and so it
    survives independently of the feature being toggled off (rows are never
    deleted when the feature is disabled — only pruned by age/count)."""
    id = AutoField()
    action = CharField(max_length=40)      # enabled | disabled | redirect_created | redirect_auto | …
    summary = CharField(max_length=300)
    detail = TextField(default="")
    actor = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)

    class Meta:
        table_name = "seo_activity_log"


STATUS_COMPONENT_STATES = ("operational", "degraded", "partial_outage", "major_outage", "maintenance")
STATUS_INCIDENT_STATES = ("investigating", "identified", "monitoring", "resolved")
STATUS_INCIDENT_IMPACTS = ("minor", "major", "critical")


class StatusComponent(BaseModel):
    """A piece of the customer-visible surface (e.g. "Website", "API",
    "Email channel") shown as a row on the public /status page. status is the
    component's own current health; the page's overall banner is derived
    from the worst status across all components (see status_page.py), never
    stored — there's nothing to keep in sync."""
    id = AutoField()
    name = CharField(max_length=120)
    description = CharField(max_length=300, default="")
    status = CharField(max_length=20, default="operational")
    order = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "status_components"


class StatusIncident(BaseModel):
    """One outage/maintenance event. status tracks the incident's own
    lifecycle (investigating → identified → monitoring → resolved);
    impact is set once at creation and used only for the public page's
    severity styling. resolved_at is set the moment status becomes
    "resolved" and is never un-set by a later edit."""
    id = AutoField()
    title = CharField(max_length=200)
    status = CharField(max_length=20, default="investigating")
    impact = CharField(max_length=20, default="minor")
    created_at = DateTimeField(default=utcnow)
    updated_at = DateTimeField(default=utcnow)
    resolved_at = DateTimeField(null=True)
    class Meta:
        table_name = "status_incidents"


class StatusIncidentComponent(BaseModel):
    """Which components an incident affects — a plain many-to-many link,
    no extra columns of its own."""
    id = AutoField()
    incident = ForeignKeyField(StatusIncident, backref="affected_components", on_delete="CASCADE")
    component = ForeignKeyField(StatusComponent, on_delete="CASCADE")
    class Meta:
        table_name = "status_incident_components"
        indexes = ((("incident", "component"), True),)


class StatusIncidentUpdate(BaseModel):
    """One timeline entry on an incident — the public page renders these
    newest-first under the incident. status is a snapshot of the incident's
    status at the moment this update was posted, so the timeline still
    reads correctly even after the incident moves further along."""
    id = AutoField()
    incident = ForeignKeyField(StatusIncident, backref="updates", on_delete="CASCADE")
    status = CharField(max_length=20)
    body = TextField(default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "status_incident_updates"


class DeletedVisitorArchive(BaseModel):
    """Soft-delete bin: when an admin wipes a visitor's data we snapshot it
    here as JSON for a short recovery window (see ARCHIVE_RETENTION_DAYS) so an
    accidental deletion can be restored, then it's purged for good."""
    id = AutoField()
    visitor_id = CharField(max_length=64, index=True)
    payload_json = EncryptedTextField(default="{}")  # full snapshot of the wiped rows
    item_count = IntegerField(default=0)              # how many rows were archived (for the UI)
    deleted_by = CharField(max_length=128, default="")
    deleted_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "deleted_visitor_archives"


ARCHIVE_RETENTION_DAYS = 14


class LegalHold(BaseModel):
    """Exempts one visitor from the automated data-retention purge (litigation
    hold, active dispute, etc). The row's mere existence *is* the hold — no
    separate active/inactive flag that could drift out of sync with it."""
    id = AutoField()
    visitor_id = CharField(max_length=64, unique=True, index=True)
    reason = TextField(default="")
    created_by = CharField(max_length=128, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "legal_holds"


class CookieCategory(BaseModel):
    """A consent group (e.g. Necessary, Analytics, Marketing). Visitors can
    accept/reject optional categories; required ones are always on."""
    id = AutoField()
    key = CharField(unique=True, max_length=64)
    name = CharField(max_length=128)
    description = TextField(default="")
    is_required = BooleanField(default=False)
    order = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "cookie_categories"


class CookieDefinition(BaseModel):
    """A single cookie/storage item the admin documents for the visitor-facing
    cookie notice (e.g. "session_id" — mandatory, "analytics" — optional)."""
    id = AutoField()
    name = CharField(max_length=128)
    description = TextField(default="")
    is_mandatory = BooleanField(default=False)
    category_key = CharField(max_length=64, default="necessary")
    provider = CharField(max_length=128, default="")
    duration = CharField(max_length=64, default="")
    order = IntegerField(default=0)
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "cookie_definitions"


class CookieConsentLog(BaseModel):
    """Record of a visitor's cookie consent choices, kept for compliance."""
    id = AutoField()
    visitor_id = CharField(max_length=64, index=True)
    choices_json = EncryptedTextField(default="{}")
    accepted_categories = CharField(max_length=512, default="")
    ip_address = CharField(max_length=64, default="")
    user_agent = CharField(max_length=512, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "cookie_consent_logs"


class TermsAcceptanceLog(BaseModel):
    """Record of a visitor's accept/decline decision on a bot-configured
    legal agreement button (see Bot.options_json's optional "agreement"
    sub-object), kept for compliance proof.

    content_snapshot stores the EXACT text shown to the visitor at the
    moment of their decision — not just a reference to a StaticPage — since
    the linked page's content can be edited later and this record must
    remain provable regardless. bot_id is a plain int (not a ForeignKey) so
    deleting a Bot later never cascades into destroying this legal record.

    content_hash is a plain (non-encrypted) sha256 of content_snapshot, used
    only to answer "has this visitor already accepted this exact text?"
    (server/routes/chat/rest.py's /api/terms-acceptance/check, for the
    agreement option's optional "remember" mode). content_snapshot itself
    can't be used for that lookup — EncryptedTextField's ciphertext differs
    on every encryption call even for identical plaintext (Fernet includes a
    random nonce), so a SQL equality match against it would never hit. Same
    fingerprint-hash pattern as CookieConsentLog's cookie_config_version.
    """
    id = AutoField()
    visitor_id = CharField(max_length=64, index=True)
    bot_id = IntegerField(null=True)
    option_label = CharField(max_length=128, default="")
    content_mode = CharField(max_length=16, default="static_page")  # static_page | custom_text
    static_page_slug = CharField(max_length=140, default="")
    content_snapshot = EncryptedTextField(default="")
    content_hash = CharField(max_length=64, default="", index=True)
    accepted = BooleanField(default=False)
    ip_address = CharField(max_length=64, default="")
    user_agent = CharField(max_length=512, default="")
    created_at = DateTimeField(default=utcnow)
    class Meta:
        table_name = "terms_acceptance_logs"


_DEFAULT_COOKIE_CATEGORIES = [
    {"key": "necessary",  "name": "Necessary",  "description": "Required for the chat to work. Always on.", "is_required": True,  "order": 0},
    {"key": "functional", "name": "Functional", "description": "Remembers your preferences (language, name).",  "is_required": False, "order": 1},
    {"key": "analytics",  "name": "Analytics",  "description": "Anonymous usage statistics.",                   "is_required": False, "order": 2},
    {"key": "marketing",  "name": "Marketing",  "description": "Advertising and retargeting.",                  "is_required": False, "order": 3},
]


def _seed_cookie_categories():
    """Seed a sensible default category set the first time, so consent mode
    works out of the box. Never touches categories the admin already made."""
    if CookieCategory.select().count() > 0:
        return
    for c in _DEFAULT_COOKIE_CATEGORIES:
        CookieCategory.create(**c)


def _migrate_botflow_to_bot():
    """One-time, best-effort copy of the old single BotFlow row into the new
    Bot model as the default bot. Never overwrites bots a user already made.

    `bot_flows` is a legacy table, deliberately absent from create_tables()
    — it only exists on installs upgraded from before Bot/BotRule existed.
    On a fresh install the table is simply missing, which raises here. On
    SQLite that's a harmless per-statement error, but on Postgres a failed
    statement aborts the whole surrounding transaction, so every later
    statement in init_db() (e.g. _seed_cookie_categories) would fail with
    "current transaction is aborted" unless this runs in its own savepoint
    that can be rolled back in isolation — same reasoning as _safe_migrations
    below.
    """
    try:
        with database.atomic():
            if Bot.select().count() > 0:
                return
            old = BotFlow.get_or_none(BotFlow.is_active == True) or BotFlow.select().order_by(BotFlow.created_at).first()
    except Exception:
        old = None
    if old:
        Bot.create(
            name=old.name, is_enabled=True, is_default=True,
            greeting=old.greeting, options_json=old.options_json,
        )


def _backfill_contacts_from_conversations():
    """One-time, best-effort: give every conversation's visitor_id a Contact,
    so existing installs get cross-channel identity records without losing
    any history. Idempotent — skips any visitor_id that already has a
    ContactIdentity, so it's a no-op on every boot after the first. Mirrors
    _migrate_botflow_to_bot()'s own-savepoint pattern for the same reason:
    isolate a best-effort step from the rest of init_db().
    """
    try:
        with database.atomic():
            existing = {ci.visitor_id for ci in ContactIdentity.select(ContactIdentity.visitor_id)}
            seen = set()
            for conv in Conversation.select().order_by(Conversation.updated_at.desc()):
                if conv.visitor_id in existing or conv.visitor_id in seen:
                    continue
                seen.add(conv.visitor_id)
                contact = Contact.create(name=conv.visitor_name or "", email=conv.visitor_email or "")
                ContactIdentity.create(contact=contact, visitor_id=conv.visitor_id, channel=conv.channel)
    except Exception:
        pass


def _backfill_kb_article_slugs():
    """One-time, best-effort: assign a slug to every existing KBArticle that
    doesn't have one yet (installs upgrading from before the slug column
    existed). Idempotent — a no-op once every row has a slug. A title with no
    usable characters (e.g. emoji-only) falls back to "article-{id}" so the
    row always ends up with something routable rather than staying blank."""
    from . import kb_slugs
    try:
        with database.atomic():
            for a in KBArticle.select().where((KBArticle.slug == "") | (KBArticle.slug.is_null())):
                slug = kb_slugs.unique_slug(a.title, exclude_id=a.id) or f"article-{a.id}"
                KBArticle.update(slug=slug).where(KBArticle.id == a.id).execute()
    except Exception:
        pass


def init_db():
    with database:
        database.create_tables([
            Department, Agent, Conversation, Message, CannedResponse,
            Tag, ConversationTag, BlacklistedIP, BanAppeal, Rating, WorkSchedule, Setting,
            Bot, BotRule,
            Note, WebhookConfig, VisitorPageView, VisitorField, AuditLog, OfflineMessage,
            Form, FormField, FormSubmission, DeletedVisitorArchive,
            CookieDefinition, CookieCategory, CookieConsentLog,
            KBCategory, KBArticle, KBArticleView, KBArticleFeedback, SLAPolicy, ApiKey, KnownDevice,
            EmailSettings, EmailContact, EmailMessage, EmailBroadcastJob, EmailQueueItem,
            Contact, ContactIdentity, Team, TeamMember, AutomationRule, AutomationRuleFire,
            ProactiveTrigger, InstalledTemplate, InstalledLanguagePack, Announcement, StaticPage,
            Redirect, SeoActivityLog, DiscordLinkCode, TicketTranscript,
            StatusComponent, StatusIncident, StatusIncidentComponent, StatusIncidentUpdate,
            AgentSkill, InstalledCannedResponsePack, PushSubscription, LegalHold,
            CustomRole, TermsAcceptanceLog,
        ], safe=True)
        _migrate_botflow_to_bot()
        _safe_migrations = [
            "ALTER TABLE agents ADD COLUMN avatar_color VARCHAR(20) DEFAULT '#6366f1'",
            "ALTER TABLE agents ADD COLUMN department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL",
            "ALTER TABLE conversations ADD COLUMN ip_address VARCHAR(64) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN user_agent VARCHAR(512) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN country VARCHAR(64) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN city VARCHAR(128) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN language VARCHAR(16) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN priority VARCHAR(16) DEFAULT 'normal'",
            "ALTER TABLE conversations ADD COLUMN department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL",
            "ALTER TABLE blacklisted_ips ADD COLUMN kind VARCHAR(16) DEFAULT 'ip'",
            "ALTER TABLE agents ADD COLUMN permissions TEXT DEFAULT '[]'",
            "ALTER TABLE cookie_definitions ADD COLUMN category_key VARCHAR(64) DEFAULT 'necessary'",
            "ALTER TABLE cookie_definitions ADD COLUMN provider VARCHAR(128) DEFAULT ''",
            "ALTER TABLE cookie_definitions ADD COLUMN duration VARCHAR(64) DEFAULT ''",
            "ALTER TABLE messages ADD COLUMN is_delivered BOOLEAN DEFAULT 0",
            "ALTER TABLE agents ADD COLUMN totp_secret TEXT",
            "ALTER TABLE agents ADD COLUMN totp_enabled BOOLEAN DEFAULT 0",
            "ALTER TABLE agents ADD COLUMN totp_backup_codes TEXT DEFAULT '[]'",
            "ALTER TABLE conversations ADD COLUMN channel VARCHAR(16) DEFAULT 'website'",
            "ALTER TABLE conversations ADD COLUMN first_response_at TIMESTAMP NULL",
            "ALTER TABLE conversations ADD COLUMN sla_first_response_breached BOOLEAN DEFAULT 0",
            "ALTER TABLE conversations ADD COLUMN sla_resolution_breached BOOLEAN DEFAULT 0",
            "ALTER TABLE audit_logs ADD COLUMN prev_hash VARCHAR(64) DEFAULT ''",
            "ALTER TABLE audit_logs ADD COLUMN entry_hash VARCHAR(64) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN visitor_email_verified BOOLEAN DEFAULT 0",
            "ALTER TABLE conversations ADD COLUMN visitor_email_verify_token VARCHAR(64) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL",
            "ALTER TABLE conversations ADD COLUMN team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL",
            "ALTER TABLE conversations ADD COLUMN email_subject VARCHAR(255) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN email_message_id VARCHAR(255) DEFAULT ''",
            "ALTER TABLE automation_rules ADD COLUMN match_count INTEGER DEFAULT 0",
            "ALTER TABLE conversations ADD COLUMN sla_policy_override_id INTEGER REFERENCES sla_policies(id) ON DELETE SET NULL",
            "ALTER TABLE kb_articles ADD COLUMN slug VARCHAR(80) DEFAULT ''",
            "ALTER TABLE kb_articles ADD COLUMN meta_title VARCHAR(200) DEFAULT ''",
            "ALTER TABLE kb_articles ADD COLUMN meta_description VARCHAR(300) DEFAULT ''",
            "ALTER TABLE kb_articles ADD COLUMN noindex BOOLEAN DEFAULT 0",
            "ALTER TABLE installed_templates ADD COLUMN widget_js TEXT DEFAULT ''",
            "ALTER TABLE installed_templates ADD COLUMN admin_js TEXT DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN discord_channel_id VARCHAR(32) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN discord_webhook_id VARCHAR(32) DEFAULT ''",
            "ALTER TABLE conversations ADD COLUMN discord_webhook_token TEXT DEFAULT ''",
            "ALTER TABLE contacts ADD COLUMN avatar_url VARCHAR(1024) DEFAULT ''",
            "ALTER TABLE contacts ADD COLUMN discord_roles_json TEXT DEFAULT '[]'",
            "ALTER TABLE agents ADD COLUMN discord_user_id VARCHAR(32) DEFAULT ''",
            "ALTER TABLE canned_responses ADD COLUMN pack_source VARCHAR(64) DEFAULT ''",
            "ALTER TABLE webhook_configs ADD COLUMN secret TEXT DEFAULT ''",
            "ALTER TABLE agents ADD COLUMN custom_role_id INTEGER REFERENCES custom_roles(id) ON DELETE SET NULL",
            "ALTER TABLE terms_acceptance_logs ADD COLUMN content_hash VARCHAR(64) DEFAULT ''",
        ]
        for _sql in _safe_migrations:
            # Each migration runs in its OWN savepoint. On Postgres a failed
            # statement (e.g. column already exists) aborts the current
            # transaction, which would make every subsequent migration fail
            # with "current transaction is aborted". atomic() isolates each so
            # an expected failure rolls back cleanly and the next one proceeds.
            try:
                with database.atomic():
                    database.execute_sql(_sql)
            except Exception:
                pass
        # Must run after the _safe_migrations loop above: Conversation.select()
        # selects every column the model declares, including contact_id/team_id
        # — on a DB upgrading from before those columns existed, running this
        # any earlier in the same boot would fail with "no such column" before
        # the ALTER TABLEs above had a chance to add them.
        _backfill_contacts_from_conversations()
        _backfill_kb_article_slugs()
        _seed_cookie_categories()
