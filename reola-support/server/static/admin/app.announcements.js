// app.announcements.js — News & Notifications: admin-authored content items
// shown in the widget's Home tab and, optionally, as an automatic floating
// bubble while the widget is closed. Deliberately separate from Proactive
// Triggers (app.proactive.js) — different content/dedup system, see
// server/routes/admin/announcements.py for the back-end rationale.

var allAnnouncements = [];
var annEditId = null;

function loadAnnouncements() {
  return api("GET", "/announcements").then(function(data) {
    allAnnouncements = Array.isArray(data) ? data : [];
    renderAnnouncementsList();
  });
}

function renderAnnouncementsList() {
  var el = document.getElementById("announcements-list");
  if (!el) return;
  if (!allAnnouncements.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No news or notifications yet. Use "+ New" to add one.</div>';
    return;
  }
  el.innerHTML = allAnnouncements.map(function(a) {
    var kindLabel = a.kind === "news" ? "📰 News" : "🔔 Notification";
    var flags = [];
    if (!a.is_published) flags.push('<span style="font-size:11px;color:#94a3b8">(unpublished)</span>');
    if (a.show_as_bubble) flags.push('<span style="font-size:11px;color:#64748b">bubble: ' + escHtml(a.display_rule) + '</span>');
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:10px">' +
      '<div style="display:flex;align-items:flex-start;gap:10px">' +
        '<div style="font-size:22px;flex-shrink:0">' + escHtml(a.icon_emoji || "📣") + '</div>' +
        '<div style="flex:1">' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(a.title) + '</div>' +
          '<div style="font-size:12px;color:#64748b;margin-top:2px">' + kindLabel + (flags.length ? " · " + flags.join(" · ") : "") + '</div>' +
          '<div style="font-size:12px;color:#475569;margin-top:6px;background:#f8fafc;border-radius:8px;padding:8px 10px;white-space:pre-wrap">' + escHtml(a.body) + '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px;flex-shrink:0">' +
          '<button class="btn-sm" onclick="openAnnouncementModal(' + a.id + ')">Edit</button>' +
          '<button class="btn-sm" onclick="toggleAnnouncementPublished(' + a.id + ',' + (!a.is_published) + ')">' + (a.is_published ? 'Unpublish' : 'Publish') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteAnnouncement(' + a.id + ')">Delete</button>' +
        '</div>' +
      '</div>' +
    '</div>';
  }).join("");
}

function toggleAnnouncementPublished(id, published) {
  api("PATCH", "/announcements/" + id, { is_published: published }).then(function() { loadAnnouncements(); });
}

function deleteAnnouncement(id) {
  if (!confirm("Delete this item?")) return;
  api("DELETE", "/announcements/" + id).then(function() { toast("Deleted"); loadAnnouncements(); });
}

function openAnnouncementModal(id) {
  var a = id ? allAnnouncements.find(function(x) { return x.id === id; }) : null;
  annEditId = a ? a.id : null;
  document.getElementById("announcement-modal-title").textContent = a ? "Edit Item" : "New Item";
  document.getElementById("ann-kind").value = a ? a.kind : "news";
  document.getElementById("ann-title").value = a ? a.title : "";
  document.getElementById("ann-icon").value = a ? a.icon_emoji : "📣";
  document.getElementById("ann-body").value = a ? a.body : "";
  document.getElementById("ann-is-published").checked = a ? !!a.is_published : true;
  document.getElementById("ann-show-as-bubble").checked = a ? !!a.show_as_bubble : true;
  document.getElementById("ann-url-pattern").value = a ? a.url_pattern : "*";
  document.getElementById("ann-seconds").value = a ? a.time_on_page_seconds : 10;
  document.getElementById("ann-display-rule").value = a ? a.display_rule : "throttle";
  document.getElementById("ann-throttle-hours").value = a ? a.throttle_hours : 24;
  document.getElementById("ann-sort-order").value = a ? a.sort_order : 0;
  document.getElementById("announcement-modal").classList.add("open");
}

function saveAnnouncement() {
  var title = document.getElementById("ann-title").value.trim();
  if (!title) { toast("Title is required", "error"); return; }
  var body = {
    kind: document.getElementById("ann-kind").value,
    title: title,
    body: document.getElementById("ann-body").value.trim(),
    icon_emoji: document.getElementById("ann-icon").value.trim() || "📣",
    is_published: document.getElementById("ann-is-published").checked,
    show_as_bubble: document.getElementById("ann-show-as-bubble").checked,
    url_pattern: document.getElementById("ann-url-pattern").value.trim() || "*",
    time_on_page_seconds: parseInt(document.getElementById("ann-seconds").value) || 0,
    display_rule: document.getElementById("ann-display-rule").value,
    throttle_hours: parseInt(document.getElementById("ann-throttle-hours").value) || 24,
    sort_order: parseInt(document.getElementById("ann-sort-order").value) || 0,
  };
  var req = annEditId ? api("PATCH", "/announcements/" + annEditId, body) : api("POST", "/announcements", body);
  req.then(function() {
    toast(annEditId ? "Item updated" : "Item created");
    closeModal("announcement-modal");
    loadAnnouncements();
  });
}
