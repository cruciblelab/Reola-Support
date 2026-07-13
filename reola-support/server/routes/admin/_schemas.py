"""Pydantic request/response schemas shared across admin route modules."""
from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class Login2FARequest(BaseModel):
    pending_token: str = Field(max_length=2048)
    code: str = Field(max_length=16)


class TwoFAEnableRequest(BaseModel):
    secret: str = Field(max_length=128)
    code: str = Field(max_length=16)


class TwoFADisableRequest(BaseModel):
    password: str = Field(max_length=256)


class AgentCreate(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str = Field(default="", max_length=128)
    role: str = Field(default="agent", max_length=16)
    permissions: Optional[List[str]] = None
    # Reusable named role (see database.CustomRole) — additive on top of
    # permissions above. "" / omitted means no role assigned.
    custom_role_key: Optional[str] = Field(default=None, max_length=32)


class AgentUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=128)
    role: Optional[str] = Field(default=None, max_length=16)
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, max_length=256)
    department_id: Optional[int] = None
    permissions: Optional[List[str]] = None
    # "" clears the assigned role; omitted (None) leaves it unchanged.
    custom_role_key: Optional[str] = Field(default=None, max_length=32)


class DepartmentCreate(BaseModel):
    name: str = Field(max_length=64)
    description: str = Field(default="", max_length=256)
    color: str = Field(default="#6366f1", max_length=20)
    icon: str = Field(default="💼", max_length=8)


class DepartmentUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=256)
    color: Optional[str] = Field(default=None, max_length=20)
    icon: Optional[str] = Field(default=None, max_length=8)


class ConvDeptRequest(BaseModel):
    department_id: Optional[int] = None


class CannedCreate(BaseModel):
    title: str = Field(max_length=128)
    content: str = Field(max_length=20_000)
    shortcut: str = Field(default="", max_length=32)


class AssignRequest(BaseModel):
    conversation_id: int


class CloseRequest(BaseModel):
    conversation_id: int
    send_rating: bool = True


class SendMessageRequest(BaseModel):
    conversation_id: int
    content: str = Field(max_length=50_000)


class TagCreate(BaseModel):
    name: str = Field(max_length=64)
    color: str = Field(default="#6366f1", max_length=16)


class ConvTagRequest(BaseModel):
    tag_id: int


class BlacklistCreate(BaseModel):
    ip: str = Field(max_length=64)
    reason: str = Field(default="", max_length=256)
    kind: str = Field(default="ip", max_length=16)  # ip | visitor


class PriorityUpdate(BaseModel):
    priority: str = Field(max_length=16)  # low | normal | high


class BulkActionRequest(BaseModel):
    conversation_ids: List[int]
    action: str = Field(max_length=32)  # close | assign | reopen | tag
    tag_id: Optional[int] = None


class ScheduleUpdate(BaseModel):
    schedule_json: str = Field(max_length=50_000)
    timezone: str = Field(default="Europe/Istanbul", max_length=64)


class TransferRequest(BaseModel):
    conversation_id: int
    to_agent_id: int


class BotCreate(BaseModel):
    name: str = Field(default="Bot", max_length=128)
    greeting: str = Field(default="Hello! How can I help you?", max_length=5_000)
    options_json: str = Field(default="[]", max_length=20_000)
    similarity_threshold: Optional[int] = None
    priority: int = 0


class BotUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    is_enabled: Optional[bool] = None
    is_default: Optional[bool] = None
    greeting: Optional[str] = Field(default=None, max_length=5_000)
    options_json: Optional[str] = Field(default=None, max_length=20_000)
    similarity_threshold: Optional[int] = None
    priority: Optional[int] = None


class BotRuleCreate(BaseModel):
    triggers_json: str = Field(default="[]", max_length=20_000)
    reply: str = Field(default="", max_length=5_000)
    department_id: Optional[int] = None
    is_enabled: bool = True


class BotRuleUpdate(BaseModel):
    triggers_json: Optional[str] = Field(default=None, max_length=20_000)
    reply: Optional[str] = Field(default=None, max_length=5_000)
    department_id: Optional[int] = None
    is_enabled: Optional[bool] = None


class BotSettingsUpdate(BaseModel):
    default_threshold: int


class ProfileUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=256)
    avatar_color: Optional[str] = Field(default=None, max_length=20)


