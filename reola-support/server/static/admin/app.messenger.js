// app.messenger.js — Messenger (Facebook Page) live-chat channel setup/status/disable.
// Extracted from index.html; all files share one global scope and load in order.

function loadMessengerStatus() {
  var box = document.getElementById("mg-status");
  box.textContent = "Loading...";
  api("GET", "/messenger/status").then(function(data) {
    document.getElementById("mg-enabled").checked = !!data.enabled;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Access token configured: <strong>' + (data.has_access_token ? "Yes" : "No") + '</strong></div>' +
      '<div>App secret configured: <strong>' + (data.has_app_secret ? "Yes" : "No") + '</strong></div>' +
      '<div>Verify token configured: <strong>' + (data.has_verify_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Webhook path: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.webhook_path || "") + '</code></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveMessengerSetup() {
  var access_token = document.getElementById("mg-access-token").value.trim();
  var app_secret = document.getElementById("mg-app-secret").value.trim();
  var verify_token = document.getElementById("mg-verify-token").value.trim();
  var enabled = document.getElementById("mg-enabled").checked;
  if (!access_token) { toast("Access token is required", "error"); return; }
  if (!app_secret) { toast("App secret is required", "error"); return; }
  api("POST", "/messenger/setup", {
    access_token: access_token, app_secret: app_secret,
    verify_token: verify_token, enabled: enabled,
  }).then(function(data) {
    toast("Messenger channel connected: " + (data.page_name || ""));
    document.getElementById("mg-access-token").value = "";
    document.getElementById("mg-app-secret").value = "";
    document.getElementById("mg-verify-token").value = data.verify_token || "";
    loadMessengerStatus();
  }).catch(function() {});
}

function disableMessengerChannel() {
  if (!confirm("Disable the Messenger live-chat channel?")) return;
  api("POST", "/messenger/disable").then(function() {
    toast("Messenger channel disabled");
    loadMessengerStatus();
  }).catch(function() {});
}
