// app.statuspage.js — public Status Page: components + incident timeline.
// Public page itself is server-rendered at /status (server/routes/portal.py);
// this only manages the components/incidents an admin configures, via
// server/routes/admin/status_page.py.

var allStatusComponents = [];
var allStatusIncidents = [];
var statusComponentEditId = null;
var statusIncidentDetailId = null;

var STATUS_LABELS = {
  operational: "🟢 Operational", degraded: "🟡 Degraded", partial_outage: "🟠 Partial outage",
  major_outage: "🔴 Major outage", maintenance: "🔧 Maintenance",
};
var INCIDENT_STATUS_LABELS = {
  investigating: "Investigating", identified: "Identified", monitoring: "Monitoring", resolved: "Resolved",
};

function loadStatusPage() {
  return Promise.all([
    api("GET", "/status-page/components").then(function(data) { allStatusComponents = Array.isArray(data) ? data : []; }),
    api("GET", "/status-page/incidents").then(function(data) { allStatusIncidents = Array.isArray(data) ? data : []; }),
  ]).then(function() {
    renderStatusComponentsList();
    renderStatusIncidentsList();
  });
}

function renderStatusComponentsList() {
  var el = document.getElementById("status-components-list");
  if (!el) return;
  if (!allStatusComponents.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No components yet. Use "+ Add Component" to add one.</div>';
    return;
  }
  el.innerHTML = allStatusComponents.map(function(c) {
    return '<div style="display:flex;align-items:center;gap:10px;background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px 14px">' +
      '<div style="flex:1"><div style="font-weight:600;font-size:13px">' + escHtml(c.name) + '</div>' +
        (c.description ? '<div style="font-size:12px;color:#94a3b8">' + escHtml(c.description) + '</div>' : '') +
      '</div>' +
      '<span style="font-size:12px">' + (STATUS_LABELS[c.status] || c.status) + '</span>' +
      '<button class="btn-sm" onclick="openStatusComponentModal(' + c.id + ')">Edit</button>' +
      '<button class="btn-sm danger" onclick="deleteStatusComponent(' + c.id + ')">Delete</button>' +
    '</div>';
  }).join("");
}

function renderStatusIncidentsList() {
  var el = document.getElementById("status-incidents-list");
  if (!el) return;
  if (!allStatusIncidents.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No incidents. Use "+ New Incident" when something breaks.</div>';
    return;
  }
  el.innerHTML = allStatusIncidents.map(function(i) {
    var impactColor = i.impact === "critical" ? "#991b1b" : (i.impact === "major" ? "#92400e" : "#475569");
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px;cursor:pointer" onclick="openStatusIncidentDetail(' + i.id + ')">' +
      '<div style="display:flex;justify-content:space-between;align-items:center">' +
        '<div style="font-weight:600;font-size:14px">' + escHtml(i.title) + '</div>' +
        '<span style="font-size:11px;font-weight:700;color:' + impactColor + '">' + escHtml(i.impact) + '</span>' +
      '</div>' +
      '<div style="font-size:12px;color:#64748b;margin-top:4px">' + (INCIDENT_STATUS_LABELS[i.status] || i.status) +
        (i.resolved_at ? " · resolved" : "") + '</div>' +
    '</div>';
  }).join("");
}

// ── Components ────────────────────────────────────────────────────────────

function openStatusComponentModal(id) {
  var c = id ? allStatusComponents.find(function(x) { return x.id === id; }) : null;
  statusComponentEditId = c ? c.id : null;
  document.getElementById("status-component-modal-title").textContent = c ? "Edit Component" : "New Component";
  document.getElementById("stc-name").value = c ? c.name : "";
  document.getElementById("stc-description").value = c ? c.description : "";
  document.getElementById("stc-status").value = c ? c.status : "operational";
  document.getElementById("stc-order").value = c ? c.order : 0;
  document.getElementById("status-component-modal").classList.add("open");
}