class AppSettingsUpdate(BaseModel):
    site_name: Optional[str] = Field(default=None, max_length=128)
    widget_color: Optional[str] = Field(default=None, max_length=20)
    welcome_message: Optional[str] = Field(default=None, max_length=2_000)
    offline_message: Optional[str] = Field(default=None, max_length=2_000)
    proactive_delay_seconds: Optional[int] = None
    notification_sound: Optional[bool] = None
    widget_width: Optional[int] = None
    proactive_bubbles: Optional[str] = Field(default=None, max_length=5_000)  # JSON dizisi: ["mesaj1", "mesaj2"]
    # Appearance & language
    widget_position: Optional[str] = Field(default=None, max_length=16)  # right | left
    language: Optional[str] = Field(default=None, max_length=8)          # en | tr
    widget_icon: Optional[str] = Field(default=None, max_length=8)      # buton ikonu (emoji)
    widget_radius: Optional[int] = None    # border radius (px)
    widget_size_mode: Optional[str] = Field(default=None, max_length=16)  # mini | medium | full | manual
    widget_texts: Optional[str] = Field(default=None, max_length=20_000)     # JSON: {"key": "text", ...} language text overrides
    bubble_dismiss_days: Optional[int] = None  # 0=session, N=N days
    require_info_form: Optional[bool] = None  # False = visitors skip the name/email form and go straight to chat
    require_chat_email_verification: Optional[bool] = None  # send a (non-blocking) confirm link to the chat e-mail; never touches the marketing list
    restrict_uploads_until_verified: Optional[bool] = None  # only meaningful if require_chat_email_verification is on
    # Branding:
    widget_logo_url: Optional[str] = Field(default=None, max_length=1024)   # replaces the bubble emoji + chat header avatar
    brand_name: Optional[str] = Field(default=None, max_length=128)        # replaces the default product name in admin UI chrome
    brand_logo_url: Optional[str] = Field(default=None, max_length=1024)   # replaces the 💬 mark on the login screen
    # Home tab + KB analytics/feedback (widget.js Home tab, server/kb_analytics.py)
    home_tab_enabled: Optional[bool] = None              # show the widget's Home tab (latest articles + name/email capture)
    home_articles_count: Optional[int] = None            # how many latest articles the Home tab feed shows
    kb_feedback_enabled: Optional[bool] = None           # show helpful/not-helpful buttons on KB articles
    kb_feedback_position: Optional[str] = Field(default=None, max_length=16)   # top | bottom
    kb_view_tracking_mode: Optional[str] = Field(default=None, max_length=16)  # ip | identity
    # Home tab section toggles (server/routes/admin/announcements.py, widget.js Home tab)
    home_show_notifications: Optional[bool] = None       # show the Notifications list section
    home_show_news: Optional[bool] = None                # show the News list section
    home_show_articles: Optional[bool] = None             # show the Recent Articles list section
    # Public support portal (server/routes/portal.py) — server-rendered,
    # crawlable /kb + /kb/{slug} pages, separate from the widget's own
    # in-widget Home/Articles tabs (which stay unaffected either way).
    kb_portal_enabled: Optional[bool] = None


class KBCategoryCreate(BaseModel):
    name: str = Field(max_length=120)
    icon: str = Field(default="📁", max_length=8)


class KBCategoryUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    icon: Optional[str] = Field(default=None, max_length=8)
    order: Optional[int] = None


class KBArticleCreate(BaseModel):
    title: str = Field(max_length=200)
    body: str = Field(default="", max_length=100_000)
    category_id: Optional[int] = None
    is_published: bool = True
    # SEO overrides (server/routes/portal.py) — blank means "derive from
    # title/body", same convention as the Update model below.
    meta_title: str = Field(default="", max_length=200)
    meta_description: str = Field(default="", max_length=300)
    noindex: bool = False


class KBArticleUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    body: Optional[str] = Field(default=None, max_length=100_000)
    category_id: Optional[int] = None
    is_published: Optional[bool] = None
    order: Optional[int] = None
    meta_title: Optional[str] = Field(default=None, max_length=200)
    meta_description: Optional[str] = Field(default=None, max_length=300)
    noindex: Optional[bool] = None


