// app.seotools.js — the optional SEO Tools tab (product / reola-support):
// on-page audit + score, link health, and a 301/302 redirect manager for the
// public support portal. The whole feature is toggleable; enabling/disabling it
// plays a staged overlay that narrates each step and ends on "Finished".
// Shares the global scope + helpers (api, toast, escHtml, closeModal).

var _seoToolsEnabled = false;
var _seoRedirects = [];
var _seoLoaded = { audit: false, links: false, redirects: false, activity: false, settings: false };
var _seoLastExternals = [];

// ── Entry point + on/off state ────────────────────────────────────────────────
function loadSeoTools() {
  api("GET", "/seo-tools/status").then(function (s) {
    _seoToolsEnabled = !!s.enabled;
    document.getElementById("seotools-disabled").style.display = _seoToolsEnabled ? "none" : "";
    document.getElementById("seotools-enabled").style.display = _seoToolsEnabled ? "" : "none";
    if (_seoToolsEnabled) {
      _seoLoaded = { audit: false, links: false, redirects: false, activity: false };
      showSeoToolsTab("audit");
    } else {
      // Feature off — still show the saved activity trail (incl. the steps
      // from the last time it was turned off) beneath the enable card.
      loadSeoActivity("seotools-disabled-activity", "seotools-disabled-activity-wrap");
    }
  }).catch(function () {});
}

// ── Staged enable/disable overlay ─────────────────────────────────────────────
// Shows the overlay immediately, fires the toggle request, then reveals the
// real steps the server reports one at a time with a progress bar, and finishes
// on "Finished ✓" + a Done (Tamam) button that closes it.
function runSeoSetup(title, method, path, onDone) {
  var overlay = document.getElementById("seo-setup-overlay");
  var titleEl = document.getElementById("sso-title");
  var barEl = document.getElementById("sso-bar");
  var logEl = document.getElementById("sso-log");
  var spinner = document.getElementById("sso-spinner");
  var check = document.getElementById("sso-check");
  var doneBtn = document.getElementById("sso-done");

  titleEl.textContent = title;
  barEl.style.width = "0%";
  logEl.innerHTML = "";
  spinner.style.display = "";
  check.style.display = "none";
  doneBtn.style.display = "none";
  overlay.classList.add("open");

  api(method, path).then(function (res) {
    var steps = (res && res.steps) || [];
    var i = 0;
    function reveal() {
      if (i < steps.length) {
        var line = document.createElement("div");
        line.textContent = "• " + steps[i];
        logEl.appendChild(line);
        // Mark the previous line as completed (green) as we move past it.
        if (i > 0) logEl.children[i - 1].className = "done";
        barEl.style.width = Math.round(((i + 1) / (steps.length + 1)) * 100) + "%";
        logEl.scrollTop = logEl.scrollHeight;
        i++;
        setTimeout(reveal, 320 + Math.random() * 220);
      } else {
        if (steps.length) logEl.children[steps.length - 1].className = "done";
        barEl.style.width = "100%";
        var fin = document.createElement("div");
        fin.className = "done";
        fin.style.fontWeight = "700";
        fin.style.marginTop = "6px";
        fin.textContent = "✓ Finished";
        logEl.appendChild(fin);
        spinner.style.display = "none";
        check.style.display = "";
        titleEl.textContent = res.enabled ? "SEO Tools is on" : "SEO Tools is off";
        doneBtn.style.display = "";
        _seoToolsEnabled = !!res.enabled;
        if (typeof onDone === "function") onDone();
      }
    }
    reveal();
  }).catch(function () {
    // api() already toasted; close the overlay so the admin isn't stuck.
    overlay.classList.remove("open");
  });
}

function closeSeoSetupOverlay() {
  document.getElementById("seo-setup-overlay").classList.remove("open");
  loadSeoTools();  // reflect the new on/off state in the page
}

function enableSeoTools() {
  runSeoSetup("Enabling SEO Tools…", "POST", "/seo-tools/enable");
}

