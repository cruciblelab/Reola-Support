// app.discord.js — Discord ticket-bridge setup/status/panel publish.
// Extracted-file convention: all admin JS shares one global scope, loads in order.

function loadDiscordStatus() {
  var box = document.getElementById("dc-status");
  box.textContent = "Loading...";
  api("GET", "/discord/status").then(function (data) {
    document.getElementById("dc-enabled").checked = !!data.enabled;
    if (data.application_id) document.getElementById("dc-app-id").value = data.application_id;
    if (data.public_key) document.getElementById("dc-public-key").value = data.public_key;
    if (data.guild_id) document.getElementById("dc-guild-id").value = data.guild_id;
    var p = data.panel || {};
    if (p.panel_channel_id) document.getElementById("dc-panel-channel").value = p.panel_channel_id;
    if (p.ticket_category_id) document.getElementById("dc-ticket-category").value = p.ticket_category_id;
    document.getElementById("dc-panel-title").value = p.panel_title || "";
    document.getElementById("dc-panel-body").value = p.panel_body || "";
    document.getElementById("dc-button-label").value = p.button_label || "";
    document.getElementById("dc-welcome").value = p.welcome_message || "";

    var gw = data.gateway || {};
    box.innerHTML =
      '<div>Enabled: <strong>' + (data.enabled ? "Yes" : "No") + '</strong></div>' +
      '<div>Bot token configured: <strong>' + (data.has_token ? "Yes" : "No") + '</strong></div>' +
      '<div>Gateway connection: <strong>' + (gw.connected ? "🟢 Connected" : "⚪ Not connected") + '</strong></div>' +
      (gw.last_error ? '<div>Last error: <span style="color:#dc2626">' + escHtml(gw.last_error) + '</span></div>' : '') +
      '<div>Interactions endpoint: <code style="background:#f1f5f9;padding:2px 6px;border-radius:4px;font-size:11px">' + escHtml(data.interactions_path || "") + '</code></div>' +
      (p.panel_message_id ? '<div>Ticket panel: <strong>published</strong></div>' : '<div>Ticket panel: <strong>not published yet</strong></div>');

    // The one Developer-Portal switch a valid token can't prove: without the
    // Message Content Intent every ticket message arrives blank. The backend
    // flips content_intent_suspected_missing after a streak of empty
    // messages; turn the standing callout red/urgent when it does.
    var callout = document.getElementById("dc-intent-callout");
    var suspected = !!gw.content_intent_suspected_missing;
    callout.style.borderColor = suspected ? "#dc2626" : "#f59e0b";
    callout.style.background = suspected ? "#fef2f2" : "#fffbeb";
    document.getElementById("dc-intent-warning").style.display = suspected ? "" : "none";
    var link = document.getElementById("dc-portal-link");
    if (data.application_id) {
      link.href = "https://discord.com/developers/applications/" + encodeURIComponent(data.application_id) + "/bot";
      link.textContent = "Open your bot's page in the Discord Developer Portal";
    }
  }).catch(function () { box.textContent = "Failed to load status."; });
  loadDiscordTranscripts();
}

function saveDiscordSetup() {
  var body = {
    bot_token: document.getElementById("dc-bot-token").value.trim(),
    application_id: document.getElementById("dc-app-id").value.trim(),
    public_key: document.getElementById("dc-public-key").value.trim(),
    guild_id: document.getElementById("dc-guild-id").value.trim(),
    enabled: document.getElementById("dc-enabled").checked,
  };
  if (!body.application_id || !body.public_key || !body.guild_id) {
    toast("Application ID, public key, and server ID are required", "error"); return;
  }
  api("POST", "/discord/setup", body).then(function (data) {
    toast("Discord connected: " + (data.bot_username ? "@" + data.bot_username : "OK"));
    document.getElementById("dc-bot-token").value = "";
    loadDiscordStatus();
  }).catch(function () {});
}

function saveDiscordPanel() {
  var body = {
    panel_channel_id: document.getElementById("dc-panel-channel").value.trim(),
    ticket_category_id: document.getElementById("dc-ticket-category").value.trim(),
    panel_title: document.getElementById("dc-panel-title").value.trim() || "Support",
    panel_body: document.getElementById("dc-panel-body").value.trim(),
    button_label: document.getElementById("dc-button-label").value.trim() || "🎫 Open a ticket",
    welcome_message: document.getElementById("dc-welcome").value.trim(),
  };
  if (!body.panel_channel_id) { toast("Panel channel ID is required", "error"); return; }
  api("POST", "/discord/panel", body).then(function () {
    toast("Panel settings saved");
    loadDiscordStatus();
  }).catch(function () {});
}

function syncDiscordCommands() {
  var box = document.getElementById("dc-commands-status");
  box.textContent = "Syncing…";
  api("POST", "/discord/commands/sync").then(function (data) {
    box.textContent = "✓ Synced: " + (data.commands || []).join(", ");
    toast("Slash commands synced");
  }).catch(function () { box.textContent = "Sync failed — check the connection settings above."; });
}

function publishDiscordPanel() {
  api("POST", "/discord/panel/publish").then(function () {
    toast("Ticket panel published to your server");
    loadDiscordStatus();
  }).catch(function () {});
}

function disableDiscordChannel() {
  if (!confirm("Disable the Discord ticket bridge? Existing conversations are kept; new tickets and messages stop flowing.")) return;
  api("POST", "/discord/disable").then(function () {
    toast("Discord channel disabled");
    loadDiscordStatus();
  }).catch(function () {});
}

// ── Ticket transcripts ───────────────────────────────────────────────────────
// One row per ticket CLOSE (not per ticket — see TicketTranscript's
// docstring: a reopened-then-reclosed ticket produces a fresh snapshot).
function loadDiscordTranscripts() {
  var box = document.getElementById("dc-transcripts-list");
  box.innerHTML = "<p class='muted'>Loading…</p>";
  api("GET", "/discord/transcripts").then(function (data) {
    var items = data.items || [];
    if (!items.length) { box.innerHTML = "<p class='muted'>No closed tickets yet.</p>"; return; }
    box.innerHTML = items.map(function (t) {
      return "<div style='display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid #f1f5f9;font-size:12.5px'>" +
        "<div><strong>" + escHtml(t.visitor_name || "Visitor") + "</strong> — #" + t.conversation_id +
        " · " + t.message_count + " messages · " + new Date(t.created_at).toLocaleString() + "</div>" +
        "<button class='btn-sm' onclick=\"downloadDiscordTranscript(" + t.id + ")\">Download</button>" +
        "</div>";
    }).join("");
  }).catch(function () { box.innerHTML = "<p class='muted'>Failed to load transcripts.</p>"; });
}

function downloadDiscordTranscript(id) {
  fetch("/api/admin/discord/transcripts/" + id + "/download", {
    headers: { "Authorization": "Bearer " + TOKEN },
  }).then(function (r) {
    if (!r.ok) throw new Error("Download failed");
    var cd = r.headers.get("Content-Disposition") || "";
    var m = /filename="?([^;"]+)"?/.exec(cd);
    var filename = m ? m[1].trim() : ("ticket-transcript-" + id + ".txt");
    return r.blob().then(function (blob) { return { blob: blob, filename: filename }; });
  }).then(function (res) {
    var url = URL.createObjectURL(res.blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = res.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }).catch(function (e) { toast(e.message, "error"); });
}