class SeoSettingsUpdate(BaseModel):
    seo_site_description: Optional[str] = Field(default=None, max_length=300)
    seo_og_image_url: Optional[str] = Field(default=None, max_length=1024)
    seo_twitter_card: Optional[str] = Field(default=None, max_length=24)   # summary | summary_large_image
    seo_org_name: Optional[str] = Field(default=None, max_length=128)
    seo_google_verification: Optional[str] = Field(default=None, max_length=255)
    seo_bing_verification: Optional[str] = Field(default=None, max_length=255)
    seo_analytics_code: Optional[str] = Field(default=None, max_length=10_000)
    seo_robots_txt_custom: Optional[str] = Field(default=None, max_length=5_000)
    # Site identity — gated behind "custom_branding", same tier as widget_logo_url.
    seo_favicon_url: Optional[str] = Field(default=None, max_length=1024)
    seo_apple_touch_icon_url: Optional[str] = Field(default=None, max_length=1024)
    seo_theme_color: Optional[str] = Field(default=None, max_length=20)


class NoteCreate(BaseModel):
    content: str = Field(max_length=10_000)

class WebhookCreate(BaseModel):
    name: str = Field(default="Webhook", max_length=64)
    type: str = Field(max_length=32)
    url: str = Field(max_length=1024)
    telegram_chat_id: str = Field(default="", max_length=64)
    events_json: str = Field(default='["new_conversation","new_message","offline_message"]', max_length=2_000)
    secret: str = Field(default="", max_length=256)
    is_enabled: bool = True

class WebhookUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    url: Optional[str] = Field(default=None, max_length=1024)
    telegram_chat_id: Optional[str] = Field(default=None, max_length=64)
    events_json: Optional[str] = Field(default=None, max_length=2_000)
    secret: Optional[str] = Field(default=None, max_length=256)
    is_enabled: Optional[bool] = None

class TelegramChannelSetup(BaseModel):
    bot_token: str = Field(max_length=128)
    public_base_url: str = Field(max_length=1024)
    enabled: bool = True

class WhatsAppChannelSetup(BaseModel):
    phone_number_id: str = Field(max_length=64)
    access_token: str = Field(max_length=1024)
    app_secret: str = Field(max_length=256)
    verify_token: str = Field(default="", max_length=256)
    enabled: bool = True

class MessengerChannelSetup(BaseModel):
    access_token: str = Field(max_length=1024)
    app_secret: str = Field(max_length=256)
    verify_token: str = Field(default="", max_length=256)
    enabled: bool = True

class InstagramChannelSetup(BaseModel):
    access_token: str = Field(max_length=1024)
    app_secret: str = Field(max_length=256)
    verify_token: str = Field(default="", max_length=256)
    enabled: bool = True

class LineChannelSetup(BaseModel):
    access_token: str = Field(max_length=1024)
    channel_secret: str = Field(max_length=256)
    enabled: bool = True

class EmailChannelSetup(BaseModel):
    imap_host: str = Field(max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    smtp_host: str = Field(max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    username: str = Field(max_length=255)
    password: str = Field(max_length=512)
    from_name: str = Field(default="", max_length=255)
    enabled: bool = True

class DiscordChannelSetup(BaseModel):
    # bot_token may be blank on re-save: "" means keep the stored token.
    bot_token: str = Field(default="", max_length=128)
    application_id: str = Field(max_length=32)
    public_key: str = Field(max_length=128)
    guild_id: str = Field(max_length=32)
    enabled: bool = True

class DiscordPanelSetup(BaseModel):
    panel_channel_id: str = Field(max_length=32)
    ticket_category_id: str = Field(default="", max_length=32)
    panel_title: str = Field(default="Support", max_length=100)
    panel_body: str = Field(default="", max_length=1000)
    button_label: str = Field(default="🎫 Open a ticket", max_length=80)
    welcome_message: str = Field(default="", max_length=1000)


class VisitorFieldCreate(BaseModel):
    key: str = Field(max_length=64)
    value: str = Field(max_length=10_000)

class VisitorBulkDeleteRequest(BaseModel):
    visitor_ids: List[str]

class FormCreate(BaseModel):
    name: str = Field(max_length=128)
    description: str = Field(default="", max_length=256)
    welcome_text: str = Field(default="Please fill out the form below.", max_length=512)
    submit_text: str = Field(default="Submit", max_length=128)
    department_id: Optional[int] = None

class FormUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=256)
    welcome_text: Optional[str] = Field(default=None, max_length=512)
    submit_text: Optional[str] = Field(default=None, max_length=128)
    department_id: Optional[int] = None
    is_active: Optional[bool] = None

class FormFieldCreate(BaseModel):
    label: str = Field(max_length=256)
    field_type: str = Field(default="text", max_length=16)
    required: bool = True
    placeholder: str = Field(default="", max_length=128)
    options_json: str = Field(default="[]", max_length=20_000)
    order: int = 0

class FormFieldUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=256)
    field_type: Optional[str] = Field(default=None, max_length=16)
    required: Optional[bool] = None
    placeholder: Optional[str] = Field(default=None, max_length=128)
    options_json: Optional[str] = Field(default=None, max_length=20_000)
    order: Optional[int] = None

