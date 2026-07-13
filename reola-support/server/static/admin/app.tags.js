// app.tags.js — Conversation tags: list, create, delete.
// Extracted from index.html; all files share one global scope and load in order.

function loadTags() {
  api("GET", "/tags").then(function(data) {
    allTags = Array.isArray(data) ? data : [];
    var grid = document.getElementById("tags-grid");
    grid.innerHTML = allTags.map(function(t) {
      return '<div class="tag-chip" style="background:' + escHtml(t.color) + '">' +
        escHtml(t.name) +
        ' <button class="tc-del" onclick="deleteTag(' + t.id + ')">✕</button>' +
        '</div>';
    }).join("") || '<p style="color:#94a3b8;font-size:13px">No tags yet.</p>';
    if (typeof populateBulkTagSelect === "function") populateBulkTagSelect();
  });
}

function createTag() {
  var name = document.getElementById("new-tag-name").value.trim();
  var color = document.getElementById("new-tag-color").value;
  if (!name) { toast("Tag name is required", "error"); return; }
  api("POST", "/tags", { name, color }).then(function() {
    document.getElementById("new-tag-name").value = "";
    toast("Tag added");
    loadTags();
  });
}

function deleteTag(id) {
  if (!confirm("Delete this tag?")) return;
  api("DELETE", "/tags/" + id).then(function() { toast("Deleted"); loadTags(); });
}
