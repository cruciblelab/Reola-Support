// app.docs.js — in-panel documentation: card grid + a minimal, safe
// markdown-to-HTML renderer. Every entry is pure data (server/docs/
// manifest.json + a .md file) — this file never needs to change to add,
// remove, or edit a doc.

var _docsItems = [];
var _docsCurrentKey = null;

var _DOCS_CATEGORY_ORDER = [
  "Core Concepts", "Channels", "Customization", "Productivity & Automation",
  "Content & Self-Service", "Integrations",
];

function loadDocs() {
  var grid = document.getElementById("docs-grid");
  grid.innerHTML = "<p class='muted'>Loading…</p>";
  api("GET", "/docs").then(function (data) {
    _docsItems = data.items || [];
    renderDocsGrid();
  }).catch(function (e) { toast(e.message, "error"); });
}

function renderDocsGrid() {
  var grid = document.getElementById("docs-grid");
  var byCategory = {};
  _docsItems.forEach(function (it) {
    (byCategory[it.category] = byCategory[it.category] || []).push(it);
  });
  var html = "";
  Object.keys(byCategory).sort(function (a, b) {
    var ia = _DOCS_CATEGORY_ORDER.indexOf(a), ib = _DOCS_CATEGORY_ORDER.indexOf(b);
    if (ia < 0 && ib < 0) return a < b ? -1 : 1;
    if (ia < 0) return 1;
    if (ib < 0) return -1;
    return ia - ib;
  }).forEach(function (cat) {
    html += "<div style='grid-column:1/-1;font-size:12px;font-weight:700;color:#64748b;text-transform:uppercase;letter-spacing:.4px;margin:" +
      (html ? "10px" : "0") + " 0 -4px'>" + escHtml(cat) + "</div>";
    byCategory[cat].forEach(function (it) { html += docCardHtml(it); });
  });
  grid.innerHTML = html || "<p class='muted'>No documentation yet.</p>";
}

// Stable per-key hash so the same doc always gets the same generated
// gradient across reloads, instead of a random color every render.
function _docHash(s) {
  var h = 0;
  for (var i = 0; i < s.length; i++) { h = ((h << 5) - h) + s.charCodeAt(i); h |= 0; }
  return h;
}

function docPreviewHtml(it) {
  if (it.image && it.image !== "none") {
    return "<div class='doc-preview' style=\"background-image:url('" + escHtml(it.image) + "')\"></div>";
  }
  // image === "none": no artwork supplied, so generate one instead of
  // leaving a broken-image icon — a colored gradient keyed off the doc's
  // own key, with its catalog icon centered on top.
  var hue = Math.abs(_docHash(it.key)) % 360;
  return "<div class='doc-preview doc-preview-auto' style='background:linear-gradient(135deg,hsl(" + hue + ",70%,55%),hsl(" + ((hue + 40) % 360) + ",65%,42%))'>" +
    "<span class='doc-preview-icon'>" + it.icon + "</span></div>";
}

function docCardHtml(it) {
  return (
    "<div class='mkt-card doc-card' onclick=\"openDocEntry('" + it.key + "')\">" +
      docPreviewHtml(it) +
      "<div class='mkt-card-top' style='margin-top:10px'>" +
        "<div class='mkt-card-icon'>" + it.icon + "</div>" +
        "<div style='flex:1;min-width:0'>" +
          "<div class='mkt-card-name'>" + escHtml(it.title) + "</div>" +
          "<div class='mkt-card-short'>" + escHtml(it.description) + "</div>" +
        "</div>" +
      "</div>" +
    "</div>"
  );
}

// Called both from the grid (card click) and from a "📖 Documentation"
// link embedded on a feature's own settings page — the same deep link
// either way, so a doc always looks and behaves identically no matter
// where the reader came in from.
function openDocEntry(key) {
  showPage("docs");
  document.getElementById("docs-grid-view").style.display = "none";
  document.getElementById("docs-detail-view").style.display = "";
  document.getElementById("docs-detail-header").innerHTML = "<p class='muted'>Loading…</p>";
  document.getElementById("docs-detail-body").innerHTML = "";
  api("GET", "/docs/" + key).then(function (doc) {
    _docsCurrentKey = key;
    document.getElementById("docs-detail-header").innerHTML =
      "<h2 style='display:flex;align-items:center;gap:10px;margin:0'><span>" + doc.icon + "</span>" + escHtml(doc.title) + "</h2>" +
      "<p class='muted' style='margin-top:4px'>" + escHtml(doc.description) + "</p>";
    document.getElementById("docs-detail-body").innerHTML = renderMarkdownLite(doc.content);
  }).catch(function () {
    document.getElementById("docs-detail-header").innerHTML = "<p class='muted'>Couldn't load this document.</p>";
  });
}

function closeDocDetail() {
  document.getElementById("docs-detail-view").style.display = "none";
  document.getElementById("docs-grid-view").style.display = "";
}

// Minimal, safe subset: #/##/### headers, **bold**, `code`, ```fenced
// blocks```, "- " bullet lists, [text](https://...) links, and plain
// paragraphs. Every line is HTML-escaped FIRST; the inline-formatting
// regexes below only ever wrap that already-safe text in tags this
// function generates itself — raw HTML in a .md source is never trusted,
// even though these files are admin-authored, not user input.
function renderMarkdownLite(md) {
  var lines = (md || "").replace(/\r\n/g, "\n").split("\n");
  var html = "";
  var inCode = false, codeBuf = [];
  var inList = false;
  function closeList() { if (inList) { html += "</ul>"; inList = false; } }
  lines.forEach(function (raw) {
    if (raw.trim().indexOf("```") === 0) {
      if (inCode) {
        html += "<pre><code>" + escHtml(codeBuf.join("\n")) + "</code></pre>";
        codeBuf = []; inCode = false;
      } else {
        closeList(); inCode = true;
      }
      return;
    }
    if (inCode) { codeBuf.push(raw); return; }
    var h = /^(#{1,4})\s+(.*)$/.exec(raw);
    if (h) {
      closeList();
      var level = h[1].length + 2; // source's "##" becomes h4 — stays under this page's own h2
      html += "<h" + level + ">" + _docsInline(h[2]) + "</h" + level + ">";
      return;
    }
    var li = /^[-*]\s+(.*)$/.exec(raw);
    if (li) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += "<li>" + _docsInline(li[1]) + "</li>";
      return;
    }
    closeList();
    if (raw.trim() === "") return;
    html += "<p>" + _docsInline(raw) + "</p>";
  });
  closeList();
  if (inCode) html += "<pre><code>" + escHtml(codeBuf.join("\n")) + "</code></pre>";
  return html;
}

function _docsInline(text) {
  var s = escHtml(text);
  s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "<a href=\"$2\" target=\"_blank\" rel=\"noopener\">$1</a>");
  return s;
}
