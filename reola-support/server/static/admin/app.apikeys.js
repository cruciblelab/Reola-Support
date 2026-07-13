// app.apikeys.js — API key CRUD (Settings > API Keys) for the public REST
// API (/api/v1/*). The "reveal once" secret flow mirrors the 2FA backup-codes
// pattern in app.settings.js: an inline block, shown only right after
// creation, never refetchable afterwards.

var allApiKeys = [];
var _lastCreatedApiKeySecret = "";

function loadApiKeys() {
  api("GET", "/api-keys").then(function(data) {
    allApiKeys = Array.isArray(data) ? data : [];
    renderApiKeyList();
  });
}

function renderApiKeyList() {
  var el = document.getElementById("api-keys-list");
  if (!el) return;
  if (!allApiKeys.length) {
    el.innerHTML = '<p style="color:#94a3b8;font-size:13px">No API keys yet.</p>';
    return;
  }
  el.innerHTML = allApiKeys.map(function(k) {
    return (
      '<div class="settings-section" style="max-width:700px;margin-bottom:10px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">' +
        '<div>' +
          '<div style="font-weight:600">' + escHtml(k.name) + (k.is_enabled ? '' : ' <span style="color:#94a3b8;font-size:12px">(disabled)</span>') + '</div>' +
          '<div style="font-size:12px;color:#64748b;margin-top:2px;font-family:monospace">' + escHtml(k.key_prefix) + '…</div>' +
          '<div style="font-size:12px;color:#64748b">' + escHtml((k.scopes || []).join(", ")) + (k.last_used_at ? ' · last used ' + new Date(k.last_used_at).toLocaleString() : ' · never used') + '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px;flex-shrink:0">' +
          '<button class="btn-sm" onclick="toggleApiKeyEnabled(' + k.id + ')">' + (k.is_enabled ? 'Disable' : 'Enable') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteApiKey(' + k.id + ')">Delete</button>' +
        '</div>' +
      '</div>'
    );
  }).join("");
}

function createApiKey() {
  var name = document.getElementById("apikey-name").value.trim();
  if (!name) { toast("Key name is required", "error"); return; }
  var scopes = [];
  if (document.getElementById("apikey-scope-read").checked) scopes.push("read");
  if (document.getElementById("apikey-scope-write").checked) scopes.push("write");
  if (!scopes.length) { toast("Select at least one scope", "error"); return; }
  api("POST", "/api-keys", { name: name, scopes: scopes }).then(function(data) {
    document.getElementById("apikey-name").value = "";
    _lastCreatedApiKeySecret = data.secret || "";
    document.getElementById("apikey-secret-text").textContent = _lastCreatedApiKeySecret;
    document.getElementById("apikey-secret-block").style.display = "";
    toast("API key created");
    loadApiKeys();
  });
}

function copyApiKeySecret() {
  if (!_lastCreatedApiKeySecret) return;
  navigator.clipboard.writeText(_lastCreatedApiKeySecret).then(function() {
    toast("Copied to clipboard");
  }).catch(function() {});
}

function dismissApiKeySecret() {
  _lastCreatedApiKeySecret = "";
  document.getElementById("apikey-secret-text").textContent = "";
  document.getElementById("apikey-secret-block").style.display = "none";
}

function toggleApiKeyEnabled(id) {
  var k = allApiKeys.find(function(x) { return x.id === id; });
  if (!k) return;
  api("PATCH", "/api-keys/" + id, { is_enabled: !k.is_enabled }).then(function() {
    loadApiKeys();
  });
}

function deleteApiKey(id) {
  if (!confirm("Delete this API key? Any integration using it will stop working immediately.")) return;
  api("DELETE", "/api-keys/" + id).then(function() {
    toast("Deleted");
    loadApiKeys();
  });
}
