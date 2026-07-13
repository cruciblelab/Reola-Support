// app.kb.js — Knowledge Base categories & articles admin UI.
// Extracted from index.html; all files share one global scope and load in order.

var kbCategories = [];
var kbArticles = [];
var currentKbArticleId = null;

function loadKbCategories() {
  api("GET", "/kb/categories").then(function(cats) {
    kbCategories = cats;
    renderKbCategoryList();
    populateKbCategorySelect();
    loadKbArticles();
  });
  loadKbDashboard();
}

// ── Dashboard (read-only, GET /kb/dashboard) — unique views & helpful/not
// helpful vote counts, deduped per server/kb_analytics.py's tracking_mode ──
function loadKbDashboard() {
  api("GET", "/kb/dashboard").then(function(data) {
    var label = document.getElementById("kb-tracking-mode-label");
    if (label) label.textContent = data.tracking_mode === "identity" ? "By visitor name/e-mail" : "By IP address";
    var tbody = document.getElementById("kb-dashboard-tbody");
    if (!tbody) return;
    var rows = Array.isArray(data.articles) ? data.articles : [];
    tbody.innerHTML = rows.map(function(r) {
      return '<tr>' +
        '<td>' + escHtml(r.title) + '</td>' +
        '<td>' + (r.is_published ? 'Published' : 'Draft') + '</td>' +
        '<td>' + r.raw_view_count + '</td>' +
        '<td>' + r.unique_views + '</td>' +
        '<td>👍 ' + r.helpful_count + '</td>' +
        '<td>👎 ' + r.not_helpful_count + '</td>' +
      '</tr>';
    }).join("") || '<tr><td colspan="6" style="color:#94a3b8">No articles yet.</td></tr>';
  }).catch(function() {});
}

function renderKbCategoryList() {
  var list = document.getElementById("kb-category-list");
  if (!kbCategories.length) {
    list.innerHTML = '<p style="font-size:13px;color:#94a3b8;padding:8px 0">No categories yet.</p>';
    return;
  }
  list.innerHTML = kbCategories.map(function(c) {
    return '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:10px 14px;display:flex;align-items:center;gap:10px">' +
      '<div style="font-size:18px">' + escHtml(c.icon) + '</div>' +
      '<div style="flex:1">' +
        '<div style="font-size:13px;font-weight:600;color:#1e293b">' + escHtml(c.name) + '</div>' +
        '<div style="font-size:11px;color:#94a3b8;margin-top:2px">' + c.article_count + ' article(s)</div>' +
      '</div>' +
      '<button class="btn-sm" style="background:#fef2f2;color:#dc2626" onclick="deleteKbCategory(' + c.id + ')">Delete</button>' +
    '</div>';
  }).join("");
}

function createKbCategory() {
  var name = document.getElementById("kbc-name").value.trim();
  if (!name) { document.getElementById("kbc-name").focus(); return; }
  var icon = document.getElementById("kbc-icon").value.trim() || "📁";
  api("POST", "/kb/categories", { name: name, icon: icon }).then(function() {
    document.getElementById("kbc-name").value = "";
    document.getElementById("kbc-icon").value = "";
    toast("Category created");
    loadKbCategories();
  });
}

function deleteKbCategory(id) {
  if (!confirm("Delete this category? Its articles will become uncategorized.")) return;
  api("DELETE", "/kb/categories/" + id).then(function() {
    toast("Category deleted");
    loadKbCategories();
  });
}

function populateKbCategorySelect(selectedId) {
  var sel = document.getElementById("kba-category");
  sel.innerHTML = '<option value="">Uncategorized</option>' +
    kbCategories.map(function(c) {
      return '<option value="' + c.id + '">' + escHtml(c.icon) + ' ' + escHtml(c.name) + '</option>';
    }).join("");
  sel.value = selectedId != null ? String(selectedId) : "";
}

function loadKbArticles() {
  api("GET", "/kb/articles").then(function(articles) {
    kbArticles = articles;
    renderKbArticleList();
  });
}

