// app.core.js — Globals, helpers (api/toast/escHtml/showBrowserNotif/closeModal), permission gating, nav, WebSocket.
// Extracted from index.html; all files share one global scope and load in order.

var TOKEN = localStorage.getItem("st_token");
var AGENT = JSON.parse(localStorage.getItem("st_agent") || "null");
var currentConvId = null;
var ws = null;
var convs = [];
var canned = [];
var allTags = [];
var allAgents = [];
var allSlaPolicies = [];
var currentTab = "open";
var typingTimer = null;
var scheduleData = {};
var displayedMsgIds = new Set();
var chatAtBottom = true;
var chatNewMsgs = 0;
var bulkSelected = new Set();
var currentConvSecurity = {};  // {ip, visitor_id}

// Default brand string; overwritten below if a white-label brand_name is
// configured (see routes/admin/content.py). Used anywhere the UI would
// otherwise hardcode the product name (e.g. browser notifications in
// app.settings.js). Kept as its own constant so the white-label <title>
// swap below stays in sync with it automatically — hardcoding the literal
// in both spots is what let an earlier rebrand silently break the swap.
var DEFAULT_BRAND_NAME = "Reola Support";
var BRAND_NAME = DEFAULT_BRAND_NAME;

if (!TOKEN || !AGENT) { window.location.href = "/admin/login.html"; }
else document.getElementById("agent-name-display").textContent = AGENT.display_name || AGENT.username;

// Permission check: admin has all permissions
function can(perm) {
  if (!AGENT) return false;
  if (AGENT.role === "admin") return true;
  return (AGENT.permissions || []).indexOf(perm) >= 0;
}

// Apply nav visibility based on permissions
function applyNavVisibility() {
  var map = {
    "agents-btn": "manage_agents",
    "nav-settings": "manage_settings",
    "nav-cookies": "manage_settings",
    "nav-webhooks": "manage_webhooks",
    "nav-telegram": "manage_settings",
    "nav-whatsapp": "manage_settings",
    "nav-messenger": "manage_settings",
    "nav-instagram": "manage_settings",
    "nav-line": "manage_settings",
    "nav-email-channel": "manage_settings",
    "nav-discord": "manage_settings",
    "nav-audit": "view_audit",
    "nav-departments": "manage_departments",
    "nav-teams": "manage_teams",
    "nav-contacts": "manage_contacts",
    "nav-automation": "manage_automation",
    "nav-proactive": "manage_proactive_triggers",
    "nav-announcements": "manage_announcements",
    "nav-status-page": "manage_status_page",
    "nav-forms": "manage_forms",
    "nav-kb": "manage_kb",
    "nav-appeals": "manage_blacklist",
    "nav-blacklist": "manage_blacklist",
    "nav-visitor-lookup": "delete_data",
    "nav-compliance": "delete_data",
    "nav-botflow": "manage_botflow",
    "nav-legal-consents": "manage_botflow",
    "nav-tags": "manage_tags",
    "nav-schedule": "manage_schedule",
    "nav-sla": "manage_sla",
    "nav-api-keys": "manage_api_keys",
    "nav-email": "manage_email_marketing",
    "nav-analytics": "view_analytics",
    "nav-templates": "manage_templates",
    "nav-languages": "manage_languages",
    "nav-external-auth": "manage_external_auth",
    "nav-seo": "manage_settings",
    "nav-static-pages": "manage_static_pages",
    "nav-seotools": "manage_seo_tools",
  };
  var anyMgmt = false;
  Object.keys(map).forEach(function(id) {
    var el = document.getElementById(id);
    var permOk = can(map[id]);
    if (el) {
      // Permission denial fully hides the item (RBAC) — every feature is
      // otherwise always available, so there's nothing else to gate here.
      el.style.display = permOk ? "" : "none";
    }
    if (id !== "agents-btn" && permOk) anyMgmt = true;
  });
  // Backup/restore is deliberately admin-only, not gated by the custom
  // permission system — it can overwrite the live database, so it must stay
  // restricted to the admin role even as new permissions are added elsewhere.
  var isAdmin = !!(AGENT && AGENT.role === "admin");
  var backupEl = document.getElementById("nav-backup");
  if (backupEl) backupEl.style.display = isAdmin ? "" : "none";
  if (isAdmin) anyMgmt = true;
  var grp = document.getElementById("nav-group-mgmt");
  if (grp) grp.style.display = anyMgmt ? "" : "none";
}
function applyPermVisibility() {
  applyNavVisibility();
  var exp = document.getElementById("stats-export-section");
  if (exp) exp.style.display = can("export_data") ? "" : "none";
  if (typeof applyBrandingLockUI === "function") applyBrandingLockUI();
}
applyPermVisibility();

