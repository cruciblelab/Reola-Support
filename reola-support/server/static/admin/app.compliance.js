// app.compliance.js — Automated data-retention purge + legal holds.
// Gated by the "delete_data" permission.

function loadCompliance() {
  api("GET", "/compliance/retention").then(function(cfg) {
    document.getElementById("comp-retention-enabled").checked = !!cfg.enabled;
    document.getElementById("comp-retention-days").value = cfg.days || 365;
    var status = document.getElementById("comp-retention-status");
    var last = cfg.last_run_at ? new Date(cfg.last_run_at).toLocaleString() : "never";
    status.textContent = "Last run: " + last + (cfg.last_run_count ? " (" + cfg.last_run_count + " visitors purged)" : "");
  });
  loadLegalHolds();
}

function saveRetentionPolicy() {
  var enabled = document.getElementById("comp-retention-enabled").checked;
  var days = parseInt(document.getElementById("comp-retention-days").value, 10);
  var body = { enabled: enabled };
  if (!isNaN(days)) body.days = days;
  api("PATCH", "/compliance/retention", body).then(function(cfg) {
    document.getElementById("comp-retention-days").value = cfg.days;
    toast("Retention policy saved");
  }).catch(function() { toast("Failed to save retention policy", "error"); });
}

function runRetentionNow() {
  if (!confirm("Run the retention purge now? Every eligible visitor (past the retention window, not under legal hold) will be archived and deleted immediately.")) return;
  api("POST", "/compliance/retention/run-now").then(function(res) {
    toast("Purged " + res.purged_visitors + " visitor(s)");
    loadCompliance();
  }).catch(function() { toast("Purge failed", "error"); });
}

function loadLegalHolds() {
  api("GET", "/compliance/legal-holds").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("comp-holds-tbody").innerHTML = list.map(function(h) {
      return "<tr><td>" + escHtml(h.visitor_id) + "</td><td>" + escHtml(h.reason || "-") + "</td><td>" +
        escHtml(h.created_by || "-") + "</td><td>" + new Date(h.created_at).toLocaleDateString() +
        "</td><td><button class=\"btn-sm danger\" onclick=\"removeLegalHold('" + escHtml(h.visitor_id) + "')\">Remove</button></td></tr>";
    }).join("") || "<tr><td colspan=\"5\" style=\"color:#94a3b8\">No legal holds.</td></tr>";
  });
}

function createLegalHold() {
  var vid = document.getElementById("comp-hold-visitor-id").value.trim();
  var reason = document.getElementById("comp-hold-reason").value.trim();
  if (!vid) { toast("Visitor ID is required", "error"); return; }
  api("POST", "/compliance/legal-holds", { visitor_id: vid, reason: reason }).then(function() {
    document.getElementById("comp-hold-visitor-id").value = "";
    document.getElementById("comp-hold-reason").value = "";
    loadLegalHolds();
    toast("Legal hold placed");
  }).catch(function() { toast("Failed to place legal hold", "error"); });
}

function removeLegalHold(visitorId) {
  if (!confirm("Remove the legal hold for " + visitorId + "? It will become eligible for automated retention purge again.")) return;
  api("DELETE", "/compliance/legal-holds/" + encodeURIComponent(visitorId)).then(function() {
    loadLegalHolds();
    toast("Legal hold removed");
  }).catch(function() { toast("Failed to remove legal hold", "error"); });
}

// ── Visitor Info panel integration (legal hold toggle + DSAR export) ─────────
function exportVisitorDataFromPanel() {
  if (!currentVisitorId) { toast("Visitor ID not found", "error"); return; }
  api("GET", "/compliance/export/" + encodeURIComponent(currentVisitorId)).then(function(res) {
    var blob = new Blob([JSON.stringify(res, null, 2)], { type: "application/json" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "visitor-" + currentVisitorId + "-export.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast("Exported " + res.item_count + " rows");
  }).catch(function() { toast("Export failed", "error"); });
}

function placeLegalHoldFromPanel() {
  if (!currentVisitorId) { toast("Visitor ID not found", "error"); return; }
  var reason = prompt("Reason for this legal hold (optional):", "") || "";
  api("POST", "/compliance/legal-holds", { visitor_id: currentVisitorId, reason: reason }).then(function() {
    toast("Legal hold placed for this visitor");
  }).catch(function() { toast("Failed to place legal hold", "error"); });
}