function renderKbArticleList() {
  var list = document.getElementById("kb-article-list");
  if (!kbArticles.length) {
    list.innerHTML = '<p style="font-size:13px;color:#94a3b8;padding:16px 0">No articles created yet.</p>';
    return;
  }
  list.innerHTML = kbArticles.map(function(a) {
    var cat = kbCategories.find(function(c) { return c.id === a.category_id; });
    return '<div style="background:#fff;border:1px solid ' + (a.is_published ? '#e2e8f0' : '#fcd34d') + ';border-radius:12px;padding:14px 16px;display:flex;align-items:center;gap:12px">' +
      '<div style="flex:1">' +
        '<div style="font-size:14px;font-weight:700;color:#1e293b">' + escHtml(a.title) + (a.is_published ? '' : ' <span style="background:#fef3c7;color:#b45309;font-size:11px;font-weight:600;padding:2px 7px;border-radius:10px">Draft</span>') + '</div>' +
        '<div style="font-size:12px;color:#94a3b8;margin-top:3px">' + (cat ? escHtml(cat.icon) + ' ' + escHtml(cat.name) : 'Uncategorized') + ' · ' + a.view_count + ' view(s)</div>' +
      '</div>' +
      '<button class="btn-sm" onclick="editKbArticle(' + a.id + ')">Edit</button>' +
      '<button class="btn-sm" style="background:#fef2f2;color:#dc2626" onclick="deleteKbArticle(' + a.id + ')">Delete</button>' +
    '</div>';
  }).join("");
}

function showCreateKbArticlePanel() {
  currentKbArticleId = null;
  document.getElementById("kb-editor-title").textContent = "New Article";
  document.getElementById("kba-id").value = "";
  document.getElementById("kba-title").value = "";
  document.getElementById("kba-body").value = "";
  document.getElementById("kba-published").checked = true;
  document.getElementById("kba-meta-title").value = "";
  document.getElementById("kba-meta-description").value = "";
  document.getElementById("kba-noindex").checked = false;
  document.getElementById("kba-slug-display").textContent = "Assigned automatically on save";
  populateKbCategorySelect();
  document.getElementById("kb-delete-btn").style.display = "none";
  document.getElementById("kb-list-view").style.display = "none";
  document.getElementById("kb-editor-view").style.display = "";
}

function backToKbList() {
  currentKbArticleId = null;
  document.getElementById("kb-list-view").style.display = "";
  document.getElementById("kb-editor-view").style.display = "none";
  loadKbArticles();
}

function editKbArticle(id) {
  api("GET", "/kb/articles/" + id).then(function(a) {
    currentKbArticleId = a.id;
    document.getElementById("kb-editor-title").textContent = "Edit Article";
    document.getElementById("kba-id").value = a.id;
    document.getElementById("kba-title").value = a.title;
    document.getElementById("kba-body").value = a.body || "";
    document.getElementById("kba-published").checked = a.is_published;
    document.getElementById("kba-meta-title").value = a.meta_title || "";
    document.getElementById("kba-meta-description").value = a.meta_description || "";
    document.getElementById("kba-noindex").checked = !!a.noindex;
    document.getElementById("kba-slug-display").textContent = a.slug ? "/kb/" + a.slug : "—";
    populateKbCategorySelect(a.category_id);
    document.getElementById("kb-delete-btn").style.display = "";
    document.getElementById("kb-list-view").style.display = "none";
    document.getElementById("kb-editor-view").style.display = "";
  });
}

function saveKbArticle() {
  var title = document.getElementById("kba-title").value.trim();
  if (!title) { document.getElementById("kba-title").focus(); return; }
  var catVal = document.getElementById("kba-category").value;
  var payload = {
    title: title,
    body: document.getElementById("kba-body").value,
    category_id: catVal ? parseInt(catVal) : null,
    is_published: document.getElementById("kba-published").checked,
    meta_title: document.getElementById("kba-meta-title").value.trim(),
    meta_description: document.getElementById("kba-meta-description").value.trim(),
    noindex: document.getElementById("kba-noindex").checked,
  };
  var req = currentKbArticleId
    ? api("PATCH", "/kb/articles/" + currentKbArticleId, payload)
    : api("POST", "/kb/articles", payload);
  req.then(function() {
    toast(currentKbArticleId ? "Article updated" : "Article created");
    backToKbList();
  });
}

function deleteKbArticle(id) {
  if (!confirm("Are you sure you want to delete this article?")) return;
  api("DELETE", "/kb/articles/" + id).then(function() {
    toast("Article deleted");
    loadKbArticles();
  });
}

// ── Markdown toolbar — inserts syntax at the cursor in #kba-body ─────────────

function kbWrapSelection(before, after, placeholder) {
  var el = document.getElementById("kba-body");
  var start = el.selectionStart, end = el.selectionEnd;
  var selected = el.value.slice(start, end) || placeholder;
  el.value = el.value.slice(0, start) + before + selected + after + el.value.slice(end);
  el.focus();
  el.setSelectionRange(start + before.length, start + before.length + selected.length);
}

function kbInsertHeading(level) {
  var el = document.getElementById("kba-body");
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

function deleteKbArticleFromEditor() {
  if (!currentKbArticleId) return;
  if (!confirm("Are you sure you want to delete this article?")) return;
  api("DELETE", "/kb/articles/" + currentKbArticleId).then(function() {
    toast("Article deleted");
    backToKbList();
  });
}