class FieldOrderRequest(BaseModel):
    field_ids: List[int]


class CookieNoticeSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    consent_mode: Optional[str] = Field(default=None, max_length=16)         # "notice" | "consent"
    text: Optional[str] = Field(default=None, max_length=5_000)              # legacy single-language text
    text_tr: Optional[str] = Field(default=None, max_length=5_000)
    text_en: Optional[str] = Field(default=None, max_length=5_000)
    policy_url: Optional[str] = Field(default=None, max_length=1024)         # legacy single link
    policy_label: Optional[str] = Field(default=None, max_length=128)
    links: Optional[List[Dict[str, Any]]] = None   # [{label, url}, ...]
    accept_label: Optional[str] = Field(default=None, max_length=128)
    reject_label: Optional[str] = Field(default=None, max_length=128)
    customize_label: Optional[str] = Field(default=None, max_length=128)
    save_label: Optional[str] = Field(default=None, max_length=128)
    banner_position: Optional[str] = Field(default=None, max_length=16)      # "bottom" | "corner"


class CookieDefCreate(BaseModel):
    name: str = Field(max_length=128)
    description: str = Field(default="", max_length=2_000)
    is_mandatory: bool = False
    category_key: str = Field(default="necessary", max_length=64)
    provider: str = Field(default="", max_length=128)
    duration: str = Field(default="", max_length=64)


class CookieDefUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=2_000)
    is_mandatory: Optional[bool] = None
    category_key: Optional[str] = Field(default=None, max_length=64)
    provider: Optional[str] = Field(default=None, max_length=128)
    duration: Optional[str] = Field(default=None, max_length=64)


class CookieCategoryCreate(BaseModel):
    key: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(max_length=128)
    description: str = Field(default="", max_length=2_000)
    is_required: bool = False


class CookieCategoryUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=2_000)
    is_required: Optional[bool] = None


class CookieReorder(BaseModel):
    ids: List[int]


class SLAPolicyCreate(BaseModel):
    name: str = Field(max_length=128)
    department_id: Optional[int] = None
    priority: Optional[str] = Field(default=None, max_length=16)   # low | normal | high | None=any
    first_response_minutes: Optional[int] = None
    resolution_minutes: Optional[int] = None
    is_enabled: bool = True


class SLAPolicyUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    department_id: Optional[int] = None
    priority: Optional[str] = Field(default=None, max_length=16)
    first_response_minutes: Optional[int] = None
    resolution_minutes: Optional[int] = None
    is_enabled: Optional[bool] = None


class EmailSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    smtp_host: Optional[str] = Field(default=None, max_length=255)
    smtp_port: Optional[int] = Field(default=None, ge=1, le=65535)
    smtp_username: Optional[str] = Field(default=None, max_length=255)
    # Omitted/blank leaves the stored password untouched (write-only field).
    smtp_password: Optional[str] = Field(default=None, max_length=512)
    use_tls: Optional[bool] = None
    use_ssl: Optional[bool] = None
    from_address: Optional[str] = Field(default=None, max_length=255)
    from_name: Optional[str] = Field(default=None, max_length=128)
    page_title: Optional[str] = Field(default=None, max_length=200)
    page_body: Optional[str] = Field(default=None, max_length=5_000)
    page_footer: Optional[str] = Field(default=None, max_length=2_000)
    page_links: Optional[List[Dict[str, Any]]] = None  # [{label, url}, ...]
    consent_label: Optional[str] = Field(default=None, max_length=512)


class EmailSendRequest(BaseModel):
    contact_ids: List[int] = Field(default_factory=list)
    category: str = Field(max_length=32)  # advertisement | product_announcement | acceptance | other
    subject: str = Field(max_length=255)
    body_text: str = Field(max_length=20_000)