// Refresh permissions in case the stored token is missing them
api("GET", "/me").then(function(me) {
  if (me && me.role) {
    AGENT.role = me.role;
    AGENT.permissions = me.permissions || [];
    AGENT.totp_enabled = !!me.totp_enabled;
    localStorage.setItem("st_agent", JSON.stringify(AGENT));
    applyPermVisibility();
  }
}).catch(function(){});

// Poll for pending ban appeals badge every 60 seconds
setTimeout(function() {
  if (can("manage_blacklist")) {
    refreshAppealsBadge();
    setInterval(refreshAppealsBadge, 60000);
  }
}, 500);

var allDepartments = [];

// Set topbar avatar
if (AGENT) (function() {
  var av = document.getElementById("topbar-avatar");
  av.textContent = (AGENT.display_name || AGENT.username).charAt(0).toUpperCase();
  av.style.background = AGENT.avatar_color || "#6366f1";
})();

// White-label branding — /api/config is public (no auth needed), so this
// applies before/regardless of the /me call above.
fetch("/api/config").then(function(r) { return r.json(); }).then(function(cfg) {
  if (cfg.brand_name) {
    BRAND_NAME = cfg.brand_name;
    document.title = document.title.replace(DEFAULT_BRAND_NAME, BRAND_NAME);
  }
  var logoEl = document.getElementById("topbar-logo");
  if (logoEl && (cfg.brand_name || cfg.brand_logo_url)) {
    logoEl.textContent = "";
    if (cfg.brand_logo_url) {
      var img = document.createElement("img");
      img.alt = "";
      img.style.cssText = "height:22px;vertical-align:middle;margin-right:6px;border-radius:4px";
      img.src = cfg.brand_logo_url;
      logoEl.appendChild(img);
    } else {
      logoEl.appendChild(document.createTextNode("💬 "));
    }
    logoEl.appendChild(document.createTextNode(BRAND_NAME));
  }
  // Admin-panel accent skin from the installed widget template, if any.
  // Applies for every agent regardless of the manage_templates permission —
  // it's a panel-wide visual, not a templates-management action.
  var adminSkinEl = document.getElementById("st-template-admin-css");
  if (adminSkinEl) adminSkinEl.textContent = cfg.template_admin_css || "";
  applyTemplateAdminJs(cfg.template_admin_js || "");
}).catch(function(){});

// A template's admin_js runs as a real <script> element in this admin panel
// -- full page-context access (same trust boundary as this file's own code),
// not a sandboxed subset. Browsers don't re-run a <script> tag just because
// its textContent changes, so re-applying (e.g. the WS push below, after an
// admin applies a different template) removes the old element and inserts a
// fresh one to force re-execution.
function applyTemplateAdminJs(js) {
  var existing = document.getElementById("st-template-admin-js");
  if (existing) existing.remove();
  if (!js) return;
  var scriptEl = document.createElement("script");
  scriptEl.id = "st-template-admin-js";
  scriptEl.textContent = js;
  document.body.appendChild(scriptEl);
}

