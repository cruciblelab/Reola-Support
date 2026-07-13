// app.moderation.js — Offline messages, ban appeals, and IP/visitor blacklist.
// Extracted from index.html; all files share one global scope and load in order.

// ── Offline Messages ──────────────────────────────────────────────────────────
function loadOfflineMsgs() {
  api("GET", "/offline-messages").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("offline-msgs-tbody").innerHTML = list.map(function(m) {
      var t = m.created_at ? new Date(m.created_at).toLocaleString() : "";
      return '<tr style="' + (m.is_read ? "" : "font-weight:600;background:#fffbeb") + '">' +
        '<td>' + escHtml(m.visitor_name || "-") + '</td>' +
        '<td>' + escHtml(m.visitor_email || "-") + '</td>' +
        '<td style="max-width:300px">' + escHtml(m.message) + '</td>' +
        '<td style="font-size:11px;max-width:150px;word-break:break-all"><a href="' + escHtml(safeHref(m.page_url)) + '" target="_blank">' + escHtml(m.page_url) + '</a></td>' +
        '<td style="font-size:11px">' + t + '</td>' +
        '<td>' + (!m.is_read ? '<button class="btn-sm success" onclick="markOfflineRead(' + m.id + ')">Mark Read</button>' : '<span style="color:#94a3b8;font-size:11px">✓ Read</span>') + '</td>' +
        '</tr>';
    }).join("") || '<tr><td colspan="6" style="text-align:center;color:#94a3b8;padding:20px">No offline messages.</td></tr>';
  });
}

function markOfflineRead(id) {
  api("PATCH", "/offline-messages/" + id + "/read").then(function() { loadOfflineMsgs(); });
}

// ── Ban Appeals ───────────────────────────────────────────────────────────────
function loadAppeals() {
  api("GET", "/appeals").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    var el = document.getElementById("appeals-list");
    if (!list.length) {
      el.innerHTML = '<div style="color:#94a3b8;text-align:center;padding:40px 0">No appeals yet.</div>';
      return;
    }
    el.innerHTML = list.map(function(a) {
      var d = a.created_at ? new Date(a.created_at).toLocaleString() : "";
      var statusColor = a.status === "accepted" ? "#166534" : a.status === "rejected" ? "#991b1b" : "#92400e";
      var statusBg = a.status === "accepted" ? "#dcfce7" : a.status === "rejected" ? "#fef2f2" : "#fefce8";
      var btns = a.status === "pending"
        ? '<button class="btn-sm" style="background:#22c55e;color:#fff;border:none" onclick="resolveAppeal(' + a.id + ',\'accept\')">Accept (Unban)</button> ' +
          '<button class="btn-sm danger" onclick="resolveAppeal(' + a.id + ',\'reject\')">Reject</button>'
        : "";
      return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">' +
        '<div style="font-size:12px;color:#64748b">' + escHtml(d) + '</div>' +
        '<span style="font-size:11px;padding:2px 10px;border-radius:20px;background:' + statusBg + ';color:' + statusColor + '">' + a.status.toUpperCase() + '</span>' +
        '</div>' +
        '<div style="font-size:12px;color:#64748b;margin-bottom:4px">IP: <code>' + escHtml(a.ip || "-") + '</code> &nbsp; Visitor ID: <code>' + escHtml(a.visitor_id || "-") + '</code></div>' +
        '<div style="background:#f8fafc;border-radius:8px;padding:10px;font-size:13px;color:#1e293b;margin:8px 0;min-height:36px">' + escHtml(a.message || "(no message)") + '</div>' +
        (btns ? '<div style="margin-top:8px">' + btns + '</div>' : '') +
        '</div>';
    }).join("");
  });
}

function resolveAppeal(id, action) {
  var label = action === "accept" ? "Accept this appeal and unban the visitor?" : "Reject this appeal?";
  if (!confirm(label)) return;
  api("POST", "/appeals/" + id + "/" + action).then(function() {
    toast(action === "accept" ? "Appeal accepted, visitor unbanned" : "Appeal rejected");
    loadAppeals();
    refreshAppealsBadge();
  }).catch(function(e) { toast("Error", "error"); });
}

function refreshAppealsBadge() {
  api("GET", "/appeals/pending-count").then(function(d) {
    var badge = document.getElementById("appeals-badge");
    if (!badge) return;
    if (d.count > 0) {
      badge.textContent = d.count;
      badge.style.display = "";
    } else {
      badge.style.display = "none";
    }
  }).catch(function(){});
}

// ── Blacklist ─────────────────────────────────────────────────────────────────
function loadBlacklist() {
  api("GET", "/blacklist").then(function(data) {
    var tbody = document.getElementById("bl-tbody");
    var list = Array.isArray(data) ? data : [];
    tbody.innerHTML = list.map(function(b) {
      var d = b.created_at ? new Date(b.created_at).toLocaleDateString() : "";
      var kindLabel = b.kind === "visitor" ? "🆔 Visitor ID" : "🌐 IP";
      return '<tr>' +
        '<td>' + kindLabel + '</td>' +
        '<td style="font-weight:600;font-family:monospace;font-size:11px;word-break:break-all">' + escHtml(b.ip) + '</td>' +
        '<td>' + escHtml(b.reason || "-") + '</td>' +
        '<td>' + d + '</td>' +
        '<td><button class="btn-sm danger" onclick="removeBlacklist(' + b.id + ')">Remove</button></td>' +
        '</tr>';
    }).join("") || '<tr><td colspan="5" style="color:#94a3b8;text-align:center;padding:20px">List is empty.</td></tr>';
  });
}

function addBlacklist() {
  var ip = document.getElementById("new-bl-ip").value.trim();
  var reason = document.getElementById("new-bl-reason").value.trim();
  var kind = document.getElementById("new-bl-kind").value;
  if (!ip) { toast("Value is required", "error"); return; }
  api("POST", "/blacklist", { ip, reason, kind }).then(function() {
    document.getElementById("new-bl-ip").value = "";
    document.getElementById("new-bl-reason").value = "";
    toast(kind === "visitor" ? "Visitor ID blocked" : "IP blocked");
    loadBlacklist();
  });
}

function removeBlacklist(id) {
  if (!confirm("Remove this entry?")) return;
  api("DELETE", "/blacklist/" + id).then(function() { toast("Removed"); loadBlacklist(); });
}
