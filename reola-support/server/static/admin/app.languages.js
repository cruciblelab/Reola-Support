// app.languages.js — Language Packs admin surface: shows the currently
// installed 3rd-party translation pack override (if any) with a revert
// button, plus the "paste a custom translation pack" import flow. See
// server/language_manager.py for the actual logic. English, Turkish, and
// German ship as normal built-in languages selectable from Settings, so
// there is no more catalog to browse/apply here.

var _langInstalled = null;
var _langProgressTimer = null;

function loadLanguages() {
  var grid = document.getElementById("lang-grid");
  if (grid) grid.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">Loading…</p>";
  api("GET", "/languages").then(function(data) {
    _langInstalled = data.installed || null;
    renderLanguageGrid();
  }).catch(function() {
    if (grid) grid.innerHTML = "<p style=\"color:#dc2626;font-size:13px\">Failed to load language settings.</p>";
  });
}

function renderLanguageGrid() {
  var grid = document.getElementById("lang-grid");
  if (!grid) return;
  grid.innerHTML = "";

  if (_langInstalled && _langInstalled.source === "third_party") {
    grid.appendChild(buildThirdPartyLangCard(_langInstalled));
  } else {
    grid.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">No custom translation pack installed. Use \"Import 3rd-Party Language Pack\" below to add one.</p>";
  }
}

function makeLangBadge(cls, text) {
  var b = document.createElement("span");
  b.className = "tmpl-badge " + cls;
  b.textContent = text;
  return b;
}

function buildThirdPartyLangCard(installed) {
  var card = document.createElement("div");
  card.className = "tmpl-card";

  var preview = document.createElement("div");
  preview.className = "tmpl-preview";
  preview.style.background = "linear-gradient(135deg,#fef3c7,#fde68a)";
  preview.textContent = "🧩";
  card.appendChild(preview);

  var body = document.createElement("div");
  body.className = "tmpl-body";

  var name = document.createElement("div");
  name.className = "tmpl-name";
  name.textContent = (installed.name || "Custom language pack") + " (" + installed.lang_key + ")";
  body.appendChild(name);

  var desc = document.createElement("div");
  desc.className = "tmpl-desc";
  desc.textContent = "Imported from a 3rd-party source. Not reviewed or hosted by us.";
  body.appendChild(desc);

  var badges = document.createElement("div");
  badges.className = "tmpl-badges";
  badges.appendChild(makeLangBadge("third-party", "3rd-Party"));
  badges.appendChild(makeLangBadge("active", "Active"));
  body.appendChild(badges);

  var actions = document.createElement("div");
  actions.className = "tmpl-card-actions";
  var revertBtn = document.createElement("button");
  revertBtn.className = "btn-sm danger";
  revertBtn.textContent = "Revert to default";
  revertBtn.onclick = revertLanguage;
  actions.appendChild(revertBtn);
  body.appendChild(actions);

  card.appendChild(body);
  return card;
}

function revertLanguage() {
  if (!confirm("Revert to the default built-in language? This removes the currently installed language pack override.")) return;
  api("DELETE", "/languages/installed").then(function() {
    toast("Reverted to default.");
    loadLanguages();
  });
}

// ── Progress overlay (cosmetic — the real import call is one fast request) ──
// Reuses the same #tmpl-progress-overlay element as app.templates.js — the
// two tabs never show a progress overlay at the same time, so sharing the
// DOM node (rather than duplicating it) is safe.
function showLangProgress(title, steps) {
  var overlay = document.getElementById("tmpl-progress-overlay");
  if (!overlay) return;
  document.getElementById("tpo-title").textContent = title;
  var bar = document.getElementById("tpo-bar");
  var stepEl = document.getElementById("tpo-step");
  var countEl = document.getElementById("tpo-count");
  bar.style.width = "0%";
  overlay.classList.add("open");

  var i = 0;
  function tick() {
    if (i >= steps.length) return;
    stepEl.textContent = steps[i];
    countEl.textContent = "Package " + (i + 1) + " of " + steps.length;
    bar.style.width = Math.round(((i + 1) / steps.length) * 100) + "%";
    i++;
    if (i < steps.length) _langProgressTimer = setTimeout(tick, 150 + Math.random() * 100);
  }
  tick();
}

function finishLangProgress(cb) {
  setTimeout(function() { hideLangProgress(); if (cb) cb(); }, 300);
}

function hideLangProgress() {
  if (_langProgressTimer) { clearTimeout(_langProgressTimer); _langProgressTimer = null; }
  var overlay = document.getElementById("tmpl-progress-overlay");
  if (overlay) overlay.classList.remove("open");
}

// ── 3rd-party import modal (mandatory, non-dismissable warning) ────────────
function openLangImportModal() {
  document.getElementById("lang-import-ack").checked = false;
  document.getElementById("lang-import-confirm-btn").disabled = true;
  document.getElementById("lang-import-name").value = "";
  document.getElementById("lang-import-key").value = "";
  document.getElementById("lang-import-strings-json").value = "";
  document.getElementById("lang-import-modal").classList.add("open");
}

function closeLangImportModal() {
  document.getElementById("lang-import-modal").classList.remove("open");
}

function confirmLangImport() {
  if (!document.getElementById("lang-import-ack").checked) return;

  var langKey = document.getElementById("lang-import-key").value.trim();
  var stringsJson = document.getElementById("lang-import-strings-json").value;
  if (!langKey) { toast("Enter a language code (e.g. \"fr\").", "error"); return; }
  if (!stringsJson.trim()) { toast("Paste the translation strings JSON.", "error"); return; }
  try { JSON.parse(stringsJson); } catch (e) { toast("Strings must be valid JSON: " + e.message, "error"); return; }

  var body = {
    acknowledged_warning: true,
    lang_key: langKey,
    strings_json: stringsJson,
    name: document.getElementById("lang-import-name").value.trim(),
  };

  closeLangImportModal();
  showLangProgress("Importing language pack…", ["Validating JSON…", "Applying language…"]);
  api("POST", "/languages/import", body)
    .then(function() {
      finishLangProgress(function() {
        toast("3rd-party language pack imported.");
        loadLanguages();
      });
    })
    .catch(function() { hideLangProgress(); });
}
