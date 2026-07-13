// app.external_auth.js — External Auth Bridge (BETA) admin UI.
// Mirrors app.templates.js's shape: load merged state, save config, run a
// one-shot test against the saved config. Secrets are write-only here —
// the GET response never echoes them back, only secrets_set: {field: bool}.

var EA_MODE_FIELD_IDS = {
  hmac_secret: ["ea-mode-hmac_secret"],
  public_key: ["ea-mode-public_key"],
  jwks_url: ["ea-mode-jwks_url"],
  simple_hash: ["ea-mode-simple_hash"],
  webhook: ["ea-mode-webhook"],
};

function eaModeChanged() {
  var mode = document.getElementById("ea-mode").value;
  document.querySelectorAll(".ea-mode-fields").forEach(function(el) { el.style.display = "none"; });
  if (mode && document.getElementById("ea-mode-" + mode)) {
    document.getElementById("ea-mode-" + mode).style.display = "block";
  }
  var isHash = mode === "simple_hash";
  document.getElementById("ea-test-token-field").style.display = isHash ? "none" : "block";
  document.getElementById("ea-test-hash-fields").style.display = isHash ? "block" : "none";
}

function loadExternalAuthConfig() {
  api("GET", "/external-auth/config").then(function(cfg) {
    document.getElementById("ea-enabled").checked = !!cfg.enabled;
    document.getElementById("ea-mode").value = cfg.mode || "";
    document.getElementById("ea-algorithm-hmac").value = (cfg.algorithm && cfg.algorithm.indexOf("HS") === 0) ? cfg.algorithm : "HS256";
    document.getElementById("ea-algorithm-pubkey").value = (cfg.algorithm && cfg.algorithm !== "HS256" && cfg.algorithm !== "HS384" && cfg.algorithm !== "HS512") ? cfg.algorithm : "RS256";
    document.getElementById("ea-jwks-url").value = cfg.jwks_url || "";
    document.getElementById("ea-webhook-url").value = cfg.webhook_url || "";
    document.getElementById("ea-field-user-id").value = cfg.field_user_id || "";
    document.getElementById("ea-field-name").value = cfg.field_name || "";
    document.getElementById("ea-field-email").value = cfg.field_email || "";

    var secretsSet = cfg.secrets_set || {};
    document.getElementById("ea-hmac-secret").placeholder = secretsSet.hmac_secret ? "•••••••• (set — leave blank to keep)" : "Leave blank to keep current";
    document.getElementById("ea-public-key-pem").placeholder = secretsSet.public_key_pem ? "(set — leave blank to keep current)" : "Leave blank to keep current\n-----BEGIN PUBLIC KEY-----...";
    document.getElementById("ea-simple-hash-secret").placeholder = secretsSet.simple_hash_secret ? "•••••••• (set — leave blank to keep)" : "Leave blank to keep current";
    document.getElementById("ea-webhook-headers").value = "";
    document.getElementById("ea-webhook-headers").placeholder = secretsSet.webhook_headers_json ? '(set — leave blank to keep current)' : '{"X-Api-Key": "..."}';
    var setCount = Object.keys(secretsSet).filter(function(k) { return secretsSet[k]; }).length;
    document.getElementById("ea-secrets-status").textContent = setCount ? (setCount + " secret field(s) currently set") : "";

    eaModeChanged();
  }).catch(function() {});
}

function saveExternalAuthConfig() {
  var mode = document.getElementById("ea-mode").value;
  var update = {
    enabled: document.getElementById("ea-enabled").checked,
    mode: mode,
    jwks_url: document.getElementById("ea-jwks-url").value.trim(),
    webhook_url: document.getElementById("ea-webhook-url").value.trim(),
    field_user_id: document.getElementById("ea-field-user-id").value.trim() || "sub",
    field_name: document.getElementById("ea-field-name").value.trim() || "name",
    field_email: document.getElementById("ea-field-email").value.trim() || "email",
  };

  if (mode === "hmac_secret") {
    update.algorithm = document.getElementById("ea-algorithm-hmac").value;
    var hmacSecret = document.getElementById("ea-hmac-secret").value;
    if (hmacSecret) update.hmac_secret = hmacSecret;
  } else if (mode === "public_key") {
    update.algorithm = document.getElementById("ea-algorithm-pubkey").value;
    var pem = document.getElementById("ea-public-key-pem").value;
    if (pem.trim()) update.public_key_pem = pem;
  } else if (mode === "jwks_url") {
    update.algorithm = document.getElementById("ea-algorithm-pubkey").value;
  } else if (mode === "simple_hash") {
    var hashSecret = document.getElementById("ea-simple-hash-secret").value;
    if (hashSecret) update.simple_hash_secret = hashSecret;
  } else if (mode === "webhook") {
    var headers = document.getElementById("ea-webhook-headers").value;
    if (headers.trim()) update.webhook_headers_json = headers;
  }

  api("PUT", "/external-auth/config", update).then(function() {
    toast("External auth configuration saved");
    document.getElementById("ea-hmac-secret").value = "";
    document.getElementById("ea-public-key-pem").value = "";
    document.getElementById("ea-simple-hash-secret").value = "";
    document.getElementById("ea-webhook-headers").value = "";
    loadExternalAuthConfig();
  });
}

function testExternalAuthToken() {
  var mode = document.getElementById("ea-mode").value;
  var body = {
    token: document.getElementById("ea-test-token").value.trim(),
    user_id: document.getElementById("ea-test-user-id").value.trim(),
    name: document.getElementById("ea-test-name").value.trim(),
    email: document.getElementById("ea-test-email").value.trim(),
    hash: document.getElementById("ea-test-hash").value.trim(),
  };
  var resultEl = document.getElementById("ea-test-result");
  resultEl.style.display = "block";
  resultEl.style.color = "#64748b";
  resultEl.textContent = "Running…";

  api("POST", "/external-auth/test", body).then(function(res) {
    if (res.ok) {
      resultEl.style.color = "#16a34a";
      resultEl.innerHTML = "✅ Verified — <strong>user_id:</strong> " + escHtml(res.claims.user_id) +
        ", <strong>name:</strong> " + escHtml(res.claims.name || "—") +
        ", <strong>email:</strong> " + escHtml(res.claims.email || "—");
    } else {
      resultEl.style.color = "#dc2626";
      resultEl.textContent = "❌ " + res.error;
    }
  }).catch(function() {
    resultEl.style.color = "#dc2626";
    resultEl.textContent = "Request failed";
  });
}
