// app.whatsapp.js — WhatsApp Cloud API live-chat channel setup/status/disable.
// Extracted from index.html; all files share one global scope and load in order.

function loadWhatsAppStatus() {
  var box = document.getElementById("wa-status");
  box.textContent = "Loading...";
  api("GET", "/whatsapp/status").then(function(data) {
    document.getElementById("wa-enabled").checked = !!data.enabled;
    if (data.phone_number_id) document.getElementById("wa-phone-id").value = data.phone_number_id;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Access token configured: <strong>' + (data.has_access_token ? "Yes" : "No") + '</strong></div>' +
      '<div>App secret configured: <strong>' + (data.has_app_secret ? "Yes" : "No") + '</strong></div>' +
      '<div>Verify token configured: <strong>' + (data.has_verify_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Webhook path: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.webhook_path || "") + '</code></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveWhatsAppSetup() {
  var phone_number_id = document.getElementById("wa-phone-id").value.trim();
  var access_token = document.getElementById("wa-access-token").value.trim();
  var app_secret = document.getElementById("wa-app-secret").value.trim();
  var verify_token = document.getElementById("wa-verify-token").value.trim();
  var enabled = document.getElementById("wa-enabled").checked;
  if (!phone_number_id) { toast("Phone number ID is required", "error"); return; }
  if (!access_token) { toast("Access token is required", "error"); return; }
  if (!app_secret) { toast("App secret is required", "error"); return; }
  api("POST", "/whatsapp/setup", {
    phone_number_id: phone_number_id, access_token: access_token,
    app_secret: app_secret, verify_token: verify_token, enabled: enabled,
  }).then(function(data) {
    toast("WhatsApp channel connected: " + (data.display_phone_number || data.verified_name || ""));
    document.getElementById("wa-access-token").value = "";
    document.getElementById("wa-app-secret").value = "";
    document.getElementById("wa-verify-token").value = data.verify_token || "";
    loadWhatsAppStatus();
  }).catch(function() {});
}

function disableWhatsAppChannel() {
  if (!confirm("Disable the WhatsApp live-chat channel?")) return;
  api("POST", "/whatsapp/disable").then(function() {
    toast("WhatsApp channel disabled");
    loadWhatsAppStatus();
  }).catch(function() {});
}
