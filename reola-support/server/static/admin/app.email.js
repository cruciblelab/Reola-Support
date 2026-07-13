// app.email.js — Admin UI for the opt-in e-mail marketing feature
// (Management > E-mail Marketing): SMTP + sign-up page settings, the
// opted-in contact list, compose/send, and the send log. Mirrors the
// app.apikeys.js/app.sla.js style of standalone single-file admin modules.
//
// Recipients are picked by selecting rows in the contacts table below the
// compose form — there is no free-text "send to" field anywhere, since the
// backend (server/emailer.py) only ever accepts contact_ids that exist in
// the opt-in whitelist.

var allEmailContacts = [];
var emailSelectedContactIds = new Set();
var emailLinkRows = [];

function loadEmailMarketingPage() {
  loadEmailSettings();
  loadEmailContacts();
  loadEmailLog();
  loadBroadcastJobs();
}

// ── Settings (SMTP + sign-up page content) ───────────────────────────────────

function loadEmailSettings() {
  api("GET", "/email/settings").then(function(s) {
    document.getElementById("email-enabled").checked = !!s.enabled;
    document.getElementById("email-smtp-host").value = s.smtp_host || "";
    document.getElementById("email-smtp-port").value = s.smtp_port || 587;
    document.getElementById("email-smtp-username").value = s.smtp_username || "";
    document.getElementById("email-smtp-password").value = "";
    document.getElementById("email-use-tls").checked = !!s.use_tls;
    document.getElementById("email-use-ssl").checked = !!s.use_ssl;
    document.getElementById("email-from-address").value = s.from_address || "";
    document.getElementById("email-from-name").value = s.from_name || "";
    document.getElementById("email-page-title").value = s.page_title || "";
    document.getElementById("email-page-body").value = s.page_body || "";
    document.getElementById("email-page-footer").value = s.page_footer || "";
    document.getElementById("email-consent-label").value = s.consent_label || "";
    document.getElementById("email-password-status").textContent =
      s.password_set ? "Password set — leave blank to keep it" : "No password set yet";
    emailLinkRows = (s.page_links || []).map(function(l) { return { label: l.label || "", url: l.url || "" }; });
    renderEmailLinkRows();
  });
}

function renderEmailLinkRows() {
  var el = document.getElementById("email-links-rows");
  el.innerHTML = emailLinkRows.map(function(l, i) {
    return (
      '<div class="form-row" style="margin-bottom:8px">' +
        '<input class="form-input" style="margin-bottom:0" placeholder="Label" value="' + escHtml(l.label) + '" onchange="emailLinkRows[' + i + '].label=this.value">' +
        '<input class="form-input" style="margin-bottom:0" placeholder="https://..." value="' + escHtml(l.url) + '" onchange="emailLinkRows[' + i + '].url=this.value">' +
        '<button type="button" class="btn-sm danger" onclick="removeEmailLinkRow(' + i + ')">Remove</button>' +
      '</div>'
    );
  }).join("") || '<p style="font-size:12px;color:#94a3b8;margin:0 0 8px">No links yet.</p>';
}

function addEmailLinkRow() {
  emailLinkRows.push({ label: "", url: "" });
  renderEmailLinkRows();
}

function removeEmailLinkRow(i) {
  emailLinkRows.splice(i, 1);
  renderEmailLinkRows();
}

function saveEmailSettings() {
  var password = document.getElementById("email-smtp-password").value;
  var payload = {
    enabled: document.getElementById("email-enabled").checked,
    smtp_host: document.getElementById("email-smtp-host").value.trim(),
    smtp_port: parseInt(document.getElementById("email-smtp-port").value, 10) || 587,
    smtp_username: document.getElementById("email-smtp-username").value.trim(),
    use_tls: document.getElementById("email-use-tls").checked,
    use_ssl: document.getElementById("email-use-ssl").checked,
    from_address: document.getElementById("email-from-address").value.trim(),
    from_name: document.getElementById("email-from-name").value.trim(),
    page_title: document.getElementById("email-page-title").value.trim(),
    page_body: document.getElementById("email-page-body").value,
    page_footer: document.getElementById("email-page-footer").value,
    consent_label: document.getElementById("email-consent-label").value.trim(),
    page_links: emailLinkRows.filter(function(l) { return l.url.trim(); }),
  };
  if (password) payload.smtp_password = password;
  api("PUT", "/email/settings", payload).then(function() {
    toast("E-mail settings saved");
    loadEmailSettings();
  }).catch(function() {});
}

function sendEmailTestMessage() {
  api("POST", "/email/test").then(function(data) {
    toast(data.message || "Test e-mail sent");
  }).catch(function() {});
}

