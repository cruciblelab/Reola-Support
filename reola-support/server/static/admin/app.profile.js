// app.profile.js — Agent profile (avatar/display name/password) and 2FA setup.
// Extracted from index.html; all files share one global scope and load in order.

// ── Profile ───────────────────────────────────────────────────────────────────
var AVATAR_COLORS = ["#6366f1","#2563eb","#0891b2","#059669","#d97706","#dc2626","#db2777","#7c3aed","#374151"];
var selectedAvatarColor = AGENT.avatar_color || "#6366f1";

function loadProfile() {
  api("GET", "/profile").then(function(data) {
    document.getElementById("prof-username").value = data.username || "";
    document.getElementById("prof-displayname").value = data.display_name || "";
    selectedAvatarColor = data.avatar_color || "#6366f1";
    renderAvatarColors();
    updateAvatarPreview();
    AGENT.totp_enabled = !!data.totp_enabled;
    localStorage.setItem("st_agent", JSON.stringify(AGENT));
    render2faState();
    renderDiscordLinkState(data.discord_user_id || "");
  });
  loadWebPushState();
}

// ── Discord account linking ─────────────────────────────────────────────────
function renderDiscordLinkState(discordUserId) {
  document.getElementById("dc-link-unlinked").style.display = discordUserId ? "none" : "";
  document.getElementById("dc-link-linked").style.display = discordUserId ? "" : "none";
  document.getElementById("dc-link-code-block").style.display = "none";
  if (discordUserId) document.getElementById("dc-link-uid").textContent = discordUserId;
}

function startDiscordLink() {
  api("POST", "/profile/discord-link/start").then(function(data) {
    document.getElementById("dc-link-code-text").value = "/link code:" + data.code;
    document.getElementById("dc-link-code-block").style.display = "";
  }).catch(function() {});
}

function unlinkDiscord() {
  if (!confirm("Unlink your Discord account? Slash commands will stop working for you until you link again.")) return;
  api("DELETE", "/profile/discord-link").then(function() {
    toast("Discord account unlinked");
    loadProfile();
  }).catch(function() {});
}

function renderAvatarColors() {
  var row = document.getElementById("avatar-color-row");
  row.innerHTML = AVATAR_COLORS.map(function(c) {
    return '<div class="color-swatch' + (c === selectedAvatarColor ? " selected" : "") + '" style="background:' + c + '" onclick="selectAvatarColor(\'' + c + '\')" title="' + c + '"></div>';
  }).join("");
}

function selectAvatarColor(color) {
  selectedAvatarColor = color;
  renderAvatarColors();
  updateAvatarPreview();
}

function updateAvatarPreview() {
  var name = document.getElementById("prof-displayname").value || AGENT.username || "A";
  var prev = document.getElementById("prof-avatar-preview");
  prev.textContent = name.charAt(0).toUpperCase();
  prev.style.background = selectedAvatarColor;
}

document.getElementById("prof-displayname") && document.getElementById("prof-displayname").addEventListener("input", updateAvatarPreview);

function saveProfile() {
  var displayName = document.getElementById("prof-displayname").value.trim();
  if (!displayName) { toast("Display name cannot be empty", "error"); return; }
  api("PATCH", "/profile", { display_name: displayName, avatar_color: selectedAvatarColor }).then(function() {
    toast("Profile updated");
    AGENT.display_name = displayName;
    AGENT.avatar_color = selectedAvatarColor;
    localStorage.setItem("st_agent", JSON.stringify(AGENT));
    document.getElementById("agent-name-display").textContent = displayName;
    var av = document.getElementById("topbar-avatar");
    av.textContent = displayName.charAt(0).toUpperCase();
    av.style.background = selectedAvatarColor;
  }).catch(function() { toast("An error occurred", "error"); });
}

function changePassword() {
  var np = document.getElementById("prof-new-password").value;
  var cp = document.getElementById("prof-confirm-password").value;
  if (!np) { toast("Password cannot be empty", "error"); return; }
  if (np !== cp) { toast("Passwords do not match", "error"); return; }
  if (np.length < 8) { toast("Password must be at least 8 characters", "error"); return; }
  api("PATCH", "/profile", { password: np }).then(function() {
    toast("Password changed");
    document.getElementById("prof-new-password").value = "";
    document.getElementById("prof-confirm-password").value = "";
  }).catch(function() { toast("An error occurred", "error"); });
}

// ── Web Push (Faz 5.4) ────────────────────────────────────────────────────────
// Card starts hidden in the DOM; only shown once the vapid-public-key call
// succeeds (fails if the server has no VAPID keys configured).
function _wpSupported() {
  return "serviceWorker" in navigator && "PushManager" in window;
}

