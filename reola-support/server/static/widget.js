(function () {
  "use strict";

  // ── Config ────────────────────────────────────────────────────────────────
  var script = document.currentScript ||
    (function () {
      var scripts = document.getElementsByTagName("script");
      return scripts[scripts.length - 1];
    })();

  var SERVER = (function () {
    var src = script.src;
    return src.substring(0, src.lastIndexOf("/widget.js"));
  })();

  var VISITOR_ID = (function () {
    var key = "st_visitor_id";
    var id = localStorage.getItem(key);
    if (!id || !/^v4_[0-9a-f]{32}$/.test(id)) {
      // UUID v4 via crypto.getRandomValues — cryptographically random,
      // not guessable from Math.random() + timestamp like the old format.
      var arr = new Uint8Array(16);
      (window.crypto || window.msCrypto).getRandomValues(arr);
      arr[6] = (arr[6] & 0x0f) | 0x40; // version 4
      arr[8] = (arr[8] & 0x3f) | 0x80; // variant bits
      id = "v4_" + Array.from(arr).map(function(b){ return b.toString(16).padStart(2,"0"); }).join("");
      localStorage.setItem(key, id);
    }
    return id;
  })();

  var cfg = {
    color: "#2563eb",
    welcome_message: "Hello! How can I help you?",
    site_name: "Support",
    notification_sound: true,
    proactive_delay_seconds: 0,
    default_width: 360,
    size_mode: "mini",
    proactive_bubbles: [],
    proactive_triggers: [],
    position: "right",
    lang: "en",
    icon: "",
    radius: 16,
    texts: {},
    bubble_dismiss_days: 0,
    cookie_notice_enabled: true,
    cookie_consent_mode: "notice",
    cookie_notice_text: "",
    cookie_policy_url: "",
    cookie_policy_label: "",
    cookie_links: [],
    cookie_accept_label: "",
    cookie_reject_label: "",
    cookie_customize_label: "",
    cookie_save_label: "",
    cookie_banner_position: "bottom",
    cookie_categories: [],
    cookie_config_version: "",
    cookies: [],
    require_info_form: true,
    kb_enabled: false,
    home_tab_enabled: true,
    home_articles_count: 5,
    kb_feedback_enabled: true,
    kb_feedback_position: "bottom",
    template_key: "",
    template_widget_css: "",
    template_widget_js: "",
    home_show_notifications: true,
    home_show_news: true,
    home_show_articles: true,
    announcements: [],
  };

  // ── i18n ──────────────────────────────────────────────────────────────────
  var I18N = {
    tr: {
      aria_chat: "Destek Sohbeti",
      header_loading: "Yükleniyor...",
      status_connecting: "Bağlanıyor...",
      status_connected: "Bağlandı",
      status_disconnected: "Bağlantı kesildi",
      status_error: "Hata",
      status_online: "Çevrimiçi",
      status_waiting_reply: "Cevap bekleniyor",
      status_closed: "Kapatıldı",
      status_agent_left: "Temsilci ayrıldı",
      agent_left_notice: "Temsilciniz şu anda çevrimdışı. Mesajınız bekleniyor, en kısa sürede dönüş yapılacak.",
      msg_sending: "Gönderiliyor...",
      msg_failed: "Gönderilemedi, tekrar göndermek için dokunun",
      info_title: "Merhaba! 👋",
      info_subtitle: "Sohbet başlatmak için bilgilerinizi girin.",
      field_name: "Adınız",
      field_email_optional: "E-posta (isteğe bağlı)",
      start_chat: "Sohbeti Başlat",
      input_placeholder: "Mesajınızı yazın...",
      send: "Gönder",
      new_message: "↓ Yeni mesaj",
      // DEAD (offline_title..cancel): only used by the disabled "leave a
      // message / wait for agent" UI — see showOfflineForm/showWaitMode.
      offline_title: "📬 Mesaj Bırakın",
      offline_subtitle: "Temsilcilerimiz şu an çevrimdışı. Mesajınızı bırakın, size e-posta ile dönelim.",
      field_email: "E-posta adresiniz",
      field_message: "Mesajınız...",
      wait_agent: "Temsilci bekle",
      waiting_title: "Temsilci bekleniyor...",
      waiting_subtitle: "Temsilci çevrimiçi olduğunda otomatik bağlanacaksınız.",
      cancel: "İptal",
      rating_prompt: "Bu konuşmayı değerlendirin",
      rating_comment: "Yorumunuz (isteğe bağlı)",
      rating_thanks: "Değerlendirmeniz için teşekkürler! ⭐",
      typing_suffix: "yazıyor...",
      conv_closed_msg: "Konuşma kapatıldı. İyi günler!",
      // DEAD (all_offline, offline_sent): same disabled offline/wait UI as above.
      all_offline: "Şu an tüm temsilciler çevrimdışı. Mesaj bırakabilir veya bekleyebilirsiniz.",
      offline_sent: "✅ Mesajınız alındı! En kısa sürede size döneceğiz.",
      email_verification_sent: "📧 E-posta adresinize bir onay bağlantısı gönderdik.",
      email_verified: "✅ E-posta adresiniz onaylandı.",
      send_failed: "Mesaj gönderilemedi.",
      file_failed: "Dosya yüklenemedi: ",
      notif_new_msg: "Yeni mesaj",
      notif_file: "Dosya gönderildi",
      banned_title: "Erişiminiz engellendi",
      banned_reason_label: "Neden: ",
      appeal_button: "İtiraz Et",
      appeal_placeholder: "Neden engelinizin kaldırılması gerektiğini açıklayın...",
      appeal_submit: "İtiraz Gönder",
      appeal_sent: "İtirazınız alındı. Bir yönetici inceleyecektir.",
      appeal_already: "Beklemede olan bir itirazınız zaten var.",
      ban_lifted: "Engeliniz kaldırıldı! Sayfayı yenileyerek sohbet edebilirsiniz.",
      forget_me: "Verilerimi sil",
      forget_confirm: "İsim, e-posta ve geçmiş oturum bilgileriniz bu cihazdan silinecek. Sunucudaki konuşmalar 2 hafta daha saklanır. Devam edilsin mi?",
      forget_done: "Verileriniz silindi.",
      data_deleted_msg: "Verileriniz bir yönetici tarafından silindi. Bu sohbet sona erdi, sayfa yenileniyor...",
      form_thanks: "Teşekkürler! Bilgileriniz alındı. Destek ekibimiz en kısa sürede sizinle ilgilenecek.",
      cookie_notice: "Sohbeti çalıştırmak için zorunlu çerezler ve girdiğiniz bilgiler saklanır.",
      cookie_details_toggle: "Detaylar",
      cookie_mandatory: "Zorunlu",
      cookie_optional: "İsteğe bağlı",
      cookie_policy_default_label: "Çerez Politikası",
      cookie_accept: "Tümünü kabul et",
      cookie_reject: "İsteğe bağlıları reddet",
      cookie_customize: "Özelleştir",
      cookie_save: "Tercihleri kaydet",
      cookie_always_on: "Her zaman açık",
      cookie_prefs_title: "Çerez tercihleri",
      tab_chat: "Sohbet",
      tab_help: "Makaleler",
      tab_home: "Anasayfa",
      help_search_placeholder: "Yardım makalelerinde ara...",
      help_back: "Geri",
      help_toc_label: "İçindekiler",
      help_no_categories: "Henüz yardım makalesi eklenmedi.",
      help_no_articles: "Bu kategoride henüz makale yok.",
      help_no_results: "Sonuç bulunamadı.",
      help_load_error: "Yardım içerikleri yüklenemedi.",
      home_greeting_title: "Merhaba! 👋",
      home_greeting_subtitle: "Size nasıl yardımcı olabiliriz?",
      home_field_name: "Adınız",
      home_field_email: "E-posta (isteğe bağlı)",
      home_save: "Kaydet",
      home_saved: "Bilgileriniz kaydedildi.",
      home_latest_title: "Son Makaleler",
      home_no_articles: "Henüz makale eklenmedi.",
      home_start_chat: "💬 Destek Sohbetini Başlat",
      home_notifications_title: "Bildirimler",
      home_news_title: "Haberler",
      feedback_prompt: "Bu makale yardımcı oldu mu?",
      feedback_helpful: "👍 Evet",
      feedback_not_helpful: "👎 Hayır",
      feedback_thanks: "Geri bildiriminiz için teşekkürler!",
    },
    en: {
      aria_chat: "Support Chat",
      header_loading: "Loading...",
      status_connecting: "Connecting...",
      status_connected: "Connected",
      status_disconnected: "Disconnected",
      status_error: "Error",
      status_online: "Online",
      status_waiting_reply: "Awaiting reply",
      status_closed: "Closed",
      status_agent_left: "Agent left",
      agent_left_notice: "Your agent just went offline. Your message is queued and will be reviewed as soon as possible.",
      msg_sending: "Sending...",
      msg_failed: "Failed to send, tap to retry",
      info_title: "Hello! 👋",
      info_subtitle: "Enter your details to start chatting.",
      field_name: "Your name",
      field_email_optional: "Email (optional)",
      start_chat: "Start Chat",
      input_placeholder: "Type your message...",
      send: "Send",
      new_message: "↓ New message",
      // DEAD (offline_title..cancel): only used by the disabled "leave a
      // message / wait for agent" UI — see showOfflineForm/showWaitMode.
      offline_title: "📬 Leave a Message",
      offline_subtitle: "Our agents are currently offline. Leave a message and we'll get back to you by email.",
      field_email: "Your email address",
      field_message: "Your message...",
      wait_agent: "Wait for agent",
      waiting_title: "Waiting for an agent...",
      waiting_subtitle: "You'll be connected automatically once an agent is online.",
      cancel: "Cancel",
      rating_prompt: "Rate this conversation",
      rating_comment: "Your comment (optional)",
      rating_thanks: "Thanks for your feedback! ⭐",
      typing_suffix: "is typing...",
      conv_closed_msg: "Conversation closed. Have a great day!",
      // DEAD (all_offline, offline_sent): same disabled offline/wait UI as above.
      all_offline: "All agents are currently offline. You can leave a message or wait.",
      offline_sent: "✅ Your message has been received! We'll get back to you soon.",
      email_verification_sent: "📧 We've sent a confirmation link to your e-mail address.",
      email_verified: "✅ Your e-mail address is confirmed.",
      send_failed: "Message could not be sent.",
      file_failed: "File upload failed: ",
      notif_new_msg: "New message",
      notif_file: "File sent",
      banned_title: "You have been blocked",
      banned_reason_label: "Reason: ",
      appeal_button: "Submit an Appeal",
      appeal_placeholder: "Explain why your block should be removed...",
      appeal_submit: "Submit Appeal",
      appeal_sent: "Your appeal has been submitted. An admin will review it.",
      appeal_already: "You already have a pending appeal.",
      ban_lifted: "Your block has been lifted! Refresh the page to start chatting.",
      forget_me: "Clear my data",
      forget_confirm: "Your name, email and session info will be removed from this device. Server-side conversations are kept for 2 weeks. Continue?",
      forget_done: "Your data has been cleared.",
      data_deleted_msg: "Your data was deleted by an admin. This chat has ended, reloading...",
      form_thanks: "Thank you! Your information has been received. Our support team will assist you shortly.",
      cookie_notice: "We use essential cookies and store the info you enter to run this chat.",
      cookie_details_toggle: "Details",
      cookie_mandatory: "Required",
      cookie_optional: "Optional",
      cookie_policy_default_label: "Cookie Policy",
      cookie_accept: "Accept all",
      cookie_reject: "Reject optional",
      cookie_customize: "Customize",
      cookie_save: "Save preferences",
      cookie_always_on: "Always on",
      cookie_prefs_title: "Cookie preferences",
      tab_chat: "Chat",
      tab_help: "Articles",
      tab_home: "Home",
      help_search_placeholder: "Search help articles...",
      help_back: "Back",
      help_toc_label: "On this page",
      help_no_categories: "No help articles yet.",
      help_no_articles: "No articles in this category yet.",
      help_no_results: "No results found.",
      help_load_error: "Could not load help content.",
      home_greeting_title: "Hello! 👋",
      home_greeting_subtitle: "How can we help you today?",
      home_field_name: "Your name",
      home_field_email: "Email (optional)",
      home_save: "Save",
      home_saved: "Your details have been saved.",
      home_latest_title: "Latest Articles",
      home_no_articles: "No articles yet.",
      home_start_chat: "💬 Start Support Chat",
      home_notifications_title: "Notifications",
      home_news_title: "News",
      feedback_prompt: "Was this article helpful?",
      feedback_helpful: "👍 Yes",
      feedback_not_helpful: "👎 No",
      feedback_thanks: "Thanks for your feedback!",
    },
  };

  function t(key) {
    if (cfg.texts && cfg.texts[key]) return cfg.texts[key];
    var table = I18N[cfg.lang] || I18N.tr;
    return (table[key] !== undefined) ? table[key] : (I18N.tr[key] || key);
  }

  var MIN_W = 300, MAX_W = 560;
  function getStoredWidth() {
    var w = parseInt(localStorage.getItem("st_widget_width"), 10);
    return (w >= MIN_W && w <= MAX_W) ? w : 0;
  }

  var SIZE_MODES = ["mini", "medium", "full", "manual"];

  var state = {
    open: false,
    ws: null,
    pending: [],
    convId: null,
    unread: 0,
    typing_timer: null,
    reconnect_attempts: 0,
    name: localStorage.getItem("st_visitor_name") || "",
    email: localStorage.getItem("st_visitor_email") || "",
    info_given: !!(localStorage.getItem("st_visitor_name")),
    conv_closed: false,
    rating_submitted: false,
    bot_flow: null,
    emoji_open: false,
    proactive_timer: null,
    proactive_trigger_timers: [],
    pending_proactive_trigger: null,
    at_bottom: true,
    new_msg_count: 0,
    waiting: false,
    form_data: null,
    form_step: 0,
    form_answers: {},
    form_active: false,
    banned: false,
    ban_reason: "",
    appeal_sent: false,
    pending_acks: {},
    agents_currently_online: true,
    active_tab: "home",
    announcement_timers: [],
    chat_tab_unread: 0,
    // External Auth Bridge (BETA, default-off server-side): set via
    // window.ReolaSupport.setAuthToken()/setAuthPayload() by the customer's
    // own page once they know who the visitor is. null until then — every
    // "message" frame below only attaches `auth` when this is non-null, so
    // a site that never calls the API behaves exactly as before.
    auth: null,
  };

  // ── Markdown renderer ─────────────────────────────────────────────────────
  function _slugifyMd(text) {
    return String(text || "").toLowerCase()
      .replace(/[^a-z0-9\s-]/g, "").trim().replace(/\s+/g, "-");
  }

  // Single source of truth for heading ids — used both to render the <h1-3>
  // tags in the article body and to build the matching TOC links, so the
  // two never drift out of sync.
  function extractMdHeadings(text) {
    var heads = [], seen = {};
    String(text || "").split("\n").forEach(function (line) {
      var m = line.match(/^(#{1,3})\s+(.*)$/);
      if (!m) return;
      var slug = _slugifyMd(m[2]) || "section";
      seen[slug] = (seen[slug] || 0) + 1;
      var id = "st-h-" + slug + (seen[slug] > 1 ? "-" + seen[slug] : "");
      heads.push({ level: m[1].length, text: m[2], id: id });
    });
    return heads;
  }

  function _inlineMd(s) {
    return s
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*(.+?)\*/g, "<em>$1</em>")
      .replace(/`(.+?)`/g, "<code style='background:#f1f5f9;padding:1px 4px;border-radius:3px;font-size:12px'>$1</code>");
  }

  function renderMarkdown(text) {
    var heads = extractMdHeadings(text);
    var hIdx = 0;
    var lines = String(text || "").split("\n");
    return lines.map(function (line, i) {
      var m = line.match(/^(#{1,3})\s+(.*)$/);
      if (m) {
        var h = heads[hIdx++];
        return "<h" + h.level + ' id="' + h.id + '">' + _inlineMd(_escHelp(h.text)) + "</h" + h.level + ">";
      }
      return _inlineMd(_escHelp(line)) + (i < lines.length - 1 ? "<br>" : "");
    }).join("");
  }

  // ── Styles ────────────────────────────────────────────────────────────────
  var style = document.createElement("style");
  style.textContent = [
    "#st-wrapper * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }",
    "#st-btn { position:fixed; bottom:24px; right:24px; z-index:999999; width:56px; height:56px; border-radius:50%; border:none; cursor:pointer; display:flex; align-items:center; justify-content:center; box-shadow:0 6px 16px rgba(15,23,42,.2), 0 2px 5px rgba(15,23,42,.12); transition:transform .2s; }",
    "#st-btn:hover { transform:scale(1.1); }",
    "#st-badge { position:absolute; top:-4px; right:-4px; background:#ef4444; color:#fff; font-size:11px; font-weight:700; width:20px; height:20px; border-radius:50%; display:flex; align-items:center; justify-content:center; }",
    "#st-badge.hidden { display:none; }",
    "#st-window { position:fixed; bottom:90px; right:24px; z-index:999998; width:360px; height:540px; background:#fff; border-radius:16px; box-shadow:0 10px 30px rgba(15,23,42,.14), 0 2px 6px rgba(15,23,42,.08); display:flex; flex-direction:column; overflow:hidden; transform:scale(0); transform-origin:bottom right; transition:transform .25s cubic-bezier(.34,1.56,.64,1), opacity .2s; opacity:0; pointer-events:none; }",
    "#st-window.open { transform:scale(1); opacity:1; pointer-events:all; }",
    "#st-header { padding:14px 16px; display:flex; align-items:center; gap:10px; color:#fff; }",
    "#st-header .st-avatar { width:36px; height:36px; border-radius:50%; background:rgba(255,255,255,.25); display:flex; align-items:center; justify-content:center; font-size:18px; flex-shrink:0; }",
    "#st-header .st-title { flex:1; font-weight:600; font-size:15px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }",
    "#st-header .st-status { font-size:11px; opacity:.8; }",
    "#st-header .st-close { background:none; border:none; color:#fff; cursor:pointer; padding:4px; border-radius:4px; opacity:.8; font-size:18px; line-height:1; }",
    "#st-header .st-close:hover { opacity:1; background:rgba(255,255,255,.15); }",
    "#st-info-form { padding:20px; display:flex; flex-direction:column; gap:12px; }",
    "#st-info-form h3 { margin:0 0 4px; font-size:15px; color:#1e293b; }",
    "#st-info-form p { margin:0; font-size:13px; color:#64748b; }",
    "#st-info-form input { padding:10px 12px; border:1px solid #e2e8f0; border-radius:8px; font-size:14px; outline:none; transition:border-color .2s; }",
    "#st-info-form input:focus { border-color:var(--st-color); }",
    "#st-info-form button { padding:11px; border:none; border-radius:8px; color:#fff; font-size:14px; font-weight:600; cursor:pointer; }",
    "#st-messages { flex:1; min-height:0; overflow-y:auto; -webkit-overflow-scrolling:touch; overscroll-behavior:contain; padding:14px; display:flex; flex-direction:column; gap:10px; }",
    "#st-messages::-webkit-scrollbar { width:4px; }",
    "#st-messages::-webkit-scrollbar-thumb { background:#e2e8f0; border-radius:2px; }",
    "#st-scroll-btn { display:none; position:absolute; bottom:70px; left:50%; transform:translateX(-50%); background:#1e293b; color:#fff; border:none; border-radius:20px; padding:6px 14px; font-size:12px; font-weight:600; cursor:pointer; z-index:5; box-shadow:0 2px 10px rgba(0,0,0,.2); gap:5px; align-items:center; }",
    "#st-scroll-btn.show { display:flex; }",
    "#st-scroll-badge { background:#ef4444; color:#fff; border-radius:10px; padding:1px 6px; font-size:11px; font-weight:700; }",
    ".st-msg { max-width:82%; display:flex; flex-direction:column; gap:3px; }",
    ".st-msg.visitor { align-self:flex-end; align-items:flex-end; }",
    ".st-msg.agent, .st-msg.bot, .st-msg.system { align-self:flex-start; align-items:flex-start; }",
    ".st-msg .st-bubble { padding:9px 13px; border-radius:14px; font-size:13.5px; line-height:1.5; word-break:break-word; }",
    ".st-msg.visitor .st-bubble { color:#fff; border-bottom-right-radius:4px; }",
    ".st-msg.agent .st-bubble, .st-msg.bot .st-bubble { background:#f1f5f9; color:#1e293b; border-bottom-left-radius:4px; }",
    ".st-msg.system .st-bubble { background:#fef9c3; color:#854d0e; font-size:12px; border-radius:8px; }",
    ".st-msg .st-name { font-size:11px; color:#94a3b8; padding:0 4px; }",
    ".st-msg .st-time { font-size:10px; color:#cbd5e1; padding:0 4px; }",
    ".st-msg .st-file { display:flex; align-items:center; gap:8px; padding:8px 12px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; text-decoration:none; color:#1e293b; font-size:13px; }",
    ".st-msg img.st-img { max-width:200px; border-radius:10px; cursor:pointer; }",
    ".st-bot-options { display:flex; flex-direction:column; gap:6px; padding:4px 14px 8px; }",
    ".st-bot-btn { padding:8px 14px; border:1px solid var(--st-color); border-radius:10px; background:#fff; color:var(--st-color); font-size:13px; cursor:pointer; text-align:left; transition:all .15s; }",
    ".st-bot-btn:hover { background:var(--st-color); color:#fff; }",
    "#st-typing { font-size:12px; color:#94a3b8; padding:0 14px 6px; height:20px; }",
    "#st-rating-form { padding:14px; border-top:1px solid #f1f5f9; display:none; flex-direction:column; gap:8px; }",
    "#st-rating-form p { font-size:13px; color:#1e293b; margin:0; font-weight:500; }",
    ".st-stars { display:flex; gap:4px; }",
    ".st-star { font-size:22px; cursor:pointer; opacity:.4; transition:opacity .15s; }",
    ".st-star.active { opacity:1; }",
    "#st-rating-comment { padding:8px; border:1px solid #e2e8f0; border-radius:8px; font-size:12px; resize:none; outline:none; width:100%; }",
    "#st-rating-submit { padding:8px 16px; border:none; border-radius:8px; color:#fff; font-size:13px; font-weight:600; cursor:pointer; }",
    // DEAD: #st-offline-form/#st-wait-mode rules below style the disabled
    // "leave a message / wait for agent" UI — never shown, kept for now.
    "#st-offline-form { padding:20px; display:flex; flex-direction:column; gap:12px; }",
    "#st-offline-form h3 { margin:0; font-size:15px; color:#1e293b; }",
    "#st-offline-form p { margin:0; font-size:13px; color:#64748b; }",
    "#st-offline-form input, #st-offline-form textarea { padding:10px 12px; border:1px solid #e2e8f0; border-radius:8px; font-size:14px; outline:none; }",
    "#st-wait-mode { padding:20px; text-align:center; display:flex; flex-direction:column; align-items:center; gap:16px; }",
    ".st-read-status { font-size:10px; color:#cbd5e1; text-align:right; padding:0 4px; }",
    "#st-input-area { padding:10px 12px; border-top:1px solid #f1f5f9; display:flex; align-items:flex-end; gap:8px; }",
    "#st-input { flex:1; resize:none; border:1px solid #e2e8f0; border-radius:10px; padding:9px 12px; font-size:13.5px; outline:none; max-height:120px; line-height:1.4; transition:border-color .2s; }",
    "#st-input:focus { border-color:var(--st-color); }",
    ".st-action-btn { width:34px; height:34px; border:none; border-radius:8px; cursor:pointer; display:flex; align-items:center; justify-content:center; background:#f1f5f9; color:#64748b; font-size:16px; flex-shrink:0; transition:background .15s; position:relative; }",
    ".st-action-btn:hover { background:#e2e8f0; }",
    "#st-send { border:none; border-radius:10px; padding:0 14px; height:34px; color:#fff; font-weight:600; cursor:pointer; font-size:13px; flex-shrink:0; }",
    "#st-send:disabled { opacity:.4; cursor:default; }",
    ".st-file-input { display:none; }",
    "#st-emoji-picker { position:absolute; bottom:42px; right:0; background:#fff; border:1px solid #e2e8f0; border-radius:12px; box-shadow:0 4px 20px rgba(0,0,0,.12); padding:10px; display:none; z-index:10; width:220px; }",
    "#st-emoji-picker.open { display:block; }",
    "#st-emoji-grid { display:grid; grid-template-columns:repeat(6,1fr); gap:4px; }",
    ".st-emoji-btn { background:none; border:none; cursor:pointer; font-size:18px; padding:4px; border-radius:6px; text-align:center; }",
    ".st-emoji-btn:hover { background:#f1f5f9; }",
    "#st-resize { position:absolute; left:0; top:0; bottom:0; width:8px; cursor:ew-resize; z-index:6; }",
    "#st-resize:hover { background:rgba(0,0,0,.06); }",
    "#st-resize::after { content:''; position:absolute; left:2px; top:50%; transform:translateY(-50%); width:2px; height:28px; background:#cbd5e1; border-radius:2px; opacity:0; transition:opacity .15s; }",
    "#st-window:hover #st-resize::after { opacity:1; }",
    "#st-bubbles { position:fixed; bottom:94px; right:24px; z-index:999997; display:flex; flex-direction:column; gap:10px; align-items:flex-end; max-width:300px; }",
    ".st-bubble-pop { display:flex; align-items:flex-start; gap:10px; background:#fff; color:#1e293b; padding:12px 16px; border-radius:16px 16px 4px 16px; box-shadow:0 8px 28px rgba(15,23,42,.14), 0 2px 6px rgba(15,23,42,.08); font-size:13.5px; line-height:1.45; cursor:pointer; position:relative; animation:st-pop .32s cubic-bezier(.22,1,.36,1); transition:transform .15s ease, box-shadow .15s ease; border:1px solid rgba(15,23,42,.06); }",
    ".st-bubble-pop:hover { transform:translateY(-2px); box-shadow:0 12px 32px rgba(15,23,42,.18), 0 3px 8px rgba(15,23,42,.1); }",
    ".st-bubble-pop-avatar { width:30px; height:30px; border-radius:50%; flex-shrink:0; display:flex; align-items:center; justify-content:center; font-size:13px; font-weight:700; color:#fff; background:#10b981; }",
    ".st-bubble-pop-body { flex:1; min-width:0; }",
    ".st-bubble-pop-name { font-size:11.5px; font-weight:700; color:#64748b; margin-bottom:2px; text-transform:uppercase; letter-spacing:.02em; }",
    ".st-bubble-pop-text { word-break:break-word; }",
    "#st-form-wizard { display:none; flex-direction:column; flex:1; min-height:0; overflow:hidden; }",
    "#st-fw-header { padding:12px 16px; border-bottom:1px solid #f1f5f9; flex-shrink:0; }",
    "#st-fw-desc { font-size:12px; color:#64748b; margin-bottom:8px; line-height:1.4; }",
    "#st-fw-track { background:#e2e8f0; height:4px; border-radius:2px; overflow:hidden; }",
    "#st-fw-bar { height:100%; border-radius:2px; width:0%; transition:width .35s; }",
    "#st-fw-prog { font-size:11px; color:#94a3b8; margin-top:4px; text-align:right; }",
    "#st-fw-body { flex:1; overflow-y:auto; -webkit-overflow-scrolling:touch; padding:16px; display:flex; flex-direction:column; gap:10px; }",
    ".fw-label { font-size:14px; font-weight:600; color:#1e293b; line-height:1.4; }",
    ".fw-label .fw-req { color:#ef4444; margin-left:2px; }",
    ".fw-input { width:100%; padding:10px 12px; border:1.5px solid #e2e8f0; border-radius:8px; font-size:13.5px; outline:none; font-family:inherit; transition:border-color .2s; }",
    ".fw-input:focus { border-color:var(--st-color); }",
    ".fw-textarea { resize:none; min-height:80px; }",
    ".fw-opt-btn { display:block; width:100%; padding:10px 14px; border:1.5px solid #e2e8f0; border-radius:10px; background:#fff; text-align:left; font-size:13px; cursor:pointer; transition:all .15s; font-family:inherit; }",
    ".fw-opt-btn:hover { border-color:var(--st-color); background:#f8f9ff; }",
    ".fw-opt-btn.fw-selected { background:var(--st-color); color:#fff; border-color:var(--st-color); }",
    ".fw-opt-btn:disabled { opacity:.7; cursor:default; }",
    "#st-fw-foot { padding:10px 16px; border-top:1px solid #f1f5f9; flex-shrink:0; }",
    ".fw-next-btn { width:100%; padding:11px; border:none; border-radius:9px; color:#fff; font-size:14px; font-weight:600; cursor:pointer; font-family:inherit; transition:opacity .15s; }",
    ".fw-next-btn:hover { opacity:.88; }",
    ".fw-stars { display:flex; gap:8px; }",
    ".fw-star { font-size:30px; cursor:pointer; opacity:.25; transition:opacity .15s; user-select:none; }",
    ".fw-star.fw-lit { opacity:1; }",
    ".fw-reply-hint { background:#f0fdf4; color:#15803d; padding:9px 13px; border-radius:9px; font-size:12.5px; border:1px solid #bbf7d0; }",
    ".fw-success { text-align:center; padding:24px 16px; }",
    ".fw-success .fw-tick { font-size:48px; margin-bottom:12px; }",
    ".fw-success p { font-size:13.5px; color:#64748b; margin-top:6px; }",
    ".st-bubble-pop .st-bubble-x { position:absolute; top:-8px; right:-8px; width:21px; height:21px; border-radius:50%; background:#64748b; color:#fff; border:2px solid #fff; font-size:10.5px; cursor:pointer; display:flex; align-items:center; justify-content:center; line-height:1; box-shadow:0 2px 6px rgba(0,0,0,.18); transition:background .15s ease; }",
    ".st-bubble-pop .st-bubble-x:hover { background:#475569; }",
    "@keyframes st-pop { from { opacity:0; transform:translateY(14px) scale(.9); } to { opacity:1; transform:none; } }",
    "#st-cookie-bar { display:flex; flex-direction:column; gap:6px; padding:8px 12px; background:#f8fafc; border-top:1px solid #e2e8f0; font-size:11px; color:#64748b; line-height:1.4; }",
    "#st-cookie-bar.st-corner { position:fixed; bottom:24px; left:24px; z-index:999998; width:340px; max-width:calc(100vw - 48px); border:1px solid #e2e8f0; border-radius:12px; box-shadow:0 8px 30px rgba(0,0,0,.16); padding:12px 14px; }",
    "#st-cookie-main { display:flex; align-items:center; gap:8px; }",
    "#st-cookie-bar #st-cookie-text { flex:1; }",
    "#st-cookie-bar #st-cookie-close { background:none; border:none; color:#94a3b8; cursor:pointer; font-size:13px; line-height:1; padding:2px 4px; border-radius:4px; flex-shrink:0; }",
    "#st-cookie-bar #st-cookie-close:hover { color:#475569; background:#e2e8f0; }",
    "#st-cookie-links { display:flex; flex-wrap:wrap; gap:8px; }",
    "#st-cookie-links a { color:#2563eb; text-decoration:underline; }",
    "#st-cookie-actions { display:flex; flex-wrap:wrap; gap:6px; }",
    ".st-cookie-btn { border:1px solid #cbd5e1; background:#fff; color:#475569; border-radius:7px; padding:5px 10px; font-size:11px; font-weight:600; cursor:pointer; font-family:inherit; }",
    ".st-cookie-btn:hover { background:#f1f5f9; }",
    ".st-cookie-btn.primary { background:var(--st-color); border-color:var(--st-color); color:#fff; }",
    ".st-cookie-btn.primary:hover { opacity:.9; }",
    ".st-cookie-btn.link { background:none; border:none; text-decoration:underline; color:#94a3b8; padding:5px 2px; }",
    "#st-cookie-details { display:none; flex-direction:column; gap:8px; padding-top:8px; border-top:1px solid #e2e8f0; max-height:200px; overflow-y:auto; }",
    "#st-cookie-details.open { display:flex; }",
    ".st-cookie-cat { display:flex; flex-direction:column; gap:3px; }",
    ".st-cookie-cat-head { display:flex; align-items:center; justify-content:space-between; gap:8px; }",
    ".st-cookie-cat-head .st-cookie-cat-name { font-weight:700; color:#334155; font-size:11.5px; }",
    ".st-cookie-cat-head .st-cookie-always { font-size:10px; color:#16a34a; font-weight:600; }",
    ".st-cookie-cat-desc { color:#94a3b8; }",
    ".st-cookie-switch { position:relative; width:34px; height:18px; flex-shrink:0; }",
    ".st-cookie-switch input { opacity:0; width:0; height:0; }",
    ".st-cookie-switch .sl { position:absolute; inset:0; background:#cbd5e1; border-radius:18px; transition:.2s; cursor:pointer; }",
    ".st-cookie-switch .sl:before { content:''; position:absolute; height:14px; width:14px; left:2px; bottom:2px; background:#fff; border-radius:50%; transition:.2s; }",
    ".st-cookie-switch input:checked + .sl { background:var(--st-color); }",
    ".st-cookie-switch input:checked + .sl:before { transform:translateX(16px); }",
    ".st-cookie-switch input:disabled + .sl { opacity:.55; cursor:default; }",
    ".st-cookie-item { display:flex; justify-content:space-between; align-items:baseline; gap:8px; padding-left:6px; }",
    ".st-cookie-item .st-cookie-item-name { font-weight:600; color:#475569; }",
    ".st-cookie-item .st-cookie-item-meta { color:#94a3b8; }",
    ".st-cookie-item .st-cookie-item-badge { font-size:10px; padding:1px 6px; border-radius:8px; flex-shrink:0; white-space:nowrap; }",
    ".st-cookie-item .st-cookie-item-badge.mandatory { background:#fee2e2; color:#b91c1c; }",
    ".st-cookie-item .st-cookie-item-badge.optional { background:#e0f2fe; color:#0369a1; }",
    "#st-agreement-modal { position:fixed; inset:0; z-index:1000000; background:rgba(15,23,42,.45); display:flex; align-items:center; justify-content:center; padding:16px; }",
    "#st-agreement-box { background:#fff; border-radius:14px; box-shadow:0 20px 60px rgba(0,0,0,.28); width:100%; max-width:420px; max-height:80vh; display:flex; flex-direction:column; overflow:hidden; }",
    "#st-agreement-header { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:14px 16px; border-bottom:1px solid #e2e8f0; }",
    "#st-agreement-title { font-size:14px; font-weight:700; color:#1e293b; }",
    "#st-agreement-close { background:none; border:none; color:#94a3b8; cursor:pointer; font-size:14px; padding:2px 6px; border-radius:5px; }",
    "#st-agreement-close:hover { background:#f1f5f9; color:#475569; }",
    "#st-agreement-body { padding:14px 16px; font-size:13px; color:#334155; line-height:1.55; overflow-y:auto; white-space:pre-wrap; }",
    "#st-agreement-note { padding:0 16px 10px; font-size:12px; color:#dc2626; }",
    "#st-agreement-actions { display:flex; gap:8px; padding:12px 16px; border-top:1px solid #e2e8f0; }",
    "#st-agreement-actions button { flex:1; padding:9px; border-radius:8px; font-size:13px; font-weight:600; cursor:pointer; border:1px solid #e2e8f0; background:#fff; color:#475569; font-family:inherit; }",
    "#st-agreement-decline:hover { background:#f8fafc; }",
    "#st-agreement-accept { background:var(--st-color); border-color:var(--st-color); color:#fff; }",
    "#st-agreement-accept:hover { opacity:.9; }",
    "@media (max-width: 480px) { #st-btn { bottom:16px; right:16px; } #st-wrapper.st-chat-open #st-btn { display:none; } #st-window { width:100vw !important; height:100vh !important; height:100dvh !important; right:0 !important; left:0 !important; bottom:0 !important; top:0 !important; border-radius:0 !important; } #st-resize { display:none; } #st-bubbles { bottom:80px; right:16px; left:16px; max-width:none; align-items:flex-end; } }",
    // Size tiers (mini/medium/full) — gated to >480px so the always-on mobile
    // full-bleed rule above stays authoritative on phones regardless of tier.
    // width/height use clamp(min, vw/vh share, max) so each tier scales up on
    // its own as the viewport grows, rather than staying frozen at a
    // phone-appropriate pixel size on a tablet/desktop screen; the two
    // breakpoints below additionally step every tier up a notch on tablet and
    // desktop viewports for a more pronounced "auto" scale-up.
    "@media (min-width: 481px) { #st-window.st-size-mini { width:clamp(320px, 26vw, 400px) !important; height:clamp(480px, 58vh, 580px) !important; } #st-window.st-size-medium { width:clamp(380px, 34vw, 480px) !important; height:clamp(540px, 68vh, 700px) !important; } #st-window.st-size-full { width:100vw !important; height:100vh !important; height:100dvh !important; right:0 !important; left:0 !important; bottom:0 !important; top:0 !important; border-radius:0 !important; } }",
    "@media (min-width: 768px) { #st-window.st-size-mini { width:clamp(340px, 24vw, 420px) !important; height:clamp(500px, 60vh, 600px) !important; } #st-window.st-size-medium { width:clamp(400px, 32vw, 500px) !important; height:clamp(560px, 70vh, 720px) !important; } }",
    "@media (min-width: 1024px) { #st-window.st-size-mini { width:clamp(360px, 22vw, 440px) !important; height:clamp(520px, 60vh, 620px) !important; } #st-window.st-size-medium { width:clamp(420px, 28vw, 520px) !important; height:clamp(600px, 68vh, 760px) !important; } }",
    "#st-tabs { display:none; gap:4px; margin:8px 12px 2px; padding:4px; background:#f1f5f9; border-radius:999px; flex-shrink:0; }",
    "#st-tabs.show { display:flex; }",
    ".st-tab { position:relative; flex:1; display:flex; align-items:center; justify-content:center; gap:5px; padding:7px 4px; border:none; background:none; cursor:pointer; font-size:12.5px; font-weight:600; color:#64748b; border-radius:999px; transition:background .18s ease, color .18s ease; font-family:inherit; white-space:nowrap; }",
    ".st-tab.active { background:var(--st-color); color:#fff; box-shadow:0 2px 8px rgba(15,23,42,.18); }",
    ".st-tab-badge { position:absolute; top:1px; right:6px; min-width:15px; height:15px; padding:0 3px; border-radius:999px; background:#ef4444; color:#fff; font-size:9.5px; font-weight:700; line-height:15px; text-align:center; border:1.5px solid #fff; box-sizing:border-box; }",
    ".st-tab.active .st-tab-badge { border-color:var(--st-color); }",
    ".st-tab-badge.hidden { display:none; }",
    ".st-tab-dot { position:absolute; top:4px; right:10px; width:8px; height:8px; border-radius:50%; background:#ef4444; border:1.5px solid #fff; box-sizing:border-box; }",
    ".st-tab.active .st-tab-dot { border-color:var(--st-color); }",
    ".st-tab-dot.hidden { display:none; }",
    "#st-help-area { display:none; flex-direction:column; flex:1; min-height:0; overflow:hidden; }",
    "#st-help-search-wrap { padding:12px 14px 6px; flex-shrink:0; }",
    "#st-help-search-wrap input { width:100%; padding:9px 12px; border:1px solid #e2e8f0; border-radius:8px; font-size:13.5px; outline:none; transition:border-color .2s; }",
    "#st-help-search-wrap input:focus { border-color:var(--st-color); }",
    "#st-help-content { flex:1; overflow-y:auto; -webkit-overflow-scrolling:touch; padding:6px 14px 14px; }",
    ".st-help-cat { display:flex; align-items:center; gap:10px; padding:11px 12px; border-radius:10px; cursor:pointer; transition:background .15s; }",
    ".st-help-cat:hover { background:#f8fafc; }",
    ".st-help-cat .st-help-cat-icon { font-size:20px; }",
    ".st-help-cat .st-help-cat-name { flex:1; font-size:13.5px; font-weight:600; color:#1e293b; }",
    ".st-help-cat .st-help-cat-count { font-size:11px; color:#94a3b8; }",
    ".st-help-art { display:block; padding:11px 12px; border-radius:10px; cursor:pointer; font-size:13.5px; color:#1e293b; transition:background .15s; }",
    ".st-help-art:hover { background:#f8fafc; }",
    "#st-help-back { display:flex; align-items:center; gap:6px; padding:4px 2px 12px; cursor:pointer; font-size:12.5px; font-weight:600; color:#64748b; }",
    "#st-help-back:hover { color:#1e293b; }",
    ".st-help-article-title { font-size:17px; font-weight:800; color:#0f172a; margin-bottom:12px; padding:0 2px 10px; border-bottom:1px solid #e2e8f0; }",
    ".st-help-toc { display:flex; flex-direction:column; gap:6px; padding:12px 14px; margin:0 2px 16px; border-radius:10px; background:#f8fafc; border:1px solid #eef2f7; }",
    ".st-help-toc-title { font-size:10.5px; font-weight:700; color:#94a3b8; text-transform:uppercase; letter-spacing:.06em; margin-bottom:2px; }",
    ".st-help-toc-link { font-size:12.5px; font-weight:700; color:var(--st-color); text-decoration:none; cursor:pointer; }",
    ".st-help-toc-link:hover { text-decoration:underline; }",
    ".st-help-toc-h2 { padding-left:12px; font-weight:600; }",
    ".st-help-toc-h3 { padding-left:24px; font-weight:600; }",
    ".st-help-article-body { font-size:13.5px; line-height:1.7; color:#334155; padding:0 2px; }",
    ".st-help-article-body h1, .st-help-article-body h2, .st-help-article-body h3 { color:#0f172a; scroll-margin-top:8px; transition:background-color .3s ease; }",
    ".st-help-article-body h1 { font-size:19px; font-weight:800; margin:22px 0 10px; padding-bottom:8px; border-bottom:2px solid var(--st-color); }",
    ".st-help-article-body h2 { font-size:15.5px; font-weight:700; margin:18px 0 8px; padding-left:10px; border-left:3px solid var(--st-color); }",
    ".st-help-article-body h3 { font-size:12.5px; font-weight:700; margin:14px 0 6px; color:var(--st-color); text-transform:uppercase; letter-spacing:.04em; }",
    ".st-help-heading-flash { background-color:#fef9c3 !important; }",
    ".st-help-empty { font-size:13px; color:#94a3b8; text-align:center; padding:30px 10px; }",
    "#st-home-area { display:none; flex-direction:column; flex:1; min-height:0; overflow-y:auto; -webkit-overflow-scrolling:touch; padding:16px 16px 14px; gap:14px; }",
    "#st-home-greeting-title { font-size:18px; font-weight:800; color:#0f172a; }",
    "#st-home-greeting-subtitle { font-size:13px; color:#64748b; margin-top:3px; }",
    "#st-home-identity { display:flex; flex-direction:column; gap:8px; background:#f8fafc; border:1px solid #eef2f7; border-radius:12px; padding:12px; }",
    "#st-home-identity input { padding:9px 11px; border:1px solid #e2e8f0; border-radius:8px; font-size:13px; outline:none; transition:border-color .2s; font-family:inherit; }",
    "#st-home-identity input:focus { border-color:var(--st-color); }",
    "#st-home-save-btn { padding:9px; border:none; border-radius:8px; background:var(--st-color); color:#fff; font-size:13px; font-weight:600; cursor:pointer; font-family:inherit; }",
    "#st-home-save-btn:hover { opacity:.92; }",
    "#st-home-notifications { display:none; flex-direction:column; }",
    "#st-home-notifications.show { display:flex; }",
    "#st-home-notifications-title { font-size:11.5px; font-weight:700; color:#94a3b8; text-transform:uppercase; letter-spacing:.05em; margin-bottom:6px; }",
    "#st-home-notifications-list { display:flex; flex-direction:column; gap:6px; }",
    "#st-home-news { display:none; flex-direction:column; }",
    "#st-home-news.show { display:flex; }",
    "#st-home-news-title { font-size:11.5px; font-weight:700; color:#94a3b8; text-transform:uppercase; letter-spacing:.05em; margin-bottom:6px; }",
    "#st-home-news-list { display:flex; flex-direction:column; gap:6px; }",
    ".st-home-ann-item { display:flex; gap:9px; padding:11px 12px; border-radius:10px; background:#fff; border:1px solid #eef2f7; }",
    ".st-home-ann-item .st-home-ann-icon { font-size:17px; flex-shrink:0; line-height:1.3; }",
    ".st-home-ann-item .st-home-ann-body { flex:1; min-width:0; }",
    ".st-home-ann-item .st-home-ann-title { font-size:13px; font-weight:700; color:#1e293b; }",
    ".st-home-ann-item .st-home-ann-text { font-size:12px; color:#64748b; margin-top:2px; line-height:1.45; }",
    "#st-home-articles.hidden { display:none; }",
    "#st-home-articles-title { font-size:11.5px; font-weight:700; color:#94a3b8; text-transform:uppercase; letter-spacing:.05em; margin-bottom:6px; }",
    "#st-home-articles-list { display:flex; flex-direction:column; gap:4px; }",
    ".st-home-article-item { display:flex; align-items:center; gap:8px; padding:10px 11px; border-radius:10px; cursor:pointer; font-size:13px; font-weight:600; color:#1e293b; background:#fff; border:1px solid #eef2f7; transition:background .15s; }",
    ".st-home-article-item:hover { background:#f8fafc; }",
    ".st-home-article-item .st-home-article-icon { font-size:14px; flex-shrink:0; }",
    "#st-home-chat-btn { display:flex; align-items:center; justify-content:center; gap:6px; padding:13px; border:none; border-radius:12px; background:var(--st-color); color:#fff; font-size:14px; font-weight:700; cursor:pointer; font-family:inherit; }",
    "#st-home-chat-btn:hover { opacity:.92; }",
    ".st-feedback-wrap { display:flex; flex-direction:column; align-items:center; gap:8px; margin:18px 2px 4px; padding:14px; border-radius:10px; background:#f8fafc; border:1px solid #eef2f7; }",
    ".st-feedback-prompt { font-size:12.5px; font-weight:600; color:#475569; }",
    ".st-feedback-buttons { display:flex; gap:8px; }",
    ".st-feedback-btn { padding:6px 14px; border:1px solid #e2e8f0; border-radius:20px; background:#fff; font-size:12.5px; font-weight:600; cursor:pointer; color:#334155; transition:all .15s; font-family:inherit; }",
    ".st-feedback-btn:hover { background:#f1f5f9; }",
    ".st-feedback-btn.active { background:var(--st-color); color:#fff; border-color:var(--st-color); }",
    ".st-feedback-thanks { font-size:12px; color:#16a34a; font-weight:600; }",
  ].join("\n");
  document.head.appendChild(style);

  // Per-template skin overrides, appended after the structural stylesheet
  // above so a template's CSS always wins on selector ties without needing
  // !important. Empty until /api/config resolves (or the WS push below
  // updates it live), in which case the widget just keeps its built-in look.
  var templateSkinStyle = document.createElement("style");
  templateSkinStyle.id = "st-template-skin";
  document.head.appendChild(templateSkinStyle);

  function applyTemplateSkin(css) {
    cfg.template_widget_css = css || "";
    templateSkinStyle.textContent = cfg.template_widget_css;
  }

  // A template's JS (widget_js) runs as a real <script> element -- full
  // page-context access, not a sandboxed subset, same trust boundary as the
  // widget's own code (see InstalledTemplate's docstring in database.py).
  // Browsers don't re-run a <script> tag just because its textContent
  // changes, so re-applying (e.g. after switching templates via the admin's
  // WS push) removes the old element and inserts a fresh one to force
  // re-execution. This means a template author's script should be
  // idempotent/defensive about re-running rather than assuming it only ever
  // fires once per page load.
  function applyTemplateScript(js) {
    cfg.template_widget_js = js || "";
    var existing = document.getElementById("st-template-script");
    if (existing) existing.remove();
    if (!cfg.template_widget_js) return;
    var scriptEl = document.createElement("script");
    scriptEl.id = "st-template-script";
    scriptEl.textContent = cfg.template_widget_js;
    document.body.appendChild(scriptEl);
  }

  // ── DOM ───────────────────────────────────────────────────────────────────
  var wrapper = document.createElement("div");
  wrapper.id = "st-wrapper";
  document.body.appendChild(wrapper);

  var EMOJIS = ["😀","😊","😂","❤️","👍","👎","😮","😢","😡","🙏","👋","✅","❌","⚠️","🔥","💯","🎉","💬","📎","🔗","📷","📄","✏️","🔍"];

  wrapper.innerHTML = [
    '<button id="st-btn" aria-label="Destek Sohbeti">',
    '  <span id="st-badge" class="hidden">0</span>',
    '  <svg width="26" height="26" fill="none" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" fill="#fff"/></svg>',
    '</button>',
    '<div id="st-window" role="dialog" aria-label="Destek Sohbeti">',
    '  <div id="st-header">',
    '    <div class="st-avatar">💬</div>',
    '    <div style="flex:1;min-width:0"><div class="st-title">Support</div><div class="st-status">Loading...</div></div>',
    '    <button class="st-close" aria-label="Close">✕</button>',
    '  </div>',
    '  <div id="st-tabs">',
    '    <button class="st-tab active" id="st-tab-home" data-tab="home">🏠 <span>Home</span><span class="st-tab-dot hidden" id="st-tab-home-dot"></span></button>',
    '    <button class="st-tab" id="st-tab-chat" data-tab="chat">💬 <span>Chat</span><span class="st-tab-badge hidden" id="st-tab-chat-badge">0</span></button>',
    '    <button class="st-tab" id="st-tab-help" data-tab="help">📚 <span>Help</span></button>',
    '  </div>',
    '  <div id="st-body" style="position:relative;flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden">',
    '    <div id="st-home-area">',
    '      <div id="st-home-greeting">',
    '        <div id="st-home-greeting-title">Hello! 👋</div>',
    '        <div id="st-home-greeting-subtitle">How can we help you today?</div>',
    '      </div>',
    '      <div id="st-home-identity">',
    '        <input id="st-home-name" type="text" placeholder="Your name" maxlength="64" />',
    '        <input id="st-home-email" type="email" placeholder="Email (optional)" maxlength="128" />',
    '        <button id="st-home-save-btn">Save</button>',
    '      </div>',
    '      <div id="st-home-notifications">',
    '        <div id="st-home-notifications-title">Notifications</div>',
    '        <div id="st-home-notifications-list"></div>',
    '      </div>',
    '      <div id="st-home-news">',
    '        <div id="st-home-news-title">News</div>',
    '        <div id="st-home-news-list"></div>',
    '      </div>',
    '      <div id="st-home-articles">',
    '        <div id="st-home-articles-title">Latest Articles</div>',
    '        <div id="st-home-articles-list"></div>',
    '      </div>',
    '      <button id="st-home-chat-btn">💬 Start Support Chat</button>',
    '    </div>',
    // DEAD: st-offline-form/st-wait-mode markup below is never shown — the
    // trigger that used to display it (agents_online === false) was removed.
    // Left in the DOM (display:none) rather than deleted in case this gets
    // reactivated later.
    '    <div id="st-offline-form" style="display:none">',
    '      <h3>📬 Leave a Message</h3>',
    '      <p>Our agents are currently offline. Leave a message and we\'ll get back to you by email.</p>',
    '      <input id="st-ol-name" type="text" placeholder="Your name">',
    '      <input id="st-ol-email" type="email" placeholder="E-posta adresiniz">',
    '      <textarea id="st-ol-msg" rows="4" placeholder="Your message..."></textarea>',
    '      <button id="st-ol-submit" style="padding:11px;border:none;border-radius:8px;color:#fff;font-size:14px;font-weight:600;cursor:pointer">Gönder</button>',
    '      <button id="st-ol-wait" style="padding:8px;border:1px solid #e2e8f0;border-radius:8px;background:#fff;font-size:13px;cursor:pointer;color:#64748b">Temsilci bekle</button>',
    '    </div>',
    '    <div id="st-wait-mode" style="display:none">',
    '      <div style="font-size:40px">⏳</div>',
    '      <div style="font-size:14px;font-weight:600;color:#1e293b">Temsilci bekleniyor...</div>',
    '      <div style="font-size:13px;color:#64748b">You\'ll be connected automatically once an agent is online.</div>',
    '      <button id="st-cancel-wait" style="padding:8px 16px;border:1px solid #e2e8f0;border-radius:8px;background:#fff;font-size:13px;cursor:pointer;color:#64748b">İptal</button>',
    '    </div>',
    '    <div id="st-info-form" style="display:none">',
    '      <h3>Hello! 👋</h3>',
    '      <p>Enter your details to start chatting.</p>',
    '      <input id="st-name-input" type="text" placeholder="Your name" maxlength="64" />',
    '      <input id="st-email-input" type="email" placeholder="Email (optional)" maxlength="128" />',
    '      <button id="st-start-btn">Start Chat</button>',
    '      <button id="st-forget-btn" type="button" style="background:none;border:none;color:#94a3b8;font-size:11px;cursor:pointer;margin-top:6px;padding:2px 0;text-decoration:underline">🗑 Clear my data</button>',
    '    </div>',
    '    <div id="st-chat-area" style="display:none; flex-direction:column; flex:1; min-height:0; overflow:hidden; position:relative;">',
    '      <button id="st-scroll-btn"><span>↓ Yeni mesaj</span><span id="st-scroll-badge" class="hidden">0</span></button>',
    '      <div id="st-messages"></div>',
    '      <div id="st-typing"></div>',
    '      <div id="st-rating-form">',
    '        <p>Rate this conversation</p>',
    '        <div class="st-stars" id="st-stars">',
    '          <span class="st-star" data-score="1">⭐</span>',
    '          <span class="st-star" data-score="2">⭐</span>',
    '          <span class="st-star" data-score="3">⭐</span>',
    '          <span class="st-star" data-score="4">⭐</span>',
    '          <span class="st-star" data-score="5">⭐</span>',
    '        </div>',
    '        <textarea id="st-rating-comment" rows="2" placeholder="Your comment (optional)"></textarea>',
    '        <button id="st-rating-submit">Gönder</button>',
    '      </div>',
    '      <div id="st-input-area">',
    '        <textarea id="st-input" rows="1" placeholder="Type your message..." maxlength="4000"></textarea>',
    '        <div class="st-action-btn" id="st-emoji-btn" title="Emoji">',
    '          😊',
    '          <div id="st-emoji-picker">',
    '            <div id="st-emoji-grid"></div>',
    '          </div>',
    '        </div>',
    '        <label class="st-action-btn" title="Dosya ekle">',
    '          📎',
    '          <input class="st-file-input" id="st-file-input" type="file" />',
    '        </label>',
    '        <button id="st-send">Gönder</button>',
    '      </div>',
    '    </div>',
    '    <div id="st-help-area">',
    '      <div id="st-help-search-wrap">',
    '        <input id="st-help-search" type="text" placeholder="Search help articles..." />',
    '      </div>',
    '      <div id="st-help-content"></div>',
    '    </div>',
    '  </div>',
    '  <div id="st-cookie-bar" style="display:none">',
    '    <div id="st-cookie-main">',
    '      <span id="st-cookie-text"></span>',
    '      <button id="st-cookie-close" aria-label="Close">✕</button>',
    '    </div>',
    '    <div id="st-cookie-links"></div>',
    '    <div id="st-cookie-details"></div>',
    '    <div id="st-cookie-actions"></div>',
    '  </div>',
    '</div>',
    '<div id="st-agreement-modal" style="display:none">',
    '  <div id="st-agreement-box">',
    '    <div id="st-agreement-header">',
    '      <span id="st-agreement-title"></span>',
    '      <button id="st-agreement-close" aria-label="Close">✕</button>',
    '    </div>',
    '    <div id="st-agreement-body"></div>',
    '    <div id="st-agreement-note" style="display:none"></div>',
    '    <div id="st-agreement-actions">',
    '      <button id="st-agreement-decline">Decline</button>',
    '      <button id="st-agreement-accept">Accept</button>',
    '    </div>',
    '  </div>',
    '</div>',
  ].join("");

  // ── Element refs ──────────────────────────────────────────────────────────
  var btn = document.getElementById("st-btn");
  var badge = document.getElementById("st-badge");
  var win = document.getElementById("st-window");
  var header = document.getElementById("st-header");
  var closeBtn = win.querySelector(".st-close");
  var title = win.querySelector(".st-title");
  var statusEl = win.querySelector(".st-status");
  var infoForm = document.getElementById("st-info-form");
  var chatArea = document.getElementById("st-chat-area");
  var messagesEl = document.getElementById("st-messages");
  var typingEl = document.getElementById("st-typing");
  var inputEl = document.getElementById("st-input");
  var sendBtn = document.getElementById("st-send");
  var fileInput = document.getElementById("st-file-input");
  var nameInput = document.getElementById("st-name-input");
  var emailInput = document.getElementById("st-email-input");
  var startBtn = document.getElementById("st-start-btn");
  var ratingForm = document.getElementById("st-rating-form");
  var ratingComment = document.getElementById("st-rating-comment");
  var ratingSubmit = document.getElementById("st-rating-submit");
  var emojiBtn = document.getElementById("st-emoji-btn");
  var emojiPicker = document.getElementById("st-emoji-picker");
  var emojiGrid = document.getElementById("st-emoji-grid");
  var scrollBtn = document.getElementById("st-scroll-btn");
  var scrollBadge = document.getElementById("st-scroll-badge");
  var agreementModal = document.getElementById("st-agreement-modal");
  var agreementTitle = document.getElementById("st-agreement-title");
  var agreementBody = document.getElementById("st-agreement-body");
  var agreementNote = document.getElementById("st-agreement-note");
  var agreementClose = document.getElementById("st-agreement-close");
  var agreementDecline = document.getElementById("st-agreement-decline");
  var agreementAccept = document.getElementById("st-agreement-accept");
  // DEAD: offlineForm..cancelWaitBtn below back the disabled offline/wait UI.
  var offlineForm = document.getElementById("st-offline-form");
  var waitMode = document.getElementById("st-wait-mode");
  var olNameInput = document.getElementById("st-ol-name");
  var olEmailInput = document.getElementById("st-ol-email");
  var olMsgInput = document.getElementById("st-ol-msg");
  var olSubmitBtn = document.getElementById("st-ol-submit");
  var olWaitBtn = document.getElementById("st-ol-wait");
  var cancelWaitBtn = document.getElementById("st-cancel-wait");
  var cookieBar = document.getElementById("st-cookie-bar");
  var cookieClose = document.getElementById("st-cookie-close");
  var cookieLinksEl = document.getElementById("st-cookie-links");
  var cookieDetailsPanel = document.getElementById("st-cookie-details");
  var cookieActionsEl = document.getElementById("st-cookie-actions");
  var tabBar = document.getElementById("st-tabs");
  var tabHomeBtn = document.getElementById("st-tab-home");
  var tabChatBtn = document.getElementById("st-tab-chat");
  var tabHelpBtn = document.getElementById("st-tab-help");
  var tabHomeDot = document.getElementById("st-tab-home-dot");
  var tabChatBadge = document.getElementById("st-tab-chat-badge");
  var helpArea = document.getElementById("st-help-area");
  var helpContent = document.getElementById("st-help-content");
  var helpSearchInput = document.getElementById("st-help-search");
  var homeArea = document.getElementById("st-home-area");
  var homeGreetingTitle = document.getElementById("st-home-greeting-title");
  var homeGreetingSubtitle = document.getElementById("st-home-greeting-subtitle");
  var homeNameInput = document.getElementById("st-home-name");
  var homeEmailInput = document.getElementById("st-home-email");
  var homeSaveBtn = document.getElementById("st-home-save-btn");
  var homeNotifications = document.getElementById("st-home-notifications");
  var homeNotificationsTitle = document.getElementById("st-home-notifications-title");
  var homeNotificationsList = document.getElementById("st-home-notifications-list");
  var homeNews = document.getElementById("st-home-news");
  var homeNewsTitle = document.getElementById("st-home-news-title");
  var homeNewsList = document.getElementById("st-home-news-list");
  var homeArticles = document.getElementById("st-home-articles");
  var homeArticlesTitle = document.getElementById("st-home-articles-title");
  var homeArticlesList = document.getElementById("st-home-articles-list");
  var homeChatBtn = document.getElementById("st-home-chat-btn");

  // ── Cookie consent (admin-configurable: on/off, notice vs consent mode,
  //    bilingual text, multiple links, categories + per-cookie list) ───────────
  function _esc(s) { return String(s || "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }

  function _isConsentMode() { return cfg.cookie_consent_mode === "consent"; }

  function _optionalCatKeys() {
    return (cfg.cookie_categories || []).filter(function(c){ return !c.is_required; }).map(function(c){ return c.key; });
  }

  function _storedConsent() {
    try { return JSON.parse(localStorage.getItem("st_cookie_consent") || "null"); }
    catch (e) { return null; }
  }

  function _consentNeeded() {
    if (cfg.cookie_notice_enabled === false) return false;
    var ver = cfg.cookie_config_version || "";
    if (!_isConsentMode()) return localStorage.getItem("st_cookie_ack") !== ver;
    var stored = _storedConsent();
    if (!stored || !stored.categories) return true;
    // Re-ask whenever the admin changed the cookie/category config since this
    // consent was given (rename, re-categorize, mandatory flip, add/remove) —
    // a stored "version" fingerprint mismatch means the old choices cannot be trusted.
    if (stored.version !== ver) return true;
    // Also re-ask if a new optional category appeared that the visitor never answered.
    var opt = _optionalCatKeys();
    for (var i = 0; i < opt.length; i++) {
      if (!(opt[i] in stored.categories)) return true;
    }
    return false;
  }

  function _cookiesForCategory(key) {
    return (cfg.cookies || []).filter(function(c){ return (c.category_key || "necessary") === key; });
  }

  function _cookieMeta(c) {
    var bits = [];
    if (c.provider) bits.push(c.provider);
    if (c.duration) bits.push(c.duration);
    if (c.description) bits.push(c.description);
    return bits.length ? '<span class="st-cookie-item-meta"> — ' + _esc(bits.join(" · ")) + '</span>' : "";
  }

  function _renderCookieItem(c) {
    var badgeClass = c.is_mandatory ? "mandatory" : "optional";
    var badgeText = c.is_mandatory ? t("cookie_mandatory") : t("cookie_optional");
    return '<div class="st-cookie-item"><span><span class="st-cookie-item-name">' + _esc(c.name) + '</span>' +
      _cookieMeta(c) + '</span><span class="st-cookie-item-badge ' + badgeClass + '">' + badgeText + '</span></div>';
  }

  function _renderCookieDetails() {
    var cats = cfg.cookie_categories || [];
    var consent = _isConsentMode();
    var stored = _storedConsent();
    var html = "";
    if (cats.length) {
      cats.forEach(function(cat) {
        var items = _cookiesForCategory(cat.key);
        var checked = cat.is_required ? true : (stored && stored.categories && cat.key in stored.categories ? !!stored.categories[cat.key] : false);
        var toggle = consent
          ? '<label class="st-cookie-switch"><input type="checkbox" data-cat-key="' + _esc(cat.key) + '" ' +
            (checked ? "checked " : "") + (cat.is_required ? "disabled " : "") + '><span class="sl"></span></label>'
          : '';
        var always = (consent && cat.is_required) ? '<span class="st-cookie-always">' + t("cookie_always_on") + '</span>' : '';
        html += '<div class="st-cookie-cat">' +
          '<div class="st-cookie-cat-head"><span class="st-cookie-cat-name">' + _esc(cat.name) + '</span>' + always + toggle + '</div>' +
          (cat.description ? '<div class="st-cookie-cat-desc">' + _esc(cat.description) + '</div>' : '') +
          items.map(_renderCookieItem).join("") +
          '</div>';
      });
    } else {
      html = (cfg.cookies || []).map(_renderCookieItem).join("");
    }
    if (consent) {
      html += '<button class="st-cookie-btn primary" id="st-cookie-save" style="align-self:flex-start">' + (cfg.cookie_save_label || t("cookie_save")) + '</button>';
    }
    cookieDetailsPanel.innerHTML = html;
    var saveBtn = document.getElementById("st-cookie-save");
    if (saveBtn) saveBtn.addEventListener("click", function() { _saveConsent(_readSwitches()); });
  }

  function _readSwitches() {
    var choices = {};
    (cfg.cookie_categories || []).forEach(function(cat) {
      if (cat.is_required) { choices[cat.key] = true; return; }
      var inp = cookieDetailsPanel.querySelector('input[data-cat-key="' + cat.key + '"]');
      choices[cat.key] = inp ? inp.checked : false;
    });
    return choices;
  }

  function _allChoices(value) {
    var choices = {};
    (cfg.cookie_categories || []).forEach(function(cat) {
      choices[cat.key] = cat.is_required ? true : value;
    });
    return choices;
  }

  function _saveConsent(choices) {
    var ver = cfg.cookie_config_version || "";
    localStorage.setItem("st_cookie_consent", JSON.stringify({ categories: choices, version: ver, ts: new Date().toISOString() }));
    localStorage.setItem("st_cookie_ack", ver);
    try {
      fetch(SERVER + "/api/cookie-consent", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ visitor_id: VISITOR_ID, choices: choices }),
      }).catch(function(){});
    } catch (e) {}
    cookieBar.style.display = "none";
  }

  function _renderCookieActions() {
    cookieActionsEl.innerHTML = "";
    var consent = _isConsentMode();
    var hasDetails = (cfg.cookie_categories && cfg.cookie_categories.length) || (cfg.cookies && cfg.cookies.length);

    function mkBtn(cls, label, handler) {
      var b = document.createElement("button");
      b.className = "st-cookie-btn " + cls;
      b.type = "button";
      b.textContent = label;
      b.addEventListener("click", handler);
      cookieActionsEl.appendChild(b);
      return b;
    }

    if (hasDetails) {
      mkBtn("link", cfg.cookie_customize_label || (consent ? t("cookie_customize") : t("cookie_details_toggle")), function() {
        cookieDetailsPanel.classList.toggle("open");
      });
    }
    if (consent) {
      mkBtn("", cfg.cookie_reject_label || t("cookie_reject"), function() { _saveConsent(_allChoices(false)); });
      mkBtn("primary", cfg.cookie_accept_label || t("cookie_accept"), function() { _saveConsent(_allChoices(true)); });
    }
  }

  function _renderCookieLinks() {
    var links = cfg.cookie_links || [];
    if (!links.length) { cookieLinksEl.style.display = "none"; return; }
    cookieLinksEl.style.display = "flex";
    cookieLinksEl.innerHTML = links.map(function(l) {
      return '<a href="' + _esc(l.url) + '" target="_blank" rel="noopener">' + _esc(l.label || t("cookie_policy_default_label")) + '</a>';
    }).join("");
  }

  function maybeShowCookieBar() {
    if (!_consentNeeded()) return;
    document.getElementById("st-cookie-text").textContent = cfg.cookie_notice_text || t("cookie_notice");
    _renderCookieLinks();
    _renderCookieDetails();
    _renderCookieActions();
    cookieDetailsPanel.classList.remove("open");
    cookieBar.style.display = "flex";
  }

  // Corner mode: float the bar over the page and show it on load (not tied to
  // the widget being open). Applied once config arrives.
  function applyCookiePlacement() {
    if (cfg.cookie_banner_position === "corner") {
      cookieBar.classList.add("st-corner");
      if (cookieBar.parentNode !== document.body) document.body.appendChild(cookieBar);
      maybeShowCookieBar();
    }
  }

  cookieClose.addEventListener("click", function() {
    // In consent mode, closing without choosing = reject optional (safe default).
    if (_isConsentMode()) { _saveConsent(_allChoices(false)); return; }
    localStorage.setItem("st_cookie_ack", cfg.cookie_config_version || "");
    cookieBar.style.display = "none";
  });

  // Smart scroll tracking
  messagesEl.addEventListener("scroll", function() {
    var gap = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight;
    state.at_bottom = gap < 60;
    if (state.at_bottom) {
      state.new_msg_count = 0;
      scrollBtn.classList.remove("show");
      scrollBadge.classList.add("hidden");
    }
  });

  scrollBtn.addEventListener("click", function() {
    scrollBottom();
    state.new_msg_count = 0;
    scrollBtn.classList.remove("show");
  });

  // Build emoji grid
  emojiGrid.innerHTML = EMOJIS.map(function(e) {
    return '<button class="st-emoji-btn" data-emoji="' + e + '">' + e + '</button>';
  }).join("");

  emojiGrid.addEventListener("click", function(ev) {
    var target = ev.target.closest(".st-emoji-btn");
    if (target) {
      inputEl.value += target.dataset.emoji;
      inputEl.focus();
    }
  });

  emojiBtn.addEventListener("click", function(ev) {
    ev.stopPropagation();
    state.emoji_open = !state.emoji_open;
    emojiPicker.classList.toggle("open", state.emoji_open);
  });

  document.addEventListener("click", function() {
    if (state.emoji_open) {
      state.emoji_open = false;
      emojiPicker.classList.remove("open");
    }
  });

  // ── Rating form ───────────────────────────────────────────────────────────
  var selectedScore = 0;
  var stars = document.querySelectorAll(".st-star");

  stars.forEach(function(star) {
    star.addEventListener("click", function() {
      selectedScore = parseInt(this.dataset.score);
      stars.forEach(function(s) {
        s.classList.toggle("active", parseInt(s.dataset.score) <= selectedScore);
      });
    });
  });

  ratingSubmit.addEventListener("click", function() {
    if (!selectedScore) { return; }
    if (!state.convId) return;
    ratingSubmit.disabled = true;
    fetch(SERVER + "/api/rating/" + state.convId, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ score: selectedScore, comment: ratingComment.value.trim(), visitor_id: VISITOR_ID }),
    }).then(function(r) {
      if (!r.ok) throw new Error("rating failed");
      ratingForm.innerHTML = '<p style="color:#22c55e;font-weight:500">' + t("rating_thanks") + '</p>';
      state.rating_submitted = true;
    }).catch(function() {
      ratingSubmit.disabled = false;
      appendSystemMsg(t("send_failed"));
    });
  });

  // ── Apply color ───────────────────────────────────────────────────────────
  function applyColor(color) {
    cfg.color = color;
    document.documentElement.style.setProperty("--st-color", color);
    btn.style.background = color;
    header.style.background = color;
    var startBtnEl = document.getElementById("st-start-btn");
    if (startBtnEl) startBtnEl.style.background = color;
    sendBtn.style.background = color;
    ratingSubmit.style.background = color;
  }
  applyColor(cfg.color);

  // ── Appearance: position, icon, radius ────────────────────────────────────
  function applyPosition(pos) {
    cfg.position = (pos === "left") ? "left" : "right";
    var left = cfg.position === "left";
    var edge = left ? "left" : "right";
    var opp = left ? "right" : "left";
    var mobile = window.matchMedia("(max-width: 480px)").matches;
    // Button and bubbles always; window only on desktop (mobile is full-screen)
    [btn, bubbleWrap].forEach(function(el) {
      if (!el) return;
      el.style[edge] = "24px";
      el.style[opp] = "auto";
    });
    if (mobile) {
      win.style.left = ""; win.style.right = "";
    } else {
      win.style[edge] = "24px";
      win.style[opp] = "auto";
    }
    win.style.transformOrigin = "bottom " + edge;
    // Resize handle on the opposite edge
    if (resizeEl) {
      resizeEl.style[left ? "right" : "left"] = "0";
      resizeEl.style[left ? "left" : "right"] = "auto";
    }
    bubbleWrap.style.alignItems = left ? "flex-start" : "flex-end";
  }

  function applyIcon(icon) {
    cfg.icon = icon || "";
    if (cfg.icon) {
      btn.innerHTML = '<span id="st-badge"' + (state.unread ? '' : ' class="hidden"') + '>' +
        (state.unread || 0) + '</span><span style="font-size:26px;line-height:1">' + cfg.icon + '</span>';
      badge = document.getElementById("st-badge");
    }
  }

  // Branded logo takes precedence over the emoji icon / default SVG. Built via
  // DOM API + a property assignment (never string-interpolated into innerHTML)
  // so the admin-supplied URL can't break out of an attribute even if it
  // contains quotes — and a javascript: URL would simply fail to load as an
  // <img src>, not execute.
  function applyLogo(url) {
    cfg.logo_url = url || "";
    if (!cfg.logo_url) return;
    btn.innerHTML = '<span id="st-badge"' + (state.unread ? '' : ' class="hidden"') + '>' +
      (state.unread || 0) + '</span>';
    badge = document.getElementById("st-badge");
    var btnImg = document.createElement("img");
    btnImg.alt = "";
    btnImg.style.cssText = "width:100%;height:100%;border-radius:50%;object-fit:cover";
    btnImg.src = cfg.logo_url;
    btn.appendChild(btnImg);

    var avatarEl = header.querySelector(".st-avatar");
    if (avatarEl) {
      avatarEl.textContent = "";
      var hdrImg = document.createElement("img");
      hdrImg.alt = "";
      hdrImg.style.cssText = "width:100%;height:100%;border-radius:50%;object-fit:cover";
      hdrImg.src = cfg.logo_url;
      avatarEl.appendChild(hdrImg);
    }
  }

  function applyRadius(px) {
    cfg.radius = (typeof px === "number") ? px : cfg.radius;
    if (!window.matchMedia("(max-width: 480px)").matches) {
      win.style.borderRadius = cfg.radius + "px";
    }
  }

  // ── Apply all translated UI strings ───────────────────────────────────────
  function setText(sel, key, attr) {
    var el = win.querySelector(sel) || document.querySelector(sel);
    if (!el) return;
    if (attr) el.setAttribute(attr, t(key));
    else el.textContent = t(key);
  }

  function applyTexts() {
    btn.setAttribute("aria-label", t("aria_chat"));
    win.setAttribute("aria-label", t("aria_chat"));
    // Info form
    setText("#st-info-form h3", "info_title");
    setText("#st-info-form p", "info_subtitle");
    setText("#st-name-input", "field_name", "placeholder");
    setText("#st-email-input", "field_email_optional", "placeholder");
    setText("#st-start-btn", "start_chat");
    // Chat input
    if (!state.form_active) inputEl.placeholder = t("input_placeholder");
    sendBtn.textContent = t("send");
    // Scroll btn
    var sb = document.querySelector("#st-scroll-btn span:first-child");
    if (sb) sb.textContent = t("new_message");
    // DEAD: applies translations to the disabled offline/wait UI (hidden,
    // never shown) — harmless no-op on a detached-from-flow part of the DOM.
    // Offline form
    setText("#st-offline-form h3", "offline_title");
    setText("#st-offline-form p", "offline_subtitle");
    setText("#st-ol-name", "field_name", "placeholder");
    setText("#st-ol-email", "field_email", "placeholder");
    setText("#st-ol-msg", "field_message", "placeholder");
    setText("#st-ol-submit", "send");
    setText("#st-ol-wait", "wait_agent");
    // Wait mode
    var wm = document.getElementById("st-wait-mode");
    if (wm) {
      var wmDivs = wm.querySelectorAll("div");
      if (wmDivs[1]) wmDivs[1].textContent = t("waiting_title");
      if (wmDivs[2]) wmDivs[2].textContent = t("waiting_subtitle");
    }
    setText("#st-cancel-wait", "cancel");
    // Rating form
    var rfp = document.querySelector("#st-rating-form p");
    if (rfp) rfp.textContent = t("rating_prompt");
    setText("#st-rating-comment", "rating_comment", "placeholder");
    setText("#st-rating-submit", "send");
    // Tabs + Help (Knowledge Base)
    setText("#st-tab-home span", "tab_home");
    setText("#st-tab-chat span", "tab_chat");
    setText("#st-tab-help span", "tab_help");
    setText("#st-help-search", "help_search_placeholder", "placeholder");
    // Header status if still loading
    if (statusEl.textContent === "Yükleniyor..." || statusEl.textContent === "Loading...") {
      statusEl.textContent = t("header_loading");
    }
  }

  // ── Width (admin default + visitor adjustable) ────────────────────────────
  function applyWidth(px) {
    px = Math.max(MIN_W, Math.min(MAX_W, px || cfg.default_width));
    cfg._width = px;
    // Full-screen on mobile — let the media query handle it, no inline width
    if (window.matchMedia("(max-width: 480px)").matches) {
      win.style.width = "";
    } else {
      win.style.width = px + "px";
    }
  }

  // Drag-to-resize handle (from the left edge)
  var resizeEl = document.createElement("div");
  resizeEl.id = "st-resize";
  resizeEl.title = "Resize width";
  win.appendChild(resizeEl);
  (function () {
    var dragging = false;
    function startDrag(e) { dragging = true; e.preventDefault(); document.body.style.userSelect = "none"; }
    function onMove(e) {
      if (!dragging) return;
      var clientX = e.touches ? e.touches[0].clientX : e.clientX;
      var rect = win.getBoundingClientRect();
      applyWidth(rect.right - clientX);
    }
    function endDrag() {
      if (!dragging) return;
      dragging = false; document.body.style.userSelect = "";
      if (cfg._width) localStorage.setItem("st_widget_width", String(Math.round(cfg._width)));
    }
    resizeEl.addEventListener("mousedown", startDrag);
    resizeEl.addEventListener("touchstart", startDrag, { passive: false });
    document.addEventListener("mousemove", onMove);
    document.addEventListener("touchmove", onMove, { passive: false });
    document.addEventListener("mouseup", endDrag);
    document.addEventListener("touchend", endDrag);
  })();

  // ── Size tiers (mini/medium/full/manual) ──────────────────────────────────
  // mini/medium/full are pure-CSS (clamp()-based, see the style block above)
  // so they stay responsive across viewport resizes with no JS recompute;
  // "manual" restores the original drag-to-resize px-width behavior.
  function applySizeMode(mode) {
    cfg.size_mode = (SIZE_MODES.indexOf(mode) !== -1) ? mode : "mini";
    SIZE_MODES.forEach(function (m) { win.classList.remove("st-size-" + m); });
    win.classList.add("st-size-" + cfg.size_mode);
    var manual = cfg.size_mode === "manual";
    resizeEl.style.display = manual ? "" : "none";
    win.style.width = "";
    if (manual) applyWidth(getStoredWidth() || cfg.default_width);
  }

  window.addEventListener("resize", function () {
    if (cfg.size_mode === "manual") applyWidth(cfg._width || getStoredWidth() || cfg.default_width);
    applyPosition(cfg.position);
    applyRadius();
  });
  applySizeMode(cfg.size_mode);

  // ── Proactive notification bubbles (admin tanımlı) ────────────────────────
  var bubbleWrap = document.createElement("div");
  bubbleWrap.id = "st-bubbles";
  document.body.appendChild(bubbleWrap);

  function hideProactiveBubbles() { bubbleWrap.innerHTML = ""; }

  function _bubbleDismissed() {
    var until = localStorage.getItem("st_bubble_dismiss_until");
    if (until && parseInt(until) > Date.now()) return true;
    if (until) localStorage.removeItem("st_bubble_dismiss_until");
    return sessionStorage.getItem("st_bubbles_dismissed") === "1";
  }

  function _dismissBubbles() {
    hideProactiveBubbles();
    if (cfg.bubble_dismiss_days > 0) {
      localStorage.setItem("st_bubble_dismiss_until", String(Date.now() + cfg.bubble_dismiss_days * 86400000));
    } else {
      sessionStorage.setItem("st_bubbles_dismissed", "1");
    }
  }

  function showProactiveBubbles() {
    if (state.open) return;
    if (_bubbleDismissed()) return;
    hideProactiveBubbles();
    cfg.proactive_bubbles.slice(0, 3).forEach(function (item) {
      var text = typeof item === "string" ? item : (item && item.text);
      if (!text) return;
      var color = (typeof item === "object" && item.color) ? item.color : "";
      var size  = (typeof item === "object" && item.size)  ? item.size  : "normal";
      var b = document.createElement("div");
      b.className = "st-bubble-pop";
      if (color) b.style.background = color;
      if (size === "small") b.style.fontSize = "12px";
      else if (size === "large") b.style.fontSize = "16px";
      b.textContent = text;
      b.addEventListener("click", function () { _dismissBubbles(); state.active_tab = "chat"; openChat(); });
      var x = document.createElement("button");
      x.className = "st-bubble-x";
      x.textContent = "✕";
      x.setAttribute("aria-label", "Close");
      x.addEventListener("click", function (e) {
        e.stopPropagation();
        _dismissBubbles();
      });
      b.appendChild(x);
      bubbleWrap.appendChild(b);
    });
  }

  // ── Page/dwell-time proactive triggers (admin-defined, per-page) ─────────
  // Unlike showProactiveBubbles() above (a fixed set shown on a flat delay),
  // each trigger only fires once it has matched the current URL for its own
  // configured dwell time, and never fires again for the same visitor once
  // shown (permanent dedup below) — there's no open WebSocket for an idle
  // visitor to evaluate this server-side, so matching and timing both run here.
  function _ptFiredSet() {
    try {
      var arr = JSON.parse(localStorage.getItem("st_pt_fired") || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch (e) { return []; }
  }
  function _ptIsFired(id) { return _ptFiredSet().indexOf(id) !== -1; }
  function _ptMarkFired(id) {
    var set = _ptFiredSet();
    if (set.indexOf(id) === -1) {
      set.push(id);
      try { localStorage.setItem("st_pt_fired", JSON.stringify(set)); } catch (e) {}
    }
  }

  // Glob match: '*' = any run of characters, everything else literal — a JS
  // port of server/proactive.py's url_matches(), kept in sync so a pattern
  // behaves the same wherever it's evaluated.
  function _ptUrlMatches(pattern, path) {
    pattern = (pattern || "*").trim() || "*";
    var re = new RegExp("^" + pattern.split("*").map(function (part) {
      return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }).join(".*") + "$");
    return re.test(path || "");
  }

  function showProactiveTriggerBubble(trigger) {
    if (state.open || _ptIsFired(trigger.id) || _bubbleDismissed()) return;
    hideProactiveBubbles();
    var b = document.createElement("div");
    b.className = "st-bubble-pop";
    var av = document.createElement("div");
    av.className = "st-bubble-pop-avatar";
    av.textContent = (trigger.sender_name || cfg.site_name || "?").charAt(0).toUpperCase();
    b.appendChild(av);
    var body = document.createElement("div");
    body.className = "st-bubble-pop-body";
    if (trigger.sender_name) {
      var nameEl = document.createElement("div");
      nameEl.className = "st-bubble-pop-name";
      nameEl.textContent = trigger.sender_name;
      body.appendChild(nameEl);
    }
    var textEl = document.createElement("div");
    textEl.className = "st-bubble-pop-text";
    textEl.textContent = trigger.message_text;
    body.appendChild(textEl);
    b.appendChild(body);
    b.addEventListener("click", function () {
      _ptMarkFired(trigger.id);
      hideProactiveBubbles();
      state.pending_proactive_trigger = trigger;
      state.active_tab = "chat";
      openChat();
    });
    var x = document.createElement("button");
    x.className = "st-bubble-x";
    x.textContent = "✕";
    x.setAttribute("aria-label", "Close");
    x.addEventListener("click", function (e) {
      e.stopPropagation();
      _ptMarkFired(trigger.id);
      hideProactiveBubbles();
    });
    b.appendChild(x);
    bubbleWrap.appendChild(b);
  }

  function _ptClearTimers() {
    state.proactive_trigger_timers.forEach(function (id) { clearTimeout(id); });
    state.proactive_trigger_timers = [];
  }

  // Cancels any pending timers and reschedules against the current URL —
  // called once after /api/config loads, then again on every SPA navigation
  // (popstate/hashchange) so a trigger only counts dwell time actually spent
  // on a matching page.
  function scheduleProactiveTriggers() {
    _ptClearTimers();
    if (state.open) return;
    var path = window.location.pathname;
    cfg.proactive_triggers.forEach(function (trigger) {
      if (_ptIsFired(trigger.id) || !_ptUrlMatches(trigger.url_pattern, path)) return;
      state.proactive_trigger_timers.push(setTimeout(function () {
        showProactiveTriggerBubble(trigger);
      }, (trigger.time_on_page_seconds || 10) * 1000));
    });
  }

  // ── Announcement bubbles (News/Notifications) ─────────────────────────────
  // Admin-authored content (see server/announcements.py) shown as a floating
  // bubble while the widget is closed, per announcement display_rule
  // ("always" / "once" / "throttle"). Deliberately separate localStorage
  // keys + timers from the proactive-trigger system above — these are two
  // distinct content systems per product requirements and must not share
  // dedup state, even though the bubble UI (.st-bubble-pop) is reused as-is.
  function _annShownMap() {
    try {
      var obj = JSON.parse(localStorage.getItem("st_ann_shown") || "{}");
      return (obj && typeof obj === "object") ? obj : {};
    } catch (e) { return {}; }
  }
  function _annLastShown(id) { return _annShownMap()[id] || 0; }
  function _annMarkShown(id) {
    var map = _annShownMap();
    map[id] = Date.now();
    try { localStorage.setItem("st_ann_shown", JSON.stringify(map)); } catch (e) {}
  }

  // Separate from the dedup above: tracks which announcements the visitor
  // has already seen rendered in the Home tab list, purely to drive the
  // unseen-indicator dot on the Home tab button.
  function _annSeenSet() {
    try {
      var arr = JSON.parse(localStorage.getItem("st_ann_seen") || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch (e) { return []; }
  }
  function _annIsSeen(id) { return _annSeenSet().indexOf(id) !== -1; }
  function _annMarkSeen(id) {
    var set = _annSeenSet();
    if (set.indexOf(id) === -1) {
      set.push(id);
      try { localStorage.setItem("st_ann_seen", JSON.stringify(set)); } catch (e) {}
    }
  }

  function updateHomeTabDot() {
    var unseen = cfg.announcements.some(function (a) { return !_annIsSeen(a.id); });
    tabHomeDot.classList.toggle("hidden", !unseen);
  }

  function showAnnouncementBubble(ann) {
    if (state.open || _bubbleDismissed()) return;
    hideProactiveBubbles();
    var b = document.createElement("div");
    b.className = "st-bubble-pop";
    var av = document.createElement("div");
    av.className = "st-bubble-pop-avatar";
    av.textContent = ann.icon_emoji || (ann.kind === "news" ? "📰" : "🔔");
    b.appendChild(av);
    var body = document.createElement("div");
    body.className = "st-bubble-pop-body";
    var nameEl = document.createElement("div");
    nameEl.className = "st-bubble-pop-name";
    nameEl.textContent = ann.title;
    body.appendChild(nameEl);
    var textEl = document.createElement("div");
    textEl.className = "st-bubble-pop-text";
    textEl.textContent = ann.body;
    body.appendChild(textEl);
    b.appendChild(body);
    b.addEventListener("click", function () {
      hideProactiveBubbles();
      state.active_tab = "home";
      openChat();
    });
    var x = document.createElement("button");
    x.className = "st-bubble-x";
    x.textContent = "✕";
    x.setAttribute("aria-label", "Close");
    x.addEventListener("click", function (e) {
      e.stopPropagation();
      hideProactiveBubbles();
    });
    b.appendChild(x);
    bubbleWrap.appendChild(b);
  }

  function _annClearTimers() {
    state.announcement_timers.forEach(function (id) { clearTimeout(id); });
    state.announcement_timers = [];
  }

  // Cancels any pending timers and reschedules against the current URL —
  // called once after /api/config loads, then again on every SPA navigation
  // (popstate/hashchange), mirroring scheduleProactiveTriggers() above.
  function scheduleAnnouncementBubbles() {
    _annClearTimers();
    if (state.open) return;
    var path = window.location.pathname;
    cfg.announcements.forEach(function (ann) {
      if (!ann.show_as_bubble || !_ptUrlMatches(ann.url_pattern, path)) return;
      var rule = ann.display_rule || "always";
      var last = _annLastShown(ann.id);
      if (rule === "once" && last) return;
      if (rule === "throttle" && last && (Date.now() - last) < (ann.throttle_hours || 24) * 3600000) return;
      state.announcement_timers.push(setTimeout(function () {
        _annMarkShown(ann.id);
        showAnnouncementBubble(ann);
      }, (ann.time_on_page_seconds || 10) * 1000));
    });
  }

  // ── Help tab (Knowledge Base) ─────────────────────────────────────────────
  var helpState = { view: "categories", categoryId: null, articleId: null, fromView: "categories", categories: [], articles: [], article: null, searchResults: [] };

  function _escHelp(s) { return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }

  function loadHelpCategories() {
    helpContent.innerHTML = '<div class="st-help-empty">' + t("header_loading") + '</div>';
    fetch(SERVER + "/api/kb/categories").then(function (r) { return r.json(); }).then(function (cats) {
      helpState.categories = Array.isArray(cats) ? cats : [];
      helpState.view = "categories";
      renderHelpView();
    }).catch(function () {
      helpContent.innerHTML = '<div class="st-help-empty">' + t("help_load_error") + '</div>';
    });
  }

  function renderHelpView() {
    if (helpState.view === "articles") return renderHelpArticlesList();
    if (helpState.view === "article") return renderHelpArticleDetail();
    if (helpState.view === "search") return renderHelpSearchResults();
    return renderHelpCategoriesList();
  }

  function _wireHelpBack(target) {
    var back = document.getElementById("st-help-back");
    if (!back) return;
    back.addEventListener("click", function () {
      helpState.view = target;
      renderHelpView();
    });
  }

  function renderHelpCategoriesList() {
    if (!helpState.categories.length) {
      helpContent.innerHTML = '<div class="st-help-empty">' + t("help_no_categories") + '</div>';
      return;
    }
    helpContent.innerHTML = helpState.categories.map(function (c) {
      return '<div class="st-help-cat" data-cat="' + c.id + '">' +
        '<span class="st-help-cat-icon">' + _escHelp(c.icon) + '</span>' +
        '<span class="st-help-cat-name">' + _escHelp(c.name) + '</span>' +
        '<span class="st-help-cat-count">' + c.article_count + '</span>' +
      '</div>';
    }).join("");
    Array.prototype.forEach.call(helpContent.querySelectorAll(".st-help-cat"), function (el) {
      el.addEventListener("click", function () { openHelpCategory(parseInt(el.getAttribute("data-cat"), 10)); });
    });
  }

  function openHelpCategory(catId) {
    helpState.categoryId = catId;
    helpContent.innerHTML = '<div class="st-help-empty">' + t("header_loading") + '</div>';
    fetch(SERVER + "/api/kb/articles?category_id=" + catId).then(function (r) { return r.json(); }).then(function (arts) {
      helpState.articles = Array.isArray(arts) ? arts : [];
      helpState.view = "articles";
      renderHelpView();
    }).catch(function () {});
  }

  function renderHelpArticlesList() {
    var backHtml = '<div id="st-help-back">← ' + t("help_back") + '</div>';
    if (!helpState.articles.length) {
      helpContent.innerHTML = backHtml + '<div class="st-help-empty">' + t("help_no_articles") + '</div>';
    } else {
      helpContent.innerHTML = backHtml + helpState.articles.map(function (a) {
        return '<div class="st-help-art" data-art="' + a.id + '">' + _escHelp(a.title) + '</div>';
      }).join("");
    }
    _wireHelpBack("categories");
    Array.prototype.forEach.call(helpContent.querySelectorAll(".st-help-art"), function (el) {
      el.addEventListener("click", function () { openHelpArticle(parseInt(el.getAttribute("data-art"), 10), "articles"); });
    });
  }

  function openHelpArticle(articleId, fromView) {
    helpState.articleId = articleId;
    helpState.fromView = fromView || "categories";
    helpContent.innerHTML = '<div class="st-help-empty">' + t("header_loading") + '</div>';
    fetch(SERVER + "/api/kb/articles/" + articleId + "?visitor_email=" + encodeURIComponent(state.email || "")).then(function (r) { return r.json(); }).then(function (a) {
      helpState.article = a;
      helpState.view = "article";
      renderHelpView();
    }).catch(function () {});
  }

  // Helpful/not-helpful voting — placement (above/below the body) follows
  // the admin's kb_feedback_position setting; toggling kb_feedback_enabled
  // off omits the widget entirely.
  function _renderFeedbackWidget(a) {
    if (!cfg.kb_feedback_enabled) return "";
    return '<div class="st-feedback-wrap" data-art="' + a.id + '">' +
      '<div class="st-feedback-prompt">' + t("feedback_prompt") + '</div>' +
      '<div class="st-feedback-buttons">' +
        '<button class="st-feedback-btn" data-vote="1">' + t("feedback_helpful") + '</button>' +
        '<button class="st-feedback-btn" data-vote="0">' + t("feedback_not_helpful") + '</button>' +
      '</div>' +
    '</div>';
  }

  function _wireFeedbackWidget(articleId) {
    var wrap = helpContent.querySelector(".st-feedback-wrap");
    if (!wrap) return;
    Array.prototype.forEach.call(wrap.querySelectorAll(".st-feedback-btn"), function (voteBtn) {
      voteBtn.addEventListener("click", function () {
        var isHelpful = voteBtn.getAttribute("data-vote") === "1";
        fetch(SERVER + "/api/kb/articles/" + articleId + "/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_helpful: isHelpful, visitor_email: state.email || "" }),
        }).then(function (r) { return r.json(); }).then(function () {
          Array.prototype.forEach.call(wrap.querySelectorAll(".st-feedback-btn"), function (b) {
            b.classList.toggle("active", b === voteBtn);
          });
          var promptEl = wrap.querySelector(".st-feedback-prompt");
          if (promptEl) promptEl.textContent = t("feedback_thanks");
        }).catch(function () {});
      });
    });
  }

  function renderHelpArticleDetail() {
    var a = helpState.article || {};
    var backHtml = '<div id="st-help-back">← ' + t("help_back") + '</div>';
    var heads = extractMdHeadings(a.body);
    var tocHtml = heads.length ? '<div class="st-help-toc"><div class="st-help-toc-title">' + t("help_toc_label") + '</div>' + heads.map(function (h) {
      return '<a class="st-help-toc-link st-help-toc-h' + h.level + '" data-target="' + h.id + '">' + _escHelp(h.text) + '</a>';
    }).join("") + '</div>' : "";
    var feedbackHtml = _renderFeedbackWidget(a);
    var bodyHtml = '<div class="st-help-article-body">' + renderMarkdown(a.body) + '</div>';
    helpContent.innerHTML = backHtml +
      '<div class="st-help-article-title">' + _escHelp(a.title) + '</div>' +
      tocHtml +
      (cfg.kb_feedback_position === "top" ? feedbackHtml + bodyHtml : bodyHtml + feedbackHtml);
    _wireHelpBack(helpState.fromView);
    Array.prototype.forEach.call(helpContent.querySelectorAll(".st-help-toc-link"), function (el) {
      el.addEventListener("click", function () {
        var target = helpContent.querySelector("#" + el.getAttribute("data-target"));
        if (!target) return;
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        // Flash the target so clicking always gives visible feedback, even
        // when the heading is already in view and nothing actually scrolls.
        target.classList.add("st-help-heading-flash");
        setTimeout(function () { target.classList.remove("st-help-heading-flash"); }, 900);
      });
    });
    _wireFeedbackWidget(a.id);
  }

  function renderHelpSearchResults() {
    var backHtml = '<div id="st-help-back">← ' + t("help_back") + '</div>';
    if (!helpState.searchResults.length) {
      helpContent.innerHTML = backHtml + '<div class="st-help-empty">' + t("help_no_results") + '</div>';
    } else {
      helpContent.innerHTML = backHtml + helpState.searchResults.map(function (a) {
        return '<div class="st-help-art" data-art="' + a.id + '">' + _escHelp(a.title) + '</div>';
      }).join("");
    }
    _wireHelpBack("categories");
    Array.prototype.forEach.call(helpContent.querySelectorAll(".st-help-art"), function (el) {
      el.addEventListener("click", function () { openHelpArticle(parseInt(el.getAttribute("data-art"), 10), "search"); });
    });
  }

  var _helpSearchDebounce = null;
  if (helpSearchInput) helpSearchInput.addEventListener("input", function () {
    var q = helpSearchInput.value.trim();
    clearTimeout(_helpSearchDebounce);
    _helpSearchDebounce = setTimeout(function () {
      if (!q) { helpState.view = "categories"; renderHelpView(); return; }
      fetch(SERVER + "/api/kb/search?q=" + encodeURIComponent(q)).then(function (r) { return r.json(); }).then(function (results) {
        helpState.searchResults = Array.isArray(results) ? results : [];
        helpState.view = "search";
        renderHelpView();
      }).catch(function () {});
    }, 300);
  });

  // ── Home tab — greeting, optional name/email capture, latest articles ─────
  // The identity mini-form mirrors startBtn's click handler exactly (same
  // state fields, same localStorage keys) so it's the same "give your name"
  // operation exposed via a second entry point, not a parallel gating path.
  // The pre-chat info form (renderChatScreen/showInfoForm/showChat/startBtn)
  // below is untouched by any of this.
  function renderHomeGreeting() {
    homeGreetingTitle.textContent = t("home_greeting_title");
    homeGreetingSubtitle.textContent = t("home_greeting_subtitle");
    homeNameInput.placeholder = t("home_field_name");
    homeEmailInput.placeholder = t("home_field_email");
    homeSaveBtn.textContent = t("home_save");
    homeNotificationsTitle.textContent = t("home_notifications_title");
    homeNewsTitle.textContent = t("home_news_title");
    homeArticlesTitle.textContent = t("home_latest_title");
    homeChatBtn.textContent = t("home_start_chat");
    if (state.name) homeNameInput.value = state.name;
    if (state.email) homeEmailInput.value = state.email;
  }

  // ── Home tab — Notifications/News sections (independently admin-toggled
  // via cfg.home_show_*) + Articles visibility toggle. Kept separate from
  // the live-chat unread system; see the Announcement bubbles section above
  // for the matching bubble-popup half of this feature.
  function _annItemHtml(a) {
    return '<div class="st-home-ann-item" data-ann="' + a.id + '">' +
      '<span class="st-home-ann-icon">' + _escHelp(a.icon_emoji || (a.kind === "news" ? "📰" : "🔔")) + '</span>' +
      '<div class="st-home-ann-body">' +
        '<div class="st-home-ann-title">' + _escHelp(a.title) + '</div>' +
        '<div class="st-home-ann-text">' + _escHelp(a.body) + '</div>' +
      '</div>' +
    '</div>';
  }

  function renderHomeAnnouncements() {
    var notifications = cfg.announcements.filter(function (a) { return a.kind === "notification"; });
    var news = cfg.announcements.filter(function (a) { return a.kind === "news"; });

    var showNotifications = cfg.home_show_notifications && notifications.length > 0;
    homeNotifications.classList.toggle("show", showNotifications);
    if (showNotifications) homeNotificationsList.innerHTML = notifications.map(_annItemHtml).join("");

    var showNews = cfg.home_show_news && news.length > 0;
    homeNews.classList.toggle("show", showNews);
    if (showNews) homeNewsList.innerHTML = news.map(_annItemHtml).join("");

    homeArticles.classList.toggle("hidden", cfg.home_show_articles === false);

    cfg.announcements.forEach(function (a) { _annMarkSeen(a.id); });
    updateHomeTabDot();
  }

  function renderHomeArticles(articles) {
    if (!articles.length) {
      homeArticlesList.innerHTML = '<div class="st-help-empty">' + t("home_no_articles") + '</div>';
      return;
    }
    homeArticlesList.innerHTML = articles.map(function (a) {
      return '<div class="st-home-article-item" data-art="' + a.id + '">' +
        '<span class="st-home-article-icon">📄</span><span>' + _escHelp(a.title) + '</span>' +
      '</div>';
    }).join("");
    Array.prototype.forEach.call(homeArticlesList.querySelectorAll(".st-home-article-item"), function (el) {
      el.addEventListener("click", function () {
        openHelpArticle(parseInt(el.getAttribute("data-art"), 10), "categories");
        setActiveTab("help");
      });
    });
  }

  function loadHomeArticles() {
    homeArticlesList.innerHTML = '<div class="st-help-empty">' + t("header_loading") + '</div>';
    fetch(SERVER + "/api/kb/latest?limit=" + (cfg.home_articles_count || 5)).then(function (r) { return r.json(); }).then(function (articles) {
      renderHomeArticles(Array.isArray(articles) ? articles : []);
    }).catch(function () {
      homeArticlesList.innerHTML = '<div class="st-help-empty">' + t("help_load_error") + '</div>';
    });
  }

  homeSaveBtn.addEventListener("click", function () {
    var name = homeNameInput.value.trim();
    if (!name) { homeNameInput.focus(); return; }
    state.name = name;
    state.email = homeEmailInput.value.trim();
    state.info_given = true;
    localStorage.setItem("st_visitor_name", state.name);
    if (state.email) localStorage.setItem("st_visitor_email", state.email);
    homeSaveBtn.textContent = t("home_saved");
    setTimeout(function () { homeSaveBtn.textContent = t("home_save"); }, 1800);
  });

  homeChatBtn.addEventListener("click", function () { setActiveTab("chat"); });

  // ── Fetch public config + bot flow ────────────────────────────────────────
  fetch(SERVER + "/api/config").then(function (r) { return r.json(); }).then(function (data) {
    cfg.welcome_message = data.welcome_message || cfg.welcome_message;
    cfg.site_name = data.site_name || cfg.site_name;
    cfg.notification_sound = data.notification_sound !== false;
    cfg.proactive_delay_seconds = data.proactive_delay_seconds || 0;
    title.textContent = data.site_name || "Support";
    if (data.widget_color) applyColor(data.widget_color);

    // Language & appearance
    cfg.lang = (data.language === "en" || data.language === "tr") ? data.language : "en";
    cfg.texts = (data.widget_texts && typeof data.widget_texts === "object") ? data.widget_texts : {};
    applyTexts();
    applyPosition(data.widget_position || "right");
    if (data.widget_logo_url) applyLogo(data.widget_logo_url);
    else if (data.widget_icon) applyIcon(data.widget_icon);
    if (typeof data.widget_radius === "number") applyRadius(data.widget_radius);

    // Default width (admin setting) — visitor preference takes precedence
    cfg.default_width = data.widget_width || cfg.default_width;
    applySizeMode(data.widget_size_mode || cfg.size_mode);

    // Proactive chat
    if (cfg.proactive_delay_seconds > 0 && !state.open) {
      state.proactive_timer = setTimeout(function() {
        if (!state.open) { state.active_tab = "chat"; openChat(); }
      }, cfg.proactive_delay_seconds * 1000);
    }

    // Admin-defined proactive chat bubbles
    cfg.bubble_dismiss_days = typeof data.bubble_dismiss_days === "number" ? data.bubble_dismiss_days : 0;
    cfg.proactive_bubbles = Array.isArray(data.proactive_bubbles) ? data.proactive_bubbles : [];
    if (cfg.proactive_bubbles.length) {
      setTimeout(showProactiveBubbles, 1500);
    }

    // Page/dwell-time proactive triggers
    cfg.proactive_triggers = Array.isArray(data.proactive_triggers) ? data.proactive_triggers : [];
    if (cfg.proactive_triggers.length) {
      scheduleProactiveTriggers();
    }

    // Cookie consent (admin-configurable: notice vs consent mode)
    cfg.cookie_notice_enabled = data.cookie_notice_enabled !== false;
    cfg.cookie_consent_mode = data.cookie_consent_mode === "consent" ? "consent" : "notice";
    cfg.cookie_notice_text = data.cookie_notice_text || "";
    cfg.cookie_policy_url = data.cookie_policy_url || "";
    cfg.cookie_policy_label = data.cookie_policy_label || "";
    cfg.cookie_links = Array.isArray(data.cookie_links) ? data.cookie_links : [];
    cfg.cookie_accept_label = data.cookie_accept_label || "";
    cfg.cookie_reject_label = data.cookie_reject_label || "";
    cfg.cookie_customize_label = data.cookie_customize_label || "";
    cfg.cookie_save_label = data.cookie_save_label || "";
    cfg.cookie_banner_position = data.cookie_banner_position === "corner" ? "corner" : "bottom";
    cfg.cookie_categories = Array.isArray(data.cookie_categories) ? data.cookie_categories : [];
    cfg.cookie_config_version = data.cookie_config_version || "";
    cfg.cookies = Array.isArray(data.cookies) ? data.cookies : [];
    applyCookiePlacement();
    if (state.open && cfg.cookie_banner_position !== "corner") maybeShowCookieBar();

    // Pre-chat info form toggle + Knowledge Base "Help" tab
    cfg.require_info_form = data.require_info_form !== false;
    cfg.kb_enabled = !!data.kb_enabled;

    // Home tab (greeting + optional identity capture + latest articles) +
    // article feedback widget — independent of kb_enabled (kb_enabled only
    // reflects whether any published article exists for the Help tab).
    cfg.home_tab_enabled = data.home_tab_enabled !== false;
    cfg.home_articles_count = data.home_articles_count || cfg.home_articles_count;
    cfg.kb_feedback_enabled = data.kb_feedback_enabled !== false;
    cfg.kb_feedback_position = data.kb_feedback_position === "top" ? "top" : "bottom";

    // Home tab Notifications/News/Articles sections (independently
    // admin-toggled) + the announcements themselves (also drive the
    // automatic bubble-popup system — see scheduleAnnouncementBubbles()).
    cfg.home_show_notifications = data.home_show_notifications !== false;
    cfg.home_show_news = data.home_show_news !== false;
    cfg.home_show_articles = data.home_show_articles !== false;
    cfg.announcements = Array.isArray(data.announcements) ? data.announcements : [];
    updateHomeTabDot();
    if (cfg.announcements.length) scheduleAnnouncementBubbles();

    // Widget template skin + optional custom JS
    cfg.template_key = data.template_key || "";
    applyTemplateSkin(data.template_widget_css || "");
    applyTemplateScript(data.template_widget_js || "");

    tabHomeBtn.style.display = cfg.home_tab_enabled ? "" : "none";
    tabHelpBtn.style.display = cfg.kb_enabled ? "" : "none";
    tabBar.classList.toggle("show", cfg.home_tab_enabled || cfg.kb_enabled);
    if (state.active_tab === "home" && !cfg.home_tab_enabled) state.active_tab = "chat";
    if (state.open) setActiveTab(state.active_tab);
  }).catch(function () {});

  // Fetch default bot greeting
  fetch(SERVER + "/api/bot/greeting").then(function(r) { return r.json(); }).then(function(data) {
    if (data && data.id) {
      state.bot_flow = data;
    }
  }).catch(function() {});

  // Fetch active form
  fetch(SERVER + "/api/form").then(function(r) { return r.json(); }).then(function(data) {
    if (data && data.id && data.fields && data.fields.length) {
      state.form_data = data;
    }
  }).catch(function() {});

  // ── Toggle window ─────────────────────────────────────────────────────────
  function renderChatScreen() {
    // If visitor has not yet given their name (and the admin hasn't disabled
    // the pre-chat form), show the info form; otherwise go straight to chat.
    if (!state.info_given && cfg.require_info_form !== false) {
      showInfoForm();
    } else {
      showChat();
      if (!state.ws || state.ws.readyState > 1) {
        connectWS();
      }
    }
  }

  function setActiveTab(tab) {
    state.active_tab = tab;
    tabHomeBtn.classList.toggle("active", tab === "home");
    tabChatBtn.classList.toggle("active", tab === "chat");
    tabHelpBtn.classList.toggle("active", tab === "help");
    if (tab === "help") {
      homeArea.style.display = "none";
      infoForm.style.display = "none";
      chatArea.style.display = "none";
      offlineForm.style.display = "none";
      waitMode.style.display = "none";
      helpArea.style.display = "flex";
      if (!helpState.categories.length) loadHelpCategories();
    } else if (tab === "home") {
      helpArea.style.display = "none";
      infoForm.style.display = "none";
      chatArea.style.display = "none";
      offlineForm.style.display = "none";
      waitMode.style.display = "none";
      homeArea.style.display = "flex";
      renderHomeGreeting();
      loadHomeArticles();
      renderHomeAnnouncements();
    } else {
      homeArea.style.display = "none";
      renderChatScreen();
      if (tab === "chat") clearChatTabUnread();
    }
  }

  tabHomeBtn.addEventListener("click", function () { setActiveTab("home"); });
  tabChatBtn.addEventListener("click", function () { setActiveTab("chat"); });
  tabHelpBtn.addEventListener("click", function () { setActiveTab("help"); });

  function openChat() {
    state.open = true;
    win.classList.add("open");
    wrapper.classList.add("st-chat-open");
    hideProactiveBubbles();
    _ptClearTimers();
    clearUnread();
    maybeShowCookieBar();
    var tab = state.active_tab;
    if (tab === "help" && !cfg.kb_enabled) tab = "chat";
    if (tab === "home" && !cfg.home_tab_enabled) tab = "chat";
    setActiveTab(tab);
    if (window.innerWidth > 480) {
      setTimeout(function () { inputEl.focus(); }, 300);
    }
  }

  function closeChat() {
    state.open = false;
    win.classList.remove("open");
    wrapper.classList.remove("st-chat-open");
  }

  btn.addEventListener("click", function () { state.open ? closeChat() : openChat(); });
  closeBtn.addEventListener("click", closeChat);

  // ── Info form ─────────────────────────────────────────────────────────────
  function showInfoForm() {
    helpArea.style.display = "none";
    infoForm.style.display = "flex";
    chatArea.style.display = "none";
    nameInput.value = state.name;
    emailInput.value = state.email;
  }

  function showChat() {
    helpArea.style.display = "none";
    infoForm.style.display = "none";
    chatArea.style.display = "flex";
  }

  // DEAD: the branch that used to invoke showOfflineForm() (agents_online
  // === false on history load) was removed, so visitors are never forced to
  // wait/leave a message anymore. showOfflineForm() now has zero callers;
  // showWaitMode() is technically still wired to olWaitBtn's click handler
  // below, but that button lives inside #st-offline-form, which is never
  // shown — so neither function can run in practice. Kept rather than
  // deleted in case this UI gets reactivated in some other form later.
  function showOfflineForm() {
    helpArea.style.display = "none";
    infoForm.style.display = "none";
    chatArea.style.display = "none";
    offlineForm.style.display = "flex";
    waitMode.style.display = "none";
  }

  function showWaitMode() {
    state.waiting = true;
    helpArea.style.display = "none";
    infoForm.style.display = "none";
    chatArea.style.display = "none";
    offlineForm.style.display = "none";
    waitMode.style.display = "flex";
    connectWS();
  }

  if (olSubmitBtn) olSubmitBtn.addEventListener("click", function() {
    var name = olNameInput.value.trim();
    var email = olEmailInput.value.trim();
    var msg = olMsgInput.value.trim();
    if (!msg) { olMsgInput.focus(); return; }
    olSubmitBtn.disabled = true;

    // Keep the existing "offline message" record — it still feeds the admin
    // inbox and webhook notifications — but don't block the visitor on it.
    fetch(SERVER + "/api/offline-message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        visitor_id: VISITOR_ID,
        visitor_name: name || state.name || "Visitor",
        visitor_email: email || state.email || "",
        message: msg,
        page_url: window.location.href,
      }),
    }).catch(function() {});

    // Remember the visitor like the info form does, then treat this as the
    // visitor's real first chat message so a conversation actually gets
    // created and they land in the chat instead of a dead-end "received" screen.
    if (name) state.name = name;
    if (email) state.email = email;
    state.info_given = true;
    localStorage.setItem("st_visitor_name", state.name);
    if (state.email) localStorage.setItem("st_visitor_email", state.email);

    offlineForm.style.display = "none";
    showChat();
    sendVisitorText(msg);

    olMsgInput.value = "";
    olSubmitBtn.disabled = false;
    if (window.innerWidth > 480) inputEl.focus();
  });

  if (olWaitBtn) olWaitBtn.addEventListener("click", function() {
    showWaitMode();
  });

  if (cancelWaitBtn) cancelWaitBtn.addEventListener("click", function() {
    waitMode.style.display = "none";
    offlineForm.style.display = "flex";
  });

  startBtn.addEventListener("click", function () {
    var name = nameInput.value.trim();
    if (!name) { nameInput.focus(); return; }
    state.name = name;
    state.email = emailInput.value.trim();
    state.info_given = true;
    localStorage.setItem("st_visitor_name", state.name);
    if (state.email) localStorage.setItem("st_visitor_email", state.email);
    showChat();
    connectWS();
  });

  nameInput.addEventListener("keydown", function (e) {
    if (e.key === "Enter") startBtn.click();
  });

  var forgetBtn = document.getElementById("st-forget-btn");
  if (forgetBtn) {
    forgetBtn.textContent = t("forget_me");
    forgetBtn.addEventListener("click", function () {
      if (!confirm(t("forget_confirm"))) return;
      ["st_visitor_id", "st_visitor_name", "st_visitor_email",
       "st_widget_width", "st_bubble_dismiss_until",
       "st_cookie_consent", "st_cookie_ack",
       "st_pt_fired", "st_ann_shown", "st_ann_seen"].forEach(function(k) {
        localStorage.removeItem(k);
      });
      sessionStorage.removeItem("st_bubbles_dismissed");
      alert(t("forget_done"));
      location.reload();
    });
  }

  // ── WebSocket ─────────────────────────────────────────────────────────────
  function wsUrl() {
    var base = SERVER.replace(/^http/, "ws");
    return base + "/ws/visitor/" + VISITOR_ID;
  }

  function connectWS() {
    if (state.ws && state.ws.readyState < 2) return;
    statusEl.textContent = t("status_connecting");
    try {
      state.ws = new WebSocket(wsUrl());
    } catch (e) {
      statusEl.textContent = t("status_error");
      return;
    }

    state.ws.onopen = function () {
      state.reconnect_attempts = 0;
      statusEl.textContent = t("status_connected");
      // Send current page
      state.ws.send(JSON.stringify({
        type: "page_view",
        url: window.location.href,
        title: document.title,
      }));
      flushPending();
    };

    state.ws.onmessage = function (evt) {
      var data = JSON.parse(evt.data);
      handleMessage(data);
    };

    state.ws.onclose = function () {
      if (state.banned) return;
      statusEl.textContent = t("status_disconnected");
      scheduleReconnect();
    };

    state.ws.onerror = function () {
      statusEl.textContent = t("status_error");
    };
  }

  window.addEventListener("popstate", function() {
    if (state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify({ type: "page_view", url: window.location.href, title: document.title }));
    }
    scheduleProactiveTriggers();
    scheduleAnnouncementBubbles();
  });
  window.addEventListener("hashchange", function() {
    if (state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify({ type: "page_view", url: window.location.href, title: document.title }));
    }
    scheduleProactiveTriggers();
    scheduleAnnouncementBubbles();
  });

  function showBanUI() {
    statusEl.textContent = t("banned_title");
    inputEl.disabled = true;
    inputEl.placeholder = t("banned_title");
    var banDiv = document.createElement("div");
    banDiv.className = "st-ban-notice";
    banDiv.style.cssText = "margin:16px;padding:16px;background:#fef2f2;border:1px solid #fca5a5;border-radius:12px;font-size:13px;color:#991b1b;text-align:center";
    var reasonHtml = state.ban_reason
      ? "<div style='margin:6px 0 12px;font-size:12px;color:#7f1d1d'>" + t("banned_reason_label") + String(state.ban_reason).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;") + "</div>"
      : "<div style='margin:6px 0 12px'></div>";
    banDiv.innerHTML = "<div style='font-size:18px;margin-bottom:6px'>🚫</div><strong>" + t("banned_title") + "</strong>" + reasonHtml;
    if (!state.appeal_sent) {
      var appealBtn = document.createElement("button");
      appealBtn.className = "st-bot-btn";
      appealBtn.textContent = t("appeal_button");
      appealBtn.style.cssText = "margin-top:4px;background:#3b82f6;color:#fff;border:none;padding:8px 18px;border-radius:8px;cursor:pointer;font-size:13px";
      appealBtn.addEventListener("click", function() {
        appealBtn.remove();
        var ta = document.createElement("textarea");
        ta.placeholder = t("appeal_placeholder");
        ta.style.cssText = "width:100%;box-sizing:border-box;padding:8px;border:1px solid #e2e8f0;border-radius:8px;font-size:12px;margin-top:8px;resize:none;height:80px;color:#1e293b";
        var sendBtn = document.createElement("button");
        sendBtn.textContent = t("appeal_submit");
        sendBtn.style.cssText = "margin-top:8px;background:#3b82f6;color:#fff;border:none;padding:7px 16px;border-radius:8px;cursor:pointer;font-size:13px;width:100%";
        sendBtn.addEventListener("click", function() {
          sendBtn.disabled = true;
          sendBtn.textContent = "...";
          fetch(SERVER + "/api/ban-appeal", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({visitor_id: VISITOR_ID, message: ta.value}),
          }).then(function(r) {
            if (r.ok) {
              state.appeal_sent = true;
              ta.remove();
              sendBtn.remove();
              var ok = document.createElement("div");
              ok.style.cssText = "margin-top:10px;font-size:12px;color:#166534;background:#dcfce7;padding:8px;border-radius:8px";
              ok.textContent = t("appeal_sent");
              banDiv.appendChild(ok);
            } else {
              return r.json().then(function(e) {
                sendBtn.disabled = false;
                sendBtn.textContent = t("appeal_submit");
                var errDiv = document.createElement("div");
                errDiv.style.cssText = "margin-top:6px;font-size:12px;color:#991b1b";
                errDiv.textContent = e.detail || t("send_failed");
                banDiv.appendChild(errDiv);
              });
            }
          }).catch(function() {
            sendBtn.disabled = false;
            sendBtn.textContent = t("appeal_submit");
          });
        });
        banDiv.appendChild(ta);
        banDiv.appendChild(sendBtn);
      });
      banDiv.appendChild(appealBtn);
    }
    messagesEl.appendChild(banDiv);
    scrollBottom();
  }

  function scheduleReconnect() {
    if (state.banned) return;
    // After 8 exponential attempts (~30s max), keep retrying every 30s indefinitely.
    // Jittered so visitors don't all reconnect in lockstep after a shared outage
    // (e.g. a server restart) and recreate the same connection storm together.
    var base = Math.min(1000 * Math.pow(2, Math.min(state.reconnect_attempts, 8)), 30000);
    var delay = base * (0.5 + Math.random() * 0.5);
    state.reconnect_attempts++;
    setTimeout(connectWS, delay);
  }

  // ── Bot flow ──────────────────────────────────────────────────────────────
  // Relays bot/visitor-authored text to the server so it becomes a real,
  // persisted chat message and survives reconnects (see handleMessage's
  // "history" branch — once anything is persisted, this never re-runs).
  function sendBotText(content, senderName) {
    if (state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify({ type: "bot_text", content: content, sender_name: senderName || "Bot" }));
    }
  }

  function sendVisitorText(content) {
    var clientId = "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    var el = appendMsg({
      sender_type: "visitor",
      content: content,
      created_at: new Date().toISOString(),
      client_id: clientId,
      status: "pending",
    });
    scrollBottom();

    var payload = {
      type: "message",
      content: content,
      visitor_name: state.name,
      visitor_email: state.email,
      page_url: window.location.href,
      client_id: clientId,
    };
    if (state.auth) payload.auth = state.auth;

    state.pending_acks[clientId] = { content: content, el: el };
    state.pending_acks[clientId].timer = setTimeout(function () {
      markMessageFailed(clientId);
    }, 15000);

    if (state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify(payload));
    } else {
      state.pending.push(payload);
      connectWS();
    }
  }

  function markMessageSent(clientId, serverMsg) {
    var entry = state.pending_acks[clientId];
    if (!entry) return;
    clearTimeout(entry.timer);
    delete state.pending_acks[clientId];
    if (!entry.el) return;
    var statusEl = entry.el.querySelector(".st-read-status");
    if (!statusEl) return;
    var isRead = serverMsg && serverMsg.is_read;
    statusEl.textContent = isRead ? "✓✓" : "✓";
    statusEl.style.color = isRead ? "#22c55e" : "";
    statusEl.style.cursor = "";
    statusEl.title = "";
    statusEl.onclick = null;
  }

  function markMessageFailed(clientId) {
    var entry = state.pending_acks[clientId];
    if (!entry || !entry.el) return;
    var statusEl = entry.el.querySelector(".st-read-status");
    if (!statusEl) return;
    statusEl.textContent = "⚠";
    statusEl.style.color = "#ef4444";
    statusEl.style.cursor = "pointer";
    statusEl.title = t("msg_failed");
    statusEl.onclick = function () {
      delete state.pending_acks[clientId];
      entry.el.remove();
      sendVisitorText(entry.content);
    };
  }

  function showBotFlow() {
    if (!state.bot_flow) return;
    appendMsg({
      sender_type: "bot",
      sender_name: "Bot",
      content: state.bot_flow.greeting,
    });
    sendBotText(state.bot_flow.greeting, "Bot");
    renderBotOptions();
  }

  // Render a list of bot option buttons. Options may have a "children" array
  // for sub-menus — clicking a button with children shows the next level
  // instead of (or after) a simple reply, enabling arbitrarily deep flows.
  // Normal agent conversation is never blocked: once the visitor types freely
  // the bot flow is considered done and ordinary messages go through as usual.
  //
  // An option may also carry an "agreement" sub-object (Legal Consent Button
  // marketplace feature): { enabled, mode: "static_page"|"custom_text",
  // static_page_slug, custom_text, require_acceptance }. Such an option opens
  // a consent modal instead of proceeding immediately — see
  // _openAgreementModal below.
  function renderBotOptions(options, parentLabel) {
    var opts = options || (state.bot_flow && state.bot_flow.options);
    if (!opts || !opts.length) return;
    var optDiv = document.createElement("div");
    optDiv.className = "st-bot-options";
    opts.forEach(function(opt) {
      var b = document.createElement("button");
      b.className = "st-bot-btn";
      b.textContent = opt.label;
      var hasChildren = opt.children && opt.children.length;
      var proceedWithOption = function() {
        optDiv.remove();
        sendVisitorText(opt.label);

        // Department routing
        if (opt.department_id && state.ws && state.ws.readyState === 1) {
          state.ws.send(JSON.stringify({
            type: "set_department",
            department_id: opt.department_id,
          }));
        }

        var showNextLevel = function() {
          if (hasChildren) {
            // Show sub-options after the reply (or immediately if no reply)
            renderBotOptions(opt.children, opt.label);
          }
        };

        if (opt.reply) {
          setTimeout(function() {
            appendMsg({ sender_type: "bot", sender_name: "Bot", content: opt.reply });
            sendBotText(opt.reply, "Bot");
            scrollBottom();
            if (hasChildren) setTimeout(showNextLevel, 400);
          }, 600);
        } else {
          if (hasChildren) setTimeout(showNextLevel, 300);
        }
      };
      b.addEventListener("click", function() {
        if (opt.agreement && opt.agreement.enabled) {
          _openAgreementModal(opt, proceedWithOption);
        } else {
          proceedWithOption();
        }
      });
      optDiv.appendChild(b);
    });
    messagesEl.appendChild(optDiv);
    scrollBottom();
  }

  // Shows the agreement's content (from a Static Page or custom text) in a
  // floating modal with Accept/Decline. Records the decision via
  // /api/terms-acceptance (including a content_snapshot — the exact text
  // shown at that moment, for compliance proof). Calls `proceed()` only on
  // Accept, or on Decline too when the option's require_acceptance is
  // explicitly false (an FYI-only agreement that never blocks the flow).
  function _openAgreementModal(opt, proceed) {
    var ag = opt.agreement || {};
    var mode = ag.mode === "custom_text" ? "custom_text" : "static_page";
    agreementTitle.textContent = opt.label || "Agreement";
    agreementNote.style.display = "none";
    agreementBody.textContent = "…";
    agreementModal.style.display = "flex";

    function record(accepted, snapshot) {
      try {
        fetch(SERVER + "/api/terms-acceptance", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            visitor_id: VISITOR_ID,
            bot_id: state.bot_flow && state.bot_flow.id,
            option_label: opt.label || "",
            content_mode: mode,
            static_page_slug: ag.static_page_slug || "",
            content_snapshot: snapshot || "",
            accepted: !!accepted,
          }),
        }).catch(function () {});
      } catch (e) {}
    }

    function wire(snapshot) {
      agreementAccept.onclick = function () {
        agreementModal.style.display = "none";
        record(true, snapshot);
        proceed();
      };
      agreementDecline.onclick = function () {
        record(false, snapshot);
        if (ag.require_acceptance === false) {
          agreementModal.style.display = "none";
          proceed();
        } else {
          agreementNote.textContent = "You need to accept to continue.";
          agreementNote.style.display = "block";
        }
      };
      agreementClose.onclick = function () {
        agreementModal.style.display = "none";
      };
    }

    if (mode === "custom_text") {
      var text = ag.custom_text || "";
      agreementBody.textContent = text;
      wire(text);
    } else {
      fetch(SERVER + "/api/static-pages/" + encodeURIComponent(ag.static_page_slug || ""))
        .then(function (r) { if (!r.ok) throw new Error("not found"); return r.json(); })
        .then(function (data) {
          agreementBody.textContent = data.body || "";
          if (data.title) agreementTitle.textContent = data.title;
          wire(data.body || "");
        })
        .catch(function () {
          agreementBody.textContent = "This agreement's content could not be loaded.";
          wire("");
        });
    }
  }

  // ── Form flow (in-chat) ────────────────────────────────────────────────────
  function startFormInChat() {
    if (!state.form_data) return;
    state.form_active = true;
    state.form_step = 0;
    state.form_answers = {};
    // Greet with welcome text
    var welcome = state.form_data.welcome_text || state.form_data.name;
    appendMsg({
      sender_type: "bot",
      sender_name: state.form_data.name,
      content: welcome,
    });
    sendBotText(welcome, state.form_data.name);
    scrollBottom();
    setTimeout(function() { askNextFormField(); }, 500);
  }

  function askNextFormField() {
    var fields = state.form_data.fields;
    var step = state.form_step;
    if (step >= fields.length) { finishFormInChat(); return; }
    var field = fields[step];
    var total = fields.length;
    var qText = "(" + (step + 1) + "/" + total + ") " + field.label + (field.required ? " *" : "");

    appendMsg({ sender_type: "bot", sender_name: state.form_data.name, content: qText });
    sendBotText(qText, state.form_data.name);
    scrollBottom();

    if (field.field_type === "select" || field.field_type === "radio") {
      var opts = field.options || [];
      var optDiv = document.createElement("div");
      optDiv.className = "st-bot-options";
      opts.forEach(function(opt) {
        var btn = document.createElement("button");
        btn.className = "st-bot-btn";
        btn.textContent = opt.label;
        btn.addEventListener("click", function() {
          optDiv.remove();
          state.form_answers[String(field.id)] = opt.label;
          sendVisitorText(opt.label);
          if (opt.reply) {
            setTimeout(function() {
              appendMsg({ sender_type: "bot", sender_name: state.form_data.name, content: opt.reply });
              sendBotText(opt.reply, state.form_data.name);
              scrollBottom();
              setTimeout(function() { state.form_step++; askNextFormField(); }, 700);
            }, 450);
          } else {
            state.form_step++;
            setTimeout(function() { askNextFormField(); }, 350);
          }
        });
        optDiv.appendChild(btn);
      });
      messagesEl.appendChild(optDiv);
      scrollBottom();

    } else if (field.field_type === "rating") {
      var ratingDiv = document.createElement("div");
      ratingDiv.className = "st-bot-options";
      var starsRow = document.createElement("div");
      starsRow.style.cssText = "display:flex;gap:8px;padding:4px 14px 10px";
      for (var i = 1; i <= 5; i++) {
        (function(score) {
          var star = document.createElement("span");
          star.textContent = "⭐";
          star.style.cssText = "font-size:26px;cursor:pointer;opacity:.25;transition:opacity .15s;user-select:none";
          star.addEventListener("mouseover", function() {
            starsRow.querySelectorAll("span").forEach(function(s, idx) {
              s.style.opacity = idx < score ? "1" : "0.25";
            });
          });
          star.addEventListener("mouseout", function() {
            starsRow.querySelectorAll("span").forEach(function(s) { s.style.opacity = "0.25"; });
          });
          star.addEventListener("click", function() {
            ratingDiv.remove();
            state.form_answers[String(field.id)] = score + "/5 ⭐";
            sendVisitorText(score + "/5 ⭐");
            state.form_step++;
            setTimeout(function() { askNextFormField(); }, 350);
          });
          starsRow.appendChild(star);
        })(i);
      }
      ratingDiv.appendChild(starsRow);
      messagesEl.appendChild(ratingDiv);
      scrollBottom();

    } else {
      // text / email / phone / number / textarea
      // Intercept the next user send via state.form_active
      inputEl.placeholder = field.placeholder ||
        (field.field_type === "email" ? "Enter your email address..." :
         field.field_type === "phone" ? "Enter your phone number..." :
         field.field_type === "number" ? "Enter a number..." : "Type your answer...");
      if (window.innerWidth > 480) inputEl.focus();
    }
  }

  function finishFormInChat() {
    state.form_active = false;
    inputEl.placeholder = t("input_placeholder");

    var thanks = "✅ " + t("form_thanks");
    appendMsg({
      sender_type: "bot",
      sender_name: state.form_data.name,
      content: thanks,
    });
    sendBotText(thanks, state.form_data.name);
    scrollBottom();

    fetch(SERVER + "/api/form/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        form_id: state.form_data.id,
        visitor_id: VISITOR_ID,
        conversation_id: state.convId || null,
        answers: state.form_answers,
      }),
    }).catch(function() {});
  }

  // ── Handle incoming messages ───────────────────────────────────────────────
  function handleMessage(data) {
    if (data.type === "visitor_data_deleted") {
      // An admin wiped this visitor's data server-side. Reflect that live
      // instead of letting the visitor keep typing into a conversation that
      // no longer exists, and reset local consent state so the cookie
      // notice is shown fresh next load.
      inputEl.disabled = true;
      sendBtn.disabled = true;
      appendSystemMsg(t("data_deleted_msg"));
      scrollBottom();
      ["st_visitor_id", "st_visitor_name", "st_visitor_email",
       "st_widget_width", "st_bubble_dismiss_until",
       "st_cookie_consent", "st_cookie_ack",
       "st_pt_fired", "st_ann_shown", "st_ann_seen"].forEach(function (k) {
        localStorage.removeItem(k);
      });
      sessionStorage.removeItem("st_bubbles_dismissed");
      if (state.ws) { try { state.ws.close(); } catch (e) {} }
      setTimeout(function () { location.reload(); }, 1500);
      return;
    }
    if (data.type === "banned") {
      state.banned = true;
      state.ban_reason = data.reason || "";
      showBanUI();
      return;
    }
    if (data.type === "ban_lifted") {
      state.banned = false;
      inputEl.disabled = false;
      inputEl.placeholder = t("input_placeholder");
      var liftDiv = document.createElement("div");
      liftDiv.style.cssText = "margin:12px 16px;padding:12px;background:#dcfce7;border:1px solid #86efac;border-radius:10px;font-size:13px;color:#166534;text-align:center";
      liftDiv.textContent = t("ban_lifted");
      messagesEl.appendChild(liftDiv);
      scrollBottom();
      return;
    }
    if (data.type === "history") {
      state.convId = data.conversation_id;
      if (data.config) {
        if (data.config.color) applyColor(data.config.color);
        if (data.config.site_name) title.textContent = data.config.site_name;
        statusEl.textContent = data.config.agents_online ? t("status_online") : t("status_waiting_reply");
        state.agents_currently_online = !!data.config.agents_online;
      }
      messagesEl.innerHTML = "";
      var histMsgs = data.messages || [];
      var hasVisitorMsg = histMsgs.some(function (m) { return m.sender_type === "visitor"; });
      if (!histMsgs.length) {
        // Nothing persisted yet for this conversation — offer the form/bot/
        // welcome. Once any of these relay their text via sendBotText(),
        // history will never be empty again, so this branch won't re-fire
        // on later reconnects (no duplicate greetings).
        if (state.form_data) {
          startFormInChat();
        } else if (state.bot_flow) {
          showBotFlow();
        } else {
          appendWelcome();
        }
      } else {
        histMsgs.forEach(appendMsg);
        // Re-offer bot option buttons after a reconnect if the visitor
        // hasn't picked one yet (the greeting itself is already in history).
        if (!hasVisitorMsg && state.bot_flow) {
          renderBotOptions();
        }
      }
      // Deliver an engaged proactive trigger's message exactly once, after
      // whichever of the form/bot/welcome/history branches above ran —
      // sendBotText() below persists it, so it shows up in history on any
      // later reconnect instead of re-firing from this flag.
      if (state.pending_proactive_trigger) {
        var pendingTrigger = state.pending_proactive_trigger;
        state.pending_proactive_trigger = null;
        var ptSenderName = pendingTrigger.sender_name || "Bot";
        appendMsg({ sender_type: "bot", sender_name: ptSenderName, content: pendingTrigger.message_text });
        sendBotText(pendingTrigger.message_text, ptSenderName);
      }
      scrollBottom();

    } else if (data.type === "conversation_started") {
      // Server created the conversation on our first message; remember its id
      // so rating / form submission can reference it within this same session.
      state.convId = data.conversation_id;

    } else if (data.type === "message") {
      appendMsg(data.message);
      maybeScrollBottom();
      if (!state.open || document.hidden) {
        addUnread();
        playSound();
        showNotification(data.message);
      } else {
        // Window already open — mark as read immediately so the agent sees ✓✓
        // without the visitor needing to close and reopen the chat.
        if (state.ws && state.ws.readyState === 1) {
          state.ws.send(JSON.stringify({ type: "read" }));
        }
        // Visitor is on a different tab (Home/Help) — badge the Chat tab
        // itself, distinct from the floating-launcher badge above.
        if (state.active_tab !== "chat") {
          addChatTabUnread();
          playSound();
        }
      }

    } else if (data.type === "message_ack") {
      markMessageSent(data.client_id, data.message);

    } else if (data.type === "agent_typing") {
      typingEl.textContent = (data.agent_name || t("status_online")) + " " + t("typing_suffix");
      clearTimeout(state.typing_timer);
      state.typing_timer = setTimeout(function () { typingEl.textContent = ""; }, 3000);

    } else if (data.type === "conversation_closed") {
      state.conv_closed = true;
      statusEl.textContent = t("status_closed");
      inputEl.disabled = true;
      sendBtn.disabled = true;
      appendSystemMsg(t("conv_closed_msg"));
      if (!state.rating_submitted && data.request_rating !== false) {
        ratingForm.style.display = "flex";
      }

    } else if (data.type === "conversation_assigned") {
      statusEl.textContent = t("status_connected");
    } else if (data.type === "messages_read") {
      messagesEl.querySelectorAll(".st-msg.visitor .st-read-status").forEach(function(el) {
        el.textContent = "✓✓";
        el.style.color = "#22c55e";
        el.style.cursor = "";
        el.title = "";
        el.onclick = null;
      });
      // If anything was still "sending", the agent reading the conversation
      // proves it reached the server — clear pending timers so they can't
      // later flip an already-delivered message to "failed".
      Object.keys(state.pending_acks).forEach(function (cid) {
        clearTimeout(state.pending_acks[cid].timer);
        delete state.pending_acks[cid];
      });
    } else if (data.type === "agent_online" || data.type === "assigned_agent_online") {
      // "agent_online" is the global broadcast (fires only on the 0->1
      // transition, any agent). "assigned_agent_online" is targeted: sent
      // only to a visitor whose conversation is durably assigned to the
      // specific agent who just reconnected, even if other agents were
      // already online and the global broadcast stayed silent.
      state.agents_currently_online = true;
      statusEl.textContent = t("status_online");
      // If in wait mode, switch to chat
      if (state.waiting) {
        state.waiting = false;
        waitMode.style.display = "none";
        showChat();
      }
    } else if (data.type === "agent_offline" || data.type === "assigned_agent_offline") {
      // "agent_offline" is the global broadcast sent only when the last
      // agent disconnects. "assigned_agent_offline" is targeted: sent only
      // to a visitor whose own assigned agent just went offline, even while
      // other agents remain online.
      statusEl.textContent = t("status_agent_left");
      if (state.agents_currently_online) {
        state.agents_currently_online = false;
        appendSystemMsg(t("agent_left_notice"));
        scrollBottom();
      }
    } else if (data.type === "email_verification_sent") {
      appendSystemMsg(t("email_verification_sent"));
      scrollBottom();
    } else if (data.type === "email_verified") {
      appendSystemMsg(t("email_verified"));
      scrollBottom();
    } else if (data.type === "settings_changed") {
      // Apply live config updates from admin panel without requiring reconnect
      if (data.config) {
        if (data.config.color) { cfg.color = data.config.color; applyColor(data.config.color); }
        if (data.config.site_name) { cfg.site_name = data.config.site_name; title.textContent = data.config.site_name; }
        if (data.config.welcome_message) cfg.welcome_message = data.config.welcome_message;
        if (data.config.widget_logo_url) applyLogo(data.config.widget_logo_url);
        if (data.config.widget_size_mode) applySizeMode(data.config.widget_size_mode);
      }
    } else if (data.type === "template_changed") {
      // A new widget template was applied/reverted from the admin panel —
      // re-skin live, no reconnect required.
      if (data.config && data.config.template_widget_css !== undefined) {
        cfg.template_key = data.config.template_key || "";
        applyTemplateSkin(data.config.template_widget_css);
        applyTemplateScript(data.config.template_widget_js || "");
      }
    }
  }

  function appendWelcome() {
    appendSystemMsg(cfg.welcome_message);
  }

  function appendMsg(msg) {
    if (!msg) return;
    var div = document.createElement("div");
    div.className = "st-msg " + (msg.sender_type || "agent");
    if (msg.client_id) div.dataset.clientId = msg.client_id;

    // Agent/bot avatar (initial letter) shown left of the bubble
    if (msg.sender_type === "agent" || msg.sender_type === "bot") {
      var av = document.createElement("div");
      av.className = "st-msg-avatar";
      av.textContent = (msg.sender_name || "?").charAt(0).toUpperCase();
      av.style.cssText = "width:28px;height:28px;border-radius:50%;display:flex;align-items:center;" +
        "justify-content:center;font-size:12px;font-weight:700;color:#fff;flex-shrink:0;margin-top:2px;" +
        "background:" + (msg.sender_type === "bot" ? "#10b981" : (msg._avatar_color || cfg.color)) + ";";
      div.appendChild(av);
    }

    var bubble = document.createElement("div");
    bubble.className = "st-bubble";

    if (msg.sender_type === "visitor") {
      bubble.style.background = cfg.color;
    }

    if (msg.file_url) {
      var isImage = /\.(jpg|jpeg|png|gif|webp)$/i.test(msg.file_name || msg.file_url);
      var fileHref = SERVER + msg.file_url + (msg.file_url.indexOf("?") === -1 ? "?" : "&") + "vid=" + encodeURIComponent(VISITOR_ID);
      if (isImage) {
        var img = document.createElement("img");
        img.className = "st-img";
        img.src = fileHref;
        img.alt = msg.file_name || "Image";
        img.onclick = function () { window.open(fileHref, "_blank"); };
        bubble.appendChild(img);
      } else {
        var link = document.createElement("a");
        link.className = "st-file";
        link.href = fileHref;
        link.target = "_blank";
        link.textContent = "📎 " + (msg.file_name || "File");
        bubble.appendChild(link);
      }
    } else if (msg.content) {
      bubble.innerHTML = renderMarkdown(msg.content);
    }

    div.appendChild(bubble);

    if (msg.sender_type !== "visitor" && msg.sender_name) {
      var name = document.createElement("div");
      name.className = "st-name";
      name.textContent = msg.sender_name + (msg._department_name ? " · " + msg._department_name : "");
      div.insertBefore(name, bubble);
    }

    if (msg.created_at) {
      var time = document.createElement("div");
      time.className = "st-time";
      time.textContent = formatTime(msg.created_at);
      div.appendChild(time);
    }

    if (msg.sender_type === "visitor") {
      var readStatus = document.createElement("div");
      readStatus.className = "st-read-status";
      if (msg.status === "pending") {
        readStatus.textContent = "🕓";
        readStatus.title = t("msg_sending");
      } else if (msg.status === "failed") {
        readStatus.textContent = "⚠";
        readStatus.style.color = "#ef4444";
        readStatus.style.cursor = "pointer";
        readStatus.title = t("msg_failed");
      } else {
        readStatus.textContent = msg.is_read ? "✓✓" : "✓";
        if (msg.is_read) readStatus.style.color = "#22c55e";
      }
      div.appendChild(readStatus);
    }

    messagesEl.appendChild(div);
    return div;
  }

  function appendSystemMsg(text) {
    appendMsg({ sender_type: "system", content: text });
  }

  function scrollBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
    state.at_bottom = true;
    state.new_msg_count = 0;
    scrollBtn.classList.remove("show");
  }

  function maybeScrollBottom() {
    if (state.at_bottom) {
      scrollBottom();
    } else {
      state.new_msg_count++;
      scrollBtn.classList.add("show");
      scrollBadge.textContent = state.new_msg_count;
      scrollBadge.classList.remove("hidden");
    }
  }

  function formatTime(iso) {
    try {
      var d = new Date(iso);
      return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    } catch (e) { return ""; }
  }

  // ── Send ──────────────────────────────────────────────────────────────────
  function sendMessage() {
    var content = inputEl.value.trim();
    if (!content) return;

    // Capture as a form answer
    if (state.form_active && state.form_data) {
      var fields = state.form_data.fields;
      var field = fields[state.form_step];
      if (field) {
        state.form_answers[String(field.id)] = content;
        sendVisitorText(content);
        inputEl.value = "";
        inputEl.style.height = "";
        inputEl.placeholder = t("input_placeholder");
        state.form_step++;
        setTimeout(function() { askNextFormField(); }, 350);
        return;
      }
    }

    sendVisitorText(content);

    inputEl.value = "";
    inputEl.style.height = "";
    sendBtn.disabled = false;
  }

  function flushPending() {
    if (!state.ws || state.ws.readyState !== 1) return;
    // Send the first message immediately; stagger subsequent ones by 80 ms.
    // This gives the server time to run _ensure_conversation and reply with
    // conversation_started before the next message arrives, preventing the
    // race condition where two rapid messages both see conv=None and each
    // trigger a separate Conversation.create() — producing two conversations.
    (function drainNext() {
      if (!state.pending.length) return;
      if (!state.ws || state.ws.readyState !== 1) return;
      state.ws.send(JSON.stringify(state.pending.shift()));
      if (state.pending.length) setTimeout(drainNext, 80);
    })();
  }

  sendBtn.addEventListener("click", sendMessage);

  inputEl.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });

  inputEl.addEventListener("input", function () {
    this.style.height = "";
    this.style.height = Math.min(this.scrollHeight, 120) + "px";
    if (state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify({ type: "typing" }));
    }
  });

  // ── File upload ───────────────────────────────────────────────────────────
  fileInput.addEventListener("change", function () {
    var file = this.files[0];
    if (!file) return;
    var formData = new FormData();
    formData.append("file", file);
    fetch(SERVER + "/api/files/upload/visitor/" + VISITOR_ID, {
      method: "POST",
      body: formData,
    }).then(function (r) {
      if (!r.ok) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          throw new Error((d && d.detail) || "Upload failed");
        });
      }
      return r.json();
    }).then(function (data) {
      fileInput.value = "";
      appendMsg({
        sender_type: "visitor",
        content: "",
        file_url: data.url,
        file_name: data.filename,
        created_at: new Date().toISOString(),
      });
      scrollBottom();
    }).catch(function (e) {
      appendSystemMsg(t("file_failed") + e.message);
    });
  });

  // ── Unread badge ──────────────────────────────────────────────────────────
  function addUnread() {
    state.unread++;
    badge.textContent = state.unread > 9 ? "9+" : String(state.unread);
    badge.classList.remove("hidden");
    document.title = "(" + state.unread + ") " + document.title.replace(/^\(\d+\+?\) /, "");
  }

  function clearUnread() {
    state.unread = 0;
    badge.classList.add("hidden");
    document.title = document.title.replace(/^\(\d+\+?\) /, "");
  }

  // Separate badge on the Chat tab itself, for when the widget is open but
  // the visitor is on Home/Help while a chat message arrives — distinct
  // from the floating-launcher badge above (#st-badge/state.unread), which
  // only applies while the widget is fully closed/hidden.
  function addChatTabUnread() {
    state.chat_tab_unread++;
    tabChatBadge.textContent = state.chat_tab_unread > 9 ? "9+" : String(state.chat_tab_unread);
    tabChatBadge.classList.remove("hidden");
  }

  function clearChatTabUnread() {
    state.chat_tab_unread = 0;
    tabChatBadge.classList.add("hidden");
  }

  // ── Notification ──────────────────────────────────────────────────────────
  function showNotification(msg) {
    if (!("Notification" in window)) return;
    if (Notification.permission === "granted") {
      new Notification(cfg.site_name + " - " + t("notif_new_msg"), {
        body: msg.content || t("notif_file"),
        icon: SERVER + "/static/icon.png",
      });
    } else if (Notification.permission !== "denied") {
      Notification.requestPermission();
    }
  }

  function playSound() {
    if (!cfg.notification_sound) return;
    try {
      var ctx = new (window.AudioContext || window.webkitAudioContext)();
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.1, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.3);
      osc.start(ctx.currentTime);
      osc.stop(ctx.currentTime + 0.3);
    } catch (e) {}
  }

  // ── Page visibility ───────────────────────────────────────────────────────
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && state.open) clearUnread();
  });

  // ── Mark messages read when window opens ─────────────────────────────────
  win.addEventListener("transitionend", function () {
    if (state.open && state.ws && state.ws.readyState === 1) {
      state.ws.send(JSON.stringify({ type: "read" }));
    }
  });

  // ── Public API for External Auth Bridge (BETA) ───────────────────────────
  // Only meaningful when an admin has enabled External Auth on the server —
  // a site that never calls this behaves exactly as before. Shape mirrors
  // server/external_auth.py's verify() payload for each mode:
  //   JWT modes (hmac_secret/public_key/jwks_url) and webhook: {token}
  //   simple_hash mode: {user_id, name, email, hash}
  window.ReolaSupport = window.ReolaSupport || {};
  window.ReolaSupport.setAuthToken = function (token) {
    state.auth = token ? { token: String(token) } : null;
  };
  window.ReolaSupport.setAuthPayload = function (payload) {
    state.auth = payload && typeof payload === "object" ? payload : null;
  };
  if (window.REOLA_SUPPORT_AUTH && typeof window.REOLA_SUPPORT_AUTH === "object") {
    state.auth = window.REOLA_SUPPORT_AUTH;
  }

})();