// Only allow http(s) URLs to be used as href targets. Visitor-controlled
// fields (page_url, etc.) must never be rendered into href as-is — a
// "javascript:" or "data:" scheme there would execute in the agent's
// authenticated session the moment they click the link. Returns "#" for
// anything that isn't a plain http(s) URL, which renders as a dead link
// instead of an XSS vector.
function safeHref(url) {
  var s = String(url || "").trim();
  if (/^https?:\/\//i.test(s)) return s;
  return "#";
}

function renderMd(text) {
  return String(text||"")
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>")
    .replace(/\*(.+?)\*/g,"<em>$1</em>")
    .replace(/`(.+?)`/g,'<code style="background:#f1f5f9;padding:1px 4px;border-radius:3px;font-size:12px">$1</code>')
    .replace(/\n/g,"<br>");
}

function api(method, path, body) {
  return fetch("/api/admin" + path, {
    method,
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + TOKEN },
    body: body ? JSON.stringify(body) : undefined,
  }).then(function(r) {
    if (r.status === 401) { logout(); throw new Error("Session expired"); }
    return r.json().catch(function() { return {}; }).then(function(data) {
      if (!r.ok) {
        var msg = (data && data.detail) || ("Request failed (" + r.status + ")");
        toast(msg, "error");
        throw new Error(msg);
      }
      return data;
    });
  });
}

function apiRaw(method, path, body) {
  return fetch("/api/admin" + path, {
    method,
    headers: { "Content-Type": "application/json", "Authorization": "Bearer " + TOKEN },
    body: body ? JSON.stringify(body) : undefined,
  });
}

function logout() {
  localStorage.removeItem("st_token");
  localStorage.removeItem("st_agent");
  // Drop the PWA shell cache (sw.js) so a signed-out device doesn't keep
  // serving cached admin pages for whoever signs in next.
  if (window.caches) {
    caches.keys().then(function (names) {
      names.forEach(function (n) { caches.delete(n); });
    });
  }
  window.location.href = "/admin/login.html";
}

function toast(msg, type) {
  var t = document.getElementById("toast");
  t.textContent = msg;
  t.style.background = type === "error" ? "#dc2626" : "#1e293b";
  t.style.display = "block";
  setTimeout(function() { t.style.display = "none"; }, 2500);
}