function _wpUrlBase64ToUint8Array(base64String) {
  var padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  var base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  var raw = atob(base64);
  var out = new Uint8Array(raw.length);
  for (var i = 0; i < raw.length; ++i) out[i] = raw.charCodeAt(i);
  return out;
}

function loadWebPushState() {
  if (!_wpSupported()) return; // card stays hidden -- no point offering a toggle that can't work
  api("GET", "/web-push/vapid-public-key").then(function() {
    document.getElementById("wp-card").style.display = "";
    navigator.serviceWorker.ready.then(function(reg) {
      return reg.pushManager.getSubscription();
    }).then(function(sub) {
      document.getElementById("wp-off").style.display = sub ? "none" : "";
      document.getElementById("wp-on").style.display = sub ? "" : "none";
    });
  }).catch(function() {}); // VAPID keys not configured -- leave the card hidden
}

function enableWebPush() {
  api("GET", "/web-push/vapid-public-key").then(function(data) {
    return navigator.serviceWorker.ready.then(function(reg) {
      return reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: _wpUrlBase64ToUint8Array(data.public_key),
      });
    });
  }).then(function(sub) {
    var json = sub.toJSON();
    return api("POST", "/web-push/subscribe", {
      endpoint: json.endpoint, keys: json.keys, user_agent: navigator.userAgent.slice(0, 512),
    });
  }).then(function() {
    toast("Push notifications enabled on this device");
    loadWebPushState();
  }).catch(function(e) {
    toast(e && e.message ? e.message : "Couldn't enable push notifications", "error");
  });
}

function disableWebPush() {
  navigator.serviceWorker.ready.then(function(reg) {
    return reg.pushManager.getSubscription();
  }).then(function(sub) {
    if (!sub) return;
    var endpoint = sub.endpoint;
    return sub.unsubscribe().then(function() {
      return api("DELETE", "/web-push/subscribe", { endpoint: endpoint });
    });
  }).then(function() {
    toast("Push notifications disabled on this device");
    loadWebPushState();
  }).catch(function() { toast("An error occurred", "error"); });
}

function testWebPush() {
  api("POST", "/web-push/test").then(function() {
    toast("Test notification sent");
  }).catch(function() {});
}

// ── Two-factor auth (TOTP) ────────────────────────────────────────────────────
var _tfaPendingSecret = null;

function render2faState() {
  var enabled = !!AGENT.totp_enabled;
  document.getElementById("tfa-disabled-block").style.display = enabled ? "none" : "";
  document.getElementById("tfa-setup-block").style.display = "none";
  document.getElementById("tfa-codes-block").style.display = "none";
  document.getElementById("tfa-enabled-block").style.display = enabled ? "" : "none";
}

function start2faSetup() {
  api("POST", "/profile/2fa/setup").then(function(data) {
    _tfaPendingSecret = data.secret;
    document.getElementById("tfa-secret-text").value = data.secret;
    document.getElementById("tfa-uri-text").value = data.uri;
    document.getElementById("tfa-setup-code").value = "";
    document.getElementById("tfa-disabled-block").style.display = "none";
    document.getElementById("tfa-setup-block").style.display = "";
  }).catch(function() {});
}

function cancel2faSetup() {
  _tfaPendingSecret = null;
  document.getElementById("tfa-setup-block").style.display = "none";
  document.getElementById("tfa-disabled-block").style.display = "";
}

function confirm2faSetup() {
  var code = document.getElementById("tfa-setup-code").value.trim();
  if (!code) { toast("Enter the 6-digit code from your authenticator app", "error"); return; }
  api("POST", "/profile/2fa/enable", { secret: _tfaPendingSecret, code: code }).then(function(data) {
    _tfaPendingSecret = null;
    AGENT.totp_enabled = true;
    localStorage.setItem("st_agent", JSON.stringify(AGENT));
    document.getElementById("tfa-setup-block").style.display = "none";
    document.getElementById("tfa-codes-list").textContent = (data.backup_codes || []).join("\n");
    document.getElementById("tfa-codes-block").style.display = "";
    toast("Two-factor authentication enabled");
  }).catch(function() {});
}

function dismiss2faCodes() {
  document.getElementById("tfa-codes-block").style.display = "none";
  document.getElementById("tfa-enabled-block").style.display = "";
}

function disable2fa() {
  var pw = document.getElementById("tfa-disable-password").value;
  if (!pw) { toast("Enter your password to disable 2FA", "error"); return; }
  if (!confirm("Disable two-factor authentication on your account?")) return;
  api("POST", "/profile/2fa/disable", { password: pw }).then(function() {
    document.getElementById("tfa-disable-password").value = "";
    AGENT.totp_enabled = false;
    localStorage.setItem("st_agent", JSON.stringify(AGENT));
    render2faState();
    toast("Two-factor authentication disabled");
  }).catch(function() {});
}