function disableSeoTools() {
  if (!confirm("Turn SEO Tools off? Your redirect rules are kept but stop working until you turn it back on.")) return;
  runSeoSetup("Turning SEO Tools off…", "POST", "/seo-tools/disable");
}

// ── Sub-tabs ──────────────────────────────────────────────────────────────────
function showSeoToolsTab(tab) {
  ["audit", "links", "redirects", "activity", "settings"].forEach(function (t) {
    document.getElementById("seotools-sub-" + t).style.display = t === tab ? "" : "none";
    document.getElementById("seotools-tab-" + t).classList.toggle("active", t === tab);
  });
  if (!_seoLoaded[tab]) {
    _seoLoaded[tab] = true;
    if (tab === "audit") loadSeoAudit();
    else if (tab === "links") loadSeoLinks();
    else if (tab === "redirects") loadSeoRedirects();
    else if (tab === "activity") loadSeoActivity();
    else loadSeoConfig();
  }
}

// Generic accordion toggle: expands the row's body downward. Optional
// data-lazy on the .seo-acc makes it fetch its body once, the first time it's
// opened, via the function named in data-loader with args in data-args.
function toggleSeoAcc(headEl) {
  var acc = headEl.closest(".seo-acc");
  var opening = !acc.classList.contains("open");
  acc.classList.toggle("open");
  if (opening && acc.dataset.lazy === "1" && acc.dataset.loaded !== "1") {
    acc.dataset.loaded = "1";
    var body = acc.querySelector(".seo-acc-body");
    body.innerHTML = "<div style='color:#94a3b8;font-size:12px;padding-top:10px'>Loading…</div>";
    loadAuditDetailInto(body, acc.dataset.kind, parseInt(acc.dataset.id, 10));
  }
}

// ── Audit ─────────────────────────────────────────────────────────────────────
function seoScoreColor(s) {
  if (s >= 90) return "#15803d";
  if (s >= 75) return "#2563eb";
  if (s >= 60) return "#a16207";
  if (s >= 40) return "#c2410c";
  return "#b91c1c";
}
function seoScoreBadge(score, grade) {
  return "<span class='seo-score-badge' style='background:" + seoScoreColor(score) + "'>" +
    score + (grade ? "<span style='font-size:10px;opacity:.85;margin-left:2px'>" + escHtml(grade) + "</span>" : "") + "</span>";
}

function loadSeoAudit() {
  api("GET", "/seo-tools/audit").then(function (data) {
    var refEl = document.getElementById("seotools-audit-refreshed");
    if (refEl) {
      if (data.last_audit_at) {
        refEl.textContent = "Last refresh: " + data.last_audit_at.replace("T", " ").slice(0, 16) +
          (data.auto_audit && data.auto_audit !== "off" ? " (auto: " + data.auto_audit + ")" : "");
      } else {
        refEl.textContent = data.auto_audit && data.auto_audit !== "off" ? "Auto-audit: " + data.auto_audit : "";
      }
    }
    document.getElementById("seotools-audit-summary").innerHTML =
      "<div style='display:flex;gap:14px;align-items:center;padding:12px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px'>" +
      seoScoreBadge(data.average_score || 0, "") +
      "<div style='font-size:13px'><b>Site average</b> across " + data.count + " item(s). Lowest-scoring first. Click a row to expand.</div></div>";
    var rows = (data.items || []).map(function (it) {
      var kindLabel = it.kind === "article" ? "Article" : "Page";
      return "<div class='seo-acc' data-lazy='1' data-loaded='0' data-kind='" + it.kind + "' data-id='" + it.id + "'>" +
        "<div class='seo-acc-head' onclick='toggleSeoAcc(this)'>" +
        seoScoreBadge(it.score, it.grade) +
        "<div style='flex:1'><div style='font-weight:600;font-size:13px'>" + escHtml(it.title) + "</div>" +
        "<div style='font-size:11px;color:#94a3b8'>" + kindLabel + " · /" + (it.kind === "article" ? "kb" : "p") + "/" + escHtml(it.slug || "") + (it.published ? "" : " · draft") + "</div></div>" +
        "<div style='font-size:12px;color:" + (it.issues ? "#c2410c" : "#15803d") + "'>" + (it.issues ? it.issues + " to review" : "Clean") + "</div>" +
        "<span class='seo-acc-caret'>▶</span></div>" +
        "<div class='seo-acc-body'></div></div>";
    }).join("");
    document.getElementById("seotools-audit-rows").innerHTML = rows ||
      "<div style='color:#94a3b8;font-size:13px'>No articles or pages yet.</div>";
  });
}

