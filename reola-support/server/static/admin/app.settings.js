// app.settings.js — Site/branding/widget settings.
// Extracted from index.html; all files share one global scope and load in order.

// ── Site Settings ─────────────────────────────────────────────────────────────
var siteBubbles = [];

var widgetTexts = {};

function loadSiteSettings() {
  api("GET", "/settings").then(function(data) {
    if (data.site_name) document.getElementById("set-site-name").value = data.site_name;
    if (data.widget_color) document.getElementById("set-widget-color").value = data.widget_color;
    if (data.welcome_message) document.getElementById("set-welcome-msg").value = data.welcome_message;
    if (data.offline_message) document.getElementById("set-offline-msg").value = data.offline_message; // DEAD: widget never displays this text, see config.py ChatConfig.offline_message
    if (data.proactive_delay_seconds) document.getElementById("set-proactive").value = data.proactive_delay_seconds;
    if (data.widget_width) document.getElementById("set-widget-width").value = data.widget_width;
    document.getElementById("set-notif-sound").checked = data.notification_sound !== "false";
    document.getElementById("set-require-info-form").checked = data.require_info_form !== "false";
    document.getElementById("set-require-chat-email-verification").checked = data.require_chat_email_verification === "true";
    document.getElementById("set-restrict-uploads-until-verified").checked = data.restrict_uploads_until_verified === "true";
    // Branding — populated even when locked, so an admin who upgrades later
    // sees what's already configured rather than a blank field.
    document.getElementById("set-widget-logo-url").value = data.widget_logo_url || "";
    document.getElementById("set-brand-name").value = data.brand_name || "";
    document.getElementById("set-brand-logo-url").value = data.brand_logo_url || "";
    applyBrandingLockUI();
    // Appearance & language
    document.getElementById("set-widget-size-mode").value = data.widget_size_mode || "mini";
    onWidgetSizeModeChange();
    document.getElementById("set-widget-position").value = data.widget_position || "right";
    document.getElementById("set-widget-lang").value = data.language || "en";
    document.getElementById("set-widget-icon").value = data.widget_icon || "";
    document.getElementById("set-widget-radius").value = data.widget_radius || 16;
    try { widgetTexts = JSON.parse(data.widget_texts || "{}"); } catch(e) { widgetTexts = {}; }
    if (typeof widgetTexts !== "object" || !widgetTexts) widgetTexts = {};
    renderWidgetTexts();
    try { siteBubbles = JSON.parse(data.proactive_bubbles || "[]"); } catch(e) { siteBubbles = []; }
    if (!Array.isArray(siteBubbles)) siteBubbles = [];
    renderBubbles();
    var dismissDays = parseInt(data.bubble_dismiss_days) || 0;
    var dismissSel = document.getElementById("set-bubble-dismiss");
    if (dismissSel) {
      // Pick the closest option
      var opts = [0,1,3,7,14,999];
      var best = opts.reduce(function(a,b){ return Math.abs(b-dismissDays) < Math.abs(a-dismissDays) ? b : a; });
      dismissSel.value = String(best);
    }
    // Knowledge Base & Home tab
    document.getElementById("set-home-tab-enabled").checked = data.home_tab_enabled !== "false";
    document.getElementById("set-home-articles-count").value = data.home_articles_count || 5;
    document.getElementById("set-home-show-articles").checked = data.home_show_articles !== "false";
    document.getElementById("set-home-show-notifications").checked = data.home_show_notifications !== "false";
    document.getElementById("set-home-show-news").checked = data.home_show_news !== "false";
    document.getElementById("set-kb-feedback-enabled").checked = data.kb_feedback_enabled !== "false";
    document.getElementById("set-kb-feedback-position").value = data.kb_feedback_position || "bottom";
    document.getElementById("set-kb-view-tracking-mode").value = data.kb_view_tracking_mode || "ip";
  }).catch(function() {});
}

function applyBrandingLockUI() {
  // Branding/white-label are always available — nothing to lock.
}

