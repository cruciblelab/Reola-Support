// app.instagram.js — Instagram DM live-chat channel setup/status/disable.
// Extracted from index.html; all files share one global scope and load in order.

function loadInstagramStatus() {
  var box = document.getElementById("ig-status");
  box.textContent = "Loading...";
  api("GET", "/instagram/status").then(function(data) {
    document.getElementById("ig-enabled").checked = !!data.enabled;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Access token configured: <strong>' + (data.has_access_token ? "Yes" : "No") + '</strong></div>' +
      '<div>App secret configured: <strong>' + (data.has_app_secret ? "Yes" : "No") + '</strong></div>' +
      '<div>Verify token configured: <strong>' + (data.has_verify_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Webhook path: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.webhook_path || "") + '</code></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveInstagramSetup() {
  var access_token = document.getElementById("ig-access-token").value.trim();
  var app_secret = document.getElementById("ig-app-secret").value.trim();
  var verify_token = document.getElementById("ig-verify-token").value.trim();
  var enabled = document.getElementById("ig-enabled").checked;
  if (!access_token) { toast("Access token is required", "error"); return; }
  if (!app_secret) { toast("App secret is required", "error"); return; }
  api("POST", "/instagram/setup", {
    access_token: access_token, app_secret: app_secret,
    verify_token: verify_token, enabled: enabled,
  }).then(function(data) {
    toast("Instagram channel connected: " + (data.username || data.name || ""));
    document.getElementById("ig-access-token").value = "";
    document.getElementById("ig-app-secret").value = "";
    document.getElementById("ig-verify-token").value = data.verify_token || "";
    loadInstagramStatus();
  }).catch(function() {});
}

function disableInstagramChannel() {
  if (!confirm("Disable the Instagram live-chat channel?")) return;
  api("POST", "/instagram/disable").then(function() {
    toast("Instagram channel disabled");
    loadInstagramStatus();
  }).catch(function() {});
}