function escHtml(s) {
  return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

function showBrowserNotif(text) {
  if (!("Notification" in window)) return;
  if (document.hasFocus()) return;
  if (Notification.permission === "granted") {
    new Notification(BRAND_NAME, { body: text });
  } else if (Notification.permission !== "denied") {
    Notification.requestPermission();
  }
}

function closeModal(id) {
  document.getElementById(id).classList.remove("open");
}

// ── Mobile nav helpers ────────────────────────────────────────────────────────
function toggleNav() {
  document.getElementById("left-nav").classList.toggle("open");
  document.getElementById("nav-backdrop").classList.toggle("show");
}
function closeNav() {
  document.getElementById("left-nav").classList.remove("open");
  document.getElementById("nav-backdrop").classList.remove("show");
}
function closeChatMobile() {
  document.getElementById("page-convs").classList.remove("chat-open");
}

// ── Page navigation ───────────────────────────────────────────────────────────
function showPage(name) {
  closeNav();
  document.querySelectorAll(".page").forEach(function(p) { p.classList.remove("active"); });
  document.querySelectorAll(".nav-item").forEach(function(n) { n.classList.remove("active"); });
  var page = document.getElementById("page-" + name);
  if (page) page.classList.add("active");
  var nav = document.querySelector(".nav-item[data-page='" + name + "']");
  if (nav) nav.classList.add("active");

  if (name === "stats") loadDetailedStats();
  if (name === "tags") loadTags();
  if (name === "blacklist") loadBlacklist();
  if (name === "visitor-lookup") loadVisitorLookup();
  if (name === "appeals") loadAppeals();
  if (name === "botflow") loadBots();
  if (name === "legal-consents") loadLegalConsents();
  if (name === "schedule") loadScheduleAgents();
  if (name === "profile") loadProfile();
  if (name === "settings") loadSiteSettings();
  if (name === "cookies") loadCookieSettings();
  if (name === "visitors") loadLiveVisitors();
  if (name === "webhooks") loadWebhooks();
  if (name === "telegram") loadTelegramStatus();
  if (name === "whatsapp") loadWhatsAppStatus();
  if (name === "messenger") loadMessengerStatus();
  if (name === "instagram") loadInstagramStatus();
  if (name === "line") loadLineStatus();
  if (name === "email-channel") loadEmailChannelStatus();
  if (name === "discord") loadDiscordStatus();
  if (name === "offline-msgs") loadOfflineMsgs();
  if (name === "audit") loadAuditLog();
  if (name === "compliance") loadCompliance();
  if (name === "departments") loadDepartments();
  if (name === "teams") loadTeams();
  if (name === "contacts") loadContacts();
  if (name === "automation") loadAutomationRules();
  if (name === "proactive") loadProactiveTriggers();
  if (name === "announcements") loadAnnouncements();
  if (name === "status-page") loadStatusPage();
  if (name === "forms") loadForms();
  if (name === "kb") loadKbCategories();
  if (name === "sla") loadSlaPolicies();
  if (name === "api-keys") loadApiKeys();
  if (name === "email") loadEmailMarketingPage();
  if (name === "analytics") loadAnalytics();
  if (name === "templates") loadTemplates();
  if (name === "languages") loadLanguages();
  if (name === "external-auth") loadExternalAuthConfig();
  if (name === "seo") loadSeoSettings();
  if (name === "seotools") loadSeoTools();
  if (name === "static-pages") loadStaticPages();
  if (name === "backup") renderBackupGate();
  if (name === "docs") { closeDocDetail(); loadDocs(); }
}

// ── WebSocket ────────────────────────────────────────────────────────────────
function connectWS() {
  var proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(proto + "//" + location.host + "/ws/agent/" + TOKEN);
  ws.onopen = function() {};
  ws.onmessage = function(e) { handleWS(JSON.parse(e.data)); };
  ws.onclose = function() { setTimeout(connectWS, 3000); };
  ws.onerror = function() { ws.close(); };
}

// Tell the backend we're no longer viewing this conversation. Must be paired
// with every "watch" (see openConv) — otherwise the server keeps broadcasting
// every future message in that conversation to us as a "watcher" AND as part
// of the all-agents broadcast, so we'd receive (and act on) each one twice.
function sendUnwatch(id) {
  if (id && ws && ws.readyState === 1) {
    ws.send(JSON.stringify({ action: "unwatch", conversation_id: id }));
  }
}

function handleWS(data) {
  if (data.type === "new_conversation") {
    // Ensure visitor_online field is present
    if (data.conversation.visitor_online === undefined) {
      data.conversation.visitor_online = true;
    }
    convs.unshift(data.conversation);
    renderConvList();
    showBrowserNotif("New conversation: " + (data.conversation.visitor_name || "Visitor"));
  } else if (data.type === "message") {
    var conv = convs.find(function(c) { return c.id === data.conversation_id; });
    if (conv) {
      conv.last_message = data.message;
      conv.updated_at = data.message.created_at;
      if (data.conversation_id !== currentConvId) conv.unread_count = (conv.unread_count||0)+1;
      renderConvList();
    } else {
      // Conv not in list (e.g. agent on a different tab) — reload to show it.
      // This is a background sync triggered by someone else's message, not
      // something the agent asked for, so don't wipe an in-progress bulk
      // selection out from under them.
      loadConvs(true);
    }
    if (data.conversation_id === currentConvId) {
      appendMsg(data.message);
      maybeChatScrollBottom();
    } else {
      showBrowserNotif("New message: " + (data.message.content || "File"));
    }
  } else if (data.type === "visitor_typing") {
    if (data.conversation_id === currentConvId) {
      document.getElementById("typing-indicator").textContent = "Visitor is typing...";
      clearTimeout(typingTimer);
      typingTimer = setTimeout(function() { document.getElementById("typing-indicator").textContent = ""; }, 3000);
    }
  } else if (data.type === "conversation_assigned") {
    var c = convs.find(function(x){ return x.id === data.conversation_id; });
    if (c) { c.status = "assigned"; c.assigned_to = data.agent; renderConvList(); }
    if (data.conversation_id === currentConvId && data.message) appendMsg(data.message);
  } else if (data.type === "conversation_closed") {
    convs = convs.filter(function(x){ return x.id !== data.conversation_id; });
    renderConvList();
    if (data.conversation_id === currentConvId) {
      document.getElementById("msg-input").disabled = true;
      document.getElementById("send-btn").disabled = true;
      appendSystemMsg("Conversation closed.");
      sendUnwatch(currentConvId);
      currentConvId = null;
      document.getElementById("page-convs").classList.remove("chat-open");
      document.getElementById("active-chat").style.display = "none";
      document.getElementById("no-conv").style.display = "flex";
      if (typeof renderNoConvDashboard === "function") renderNoConvDashboard();
    }
  } else if (data.type === "messages_seen") {
    if (data.conversation_id === currentConvId) {
      markAgentMsgsSeen();
    }
  } else if (data.type === "conversation_read") {
    var readConv = convs.find(function(x){ return x.id === data.conversation_id; });
    if (readConv && readConv.unread_count) {
      readConv.unread_count = 0;
      renderConvList();
    }
  } else if (data.type === "agent_online" || data.type === "agent_offline") {
    loadStats();
  } else if (data.type === "visitor_offline") {
    if (data.conversation_id === currentConvId) {
      document.getElementById("typing-indicator").textContent = "";
    }
  } else if (data.type === "offline_message") {
    showBrowserNotif("Offline message: " + (data.offline_message.visitor_name || "Visitor"));
  } else if (data.type === "mention") {
    var mentionText = (data.author_name || "Someone") + " mentioned you in a note";
    toast(mentionText);
    showBrowserNotif(mentionText + ": " + (data.content || ""));
  } else if (data.type === "visitor_page_view") {
    if (data.conversation_id === currentConvId) {
      var chMeta = document.getElementById("ch-meta");
      if (chMeta) {
        var currentMeta = chMeta.textContent;
        var parts = currentMeta.split(" · ");
        parts[parts.length - 1] = data.url;
        chMeta.textContent = parts.join(" · ");
      }
    }
  } else if (data.type === "conv_department_changed") {
    var conv = convs.find(function(c){ return c.id === data.conversation_id; });
    if (conv) { conv.department = data.department; renderConvList(); }
  } else if (data.type === "bulk_action_done") {
    // Broadcast to every agent, not just the one who triggered it — if it
    // was someone else's bulk action, don't clear this agent's own
    // in-progress selection.
    loadConvs(true);
  } else if (data.type === "conversation_reopened") {
    loadConvs(true);
  } else if (data.type === "settings_changed") {
    // Reload settings page if it's currently open so panel reflects live changes
    if (document.getElementById("page-settings") && document.getElementById("page-settings").classList.contains("active")) {
      loadSiteSettings();
    }
  } else if (data.type === "template_changed") {
    // A template was applied/reverted (by this agent or another) — re-skin
    // the admin panel's accent CSS live, and refresh the Templates tab grid
    // if it's the one currently open.
    var adminSkinEl = document.getElementById("st-template-admin-css");
    if (adminSkinEl && data.config && data.config.template_admin_css !== undefined) {
      adminSkinEl.textContent = data.config.template_admin_css;
      applyTemplateAdminJs(data.config.template_admin_js || "");
    }
    if (document.getElementById("page-templates") && document.getElementById("page-templates").classList.contains("active") && typeof loadTemplates === "function") {
      loadTemplates();
    }
  } else if (data.type === "language_changed") {
    // A language pack was applied/reverted — refresh the Languages tab grid
    // if it's the one currently open. Unlike template_changed there's no
    // CSS variable to re-inject live: translated strings only take effect
    // on the next full page load (admin panel) or /api/config refetch
    // (widget), same as changing Settings > Language always has.
    if (document.getElementById("page-languages") && document.getElementById("page-languages").classList.contains("active") && typeof loadLanguages === "function") {
      loadLanguages();
    }
  }
}

// ── Mobilde geri tuşu: chat-open'ı kapat, login'e gitme ──────────────────────
window.addEventListener("popstate", function(e) {
  var page = document.getElementById("page-convs");
  if (page && page.classList.contains("chat-open")) {
    page.classList.remove("chat-open");
    sendUnwatch(currentConvId);
    currentConvId = null;
    // history state'i tükettik; bir sonraki back sayfadan çıkmasın diye
    // tekrar state ekle
    history.pushState(null, "");
  }
});
// Sayfa yüklenince de boş bir state koy, böylece ilk back'te yukarıdaki
// handler devreye girebilir
history.replaceState(null, "");
