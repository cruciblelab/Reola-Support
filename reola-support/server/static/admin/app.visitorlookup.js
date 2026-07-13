// app.visitorlookup.js — Per-conversation notes, visitor info panel, and the
// Data page (visitor search, profile view, single/bulk delete, restore).
// Extracted from index.html; all files share one global scope and load in order.

// ── Notes ────────────────────────────────────────────────────────────────────
var notesCollapsed = false;

function toggleNotes() {
  notesCollapsed = !notesCollapsed;
  document.getElementById("notes-list").style.display = notesCollapsed ? "none" : "";
  document.getElementById("notes-input-row").style.display = notesCollapsed ? "none" : "";
  document.getElementById("notes-toggle").textContent = notesCollapsed ? "▸" : "▾";
}

function loadNotes(convId) {
  if (!convId) return;
  api("GET", "/conversations/" + convId + "/notes").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("notes-list").innerHTML = list.map(function(n) {
      var t = n.created_at ? new Date(n.created_at).toLocaleString([], {dateStyle:"short",timeStyle:"short"}) : "";
      return '<div class="note-item">' + escHtml(n.content) +
        '<div class="note-meta">' + escHtml(n.agent_name) + ' · ' + t +
        ' <button onclick="deleteNote(' + convId + ',' + n.id + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;font-size:10px">✕</button></div></div>';
    }).join("") || '<p style="font-size:11px;color:#92400e;margin:0">No notes.</p>';
  });
}

function addNote() {
  if (!currentConvId) return;
  var content = document.getElementById("note-input").value.trim();
  if (!content) return;
  api("POST", "/conversations/" + currentConvId + "/notes", { content: content }).then(function() {
    document.getElementById("note-input").value = "";
    loadNotes(currentConvId);
    toast("Note added");
  });
}

function deleteNote(convId, noteId) {
  api("DELETE", "/conversations/" + convId + "/notes/" + noteId).then(function() {
    loadNotes(convId);
    toast("Note deleted");
  });
}

// ── Visitor info panel ────────────────────────────────────────────────────────
var currentVisitorId = null;

function toggleVisitorInfo() {
  var panel = document.getElementById("visitor-info-panel");
  panel.classList.toggle("open");
}

function loadVisitorInfo(visitorId, name, email, vid, convData) {
  currentVisitorId = visitorId;
  document.getElementById("vip-name").textContent = name || "-";
  document.getElementById("vip-email").textContent = email || "-";
  document.getElementById("vip-id").textContent = vid || "-";
  // Security fields
  if (convData) {
    document.getElementById("vip-ip").textContent = convData.ip_address || "-";
    var loc = [convData.city, convData.country].filter(Boolean).join(", ") || "-";
    document.getElementById("vip-location").textContent = loc;
    document.getElementById("vip-lang").textContent = convData.language || "-";
    document.getElementById("vip-ua").textContent = convData.user_agent || "-";
  }

  // Load custom fields
  api("GET", "/visitors/" + visitorId + "/fields").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("vip-fields-list").innerHTML = list.map(function(f) {
      return '<div class="vip-field"><span class="vf-key">' + escHtml(f.key) + ':</span><span>' + escHtml(f.value) +
        ' <button onclick="deleteVisitorField(\'' + escHtml(f.key) + '\')" style="background:none;border:none;color:#dc2626;cursor:pointer;font-size:10px">✕</button></span></div>';
    }).join("") || '<p style="font-size:11px;color:#94a3b8">No custom fields.</p>';
  });

  // Load page history
  api("GET", "/visitors/" + visitorId + "/pages").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("vip-pages-list").innerHTML = list.slice(0, 10).map(function(p) {
      var t = p.created_at ? new Date(p.created_at).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "";
      return '<div class="page-hist-item">' + t + ' <a href="' + escHtml(safeHref(p.url)) + '" target="_blank" style="color:#2563eb">' + escHtml(p.title || p.url) + '</a></div>';
    }).join("") || '<p style="font-size:11px;color:#94a3b8">No page history.</p>';
  });

  // Load conversation history
  api("GET", "/visitors/" + visitorId + "/history").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("vip-history-list").innerHTML = list.map(function(c) {
      var t = c.created_at ? new Date(c.created_at).toLocaleDateString() : "";
      return '<div class="prev-conv-item" onclick="openConv(' + c.id + ')">' +
        t + ' · ' + escHtml(c.status) + (c.last_message ? ' — ' + escHtml((c.last_message.content||"").substring(0,40)) : '') + '</div>';
    }).join("") || '<p style="font-size:11px;color:#94a3b8">No previous conversations.</p>';
  });

  // Load form responses
  api("GET", "/visitors/" + visitorId + "/forms").then(function(data) {
    document.getElementById("vip-forms-list").innerHTML = renderVisitorForms(data);
  });

  // Reveal the destructive "delete all data" action only to permitted agents.
  var danger = document.getElementById("vip-danger-section");
  if (danger) danger.style.display = can("delete_data") ? "" : "none";
  var compActions = document.getElementById("vip-compliance-actions");
  if (compActions) compActions.style.display = can("delete_data") ? "" : "none";
}

