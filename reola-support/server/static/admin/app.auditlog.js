// app.auditlog.js — Admin audit log table.
// Extracted from index.html; all files share one global scope and load in order.

function loadAuditLog() {
  api("GET", "/audit-log").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("audit-tbody").innerHTML = list.map(function(l) {
      var t = l.created_at ? new Date(l.created_at).toLocaleString() : "";
      return '<tr>' +
        '<td>' + escHtml(l.agent_name) + '</td>' +
        '<td><code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(l.action) + '</code></td>' +
        '<td>' + escHtml(l.target_type) + (l.target_id ? ' #' + l.target_id : '') + '</td>' +
        '<td style="max-width:200px">' + escHtml(l.details || "-") + '</td>' +
        '<td style="font-size:11px">' + t + '</td>' +
        '</tr>';
    }).join("") || '<tr><td colspan="5" style="text-align:center;color:#94a3b8;padding:20px">No log entries.</td></tr>';
  });
}
