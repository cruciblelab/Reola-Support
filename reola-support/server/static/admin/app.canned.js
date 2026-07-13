// app.canned.js — Canned response shortcuts: autocomplete dropdown and CRUD modal.
// Extracted from index.html; all files share one global scope and load in order.

function loadCanned() {
  // Runs unconditionally on every page load (see app.forms.js) to populate
  // the "/" autocomplete — on a license tier without canned_responses this
  // 403s, which is expected and already toasted by api(); swallow it here
  // so it doesn't surface as an unhandled promise rejection.
  api("GET", "/canned").then(function(data) { canned = Array.isArray(data) ? data : []; }).catch(function(){});
}

function checkCannedTrigger(val) {
  var dd = document.getElementById("canned-dropdown");
  if (!val.startsWith("/") || !canned.length) { dd.style.display="none"; return; }
  var q = val.slice(1).toLowerCase();
  var matches = canned.filter(function(c) {
    return (c.shortcut||"").toLowerCase().startsWith(q) || c.title.toLowerCase().includes(q);
  });
  if (!matches.length) { dd.style.display="none"; return; }
  dd.innerHTML = matches.map(function(c) {
    return '<div class="cd-item" onclick="insertCanned(' + c.id + ')">' +
      '<div class="cd-title">' + escHtml(c.title) + (c.shortcut ? ' <small style="color:#94a3b8">/' + escHtml(c.shortcut) + '</small>' : '') + '</div>' +
      '<div class="cd-preview">' + escHtml(c.content.substring(0,80)) + '</div>' +
      '</div>';
  }).join("");
  dd.style.display = "block";
}

function insertCanned(id) {
  var cr = canned.find(function(c){ return c.id===id; });
  if (cr) {
    document.getElementById("msg-input").value = cr.content;
    document.getElementById("canned-dropdown").style.display = "none";
    document.getElementById("msg-input").focus();
  }
}

function openCannedModal() {
  api("GET", "/canned").then(function(data) {
    canned = Array.isArray(data) ? data : [];
    document.getElementById("canned-list").innerHTML = data.map(function(c) {
      return '<div class="cr-row">' +
        '<div style="flex:1"><div class="cr-title">' + escHtml(c.title) + (c.shortcut ? ' <small>/' + escHtml(c.shortcut) + '</small>' : '') + (c.pack_source ? ' <small style="color:#94a3b8">📦</small>' : '') + '</div>' +
        '<div class="cr-content">' + escHtml(c.content.substring(0,100)) + '</div></div>' +
        '<button class="cr-del" onclick="deleteCanned(' + c.id + ')">🗑</button></div>';
    }).join("") || '<p style="color:#94a3b8;font-size:13px">No canned responses yet.</p>';
  });
  document.getElementById("canned-modal").classList.add("open");
}

function createCanned() {
  var title = document.getElementById("cr-title").value.trim();
  var content = document.getElementById("cr-content").value.trim();
  var shortcut = document.getElementById("cr-shortcut").value.trim();
  if (!title || !content) { toast("Title and content are required", "error"); return; }
  api("POST", "/canned", { title, content, shortcut }).then(function() {
    toast("Canned response added");
    openCannedModal();
    document.getElementById("cr-title").value="";
    document.getElementById("cr-content").value="";
    document.getElementById("cr-shortcut").value="";
  });
}

function deleteCanned(id) {
  if (!confirm("Delete this?")) return;
  api("DELETE", "/canned/" + id).then(function() { openCannedModal(); });
}

// ── Canned Response Packs marketplace ────────────────────────────────────────
// Sector-specific bundles fetched from the license server (see
// canned_pack_manager.py); installing one copies its replies into the same
// list rendered above, tagged pack_source — see that module's docstring for
// why re-installing/updating overwrites them wholesale.

var _cpkBrowserLoaded = false;

function toggleCannedPacksBrowser() {
  var box = document.getElementById("cpk-browser");
  var open = box.style.display !== "none";
  box.style.display = open ? "none" : "block";
  document.getElementById("cpk-browse-toggle").textContent = open ? "Browse packs" : "Hide packs";
  if (!open && !_cpkBrowserLoaded) {
    _cpkBrowserLoaded = true;
    loadCannedPacksData();
  }
}

function loadCannedPacksData() {
  var installedEl = document.getElementById("cpk-installed-list");
  var catalogEl = document.getElementById("cpk-catalog-list");
  catalogEl.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">Loading packs…</p>";
  api("GET", "/canned-packs/installed").then(function(installed) {
    renderCannedPacksInstalled(installed || []);
  }).catch(function() { installedEl.innerHTML = ""; });
  api("GET", "/canned-packs/catalog").then(function(data) {
    renderCannedPacksCatalog(data && data.packs ? data.packs : [], data ? data.error : null);
  }).catch(function() {
    catalogEl.innerHTML = "<p style=\"color:#dc2626;font-size:13px\">Failed to load the pack catalog.</p>";
  });
}

function renderCannedPacksInstalled(installed) {
  var el = document.getElementById("cpk-installed-list");
  if (!installed.length) { el.innerHTML = ""; return; }
  el.innerHTML = installed.map(function(row) {
    return '<div class="cr-row">' +
      '<div style="flex:1"><div class="cr-title">' + escHtml(row.name) +
      (row.update_available ? ' <small style="color:#d97706">update available</small>' : '') + '</div>' +
      '<div class="cr-content">' + escHtml(row.category || "") + ' · v' + row.version + '</div></div>' +
      (row.update_available ? '<button class="btn-sm" onclick="installCannedPack(\'' + row.pack_key + '\')">Update</button>' : '') +
      '<button class="btn-sm danger" onclick="uninstallCannedPack(\'' + row.pack_key + '\')">Uninstall</button>' +
      '</div>';
  }).join("");
}

function renderCannedPacksCatalog(packs, error) {
  var el = document.getElementById("cpk-catalog-list");
  if (error) {
    el.innerHTML = "<p style=\"color:#dc2626;font-size:13px\">Couldn't reach the license server: " + escHtml(error) + "</p>";
    return;
  }
  if (!packs.length) { el.innerHTML = "<p style=\"color:#94a3b8;font-size:13px\">No packs available.</p>"; return; }
  el.innerHTML = packs.map(function(p) {
    return '<div class="cr-row">' +
      '<div style="flex:1"><div class="cr-title">' + escHtml(p.name) + '</div>' +
      '<div class="cr-content">' + escHtml(p.description || "") + ' · ' + p.item_count + ' replies</div></div>' +
      '<button class="btn-sm primary" onclick="installCannedPack(\'' + p.key + '\')">Install</button>' +
      '</div>';
  }).join("");
}

function installCannedPack(key) {
  api("POST", "/canned-packs/" + key + "/install").then(function(res) {
    toast("Installed \"" + res.name + "\" (" + res.item_count + " replies)");
    loadCannedPacksData();
    loadCanned();
    if (document.getElementById("canned-modal").classList.contains("open")) openCannedModal();
  });
}

function uninstallCannedPack(key) {
  if (!confirm("Uninstall this pack? Its replies will be removed from the list above.")) return;
  api("DELETE", "/canned-packs/" + key).then(function() {
    toast("Pack uninstalled");
    loadCannedPacksData();
    loadCanned();
    if (document.getElementById("canned-modal").classList.contains("open")) openCannedModal();
  });
}
