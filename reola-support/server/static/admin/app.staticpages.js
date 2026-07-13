// Static page builder (server/routes/admin/static_pages.py) — standalone
// pages (Privacy Policy, Terms, etc.) served at /p/{slug}. Structure mirrors
// app.kb.js's list/editor split.

var currentStaticPageId = null;
var staticPageTemplatesCache = null;

function loadStaticPages() {
  api("GET", "/static-pages").then(function(pages) {
    var list = document.getElementById("sp-list");
    if (!pages.length) {
      list.innerHTML = '<div style="color:#94a3b8;font-size:13px">No pages yet.</div>';
      return;
    }
    list.innerHTML = pages.map(function(p) {
      var status = p.is_published
        ? '<span style="color:#15803d;font-size:11px;font-weight:600">Published</span>'
        : '<span style="color:#94a3b8;font-size:11px;font-weight:600">Draft</span>';
      return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px 16px;display:flex;align-items:center;gap:10px;cursor:pointer" onclick="editStaticPage(' + p.id + ')">'
        + '<div style="flex:1;min-width:0">'
        + '<div style="font-weight:600;font-size:14px">' + escHtml(p.title) + '</div>'
        + '<div style="font-size:12px;color:#94a3b8">/p/' + escHtml(p.slug) + '</div>'
        + '</div>' + status + '</div>';
    }).join("");
  });
}

function _ensureStaticPageTemplates(cb) {
  if (staticPageTemplatesCache) { cb(); return; }
  api("GET", "/static-pages/templates").then(function(templates) {
    staticPageTemplatesCache = templates;
    var sel = document.getElementById("spa-template");
    sel.innerHTML = Object.keys(templates).map(function(key) {
      var label = templates[key].title || "Blank page";
      return '<option value="' + key + '">' + escHtml(label) + '</option>';
    }).join("");
    cb();
  });
}

function applyStaticPageTemplate() {
  var key = document.getElementById("spa-template").value;
  api("GET", "/static-pages/templates/" + key).then(function(t) {
    document.getElementById("spa-title").value = t.title || "";
    document.getElementById("spa-body").value = t.body || "";
  });
}

function showCreateStaticPagePanel() {
  currentStaticPageId = null;
  document.getElementById("sp-editor-title").textContent = "New Page";
  document.getElementById("spa-id").value = "";
  document.getElementById("spa-title").value = "";
  document.getElementById("spa-body").value = "";
  document.getElementById("spa-published").checked = true;
  document.getElementById("spa-meta-title").value = "";
  document.getElementById("spa-meta-description").value = "";
  document.getElementById("spa-noindex").checked = false;
  document.getElementById("spa-slug-display").textContent = "Assigned automatically on save";
  document.getElementById("sp-template-row").style.display = "";
  document.getElementById("sp-delete-btn").style.display = "none";
  _ensureStaticPageTemplates(function() {
    document.getElementById("spa-template").value = "blank";
  });
  document.getElementById("sp-list-view").style.display = "none";
  document.getElementById("sp-editor-view").style.display = "";
}

function backToStaticPageList() {
  currentStaticPageId = null;
  document.getElementById("sp-list-view").style.display = "";
  document.getElementById("sp-editor-view").style.display = "none";
  loadStaticPages();
}

function editStaticPage(id) {
  api("GET", "/static-pages/" + id).then(function(p) {
    currentStaticPageId = p.id;
    document.getElementById("sp-editor-title").textContent = "Edit Page";
    document.getElementById("spa-id").value = p.id;
    document.getElementById("spa-title").value = p.title;
    document.getElementById("spa-body").value = p.body || "";
    document.getElementById("spa-published").checked = p.is_published;
    document.getElementById("spa-meta-title").value = p.meta_title || "";
    document.getElementById("spa-meta-description").value = p.meta_description || "";
    document.getElementById("spa-noindex").checked = !!p.noindex;
    document.getElementById("spa-slug-display").textContent = p.slug ? "/p/" + p.slug : "—";
    document.getElementById("sp-template-row").style.display = "none";
    document.getElementById("sp-delete-btn").style.display = "";
    document.getElementById("sp-list-view").style.display = "none";
    document.getElementById("sp-editor-view").style.display = "";
  });
}

function saveStaticPage() {
  var title = document.getElementById("spa-title").value.trim();
  if (!title) { document.getElementById("spa-title").focus(); return; }
  var payload = {
    title: title,
    body: document.getElementById("spa-body").value,
    is_published: document.getElementById("spa-published").checked,
    meta_title: document.getElementById("spa-meta-title").value.trim(),
    meta_description: document.getElementById("spa-meta-description").value.trim(),
    noindex: document.getElementById("spa-noindex").checked,
  };
  var req = currentStaticPageId
    ? api("PATCH", "/static-pages/" + currentStaticPageId, payload)
    : api("POST", "/static-pages", payload);
  req.then(function() {
    toast(currentStaticPageId ? "Page updated" : "Page created");
    backToStaticPageList();
  });
}

function deleteStaticPageFromEditor() {
  if (!currentStaticPageId) return;
  if (!confirm("Are you sure you want to delete this page?")) return;
  api("DELETE", "/static-pages/" + currentStaticPageId).then(function() {
    toast("Page deleted");
    backToStaticPageList();
  });
}

// ── Markdown toolbar — inserts syntax at the cursor in #spa-body ────────────

function spWrapSelection(before, after, placeholder) {
  var el = document.getElementById("spa-body");
  var start = el.selectionStart, end = el.selectionEnd;
  var selected = el.value.slice(start, end) || placeholder;
  el.value = el.value.slice(0, start) + before + selected + after + el.value.slice(end);
  el.focus();
  el.setSelectionRange(start + before.length, start + before.length + selected.length);
}

function spInsertHeading(level) {
  var el = document.getElementById("spa-body");
  var start = el.selectionStart;
  var lineStart = el.value.lastIndexOf("\n", start - 1) + 1;
  var lineEnd = el.value.indexOf("\n", start);
  if (lineEnd === -1) lineEnd = el.value.length;
  var stripped = el.value.slice(lineStart, lineEnd).replace(/^#{1,3}\s*/, "");
  var newLine = "#".repeat(level) + " " + stripped;
  el.value = el.value.slice(0, lineStart) + newLine + el.value.slice(lineEnd);
  el.focus();
  el.setSelectionRange(lineStart + newLine.length, lineStart + newLine.length);
}