// Shared renderer for a visitor's form submissions (used by panel + lookup page).
function renderVisitorForms(data) {
  var list = Array.isArray(data) ? data : [];
  if (!list.length) return '<p style="font-size:11px;color:#94a3b8">No form responses.</p>';
  return list.map(function(s) {
    var when = s.submitted_at ? new Date(s.submitted_at).toLocaleString() : "";
    var rows = (s.answers || []).map(function(a) {
      return '<div class="vip-field"><span class="vf-key">' + escHtml(a.label) + ':</span><span>' + escHtml(String(a.value)) + '</span></div>';
    }).join("");
    return '<div style="margin-bottom:10px">' +
      '<div style="font-size:11px;font-weight:600;color:#475569">' + escHtml(s.form_name) +
      ' <span style="color:#94a3b8;font-weight:400">· ' + when + '</span></div>' + rows + '</div>';
  }).join("");
}

// Delete-all-data button inside the visitor info panel.
function deleteVisitorDataFromPanel() {
  if (!currentVisitorId) { toast("Visitor ID not found", "error"); return; }
  if (!confirm("All data for this visitor will be deleted. It will be recoverable for 14 days. Continue?")) return;
  api("DELETE", "/visitors/" + currentVisitorId + "/data").then(function(res) {
    toast("Visitor data deleted (" + ((res && res.archived_items) || 0) + " items archived)");
    toggleVisitorInfo();
    loadConvs();
  }).catch(function() { toast("Deletion failed", "error"); });
}

function addVisitorField() {
  if (!currentVisitorId) return;
  var key = document.getElementById("vip-field-key").value.trim();
  var value = document.getElementById("vip-field-val").value.trim();
  if (!key) return;
  api("POST", "/visitors/" + currentVisitorId + "/fields", { key: key, value: value }).then(function() {
    document.getElementById("vip-field-key").value = "";
    document.getElementById("vip-field-val").value = "";
    loadVisitorInfo(currentVisitorId,
      document.getElementById("vip-name").textContent,
      document.getElementById("vip-email").textContent,
      currentVisitorId);
    toast("Field added");
  });
}

function deleteVisitorField(key) {
  if (!currentVisitorId) return;
  api("DELETE", "/visitors/" + currentVisitorId + "/fields/" + encodeURIComponent(key)).then(function() {
    loadVisitorInfo(currentVisitorId,
      document.getElementById("vip-name").textContent,
      document.getElementById("vip-email").textContent,
      currentVisitorId);
    toast("Field deleted");
  });
}

// ── Data page (search · profile · single/bulk delete · restore) ───────────────
function loadVisitorLookup() {
  document.getElementById("vl-results").innerHTML = "";
  document.getElementById("vl-profile").style.display = "none";
  document.getElementById("vl-profile").innerHTML = "";
  clearVlSelection();
  loadVisitorArchives();
  loadDataOverview();
}

var vlResults = [];      // last search results, referenced by index from the DOM
var vlCurrentVid = null; // visitor whose profile is currently shown
var vlSelected = {};     // visitor_id -> true, for bulk delete