// Fills an accordion body with one item's full audit checklist (lazy-loaded).
function loadAuditDetailInto(bodyEl, kind, id) {
  api("GET", "/seo-tools/audit/" + kind + "/" + id).then(function (a) {
    var icon = { pass: "✅", warn: "⚠️", fail: "❌" };
    var checks = a.checks.map(function (c) {
      return "<div style='display:flex;gap:10px;padding:8px 0;border-bottom:1px solid #f1f5f9'>" +
        "<div style='font-size:15px'>" + (icon[c.status] || "•") + "</div>" +
        "<div><div style='font-weight:600;font-size:13px'>" + escHtml(c.label) + "</div>" +
        "<div style='color:#64748b;font-size:12.5px'>" + escHtml(c.detail) + "</div></div></div>";
    }).join("");
    var s = a.stats;
    bodyEl.innerHTML =
      "<div style='color:#94a3b8;font-size:12px;padding:10px 0 6px'>" + s.words + " words · " + s.headings +
      " subheadings · <a href='" + escHtml(a.public_path) + "' target='_blank'>View page ↗</a></div>" + checks;
  }).catch(function () {
    bodyEl.innerHTML = "<div style='color:#b91c1c;font-size:12px;padding-top:10px'>Could not load details.</div>";
  });
}

// ── Refresh audit now ─────────────────────────────────────────────────────────
function refreshSeoAudit() {
  api("POST", "/seo-tools/audit/refresh").then(function () {
    toast("Audit refreshed.");
    loadSeoAudit();
  });
}

// ── Automation settings ───────────────────────────────────────────────────────
function loadSeoConfig() {
  api("GET", "/seo-tools/config").then(function (c) {
    document.getElementById("seocfg-auto-audit").value = c.auto_audit || "off";
    document.getElementById("seocfg-audit-alerts").checked = !!c.audit_alerts;
    document.getElementById("seocfg-rich-preview").checked = !!c.rich_preview;
  });
}

function saveSeoConfig() {
  var btn = document.getElementById("seocfg-save");
  if (btn.disabled) return;
  btn.disabled = true;
  api("PUT", "/seo-tools/config", {
    auto_audit: document.getElementById("seocfg-auto-audit").value,
    audit_alerts: document.getElementById("seocfg-audit-alerts").checked,
    rich_preview: document.getElementById("seocfg-rich-preview").checked,
  }).then(function () {
    toast("Automation settings saved.");
  }).catch(function () {}).then(function () { btn.disabled = false; });
}

// ── Activity trail ────────────────────────────────────────────────────────────
var _seoActionMeta = {
  enabled: ["🟢", "#15803d"], disabled: ["⚪", "#64748b"],
  redirect_created: ["➕", "#2563eb"], redirect_auto: ["🤖", "#7c3aed"],
  redirect_updated: ["✏️", "#a16207"], redirect_deleted: ["🗑️", "#b91c1c"],
  link_check: ["🌐", "#0891b2"], config_updated: ["⚙️", "#475569"],
  auto_audit: ["🔄", "#0891b2"], audit_refresh: ["🔄", "#0891b2"],
  audit_alert: ["⚠️", "#b91c1c"],
};

