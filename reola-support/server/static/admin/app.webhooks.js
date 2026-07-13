// app.webhooks.js — Outgoing webhooks (create/test/toggle/delete).
// Extracted from index.html; all files share one global scope and load in order.

function loadWebhooks() {
  api("GET", "/webhooks").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("webhooks-list").innerHTML = list.map(function(w) {
      return '<div class="settings-section" style="max-width:700px;margin-bottom:12px">' +
        '<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">' +
        '<strong>' + escHtml(w.name) + '</strong>' +
        '<span style="background:#e2e8f0;padding:2px 8px;border-radius:10px;font-size:11px">' + escHtml(w.type) + '</span>' +
        (w.has_secret ? '<span style="background:#e0e7ff;color:#3730a3;padding:2px 8px;border-radius:10px;font-size:11px">🔒 Signed</span>' : '') +
        (w.is_enabled ? '<span style="background:#d1fae5;color:#065f46;padding:2px 8px;border-radius:10px;font-size:11px">Active</span>' :
          '<span style="background:#fee2e2;color:#dc2626;padding:2px 8px;border-radius:10px;font-size:11px">Inactive</span>') +
        '<div style="margin-left:auto;display:flex;gap:6px">' +
        '<button class="btn-sm" onclick="testWebhook(' + w.id + ')">Test</button>' +
        '<button class="btn-sm" onclick="setWebhookSecret(' + w.id + ')">' + (w.has_secret ? 'Change Secret' : 'Set Secret') + '</button>' +
        '<button class="btn-sm" onclick="toggleWebhook(' + w.id + ',' + !w.is_enabled + ')">' + (w.is_enabled ? 'Disable' : 'Enable') + '</button>' +
        '<button class="btn-sm danger" onclick="deleteWebhook(' + w.id + ')">Delete</button>' +
        '</div></div>' +
        '<div style="font-size:12px;color:#64748b;word-break:break-all">' + escHtml(w.url) + '</div>' +
        '</div>';
    }).join("") || '<p style="color:#94a3b8">No webhooks yet.</p>';
  });
}

function createWebhook() {
  var name = document.getElementById("wh-name").value.trim();
  var type = document.getElementById("wh-type").value;
  var url = document.getElementById("wh-url").value.trim();
  var tgChat = document.getElementById("wh-tg-chat").value.trim();
  var events = document.getElementById("wh-events").value.trim();
  var secret = document.getElementById("wh-secret").value;
  if (!url) { toast("URL is required", "error"); return; }
  api("POST", "/webhooks", { name: name||"Webhook", type: type, url: url, telegram_chat_id: tgChat, events_json: events, secret: secret }).then(function() {
    toast("Webhook added");
    document.getElementById("wh-url").value = "";
    document.getElementById("wh-tg-chat").value = "";
    document.getElementById("wh-secret").value = "";
    loadWebhooks();
  });
}

function setWebhookSecret(id) {
  var secret = prompt("New signing secret (leave blank to remove signing):", "");
  if (secret === null) return;
  api("PATCH", "/webhooks/" + id, { secret: secret }).then(function() {
    toast(secret ? "Signing secret updated" : "Signing secret removed");
    loadWebhooks();
  });
}

function testWebhook(id) {
  api("POST", "/webhooks/" + id + "/test").then(function() { toast("Test sent"); });
}

function toggleWebhook(id, enabled) {
  api("PATCH", "/webhooks/" + id, { is_enabled: enabled }).then(function() { loadWebhooks(); });
}

function deleteWebhook(id) {
  if (!confirm("Delete this webhook?")) return;
  api("DELETE", "/webhooks/" + id).then(function() { toast("Deleted"); loadWebhooks(); });
}
