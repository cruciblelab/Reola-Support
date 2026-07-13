// app.legalconsents.js — Accept/decline log viewer for a bot's "agreement"
// option button (see app.bots.js's agreement editor, server/database.py's
// TermsAcceptanceLog). Mirrors app.cookies.js's consent-log viewer.

function loadLegalConsents() {
  api("GET", "/terms-acceptances").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    var tbody = document.getElementById("lc-tbody");
    tbody.innerHTML = list.map(function(r) {
      var d = r.created_at ? new Date(r.created_at).toLocaleString() : "";
      var decision = r.accepted
        ? '<span style="color:#16a34a;font-weight:600">Accepted</span>'
        : '<span style="color:#dc2626;font-weight:600">Declined</span>';
      return '<tr>' +
        '<td style="font-family:monospace;font-size:11px;word-break:break-all">' + escHtml(r.visitor_id) + '</td>' +
        '<td style="font-size:12px">' + escHtml(r.option_label || "—") + '</td>' +
        '<td style="font-size:12px">' + escHtml(r.content_mode) + (r.static_page_slug ? " (" + escHtml(r.static_page_slug) + ")" : "") + '</td>' +
        '<td style="font-size:12px">' + decision + '</td>' +
        '<td style="font-size:12px">' + d + '</td>' +
        '<td><button class="btn-sm" onclick="_viewLegalConsentSnapshot(' + r.id + ')">View text</button></td>' +
        '</tr>';
    }).join("") || '<tr><td colspan="6" style="color:#94a3b8;text-align:center;padding:20px">No consent records yet.</td></tr>';
    window._legalConsents = list;
  }).catch(function() {});
}

function _viewLegalConsentSnapshot(id) {
  var r = (window._legalConsents || []).find(function(x) { return x.id === id; });
  if (!r) return;
  alert((r.content_snapshot || "(empty)"));
}

function clearLegalConsents() {
  if (!confirm("Clear all legal consent records? This cannot be undone.")) return;
  api("DELETE", "/terms-acceptances").then(function() { toast("Consent log cleared"); loadLegalConsents(); });
}