class EmailTestSendRequest(BaseModel):
    """Send one rendered preview of a campaign to an admin-chosen address so
    they can eyeball it (placeholders included) before broadcasting. The
    address is deliberately free-form — it's a deliverability/preview check
    the admin triggers explicitly — so it bypasses the opt-in whitelist but
    is still rate-limited and logged."""
    to_email: str = Field(max_length=255)
    subject: str = Field(max_length=255)
    body_text: str = Field(max_length=20_000)
    # Stand-in name used to fill {user}/@user in the preview, so the admin
    # sees exactly what a real recipient with that name would receive.
    sample_name: str = Field(default="", max_length=128)


class ApiKeyCreate(BaseModel):
    name: str = Field(max_length=128)
    scopes: List[str] = Field(default_factory=lambda: ["read"])


class ApiKeyUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    scopes: Optional[List[str]] = None
    is_enabled: Optional[bool] = None


class ContactUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=512)
    email: Optional[str] = Field(default=None, max_length=512)
    phone: Optional[str] = Field(default=None, max_length=128)
    notes: Optional[str] = Field(default=None, max_length=20_000)


class ContactMergeRequest(BaseModel):
    loser_id: int


class TeamCreate(BaseModel):
    name: str = Field(max_length=64)
    description: str = Field(default="", max_length=256)
    color: str = Field(default="#6366f1", max_length=20)


class TeamUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=256)
    color: Optional[str] = Field(default=None, max_length=20)
    is_enabled: Optional[bool] = None


class TeamMemberAdd(BaseModel):
    agent_id: int


class AssignTeamRequest(BaseModel):
    team_id: int


class AutomationRuleCreate(BaseModel):
    name: str = Field(max_length=128)
    trigger: str = Field(default="new_message", max_length=32)  # new_message | new_conversation | time_based
    conditions_json: str = Field(default='{"op":"and","rules":[]}', max_length=20_000)
    actions_json: str = Field(default="[]", max_length=20_000)
    priority: int = 0
    stop_on_match: bool = False
    is_enabled: bool = True


class AutomationRuleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    trigger: Optional[str] = Field(default=None, max_length=32)
    conditions_json: Optional[str] = Field(default=None, max_length=20_000)
    actions_json: Optional[str] = Field(default=None, max_length=20_000)
    priority: Optional[int] = None
    stop_on_match: Optional[bool] = None
    is_enabled: Optional[bool] = None


class AutomationTestRequest(BaseModel):
    message_text: str = Field(default="", max_length=10_000)
    department_id: Optional[int] = None
    priority: Optional[str] = Field(default=None, max_length=16)
    channel: Optional[str] = Field(default=None, max_length=32)
    is_new_conversation: bool = False
    now: Optional[str] = None  # ISO datetime string; current time used if omitted
    minutes_since_last_message: Optional[float] = None  # for time_since_last_message_minutes


class ProactiveTriggerCreate(BaseModel):
    name: str = Field(max_length=128)
    url_pattern: str = Field(default="*", max_length=512)
    time_on_page_seconds: int = Field(default=10, ge=1, le=86_400)
    message_text: str = Field(max_length=2_000)
    sender_name: str = Field(default="", max_length=128)
    is_enabled: bool = True


class ProactiveTriggerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    url_pattern: Optional[str] = Field(default=None, max_length=512)
    time_on_page_seconds: Optional[int] = Field(default=None, ge=1, le=86_400)
    message_text: Optional[str] = Field(default=None, max_length=2_000)
    sender_name: Optional[str] = Field(default=None, max_length=128)
    is_enabled: Optional[bool] = None


class AnnouncementCreate(BaseModel):
    kind: str = Field(default="news", max_length=16)  # "news" | "notification"
    title: str = Field(max_length=200)
    body: str = Field(default="", max_length=10_000)
    icon_emoji: str = Field(default="📣", max_length=8)
    is_published: bool = True
    show_as_bubble: bool = True
    url_pattern: str = Field(default="*", max_length=512)
    time_on_page_seconds: int = Field(default=0, ge=0, le=86_400)
    display_rule: str = Field(default="throttle", max_length=16)  # always | once | throttle
    throttle_hours: int = Field(default=24, ge=1, le=8_760)
    sort_order: int = 0
    starts_at: Optional[str] = None  # ISO datetime string
    ends_at: Optional[str] = None