// Editable widget texts (key → {label, TR/EN defaults})
var WIDGET_TEXT_DEFS = [
  {key: "info_title", label: "Greeting Title", tr: "Merhaba! 👋", en: "Hello! 👋"},
  {key: "info_subtitle", label: "Greeting Subtitle", tr: "Sohbet başlatmak için bilgilerinizi girin.", en: "Enter your details to start chatting."},
  {key: "field_name", label: "Name Field", tr: "Adınız", en: "Your name"},
  {key: "field_email_optional", label: "Email Field (opt.)", tr: "E-posta (isteğe bağlı)", en: "Email (optional)"},
  {key: "start_chat", label: "Start Chat Button", tr: "Sohbeti Başlat", en: "Start Chat"},
  {key: "input_placeholder", label: "Message Input", tr: "Mesajınızı yazın...", en: "Type your message..."},
  {key: "send", label: "Send Button", tr: "Gönder", en: "Send"},
  {key: "offline_title", label: "Offline Title", tr: "📬 Mesaj Bırakın", en: "📬 Leave a Message"},
  {key: "offline_subtitle", label: "Offline Subtitle", tr: "Temsilcilerimiz şu an çevrimdışı. Mesajınızı bırakın, size e-posta ile dönelim.", en: "Our agents are currently offline. Leave a message and we'll get back to you by email."},
  {key: "waiting_title", label: "Waiting Title", tr: "Temsilci bekleniyor...", en: "Waiting for an agent..."},
  {key: "rating_prompt", label: "Rating Prompt", tr: "Rate this conversation", en: "Rate this conversation"},
  {key: "status_online", label: "Status: Online", tr: "Çevrimiçi", en: "Online"},
  {key: "status_waiting_reply", label: "Status: Awaiting Reply", tr: "Cevap bekleniyor", en: "Awaiting reply"},
  {key: "conv_closed_msg", label: "Conversation Closed Message", tr: "Konuşma kapatıldı. İyi günler!", en: "Conversation closed. Have a great day!"},
  {key: "tab_home", label: "Home Tab Label", tr: "Anasayfa", en: "Home"},
  {key: "home_greeting_title", label: "Home Greeting Title", tr: "Merhaba! 👋", en: "Hello! 👋"},
  {key: "home_greeting_subtitle", label: "Home Greeting Subtitle", tr: "Size nasıl yardımcı olabiliriz?", en: "How can we help you today?"},
  {key: "home_field_name", label: "Home Name Field", tr: "Adınız", en: "Your name"},
  {key: "home_field_email", label: "Home Email Field", tr: "E-posta (isteğe bağlı)", en: "Email (optional)"},
  {key: "home_save", label: "Home Save Button", tr: "Kaydet", en: "Save"},
  {key: "home_saved", label: "Home Saved Confirmation", tr: "Bilgileriniz kaydedildi.", en: "Your details have been saved."},
  {key: "home_latest_title", label: "Home Articles Title", tr: "Son Makaleler", en: "Latest Articles"},
  {key: "home_no_articles", label: "Home No Articles Text", tr: "Henüz makale eklenmedi.", en: "No articles yet."},
  {key: "home_start_chat", label: "Home Start Chat Button", tr: "💬 Destek Sohbetini Başlat", en: "💬 Start Support Chat"},
  {key: "feedback_prompt", label: "Feedback Prompt", tr: "Bu makale yardımcı oldu mu?", en: "Was this article helpful?"},
  {key: "feedback_helpful", label: "Feedback: Helpful Button", tr: "👍 Evet", en: "👍 Yes"},
  {key: "feedback_not_helpful", label: "Feedback: Not Helpful Button", tr: "👎 Hayır", en: "👎 No"},
  {key: "feedback_thanks", label: "Feedback Thanks Message", tr: "Geri bildiriminiz için teşekkürler!", en: "Thanks for your feedback!"},
];

function renderWidgetTexts() {
  var lang = document.getElementById("set-widget-lang").value || "en";
  var grid = document.getElementById("widget-texts-grid");
  grid.innerHTML = WIDGET_TEXT_DEFS.map(function(d) {
    var def = lang === "en" ? d.en : d.tr;
    var val = widgetTexts[d.key] || "";
    return '<div style="display:flex;flex-direction:column;gap:3px">' +
      '<label style="font-size:11px;color:#64748b;font-weight:600">' + escHtml(d.label) + '</label>' +
      '<input type="text" data-wtkey="' + d.key + '" value="' + escHtml(val) + '" placeholder="' + escHtml(def) + '" style="padding:7px 10px;border:1px solid #e2e8f0;border-radius:7px;font-size:12.5px;outline:none">' +
      '</div>';
  }).join("");
}

function onWidgetLangChange() {
  // Refresh default placeholders when language changes
  renderWidgetTexts();
}

function onWidgetSizeModeChange() {
  // The fixed-px width field only applies to Manual mode — Mini/Medium/Full
  // are sized responsively and ignore it.
  var manual = document.getElementById("set-widget-size-mode").value === "manual";
  document.getElementById("row-widget-width").style.display = manual ? "" : "none";
}

function saveWidgetTexts() {
  var inputs = document.querySelectorAll("#widget-texts-grid input[data-wtkey]");
  var obj = {};
  inputs.forEach(function(inp) {
    var v = inp.value.trim();
    if (v) obj[inp.dataset.wtkey] = v;
  });
  widgetTexts = obj;
  api("PUT", "/settings", { widget_texts: JSON.stringify(obj) }).then(function() {
    toast("Widget texts saved");
  }).catch(function() { toast("An error occurred", "error"); });
}

