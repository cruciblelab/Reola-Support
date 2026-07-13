// app.proactive.js — Proactive Triggers: page/dwell-time bot messages shown
// to visitors who linger on a matching URL, before they've started chatting.
// Extracted from index.html; all files share one global scope and load in order.

var allProactiveTriggers = [];
var ptEditId = null;

function loadProactiveTriggers() {
  return api("GET", "/proactive-triggers").then(function(data) {
    allProactiveTriggers = Array.isArray(data) ? data : [];
    renderProactiveTriggersList();
  });
}

function renderProactiveTriggersList() {
  var el = document.getElementById("proactive-triggers-list");
  if (!el) return;
  if (!allProactiveTriggers.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No proactive triggers yet. Use "+ New Trigger" to add one.</div>';
    return;
  }
  el.innerHTML = allProactiveTriggers.map(function(t) {
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:10px">' +
      '<div style="display:flex;align-items:flex-start;gap:10px">' +
        '<div style="flex:1">' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(t.name) + (t.is_enabled ? '' : ' <span style="font-size:11px;color:#94a3b8">(disabled)</span>') + '</div>' +
          '<div style="font-size:12px;color:#64748b;margin-top:4px">When URL matches <code style="background:#f1f5f9;border-radius:4px;padding:1px 5px">' + escHtml(t.url_pattern) + '</code> for ' + t.time_on_page_seconds + 's</div>' +
          '<div style="font-size:12px;color:#475569;margin-top:6px;background:#f8fafc;border-radius:8px;padding:8px 10px">' +
            '<strong>' + escHtml(t.sender_name || "Bot") + ':</strong> ' + escHtml(t.message_text) +
          '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px;flex-shrink:0">' +
          '<button class="btn-sm" onclick="openProactiveTriggerModal(' + t.id + ')">Edit</button>' +
          '<button class="btn-sm" onclick="toggleProactiveTriggerEnabled(' + t.id + ',' + (!t.is_enabled) + ')">' + (t.is_enabled ? 'Disable' : 'Enable') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteProactiveTrigger(' + t.id + ')">Delete</button>' +
        '</div>' +
      '</div>' +
    '</div>';
  }).join("");
}

function toggleProactiveTriggerEnabled(id, enabled) {
  api("PATCH", "/proactive-triggers/" + id, { is_enabled: enabled }).then(function() { loadProactiveTriggers(); });
}

function deleteProactiveTrigger(id) {
  if (!confirm("Delete this proactive trigger?")) return;
  api("DELETE", "/proactive-triggers/" + id).then(function() { toast("Trigger deleted"); loadProactiveTriggers(); });
}

function openProactiveTriggerModal(id) {
  var t = id ? allProactiveTriggers.find(function(x) { return x.id === id; }) : null;
  ptEditId = t ? t.id : null;
  document.getElementById("proactive-trigger-modal-title").textContent = t ? "Edit Trigger" : "New Trigger";
  document.getElementById("pt-name").value = t ? t.name : "";
  document.getElementById("pt-url-pattern").value = t ? t.url_pattern : "*";
  document.getElementById("pt-seconds").value = t ? t.time_on_page_seconds : 10;
  document.getElementById("pt-sender-name").value = t ? t.sender_name : "";
  document.getElementById("pt-message").value = t ? t.message_text : "";
  document.getElementById("pt-is-enabled").checked = t ? !!t.is_enabled : true;
  document.getElementById("proactive-trigger-modal").classList.add("open");
}

function saveProactiveTrigger() {
  var name = document.getElementById("pt-name").value.trim();
  var messageText = document.getElementById("pt-message").value.trim();
  if (!name) { toast("Trigger name is required", "error"); return; }
  if (!messageText) { toast("Message text is required", "error"); return; }
  var body = {
    name: name,
    url_pattern: document.getElementById("pt-url-pattern").value.trim() || "*",
    time_on_page_seconds: parseInt(document.getElementById("pt-seconds").value) || 10,
    sender_name: document.getElementById("pt-sender-name").value.trim(),
    message_text: messageText,
    is_enabled: document.getElementById("pt-is-enabled").checked,
  };
  var req = ptEditId ? api("PATCH", "/proactive-triggers/" + ptEditId, body) : api("POST", "/proactive-triggers", body);
  req.then(function() {
    toast(ptEditId ? "Trigger updated" : "Trigger created");
    closeModal("proactive-trigger-modal");
    loadProactiveTriggers();
  });
}