function loadSeoActivity(targetId, wrapId) {
  targetId = targetId || "seotools-activity-rows";
  api("GET", "/seo-tools/activity").then(function (list) {
    if (wrapId) {
      // Only reveal the disabled-card history section when there's something.
      document.getElementById(wrapId).style.display = (list && list.length) ? "" : "none";
    }
    var rows = (list || []).map(function (e) {
      var meta = _seoActionMeta[e.action] || ["•", "#64748b"];
      var when = e.created_at ? e.created_at.replace("T", " ").slice(0, 16) : "";
      var body = e.detail
        ? "<pre>" + escHtml(e.detail) + "</pre>"
        : "<div style='color:#94a3b8;font-size:12px;padding-top:10px'>No extra detail.</div>";
      return "<div class='seo-acc'>" +
        "<div class='seo-acc-head' onclick='toggleSeoAcc(this)'>" +
        "<span style='font-size:15px'>" + meta[0] + "</span>" +
        "<div style='flex:1'><div style='font-weight:600;font-size:13px;color:" + meta[1] + "'>" + escHtml(e.summary) + "</div>" +
        "<div style='font-size:11px;color:#94a3b8'>" + escHtml(when) + (e.actor ? " · " + escHtml(e.actor) : "") + "</div></div>" +
        "<span class='seo-acc-caret'>▶</span></div>" +
        "<div class='seo-acc-body'>" + body + "</div></div>";
    }).join("");
    document.getElementById(targetId).innerHTML = rows ||
      "<div style='color:#94a3b8;font-size:13px'>No activity recorded yet.</div>";
  });
}

// ── Link health ───────────────────────────────────────────────────────────────
function loadSeoLinks() {
  api("GET", "/seo-tools/links").then(function (data) {
    _seoLastExternals = (data.external_urls || []).map(function (e) { return e.url; });
    var dangling = (data.dangling_redirects || []).map(function (d) {
      return "<div class='seo-row' style='cursor:default'><div style='flex:1'><code>" + escHtml(d.from_path) +
        "</code> → <code>" + escHtml(d.to_path) + "</code></div>" +
        "<button class='btn-sm' onclick='openSeoRedirectModal(" + d.id + ")'>Fix</button></div>";
    }).join("");
    var externals = (data.external_urls || []).map(function (e) {
      return "<div class='seo-row' id='ext-" + escHtml(e.url).replace(/[^a-z0-9]/gi, "") + "' style='cursor:default'>" +
        "<div style='flex:1;font-size:12.5px'><code>" + escHtml(e.url) + "</code>" +
        "<div style='font-size:11px;color:#94a3b8'>in “" + escHtml(e.title) + "”</div></div>" +
        "<span class='ext-status' style='font-size:12px;color:#94a3b8'>—</span></div>";
    }).join("");
    document.getElementById("seotools-links-body").innerHTML =
      "<h4 style='margin:6px 0 8px;font-size:13px'>Dangling redirects <span style='color:#94a3b8;font-weight:400'>(target no longer resolves)</span></h4>" +
      (dangling || "<div style='color:#15803d;font-size:13px'>None — every redirect target resolves. 🎉</div>") +
      "<h4 style='margin:18px 0 8px;font-size:13px'>External links in content <span style='color:#94a3b8;font-weight:400'>(" + (data.external_count || 0) + ")</span></h4>" +
      (externals || "<div style='color:#94a3b8;font-size:13px'>No external links found in content.</div>");
  });
}

function checkExternalLinks() {
  if (!_seoLastExternals.length) { toast("No external links to check.", "error"); return; }
  var btn = document.getElementById("seotools-checkext-btn");
  btn.disabled = true; btn.textContent = "Checking…";
  api("POST", "/seo-tools/links/check-external", { urls: _seoLastExternals }).then(function (res) {
    var byUrl = {};
    (res.results || []).forEach(function (r) { byUrl[r.url] = r; });
    document.querySelectorAll("#seotools-links-body .seo-row").forEach(function (row) {
      var codeEl = row.querySelector("code");
      var statusEl = row.querySelector(".ext-status");
      if (!codeEl || !statusEl) return;
      var r = byUrl[codeEl.textContent];
      if (!r) return;
      var map = { ok: ["OK", "#15803d"], broken: ["Broken", "#b91c1c"],
                  unreachable: ["Unreachable", "#c2410c"], blocked: ["Blocked", "#a16207"] };
      var m = map[r.status] || ["?", "#94a3b8"];
      statusEl.textContent = (r.code ? r.code + " " : "") + m[0];
      statusEl.style.color = m[1];
    });
    toast(res.broken_count ? (res.broken_count + " link(s) look broken.") : "All external links reachable.",
          res.broken_count ? "error" : undefined);
  }).catch(function () {}).then(function () {
    btn.disabled = false; btn.textContent = "🌐 Check external links";
  });
}

