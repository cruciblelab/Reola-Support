// app.templates.js — Widget Templates marketplace: browse/apply/update
// official templates fetched from the license server, plus 3rd-party CSS
// import. See server/template_manager.py for the actual fetch/cache/apply
// logic — this file is just the admin UI over it.

var _tmplCatalog = [];
var _tmplInstalled = null;
var _tmplUpdateAvailable = false;
var _tmplImportMode = "paste";
var _tmplProgressTimer = null;

function loadTemplates() {
  var grid = document.getElementById("tmpl-grid");
  var errEl = document.getElementById("tmpl-catalog-error");
  if (grid) grid.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">Loading templates…</p>";
  api("GET", "/templates").then(function(data) {
    _tmplCatalog = data.templates || [];
    _tmplInstalled = data.installed || null;
    _tmplUpdateAvailable = !!data.update_available;
    if (errEl) {
      if (data.catalog_error) {
        errEl.textContent = "Couldn't reach the license server: " + data.catalog_error;
        errEl.style.display = "block";
      } else {
        errEl.style.display = "none";
      }
    }
    renderTemplateGrid();
  }).catch(function() {
    if (grid) grid.innerHTML = "<p style=\"color:#dc2626;font-size:13px\">Failed to load templates.</p>";
  });
}

function renderTemplateGrid() {
  var grid = document.getElementById("tmpl-grid");
  if (!grid) return;
  grid.innerHTML = "";

  // A 3rd-party import isn't part of the official catalog, so it gets its
  // own card up front whenever it's the thing currently installed.
  if (_tmplInstalled && _tmplInstalled.source === "third_party") {
    grid.appendChild(buildThirdPartyCard(_tmplInstalled));
  }

  _tmplCatalog.forEach(function(t) {
    grid.appendChild(buildTemplateCard(t));
  });

  if (!_tmplCatalog.length && !(_tmplInstalled && _tmplInstalled.source === "third_party")) {
    grid.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">No templates available. Check your license server connection.</p>";
  }
}

function makeTmplBadge(cls, text) {
  var b = document.createElement("span");
  b.className = "tmpl-badge " + cls;
  b.textContent = text;
  return b;
}

function buildTemplateCard(t) {
  var isActive = !!(_tmplInstalled && _tmplInstalled.source === "official" && _tmplInstalled.template_key === t.key);

  var card = document.createElement("div");
  card.className = "tmpl-card";

  var preview = document.createElement("div");
  preview.className = "tmpl-preview";
  if (t.preview_image_url) {
    preview.style.background = "url('" + t.preview_image_url + "') center/cover";
  } else {
    preview.style.background = "linear-gradient(135deg,#e2e8f0,#cbd5e1)";
    preview.textContent = "🎨";
  }
  card.appendChild(preview);

  var body = document.createElement("div");
  body.className = "tmpl-body";

  var name = document.createElement("div");
  name.className = "tmpl-name";
  name.textContent = t.name;
  body.appendChild(name);

  var desc = document.createElement("div");
  desc.className = "tmpl-desc";
  desc.textContent = t.description || "";
  body.appendChild(desc);

  var badges = document.createElement("div");
  badges.className = "tmpl-badges";
  badges.appendChild(makeTmplBadge("official", "Official"));
  badges.appendChild(makeTmplBadge(t.is_paid ? "paid" : "free", t.is_paid ? "Paid" : "Free"));
  if (isActive) badges.appendChild(makeTmplBadge("active", "Active"));
  body.appendChild(badges);

  var actions = document.createElement("div");
  actions.className = "tmpl-card-actions";
  var btn = document.createElement("button");
  if (isActive && !_tmplUpdateAvailable) {
    btn.className = "btn-sm";
    btn.textContent = "Currently active";
    btn.disabled = true;
  } else if (isActive && _tmplUpdateAvailable) {
    btn.className = "btn-sm primary";
    btn.textContent = "Update available";
    btn.onclick = function() { applyTemplate(t.key, t); };
  } else {
    btn.className = "btn-sm primary";
    btn.textContent = "Apply";
    btn.onclick = function() { applyTemplate(t.key, t); };
  }
  actions.appendChild(btn);
  body.appendChild(actions);

  card.appendChild(body);
  return card;
}

function buildThirdPartyCard(installed) {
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
  name.textContent = installed.name || "Custom template";
  body.appendChild(name);

  var desc = document.createElement("div");
  desc.className = "tmpl-desc";
  desc.textContent = "Imported from a 3rd-party source. Not reviewed or hosted by the license server.";
  body.appendChild(desc);

  var badges = document.createElement("div");
  badges.className = "tmpl-badges";
  badges.appendChild(makeTmplBadge("third-party", "3rd-Party"));
  badges.appendChild(makeTmplBadge("active", "Active"));
  body.appendChild(badges);

  var actions = document.createElement("div");
  actions.className = "tmpl-card-actions";
  var revertBtn = document.createElement("button");
  revertBtn.className = "btn-sm danger";
  revertBtn.textContent = "Revert to default";
  revertBtn.onclick = revertTemplate;
  actions.appendChild(revertBtn);
  body.appendChild(actions);

  card.appendChild(body);
  return card;
}

