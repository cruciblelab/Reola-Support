// app.backup.js — Backup & Restore (admin-only).
// Extracted from index.html; all files share one global scope and load in order.

function _backupFmtSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function _backupSelectedComponents(prefix) {
  var comps = [];
  ["database", "uploads", "config"].forEach(function(c) {
    var el = document.getElementById(prefix + "-c-" + c);
    if (el && el.checked) comps.push(c);
  });
  return comps;
}

function _backupDownloadBlob(blob, filename) {
  var url = URL.createObjectURL(blob);
  var a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function renderBackupGate() {
  var ok = !!(AGENT && AGENT.totp_enabled);
  document.getElementById("backup-2fa-warning").style.display = ok ? "none" : "";
  document.getElementById("backup-content").style.display = ok ? "" : "none";
  if (ok) loadBackupSnapshots();
}

function downloadBackup() {
  var comps = _backupSelectedComponents("bk");
  if (!comps.length) { toast("Select at least one component", "error"); return; }
  var password = document.getElementById("bk-password").value;
  if (!password) { toast("Choose a password to encrypt this backup", "error"); return; }
  var body = new URLSearchParams();
  body.set("components", comps.join(","));
  body.set("password", password);
  fetch("/api/admin/backup/create", {
    method: "POST",
    headers: { "Authorization": "Bearer " + TOKEN },
    body: body,
  }).then(function(r) {
    if (!r.ok) return r.json().catch(function(){ return {}; }).then(function(d) { throw new Error((d && d.detail) || "Backup failed"); });
    var cd = r.headers.get("Content-Disposition") || "";
    var m = /filename=([^;]+)/.exec(cd);
    var filename = m ? m[1].trim() : "reola-support-backup.zip";
    return r.blob().then(function(blob) { return { blob: blob, filename: filename }; });
  }).then(function(res) {
    _backupDownloadBlob(res.blob, res.filename);
    document.getElementById("bk-password").value = "";
    toast("Backup downloaded");
  }).catch(function(e) { toast(e.message, "error"); });
}

function restoreBackup() {
  var comps = _backupSelectedComponents("rs");
  if (!comps.length) { toast("Select at least one component", "error"); return; }
  var fileInput = document.getElementById("rs-file");
  var file = fileInput.files[0];
  if (!file) { toast("Choose a backup .zip file first", "error"); return; }
  var password = document.getElementById("rs-password").value;
  if (!password) { toast("Enter the password this backup was encrypted with", "error"); return; }
  if (!confirm("This will overwrite the selected data (" + comps.join(", ") + ") on this server. Continue?")) return;

  var form = new FormData();
  form.set("components", comps.join(","));
  form.set("password", password);
  form.set("file", file);

  var resultEl = document.getElementById("restore-result");
  resultEl.textContent = "Restoring...";

  fetch("/api/admin/backup/restore", {
    method: "POST",
    headers: { "Authorization": "Bearer " + TOKEN },
    body: form,
  }).then(function(r) {
    return r.json().catch(function(){ return {}; }).then(function(data) {
      if (!r.ok) throw new Error((data && data.detail) || "Restore failed");
      return data;
    });
  }).then(function(data) {
    var msg = "Restored: " + data.applied.join(", ") + ".";
    if (data.restart_required) msg += " A server restart is required for this to take effect.";
    if (data.safety_snapshot) msg += " Safety snapshot saved: " + data.safety_snapshot + ".";
    resultEl.innerHTML = '<span style="color:#16a34a;font-weight:600">' + escHtml(msg) + "</span>";
    toast("Restore applied");
    loadBackupSnapshots();
    fileInput.value = "";
    document.getElementById("rs-password").value = "";
  }).catch(function(e) {
    resultEl.innerHTML = '<span style="color:#dc2626;font-weight:600">' + escHtml(e.message) + "</span>";
    toast(e.message, "error");
  });
}

function downloadSnapshot(filename) {
  fetch("/api/admin/backup/snapshots/" + encodeURIComponent(filename), {
    headers: { "Authorization": "Bearer " + TOKEN },
  }).then(function(r) {
    if (!r.ok) return r.json().catch(function(){ return {}; }).then(function(d) { throw new Error((d && d.detail) || "Download failed"); });
    return r.blob();
  }).then(function(blob) {
    _backupDownloadBlob(blob, filename);
  }).catch(function(e) { toast(e.message, "error"); });
}

function loadBackupSnapshots() {
  api("GET", "/backup/snapshots").then(function(rows) {
    var tbody = document.getElementById("backup-snapshots-tbody");
    if (!rows.length) {
      tbody.innerHTML = "<tr><td colspan='4' style='text-align:center;color:#94a3b8'>No snapshots yet</td></tr>";
      return;
    }
    tbody.innerHTML = rows.map(function(s) {
      return "<tr><td>" + escHtml(s.filename) + "</td><td>" + _backupFmtSize(s.size) + "</td><td>" +
        escHtml(new Date(s.created_at).toLocaleString()) + "</td><td><button class=\"btn-sm\" onclick=\"downloadSnapshot('" + s.filename + "')\">Download</button></td></tr>";
    }).join("");
  });
}