function renderBubbles() {
  var el = document.getElementById("bubbles-list");
  if (!siteBubbles.length) {
    el.innerHTML = '<div style="font-size:12px;color:#94a3b8">No bubbles added yet.</div>';
    return;
  }
  el.innerHTML = siteBubbles.map(function(item, i) {
    var text  = typeof item === "string" ? item : (item.text || "");
    var color = typeof item === "object" && item.color ? item.color : "#1e293b";
    var size  = typeof item === "object" && item.size  ? item.size  : "normal";
    var sizeLabel = {small:"Small", normal:"Normal", large:"Large"}[size] || "Normal";
    return '<div style="display:flex;align-items:center;gap:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 12px">' +
      '<span style="width:16px;height:16px;border-radius:3px;background:' + escHtml(color) + ';flex-shrink:0;display:inline-block"></span>' +
      '<span style="flex:1;font-size:13px">💬 ' + escHtml(text) + '</span>' +
      '<span style="font-size:11px;color:#94a3b8">' + escHtml(sizeLabel) + '</span>' +
      '<button onclick="removeBubble(' + i + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;font-size:14px">✕</button>' +
      '</div>';
  }).join("");
}

function addBubble() {
  var inp   = document.getElementById("bubble-input");
  var color = document.getElementById("bubble-color").value;
  var size  = document.getElementById("bubble-size").value;
  var v = inp.value.trim();
  if (!v) { inp.focus(); return; }
  siteBubbles.push({ text: v, color: color, size: size });
  inp.value = "";
  renderBubbles();
  saveSettings(true);
}

function removeBubble(i) {
  siteBubbles.splice(i, 1);
  renderBubbles();
  saveSettings(true);
}

function saveBubbleDismiss() {
  var days = parseInt(document.getElementById("set-bubble-dismiss").value) || 0;
  api("PUT", "/settings", { bubble_dismiss_days: days }).then(function() {
    toast("Saved");
  });
}

function saveSettings(silent) {
  var width = parseInt(document.getElementById("set-widget-width").value);
  var radius = parseInt(document.getElementById("set-widget-radius").value);
  var homeArticlesCount = parseInt(document.getElementById("set-home-articles-count").value);
  var payload = {
    site_name: document.getElementById("set-site-name").value.trim() || undefined,
    widget_color: document.getElementById("set-widget-color").value || undefined,
    welcome_message: document.getElementById("set-welcome-msg").value.trim() || undefined,
    offline_message: document.getElementById("set-offline-msg").value.trim() || undefined,
    proactive_delay_seconds: parseInt(document.getElementById("set-proactive").value) || 0,
    notification_sound: document.getElementById("set-notif-sound").checked,
    require_info_form: document.getElementById("set-require-info-form").checked,
    require_chat_email_verification: document.getElementById("set-require-chat-email-verification").checked,
    restrict_uploads_until_verified: document.getElementById("set-restrict-uploads-until-verified").checked,
    widget_width: (width >= 280 && width <= 560) ? width : undefined,
    proactive_bubbles: JSON.stringify(siteBubbles),
    widget_size_mode: document.getElementById("set-widget-size-mode").value || undefined,
    widget_position: document.getElementById("set-widget-position").value || undefined,
    language: document.getElementById("set-widget-lang").value || undefined,
    widget_icon: document.getElementById("set-widget-icon").value.trim(),
    widget_radius: (!isNaN(radius) && radius >= 0 && radius <= 28) ? radius : undefined,
    widget_logo_url: document.getElementById("set-widget-logo-url").value.trim(),
    brand_name: document.getElementById("set-brand-name").value.trim(),
    brand_logo_url: document.getElementById("set-brand-logo-url").value.trim(),
    home_tab_enabled: document.getElementById("set-home-tab-enabled").checked,
    home_articles_count: (!isNaN(homeArticlesCount) && homeArticlesCount >= 1 && homeArticlesCount <= 20) ? homeArticlesCount : undefined,
    home_show_articles: document.getElementById("set-home-show-articles").checked,
    home_show_notifications: document.getElementById("set-home-show-notifications").checked,
    home_show_news: document.getElementById("set-home-show-news").checked,
    kb_feedback_enabled: document.getElementById("set-kb-feedback-enabled").checked,
    kb_feedback_position: document.getElementById("set-kb-feedback-position").value || undefined,
    kb_view_tracking_mode: document.getElementById("set-kb-view-tracking-mode").value || undefined,
  };
  // Remove undefined keys
  Object.keys(payload).forEach(function(k) { if (payload[k] === undefined) delete payload[k]; });
  api("PUT", "/settings", payload).then(function() {
    if (!silent) toast("Settings saved");
  }).catch(function() { toast("An error occurred", "error"); });
}