function runVisitorSearch() {
  var q = document.getElementById("vl-search").value.trim();
  var box = document.getElementById("vl-results");
  box.innerHTML = '<p style="font-size:12px;color:#94a3b8">Searching…</p>';
  clearVlSelection();
  api("GET", "/visitors/search?q=" + encodeURIComponent(q)).then(function(data) {
    vlResults = Array.isArray(data) ? data : [];
    document.getElementById("vl-select-all-row").style.display = vlResults.length ? "block" : "none";
    if (!vlResults.length) { box.innerHTML = '<p style="font-size:13px;color:#94a3b8">No visitors found.</p>'; return; }
    box.innerHTML = vlResults.map(function(v, i) {
      var seen = v.last_seen ? new Date(v.last_seen).toLocaleString() : "";
      return '<div class="prev-conv-item" style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;display:flex;align-items:flex-start;gap:10px">' +
        '<input type="checkbox" class="vl-row-check" data-vid="' + escHtml(v.visitor_id) + '" style="margin-top:3px" onclick="event.stopPropagation();toggleVlSelect(\'' + escHtml(v.visitor_id) + '\',this.checked)">' +
        '<div style="flex:1;cursor:pointer" onclick="viewVisitorProfileByIdx(' + i + ')">' +
        '<strong>' + escHtml(v.visitor_name || "Visitor") + '</strong>' +
        (v.visitor_email ? ' · ' + escHtml(v.visitor_email) : '') +
        '<div style="font-size:11px;color:#94a3b8;margin-top:2px">' + escHtml(v.visitor_id) +
        ' · ' + v.conversation_count + ' conversation(s) · ' + seen + '</div></div></div>';
    }).join("");
  }).catch(function() { box.innerHTML = '<p style="font-size:13px;color:#dc2626">Search failed.</p>'; });
}

function toggleVlSelect(vid, checked) {
  if (checked) vlSelected[vid] = true; else delete vlSelected[vid];
  updateVlBulkBar();
}

function toggleVlSelectAll(checked) {
  Array.prototype.forEach.call(document.querySelectorAll(".vl-row-check"), function(cb) {
    cb.checked = checked;
    if (checked) vlSelected[cb.getAttribute("data-vid")] = true; else delete vlSelected[cb.getAttribute("data-vid")];
  });
  updateVlBulkBar();
}

function clearVlSelection() {
  vlSelected = {};
  var all = document.getElementById("vl-select-all");
  if (all) all.checked = false;
  Array.prototype.forEach.call(document.querySelectorAll(".vl-row-check"), function(cb) { cb.checked = false; });
  updateVlBulkBar();
}

function updateVlBulkBar() {
  var ids = Object.keys(vlSelected);
  document.getElementById("vl-bulk-bar").style.display = ids.length ? "flex" : "none";
  document.getElementById("vl-bulk-count").textContent = ids.length + " selected";
}

function bulkDeleteSelectedVisitors() {
  var ids = Object.keys(vlSelected);
  if (!ids.length) return;
  if (!confirm("All data for " + ids.length + " visitor(s) will be deleted. Each one is archived separately and recoverable for 14 days. Continue?")) return;
  api("POST", "/visitors/bulk-delete", { visitor_ids: ids }).then(function(res) {
    var total = (res && res.total_archived) || 0;
    toast("Deleted " + ((res && res.results && res.results.length) || 0) + " visitor(s), " + total + " items archived");
    document.getElementById("vl-profile").style.display = "none";
    clearVlSelection();
    runVisitorSearch();
    loadVisitorArchives();
    loadDataOverview();
  }).catch(function() { toast("Bulk deletion failed", "error"); });
}

function viewVisitorProfileByIdx(i) {
  var v = vlResults[i];
  if (v) viewVisitorProfile(v.visitor_id, v.visitor_name || "", v.visitor_email || "");
}

