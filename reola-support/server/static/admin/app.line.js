// app.line.js — LINE Messaging API live-chat channel setup/status/disable.
// Extracted from index.html; all files share one global scope and load in order.

function loadLineStatus() {
  var box = document.getElementById("ln-status");
  box.textContent = "Loading...";
  api("GET", "/line/status").then(function(data) {
    document.getElementById("ln-enabled").checked = !!data.enabled;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Channel access token configured: <strong>' + (data.has_access_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Channel secret configured: <strong>' + (data.has_channel_secret ? "Yes" : "No") + '</strong></div>' +
      '<div>Webhook path: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.webhook_path || "") + '</code></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveLineSetup() {
  var access_token = document.getElementById("ln-access-token").value.trim();
  var channel_secret = document.getElementById("ln-channel-secret").value.trim();
  var enabled = document.getElementById("ln-enabled").checked;
  if (!access_token) { toast("Channel access token is required", "error"); return; }
  if (!channel_secret) { toast("Channel secret is required", "error"); return; }
  api("POST", "/line/setup", {
    access_token: access_token, channel_secret: channel_secret, enabled: enabled,
  }).then(function(data) {
    toast("LINE channel connected: " + (data.display_name || ""));
    document.getElementById("ln-access-token").value = "";
    document.getElementById("ln-channel-secret").value = "";
    loadLineStatus();
  }).catch(function() {});
}

function disableLineChannel() {
  if (!confirm("Disable the LINE live-chat channel?")) return;
  api("POST", "/line/disable").then(function() {
    toast("LINE channel disabled");
    loadLineStatus();
  }).catch(function() {});
}
