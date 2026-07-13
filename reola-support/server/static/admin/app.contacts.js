// app.contacts.js — Cross-channel Contact profiles: search, view/edit, merge.
// Extracted from index.html; all files share one global scope and load in order.

var contactsState = { offset: 0, limit: 50, total: 0 };
var currentContactProfile = null;

function loadContacts() {
  contactsState.offset = 0;
  fetchContacts();
}

function fetchContacts() {
  var q = document.getElementById("contacts-search").value.trim();
  api("GET", "/contacts?q=" + encodeURIComponent(q) + "&limit=" + contactsState.limit + "&offset=" + contactsState.offset)
    .then(function(data) {
      contactsState.total = data.total || 0;
      renderContactsList(data.items || []);
    });
}

function contactsNextPage() {
  if (contactsState.offset + contactsState.limit >= contactsState.total) return;
  contactsState.offset += contactsState.limit;
  fetchContacts();
}

function contactsPrevPage() {
  contactsState.offset = Math.max(0, contactsState.offset - contactsState.limit);
  fetchContacts();
}

function renderContactsList(items) {
  var el = document.getElementById("contacts-list");
  if (!items.length) {
    el.innerHTML = '<p style="color:#94a3b8;font-size:13px">No contacts found.</p>';
  } else {
    el.innerHTML = items.map(function(c) {
      return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px 16px;margin-bottom:8px;display:flex;align-items:center;gap:12px">' +
        '<div style="flex:1">' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(c.name || "(no name)") + '</div>' +
          '<div style="font-size:12px;color:#64748b">' + escHtml(c.email || "") + (c.phone ? ' · ' + escHtml(c.phone) : '') + '</div>' +
        '</div>' +
        '<button class="btn-sm" onclick="viewContact(' + c.id + ')">View</button>' +
      '</div>';
    }).join("");
  }
  renderContactsPagination();
}

function renderContactsPagination() {
  var el = document.getElementById("contacts-pagination");
  if (!el) return;
  if (!contactsState.total) { el.innerHTML = ""; return; }
  var from = contactsState.offset + 1;
  var to = Math.min(contactsState.offset + contactsState.limit, contactsState.total);
  el.innerHTML =
    '<button class="btn-sm" onclick="contactsPrevPage()"' + (contactsState.offset <= 0 ? ' disabled' : '') + '>← Prev</button>' +
    '<span style="font-size:12px;color:#64748b">' + from + '-' + to + ' of ' + contactsState.total + '</span>' +
    '<button class="btn-sm" onclick="contactsNextPage()"' + (contactsState.offset + contactsState.limit >= contactsState.total ? ' disabled' : '') + '>Next →</button>';
}

function viewContact(id) {
  api("GET", "/contacts/" + id).then(function(c) {
    currentContactProfile = c;
    document.getElementById("contact-modal-title").textContent = c.name || c.email || ("Contact #" + c.id);

    var identitiesHtml = (c.identities || []).map(function(i) {
      return '<div style="font-size:12px;color:#475569;margin-bottom:4px">' + escHtml(i.channel) +
        ' — <span style="font-family:monospace;font-size:11px">' + escHtml(i.visitor_id) + '</span></div>';
    }).join("") || '<p style="font-size:12px;color:#94a3b8">No identities.</p>';

    var fieldsHtml = Object.keys(c.fields || {}).map(function(vid) {
      var rows = (c.fields[vid] || []).map(function(f) {
        return '<div class="vip-field"><span class="vf-key">' + escHtml(f.key) + ':</span><span>' + escHtml(f.value) + '</span></div>';
      }).join("");
      return '<div style="margin-bottom:8px"><div style="font-size:11px;color:#94a3b8;margin-bottom:4px;font-family:monospace">' + escHtml(vid) + '</div>' + rows + '</div>';
    }).join("") || '<p style="font-size:12px;color:#94a3b8">No custom fields.</p>';

    document.getElementById("contact-modal-body").innerHTML =
      '<div class="form-row"><input id="contact-name" placeholder="Name" value="' + escHtml(c.name) + '"></div>' +
      '<div class="form-row"><input id="contact-email" placeholder="Email" value="' + escHtml(c.email) + '"><input id="contact-phone" placeholder="Phone" value="' + escHtml(c.phone) + '"></div>' +
      '<textarea id="contact-notes" placeholder="Notes" style="width:100%;min-height:60px;padding:9px 12px;border:1px solid #e2e8f0;border-radius:8px;font-size:13px;outline:none;margin-bottom:10px">' + escHtml(c.notes) + '</textarea>' +
      '<div style="display:flex;gap:8px;margin-bottom:16px">' +
        '<button class="form-submit" onclick="saveContactProfile(' + c.id + ')">Save</button>' +
        '<button class="btn-sm" onclick="openMergeModal()">Merge another contact in</button>' +
      '</div>' +
      '<h4 style="margin:0 0 6px;font-size:13px">Identities (' + (c.identities || []).length + ')</h4>' + identitiesHtml +
      '<h4 style="margin:14px 0 6px;font-size:13px">Custom Fields</h4>' + fieldsHtml +
      '<h4 style="margin:14px 0 6px;font-size:13px">Conversations</h4>' +
      '<p style="font-size:13px;color:#475569">' + c.conversation_count + ' conversation(s) linked to this contact.</p>';
    document.getElementById("contact-modal").classList.add("open");
  });
}

function saveContactProfile(id) {
  var body = {
    name: document.getElementById("contact-name").value.trim(),
    email: document.getElementById("contact-email").value.trim(),
    phone: document.getElementById("contact-phone").value.trim(),
    notes: document.getElementById("contact-notes").value,
  };
  api("PATCH", "/contacts/" + id, body).then(function() {
    toast("Contact saved");
    closeModal("contact-modal");
    loadContacts();
  });
}

function openMergeModal() {
  if (!currentContactProfile) return;
  document.getElementById("merge-survivor-label").textContent = currentContactProfile.name || currentContactProfile.email || ("#" + currentContactProfile.id);
  api("GET", "/contacts?limit=200").then(function(data) {
    var sel = document.getElementById("merge-loser-select");
    sel.innerHTML = (data.items || [])
      .filter(function(c) { return c.id !== currentContactProfile.id; })
      .map(function(c) { return '<option value="' + c.id + '">' + escHtml(c.name || c.email || ("#" + c.id)) + '</option>'; })
      .join("");
    document.getElementById("contact-merge-modal").classList.add("open");
  });
}

function doMergeContact() {
  if (!currentContactProfile) return;
  var loserId = parseInt(document.getElementById("merge-loser-select").value);
  if (!loserId) { toast("Pick a contact to merge in", "error"); return; }
  api("POST", "/contacts/" + currentContactProfile.id + "/merge", { loser_id: loserId }).then(function() {
    closeModal("contact-merge-modal");
    toast("Contacts merged");
    viewContact(currentContactProfile.id);
    loadContacts();
  });
}