class AnnouncementUpdate(BaseModel):
    kind: Optional[str] = Field(default=None, max_length=16)
    title: Optional[str] = Field(default=None, max_length=200)
    body: Optional[str] = Field(default=None, max_length=10_000)
    icon_emoji: Optional[str] = Field(default=None, max_length=8)
    is_published: Optional[bool] = None
    show_as_bubble: Optional[bool] = None
    url_pattern: Optional[str] = Field(default=None, max_length=512)
    time_on_page_seconds: Optional[int] = Field(default=None, ge=0, le=86_400)
    display_rule: Optional[str] = Field(default=None, max_length=16)
    throttle_hours: Optional[int] = Field(default=None, ge=1, le=8_760)
    sort_order: Optional[int] = None
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None
    clear_starts_at: bool = False
    clear_ends_at: bool = False


class StatusComponentCreate(BaseModel):
    name: str = Field(max_length=120)
    description: str = Field(default="", max_length=300)
    status: str = Field(default="operational", max_length=20)
    order: int = 0


class StatusComponentUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=300)
    status: Optional[str] = Field(default=None, max_length=20)
    order: Optional[int] = None


class StatusIncidentCreate(BaseModel):
    title: str = Field(max_length=200)
    status: str = Field(default="investigating", max_length=20)
    impact: str = Field(default="minor", max_length=20)
    component_ids: List[int] = Field(default_factory=list)
    body: str = Field(default="", max_length=5_000)  # first timeline entry


class StatusIncidentUpdateRequest(BaseModel):
    """Posts a new timeline entry and optionally moves the incident's own
    status forward (or back) to match."""
    status: str = Field(max_length=20)
    body: str = Field(default="", max_length=5_000)


class TemplateApplyRequest(BaseModel):
    unlock_key: str = Field(default="", max_length=64)


class LanguageImportRequest(BaseModel):
    lang_key: str = Field(default="", max_length=16)
    strings_json: str = Field(default="", max_length=500_000)
    name: str = Field(default="", max_length=128)
    acknowledged_warning: bool = False


class ExternalAuthConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    mode: Optional[str] = Field(default=None, max_length=24)   # hmac_secret | public_key | jwks_url | simple_hash | webhook
    hmac_secret: Optional[str] = Field(default=None, max_length=2_048)
    algorithm: Optional[str] = Field(default=None, max_length=8)
    public_key_pem: Optional[str] = Field(default=None, max_length=8_192)
    jwks_url: Optional[str] = Field(default=None, max_length=2_048)
    simple_hash_secret: Optional[str] = Field(default=None, max_length=2_048)
    webhook_url: Optional[str] = Field(default=None, max_length=2_048)
    webhook_headers_json: Optional[str] = Field(default=None, max_length=4_096)
    field_user_id: Optional[str] = Field(default=None, max_length=64)
    field_name: Optional[str] = Field(default=None, max_length=64)
    field_email: Optional[str] = Field(default=None, max_length=64)
    # Optional — when set, enforced as the JWT "aud" claim for public_key/
    # jwks_url modes (see external_auth._verify_jwt). Matters most for
    # jwks_url: a JWKS document from a shared IdP (Auth0/Okta/...) is often
    # reused across many of that IdP's customer apps, so without an audience
    # check a token minted for a DIFFERENT app on the same IdP would still
    # verify here.
    audience: Optional[str] = Field(default=None, max_length=256)


class ExternalAuthTestRequest(BaseModel):
    token: str = Field(default="", max_length=8_192)
    user_id: str = Field(default="", max_length=256)
    name: str = Field(default="", max_length=256)
    email: str = Field(default="", max_length=256)
    hash: str = Field(default="", max_length=256)


class PushSubscribeKeys(BaseModel):
    p256dh: str = Field(max_length=255)
    auth: str = Field(max_length=255)


class PushSubscribeRequest(BaseModel):
    """Mirrors the browser's PushSubscription.toJSON() shape exactly, so the
    admin JS can POST the object straight through with no reshaping."""
    endpoint: str = Field(max_length=1024)
    keys: PushSubscribeKeys
    user_agent: str = Field(default="", max_length=512)


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(max_length=1024)


class RetentionPolicyUpdate(BaseModel):
    enabled: Optional[bool] = None
    days: Optional[int] = Field(default=None, ge=30, le=3650)


class LegalHoldCreate(BaseModel):
    visitor_id: str = Field(max_length=64)
    reason: str = Field(default="", max_length=2000)