function applyTemplate(key, t) {
  var unlockKey = "";
  if (t && t.is_paid) {
    unlockKey = prompt("This is a paid template. Enter your unlock key:", "") || "";
    if (!unlockKey) return;
  }
  showTmplProgress("Applying " + (t ? t.name : key) + "…",
    ["Fetching manifest…", "Downloading widget.css…", "Downloading admin.css…", "Applying theme…"]);
  api("POST", "/templates/" + encodeURIComponent(key) + "/apply", { unlock_key: unlockKey })
    .then(function() {
      finishTmplProgress(function() {
        toast("Template applied.");
        loadTemplates();
      });
    })
    .catch(function() { hideTmplProgress(); });
}

function revertTemplate() {
  if (!confirm("Revert to the default built-in look? This removes the currently installed template.")) return;
  api("DELETE", "/templates/installed").then(function() {
    var adminSkinEl = document.getElementById("st-template-admin-css");
    if (adminSkinEl) adminSkinEl.textContent = "";
    toast("Reverted to default.");
    loadTemplates();
  });
}

// ── Progress overlay (cosmetic — the real apply call is one fast request) ──
function showTmplProgress(title, steps) {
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
    if (i < steps.length) _tmplProgressTimer = setTimeout(tick, 150 + Math.random() * 100);
  }
  tick();
}

function finishTmplProgress(cb) {
  setTimeout(function() { hideTmplProgress(); if (cb) cb(); }, 300);
}

function hideTmplProgress() {
  if (_tmplProgressTimer) { clearTimeout(_tmplProgressTimer); _tmplProgressTimer = null; }
  var overlay = document.getElementById("tmpl-progress-overlay");
  if (overlay) overlay.classList.remove("open");
}

// ── 3rd-party import modal (mandatory, non-dismissable warning) ────────────
function openImportModal() {
  document.getElementById("tmpl-import-ack").checked = false;
  document.getElementById("tmpl-import-confirm-btn").disabled = true;
  document.getElementById("tmpl-import-name").value = "";
  document.getElementById("tmpl-import-package-file").value = "";
  document.getElementById("tmpl-import-package-summary").textContent = "";
  document.getElementById("tmpl-import-url-name").value = "";
  document.getElementById("tmpl-import-source-url").value = "";
  wireImportPackageSummary();
  setImportMode("paste");
  document.getElementById("tmpl-import-modal").classList.add("open");
}

function closeImportModal() {
  document.getElementById("tmpl-import-modal").classList.remove("open");
}

function setImportMode(mode) {
  _tmplImportMode = mode;
  document.getElementById("tmpl-import-tab-paste").classList.toggle("active", mode === "paste");
  document.getElementById("tmpl-import-tab-url").classList.toggle("active", mode === "url");
  document.getElementById("tmpl-import-paste-fields").style.display = mode === "paste" ? "" : "none";
  document.getElementById("tmpl-import-url-fields").style.display = mode === "url" ? "" : "none";
}

// Shows the picked zip's filename/size next to the field, same lightweight
// sanity check as the license-server admin's equivalent field.
function wireImportPackageSummary() {
  var input = document.getElementById("tmpl-import-package-file");
  input.onchange = function () {
    var file = input.files[0];
    document.getElementById("tmpl-import-package-summary").textContent = file
      ? "Selected: " + file.name + " (" + Math.round(file.size / 1024) + " KB)"
      : "";
  };
}

function confirmImport() {
  if (!document.getElementById("tmpl-import-ack").checked) return;

  var formData = new FormData();
  formData.append("acknowledged_warning", "true");
  if (_tmplImportMode === "url") {
    var sourceUrl = document.getElementById("tmpl-import-source-url").value.trim();
    if (!sourceUrl) { toast("Enter a source URL.", "error"); return; }
    formData.append("source_url", sourceUrl);
    formData.append("name", document.getElementById("tmpl-import-url-name").value.trim());
  } else {
    var fileInput = document.getElementById("tmpl-import-package-file");
    if (!fileInput.files.length) { toast("Choose a template package (.zip) first", "error"); return; }
    formData.append("file", fileInput.files[0]);
    formData.append("name", document.getElementById("tmpl-import-name").value.trim());
  }

  closeImportModal();
  showTmplProgress("Importing template…", ["Validating source…", "Fetching CSS…", "Applying theme…"]);
  fetch("/api/admin/templates/import", {
    method: "POST",
    headers: { Authorization: "Bearer " + TOKEN },
    body: formData,
  }).then(function (r) {
    return r.text().then(function (text) {
      var data;
      try { data = text ? JSON.parse(text) : {}; } catch (e) {
        throw new Error("Server returned an unexpected response (status " + r.status + ")");
      }
      if (!r.ok) throw new Error(data.detail || "Import failed");
      return data;
    });
  })
    .then(function() {
      finishTmplProgress(function() {
        toast("3rd-party template imported.");
        loadTemplates();
      });
    })
    .catch(function(e) { hideTmplProgress(); toast(e.message, "error"); });
}