function viewVisitorProfile(vid, name, email) {
  vlCurrentVid = vid;
  var el = document.getElementById("vl-profile");
  el.style.display = "block";
  el.innerHTML = '<p style="font-size:12px;color:#94a3b8">Loading…</p>';
  Promise.all([
    api("GET", "/visitors/" + vid + "/fields").catch(function(){return [];}),
    api("GET", "/visitors/" + vid + "/forms").catch(function(){return [];}),
    api("GET", "/visitors/" + vid + "/history").catch(function(){return [];}),
    api("GET", "/visitors/" + vid + "/pages").catch(function(){return [];}),
  ]).then(function(r) {
    var fields = r[0], forms = r[1], history = r[2], pages = r[3];
    var fieldsHtml = (Array.isArray(fields) && fields.length)
      ? fields.map(function(f){ return '<div class="vip-field"><span class="vf-key">' + escHtml(f.key) + ':</span><span>' + escHtml(f.value) + '</span></div>'; }).join("")
      : '<p style="font-size:11px;color:#94a3b8">No custom fields.</p>';
    var histHtml = (Array.isArray(history) && history.length)
      ? history.map(function(c){ var t = c.created_at ? new Date(c.created_at).toLocaleDateString() : ""; return '<div class="prev-conv-item" onclick="openConv(' + c.id + ')">' + t + ' · ' + escHtml(c.status) + (c.last_message ? ' — ' + escHtml((c.last_message.content||"").substring(0,50)) : '') + '</div>'; }).join("")
      : '<p style="font-size:11px;color:#94a3b8">No conversations.</p>';
    var pagesHtml = (Array.isArray(pages) && pages.length)
      ? pages.slice(0,15).map(function(p){ var t = p.created_at ? new Date(p.created_at).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : ""; return '<div class="page-hist-item">' + t + ' ' + escHtml(p.title || p.url) + '</div>'; }).join("")
      : '<p style="font-size:11px;color:#94a3b8">No page history.</p>';
    var del = can("delete_data")
      ? '<button class="btn-sm danger" style="margin-top:14px" onclick="deleteVisitorFromLookup()">🗑️ Delete all data (recoverable 14 days)</button>'
      : '';
    el.innerHTML =
      '<h3 style="font-size:16px;font-weight:700;margin-bottom:2px">' + escHtml(name || "Visitor") + '</h3>' +
      '<div style="font-size:12px;color:#64748b;margin-bottom:14px">' + (email ? escHtml(email) + ' · ' : '') + '<span style="word-break:break-all">' + escHtml(vid) + '</span></div>' +
      '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px">' +
        '<div><h4 style="font-size:12px;text-transform:uppercase;color:#94a3b8;margin-bottom:6px">Custom Fields</h4>' + fieldsHtml + '</div>' +
        '<div><h4 style="font-size:12px;text-transform:uppercase;color:#94a3b8;margin-bottom:6px">Form Responses</h4>' + renderVisitorForms(forms) + '</div>' +
        '<div><h4 style="font-size:12px;text-transform:uppercase;color:#94a3b8;margin-bottom:6px">Conversations</h4>' + histHtml + '</div>' +
        '<div><h4 style="font-size:12px;text-transform:uppercase;color:#94a3b8;margin-bottom:6px">Page History</h4>' + pagesHtml + '</div>' +
      '</div>' + del;
  });
}

function deleteVisitorFromLookup() {
  var vid = vlCurrentVid;
  if (!vid) return;
  if (!confirm("All data for this visitor will be deleted. It will be recoverable for 14 days. Continue?")) return;
  api("DELETE", "/visitors/" + vid + "/data").then(function(res) {
    toast("Deleted (" + ((res && res.archived_items) || 0) + " items archived)");
    document.getElementById("vl-profile").style.display = "none";
    runVisitorSearch();
    loadVisitorArchives();
    loadDataOverview();
  }).catch(function() { toast("Deletion failed", "error"); });
}

function loadVisitorArchives() {
  var box = document.getElementById("vl-archive-list");
  api("GET", "/deleted-visitors").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    if (!list.length) { box.innerHTML = '<p style="font-size:12px;color:#94a3b8">No archived deletions.</p>'; return; }
    box.innerHTML = list.map(function(a) {
      var del = a.deleted_at ? new Date(a.deleted_at).toLocaleString() : "";
      var exp = a.expires_at ? new Date(a.expires_at).toLocaleDateString() : "";
      return '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;flex-wrap:wrap">' +
        '<div style="font-size:12px"><span style="word-break:break-all">' + escHtml(a.visitor_id) + '</span>' +
        '<div style="font-size:11px;color:#94a3b8">' + a.item_count + ' items · by ' + escHtml(a.deleted_by || "—") + ' · ' + del + ' · expires ' + exp + '</div></div>' +
        '<div style="display:flex;gap:6px">' +
          '<button class="btn-sm" style="background:#16a34a;color:#fff" onclick="restoreArchive(' + a.id + ')">↩ Restore</button>' +
          '<button class="btn-sm danger" onclick="purgeArchive(' + a.id + ')">Delete now</button>' +
        '</div></div>';
    }).join("");
  }).catch(function() { box.innerHTML = '<p style="font-size:12px;color:#dc2626">Failed to load archive.</p>'; });
}

function restoreArchive(id) {
  if (!confirm("Restore this visitor's archived data back into the system?")) return;
  api("POST", "/deleted-visitors/" + id + "/restore").then(function() {
    toast("Data restored");
    loadVisitorArchives();
    loadConvs();
    loadDataOverview();
  }).catch(function() { toast("Restore failed", "error"); });
}

function purgeArchive(id) {
  if (!confirm("Permanently delete this archived data? This cannot be undone.")) return;
  api("DELETE", "/deleted-visitors/" + id).then(function() {
    toast("Archive purged");
    loadVisitorArchives();
    loadDataOverview();
  }).catch(function() { toast("Purge failed", "error"); });
}