// ── Redirects ─────────────────────────────────────────────────────────────────
function loadSeoRedirects() {
  api("GET", "/seo-tools/redirects").then(function (list) {
    _seoRedirects = list;
    var rows = list.map(function (r) {
      return "<div class='seo-row' style='cursor:default'>" +
        "<div style='flex:1;font-size:12.5px'><code>" + escHtml(r.from_path) + "</code> → <code>" + escHtml(r.to_path) + "</code>" +
        "<div style='font-size:11px;color:#94a3b8'>" + r.status_code + (r.is_active ? "" : " · inactive") + " · " + r.hits + " hits" +
        (r.note ? " · " + escHtml(r.note) : "") + "</div></div>" +
        "<button class='btn-sm' onclick='openSeoRedirectModal(" + r.id + ")'>Edit</button>" +
        "<button class='btn-sm' style='color:#b91c1c' onclick='deleteSeoRedirect(" + r.id + ")'>Delete</button></div>";
    }).join("");
    document.getElementById("seotools-redirect-rows").innerHTML = rows ||
      "<div style='color:#94a3b8;font-size:13px'>No redirects yet. Add one for a moved or retired page.</div>";
  });
}

function openSeoRedirectModal(id) {
  document.getElementById("seo-redirect-id").value = id || "";
  var activeWrap = document.getElementById("seo-redirect-active-wrap");
  if (id) {
    var r = _seoRedirects.filter(function (x) { return x.id === id; })[0] || {};
    document.getElementById("seo-redirect-modal-title").textContent = "Edit redirect";
    document.getElementById("seo-redirect-from").value = r.from_path || "";
    document.getElementById("seo-redirect-to").value = r.to_path || "";
    document.getElementById("seo-redirect-status").value = String(r.status_code || 301);
    document.getElementById("seo-redirect-active").checked = r.is_active !== false;
    document.getElementById("seo-redirect-note").value = r.note || "";
    activeWrap.style.display = "";
  } else {
    document.getElementById("seo-redirect-modal-title").textContent = "New redirect";
    document.getElementById("seo-redirect-from").value = "";
    document.getElementById("seo-redirect-to").value = "";
    document.getElementById("seo-redirect-status").value = "301";
    document.getElementById("seo-redirect-active").checked = true;
    document.getElementById("seo-redirect-note").value = "";
    activeWrap.style.display = "none";  // POST always creates active
  }
  document.getElementById("seo-redirect-modal").classList.add("open");
}

function saveSeoRedirect() {
  var btn = document.getElementById("seo-redirect-save");
  if (btn.disabled) return;
  var id = document.getElementById("seo-redirect-id").value;
  var body = {
    from_path: document.getElementById("seo-redirect-from").value.trim(),
    to_path: document.getElementById("seo-redirect-to").value.trim(),
    status_code: parseInt(document.getElementById("seo-redirect-status").value, 10),
    note: document.getElementById("seo-redirect-note").value.trim(),
  };
  if (!body.from_path || !body.to_path) { toast("Both fields are required.", "error"); return; }
  var req;
  if (id) {
    body.is_active = document.getElementById("seo-redirect-active").checked;
    req = api("PATCH", "/seo-tools/redirects/" + id, body);
  } else {
    req = api("POST", "/seo-tools/redirects", body);
  }
  btn.disabled = true;
  req.then(function () {
    toast(id ? "Redirect updated." : "Redirect created.");
    closeModal("seo-redirect-modal");
    loadSeoRedirects();
  }).catch(function () {}).then(function () { btn.disabled = false; });
}

function deleteSeoRedirect(id) {
  if (!confirm("Delete this redirect? The old URL will 404 again unless another rule covers it.")) return;
  api("DELETE", "/seo-tools/redirects/" + id).then(function () {
    toast("Redirect deleted.");
    loadSeoRedirects();
  });
}