// Send one rendered copy of the composed campaign (placeholders resolved
// against the optional sample name) to an admin-entered address, so it can be
// eyeballed before broadcasting. Backend bypasses the opt-in whitelist for
// this explicit, admin-triggered preview but still rate-limits and logs it.
function sendEmailPreviewTest() {
  var to = document.getElementById("email-test-address").value.trim();
  var subject = document.getElementById("email-subject").value.trim();
  var body_text = document.getElementById("email-body").value;
  var sample_name = document.getElementById("email-test-name").value.trim();
  if (!to) { toast("Enter an address to send the test to", "error"); return; }
  if (!subject) { toast("A subject is required", "error"); return; }
  if (!body_text.trim()) { toast("Message body is required", "error"); return; }
  api("POST", "/email/send-test", { to_email: to, subject: subject, body_text: body_text, sample_name: sample_name }).then(function(data) {
    toast(data.message || "Test sent");
    loadEmailLog();
  }).catch(function() {});
}

// ── Contacts (opt-in whitelist) ───────────────────────────────────────────────

function loadEmailContacts() {
  var q = document.getElementById("email-contact-search").value.trim();
  var verified = document.getElementById("email-contact-filter").value;
  var params = [];
  if (q) params.push("q=" + encodeURIComponent(q));
  if (verified) params.push("verified=" + verified);
  api("GET", "/email/contacts" + (params.length ? "?" + params.join("&") : "")).then(function(data) {
    allEmailContacts = Array.isArray(data) ? data : [];
    renderEmailContactsTable();
  });
}

function renderEmailContactsTable() {
  var tbody = document.getElementById("email-contacts-tbody");
  tbody.innerHTML = allEmailContacts.map(function(c) {
    var status = c.unsubscribed ? '<span style="color:#dc2626">Unsubscribed</span>'
      : c.verified ? '<span style="color:#16a34a">Verified</span>'
      : '<span style="color:#d97706">Unverified</span>';
    var canSelect = c.verified && !c.unsubscribed;
    var checked = emailSelectedContactIds.has(c.id) ? "checked" : "";
    return (
      '<tr>' +
        '<td><input type="checkbox" ' + checked + (canSelect ? "" : " disabled") + ' onchange="toggleEmailContactSelect(' + c.id + ', this.checked)" title="' + (canSelect ? "Select as recipient" : "Only verified, opted-in contacts can be selected") + '"></td>' +
        '<td>' + escHtml(c.email) + '</td>' +
        '<td>' + escHtml(c.name || "-") + '</td>' +
        '<td>' + status + '</td>' +
        '<td style="font-size:11px">' + (c.consent_at ? new Date(c.consent_at).toLocaleString() : "-") + '</td>' +
        '<td style="font-size:11px">' + new Date(c.created_at).toLocaleString() + '</td>' +
        '<td>' +
          (!c.verified ? '<button class="btn-sm" onclick="resendEmailVerification(' + c.id + ')">Resend verify</button> ' : '') +
          '<button class="btn-sm danger" onclick="deleteEmailContact(' + c.id + ')">Delete</button>' +
        '</td>' +
      '</tr>'
    );
  }).join("") || '<tr><td colspan="7" style="text-align:center;color:#94a3b8;padding:20px">No contacts yet.</td></tr>';
  updateEmailSelectedCount();
}

function toggleEmailContactSelect(id, checked) {
  if (checked) emailSelectedContactIds.add(id); else emailSelectedContactIds.delete(id);
  updateEmailSelectedCount();
}

function selectAllVerifiedContacts() {
  allEmailContacts.forEach(function(c) {
    if (c.verified && !c.unsubscribed) emailSelectedContactIds.add(c.id);
  });
  renderEmailContactsTable();
}

function updateEmailSelectedCount() {
  var el = document.getElementById("email-selected-count");
  if (el) el.textContent = String(emailSelectedContactIds.size);
}

function resendEmailVerification(id) {
  api("POST", "/email/contacts/" + id + "/send-verification").then(function(data) {
    toast(data.message || "Verification e-mail sent");
  }).catch(function() {});
}

function deleteEmailContact(id) {
  if (!confirm("Delete this contact? They will need to sign up again to receive e-mail from you.")) return;
  api("DELETE", "/email/contacts/" + id).then(function() {
    emailSelectedContactIds.delete(id);
    toast("Contact deleted");
    loadEmailContacts();
  }).catch(function() {});
}

function exportEmailContactsCsv() {
  fetch("/api/admin/email/contacts/export.csv", {
    headers: { "Authorization": "Bearer " + TOKEN },
  }).then(function(r) { return r.blob(); }).then(function(blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "email-contacts.csv";
    a.click();
    URL.revokeObjectURL(url);
  });
}

// ── Compose & send ────────────────────────────────────────────────────────────
//
// Sending is queue-based: POST /email/send only enqueues the campaign (one
// EmailBroadcastJob + one EmailQueueItem per recipient) and returns
// immediately — a background worker (background_tasks.py's
// _email_broadcast_worker_loop) drains the queue a few recipients at a
// time on its own tick. The admin panel polls the job's status every 2s
// until it flips from "running" to "done" so a large recipient list shows
// live progress instead of the page hanging on one long request.