function saveStatusComponent() {
  var name = document.getElementById("stc-name").value.trim();
  if (!name) { toast("Name is required", "error"); return; }
  var body = {
    name: name,
    description: document.getElementById("stc-description").value.trim(),
    status: document.getElementById("stc-status").value,
    order: parseInt(document.getElementById("stc-order").value) || 0,
  };
  var req = statusComponentEditId
    ? api("PATCH", "/status-page/components/" + statusComponentEditId, body)
    : api("POST", "/status-page/components", body);
  req.then(function() {
    toast(statusComponentEditId ? "Component updated" : "Component created");
    closeModal("status-component-modal");
    loadStatusPage();
  });
}

function deleteStatusComponent(id) {
  if (!confirm("Delete this component? It will be removed from any incidents it's linked to.")) return;
  api("DELETE", "/status-page/components/" + id).then(function() { toast("Deleted"); loadStatusPage(); });
}

// ── Incidents ─────────────────────────────────────────────────────────────

function openStatusIncidentModal() {
  document.getElementById("sti-title").value = "";
  document.getElementById("sti-status").value = "investigating";
  document.getElementById("sti-impact").value = "minor";
  document.getElementById("sti-body").value = "";
  var box = document.getElementById("sti-components");
  box.innerHTML = allStatusComponents.map(function(c) {
    return '<label style="display:flex;align-items:center;gap:6px;font-size:12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:4px 10px;cursor:pointer">' +
      '<input type="checkbox" class="sti-comp-cb" value="' + c.id + '"> ' + escHtml(c.name) + '</label>';
  }).join("") || '<span style="font-size:12px;color:#94a3b8">No components configured — this incident won\'t be linked to any.</span>';
  document.getElementById("status-incident-modal").classList.add("open");
}

function saveStatusIncident() {
  var title = document.getElementById("sti-title").value.trim();
  if (!title) { toast("Title is required", "error"); return; }
  var componentIds = Array.prototype.slice.call(document.querySelectorAll(".sti-comp-cb:checked"))
    .map(function(cb) { return parseInt(cb.value); });
  var body = {
    title: title,
    status: document.getElementById("sti-status").value,
    impact: document.getElementById("sti-impact").value,
    component_ids: componentIds,
    body: document.getElementById("sti-body").value.trim(),
  };
  api("POST", "/status-page/incidents", body).then(function() {
    toast("Incident created");
    closeModal("status-incident-modal");
    loadStatusPage();
  });
}

function openStatusIncidentDetail(id) {
  statusIncidentDetailId = id;
  api("GET", "/status-page/incidents/" + id).then(function(i) {
    document.getElementById("stid-title").textContent = i.title;
    document.getElementById("stid-status").value = i.status;
    document.getElementById("stid-body").value = "";
    var box = document.getElementById("stid-updates");
    box.innerHTML = (i.updates || []).map(function(u) {
      return '<div style="padding:8px 0;border-top:1px solid #f1f5f9">' +
        '<div style="font-size:11px;color:#94a3b8">' + escHtml(new Date(u.created_at).toLocaleString()) + ' · ' + (INCIDENT_STATUS_LABELS[u.status] || u.status) + '</div>' +
        '<div style="font-size:13px;margin-top:2px">' + escHtml(u.body) + '</div>' +
      '</div>';
    }).join("") || '<div style="font-size:12px;color:#94a3b8">No updates yet.</div>';
    document.getElementById("status-incident-detail-modal").classList.add("open");
  });
}

function postStatusIncidentUpdate() {
  if (!statusIncidentDetailId) return;
  var body = {
    status: document.getElementById("stid-status").value,
    body: document.getElementById("stid-body").value.trim(),
  };
  api("POST", "/status-page/incidents/" + statusIncidentDetailId + "/updates", body).then(function() {
    toast("Update posted");
    openStatusIncidentDetail(statusIncidentDetailId);
    loadStatusPage();
  });
}

function deleteStatusIncident() {
  if (!statusIncidentDetailId) return;
  if (!confirm("Delete this incident and its whole timeline?")) return;
  api("DELETE", "/status-page/incidents/" + statusIncidentDetailId).then(function() {
    toast("Deleted");
    closeModal("status-incident-detail-modal");
    loadStatusPage();
  });
}
