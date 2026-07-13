// app.telegram.js — Telegram live-chat channel setup/status/disable.
// Extracted from index.html; all files share one global scope and load in order.

function loadTelegramStatus() {
  var box = document.getElementById("tg-status");
  box.textContent = "Loading...";
  api("GET", "/telegram/status").then(function(data) {
    document.getElementById("tg-enabled").checked = !!data.enabled;
    if (data.public_base_url) document.getElementById("tg-base-url").value = data.public_base_url;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Bot token configured: <strong>' + (data.has_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Webhook path: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.webhook_path || "") + '</code></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveTelegramSetup() {
  var bot_token = document.getElementById("tg-bot-token").value.trim();
  var public_base_url = document.getElementById("tg-base-url").value.trim();
  var enabled = document.getElementById("tg-enabled").checked;
  if (!bot_token) { toast("Bot token is required", "error"); return; }
  if (!public_base_url) { toast("Public base URL is required", "error"); return; }
  api("POST", "/telegram/setup", { bot_token: bot_token, public_base_url: public_base_url, enabled: enabled }).then(function(data) {
    toast("Telegram channel connected: @" + data.bot_username);
    document.getElementById("tg-bot-token").value = "";
    loadTelegramStatus();
  }).catch(function() {});
}

function disableTelegramChannel() {
  if (!confirm("Disable the Telegram live-chat channel? The webhook will be removed from Telegram.")) return;
  api("POST", "/telegram/disable").then(function() {
    toast("Telegram channel disabled");
    loadTelegramStatus();
  }).catch(function() {});
}
