// app.emailchannel.js — Email (IMAP/SMTP) live-chat channel setup/status/disable.
// Named distinctly from app.settings.js's E-mail Marketing page; this is the
// unrelated live-chat-over-email channel. Extracted from index.html; all
// files share one global scope and load in order.

function loadEmailChannelStatus() {
  var box = document.getElementById("em-status");
  box.textContent = "Loading...";
  api("GET", "/email-channel/status").then(function(data) {
    document.getElementById("em-enabled").checked = !!data.enabled;
    if (data.imap_host) document.getElementById("em-imap-host").value = data.imap_host;
    if (data.imap_port) document.getElementById("em-imap-port").value = data.imap_port;
    if (data.smtp_host) document.getElementById("em-smtp-host").value = data.smtp_host;
    if (data.smtp_port) document.getElementById("em-smtp-port").value = data.smtp_port;
    if (data.username) document.getElementById("em-username").value = data.username;
    if (data.from_name) document.getElementById("em-from-name").value = data.from_name;
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Password configured: <strong>' + (data.has_password ? "Yes" : "No") + '</strong></div>';
  }).catch(function() { box.textContent = "Failed to load status."; });
}

function saveEmailChannelSetup() {
  var imap_host = document.getElementById("em-imap-host").value.trim();
  var imap_port = parseInt(document.getElementById("em-imap-port").value, 10) || 993;
  var smtp_host = document.getElementById("em-smtp-host").value.trim();
  var smtp_port = parseInt(document.getElementById("em-smtp-port").value, 10) || 587;
  var username = document.getElementById("em-username").value.trim();
  var password = document.getElementById("em-password").value.trim();
  var from_name = document.getElementById("em-from-name").value.trim();
  var enabled = document.getElementById("em-enabled").checked;
  if (!imap_host || !smtp_host) { toast("IMAP host and SMTP host are required", "error"); return; }
  if (!username || !password) { toast("Username and password are required", "error"); return; }
  api("POST", "/email-channel/setup", {
    imap_host: imap_host, imap_port: imap_port, smtp_host: smtp_host, smtp_port: smtp_port,
    username: username, password: password, from_name: from_name, enabled: enabled,
  }).then(function() {
    toast("Email channel connected");
    document.getElementById("em-password").value = "";
    loadEmailChannelStatus();
  }).catch(function() {});
}

function disableEmailChannel() {
  if (!confirm("Disable the Email live-chat channel?")) return;
  api("POST", "/email-channel/disable").then(function() {
    toast("Email channel disabled");
    loadEmailChannelStatus();
  }).catch(function() {});
}