var emailBroadcastPollTimer = null;

function sendEmailBroadcast() {
  var subject = document.getElementById("email-subject").value.trim();
  var category = document.getElementById("email-category").value;
  var body_text = document.getElementById("email-body").value;
  if (!subject) { toast("A subject is required", "error"); return; }
  if (!body_text.trim()) { toast("Message body is required", "error"); return; }
  var contactIds = Array.from(emailSelectedContactIds);
  if (!contactIds.length) { toast("Select at least one recipient from the contacts table below", "error"); return; }
  if (!confirm("Send this campaign to " + contactIds.length + " recipient(s)?")) return;

  api("POST", "/email/send", { contact_ids: contactIds, category: category, subject: subject, body_text: body_text }).then(function(data) {
    toast("Campaign queued for " + data.total + " recipient(s)");
    emailSelectedContactIds.clear();
    loadEmailContacts();
    _pollBroadcastJob(data.job_id);
  }).catch(function() {});
}

function _renderBroadcastProgress(job) {
  var el = document.getElementById("email-send-result");
  if (!el) return;
  var done = job.status === "done";
  var resolved = job.sent + job.failed;
  el.innerHTML =
    '<div style="font-size:13px">' +
      (done ? "Done — " : "Sending… ") +
      '<b>' + job.sent + '</b> sent, <b>' + job.failed + '</b> failed, ' +
      resolved + ' of ' + job.total + ' processed' +
    '</div>' +
    (done ? '' : '<div class="bar-wrap" style="background:#f1f5f9;border-radius:4px;height:8px;margin-top:6px;overflow:hidden;max-width:400px">' +
      '<div style="background:var(--st-admin-accent,#2563eb);height:100%;width:' +
      (job.total ? Math.round((resolved / job.total) * 100) : 0) + '%"></div></div>');
}

function _pollBroadcastJob(jobId) {
  if (emailBroadcastPollTimer) clearTimeout(emailBroadcastPollTimer);
  function tick() {
    api("GET", "/email/broadcast-jobs/" + jobId).then(function(job) {
      _renderBroadcastProgress(job);
      if (job.status === "done") {
        loadEmailLog();
        loadBroadcastJobs();
        return;
      }
      emailBroadcastPollTimer = setTimeout(tick, 2000);
    }).catch(function() {});
  }
  tick();
}

// ── Recent campaigns ──────────────────────────────────────────────────────────

function loadBroadcastJobs() {
  api("GET", "/email/broadcast-jobs").then(function(jobs) {
    var tbody = document.getElementById("email-jobs-tbody");
    if (!tbody) return;
    tbody.innerHTML = (jobs || []).map(function(j) {
      var statusHtml = j.status === "done"
        ? '<span style="color:#16a34a">done</span>'
        : '<span style="color:#d97706">sending…</span>';
      return (
        '<tr>' +
          '<td>' + escHtml(j.subject) + '</td>' +
          '<td>' + escHtml(j.category || "-") + '</td>' +
          '<td>' + j.sent + ' / ' + j.total + (j.failed ? ' (' + j.failed + ' failed)' : '') + '</td>' +
          '<td>' + statusHtml + '</td>' +
          '<td>' + escHtml(j.created_by || "-") + '</td>' +
          '<td style="font-size:11px">' + new Date(j.created_at).toLocaleString() + '</td>' +
        '</tr>'
      );
    }).join("") || '<tr><td colspan="6" style="text-align:center;color:#94a3b8;padding:20px">No campaigns sent yet.</td></tr>';
  }).catch(function() {});
}

// ── Send log ──────────────────────────────────────────────────────────────────

function loadEmailLog() {
  api("GET", "/email/log?limit=100").then(function(data) {
    var items = (data && data.items) || [];
    document.getElementById("email-log-tbody").innerHTML = items.map(function(m) {
      return (
        '<tr>' +
          '<td>' + escHtml(m.to_email) + '</td>' +
          '<td>' + escHtml(m.subject) + '</td>' +
          '<td>' + escHtml(m.kind) + '</td>' +
          '<td>' + escHtml(m.category || "-") + '</td>' +
          '<td>' + (m.status === "sent" ? '<span style="color:#16a34a">sent</span>' : '<span style="color:#dc2626" title="' + escHtml(m.error || "") + '">' + escHtml(m.status) + '</span>') + '</td>' +
          '<td>' + escHtml(m.sent_by || "-") + '</td>' +
          '<td style="font-size:11px">' + new Date(m.created_at).toLocaleString() + '</td>' +
        '</tr>'
      );
    }).join("") || '<tr><td colspan="7" style="text-align:center;color:#94a3b8;padding:20px">Nothing sent yet.</td></tr>';
  });
}
