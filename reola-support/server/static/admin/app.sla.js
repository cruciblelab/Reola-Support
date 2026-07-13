// app.sla.js — SLA policy CRUD (Settings > SLA Policies) and SLA badges
// shown in the conversation list / chat header. Loads after app.core.js
// and app.conversations.js — see the typeof guards in app.conversations.js
// for why that ordering doesn't matter at call time.

var _editingSlaPolicyId = null;

function loadSlaPolicies() {
  return api("GET", "/sla-policies").then(function(data) {
    allSlaPolicies = Array.isArray(data) ? data : [];
    _populateSlaDeptSelect();
    renderSlaPolicyList();
  });
}

function _populateSlaDeptSelect() {
  var sel = document.getElementById("sla-dept");
  if (!sel) return;
  var cur = sel.value;
  sel.innerHTML = '<option value="">Any department</option>' +
    allDepartments.map(function(d) {
      return '<option value="' + d.id + '">' + escHtml(d.icon + ' ' + d.name) + '</option>';
    }).join("");
  sel.value = cur;
}

function _slaDeptLabel(deptId) {
  if (!deptId) return "Any department";
  var d = allDepartments.find(function(x) { return x.id === deptId; });
  return d ? escHtml(d.icon + " " + d.name) : "Any department";
}

function _slaPriorityLabel(p) {
  if (p === "low") return "🟢 Low";
  if (p === "high") return "🔴 High";
  if (p === "normal") return "🟡 Normal";
  return "Any priority";
}

// Shared status -> {icon, label, colors} lookup used by both the compact
// list badge and the full chat-header badge below.
function _slaStatusMeta(status) {
  if (status === "breached") return { icon: "🔴", label: "SLA breached", bg: "#fef2f2", fg: "#dc2626" };
  if (status === "at_risk") return { icon: "🟠", label: "SLA at risk", bg: "#fffbeb", fg: "#b45309" };
  if (status === "met") return { icon: "🟢", label: "SLA met", bg: "#f0fdf4", fg: "#166534" };
  if (status === "ok") return { icon: "🔵", label: "On track", bg: "#eff6ff", fg: "#1d4ed8" };
  return null;
}

// Compact version for conv-list rows — only surfaces something that needs
// attention (at_risk/breached); "met"/"ok" would just be noise repeated on
// every row, every poll.
function slaBadgeCompact(sla) {
  if (!sla || (sla.overall !== "breached" && sla.overall !== "at_risk")) return "";
  var meta = _slaStatusMeta(sla.overall);
  return '<span title="' + meta.label + '" style="font-size:10px;background:' + meta.bg + ';color:' + meta.fg + ';border-radius:8px;padding:1px 6px;margin-left:4px">' + meta.icon + '</span>';
}

// Full version for the open conversation's chat-subbar — always reflects
// current status (including "met"/"ok") since this is a single-conversation
// detail view, not a noisy list.
function renderChatSlaBadge(sla) {
  var el = document.getElementById("ch-sla-badge");
  if (!el) return;
  var meta = sla ? _slaStatusMeta(sla.overall) : null;
  if (!meta) { el.style.display = "none"; return; }
  el.style.display = "inline-block";
  el.style.background = meta.bg;
  el.style.color = meta.fg;
  el.style.borderRadius = "8px";
  el.style.padding = "5px 10px";
  el.style.fontSize = "12px";
  el.title = "Policy: " + (sla.policy_name || "");
  el.textContent = meta.icon + " " + meta.label;
}

function renderSlaPolicyList() {
  var el = document.getElementById("sla-policies-list");
  if (!el) return;
  if (!allSlaPolicies.length) {
    el.innerHTML = '<p style="color:#94a3b8;font-size:13px">No SLA policies yet.</p>';
    return;
  }
  el.innerHTML = allSlaPolicies.map(function(p) {
    var targets = [];
    if (p.first_response_minutes) targets.push("First response: " + p.first_response_minutes + "m");
    if (p.resolution_minutes) targets.push("Resolution: " + p.resolution_minutes + "m");
    return (
      '<div class="settings-section" style="max-width:700px;margin-bottom:10px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">' +
        '<div>' +
          '<div style="font-weight:600">' + escHtml(p.name) + (p.is_enabled ? '' : ' <span style="color:#94a3b8;font-size:12px">(disabled)</span>') + '</div>' +
          '<div style="font-size:12px;color:#64748b;margin-top:2px">' + _slaDeptLabel(p.department_id) + ' · ' + _slaPriorityLabel(p.priority) + '</div>' +
          '<div style="font-size:12px;color:#64748b">' + escHtml(targets.join(" · ") || "No targets set") + '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px;flex-shrink:0">' +
          '<button class="btn-sm" onclick="editSlaPolicy(' + p.id + ')">Edit</button>' +
          '<button class="btn-sm" onclick="toggleSlaPolicyEnabled(' + p.id + ')">' + (p.is_enabled ? 'Disable' : 'Enable') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteSlaPolicy(' + p.id + ')">Delete</button>' +
        '</div>' +
      '</div>'
    );
  }).join("");
}

function _readSlaForm() {
  return {
    name: document.getElementById("sla-name").value.trim(),
    department_id: parseInt(document.getElementById("sla-dept").value) || null,
    priority: document.getElementById("sla-priority").value || null,
    first_response_minutes: parseInt(document.getElementById("sla-first-response").value) || null,
    resolution_minutes: parseInt(document.getElementById("sla-resolution").value) || null,
    is_enabled: document.getElementById("sla-enabled").checked,
  };
}

function _clearSlaForm() {
  document.getElementById("sla-name").value = "";
  document.getElementById("sla-dept").value = "";
  document.getElementById("sla-priority").value = "";
  document.getElementById("sla-first-response").value = "";
  document.getElementById("sla-resolution").value = "";
  document.getElementById("sla-enabled").checked = true;
  _editingSlaPolicyId = null;
  var btn = document.getElementById("sla-submit-btn");
  if (btn) btn.textContent = "Add";
}

function createSlaPolicy() {
  var body = _readSlaForm();
  if (!body.name) { toast("Policy name is required", "error"); return; }
  if (!body.first_response_minutes && !body.resolution_minutes) {
    toast("Set at least one target (first response or resolution)", "error");
    return;
  }
  var req = _editingSlaPolicyId
    ? api("PATCH", "/sla-policies/" + _editingSlaPolicyId, body)
    : api("POST", "/sla-policies", body);
  req.then(function() {
    toast(_editingSlaPolicyId ? "Policy updated" : "Policy added");
    _clearSlaForm();
    loadSlaPolicies();
  });
}

function editSlaPolicy(id) {
  var p = allSlaPolicies.find(function(x) { return x.id === id; });
  if (!p) return;
  _editingSlaPolicyId = id;
  document.getElementById("sla-name").value = p.name;
  document.getElementById("sla-dept").value = p.department_id || "";
  document.getElementById("sla-priority").value = p.priority || "";
  document.getElementById("sla-first-response").value = p.first_response_minutes || "";
  document.getElementById("sla-resolution").value = p.resolution_minutes || "";
  document.getElementById("sla-enabled").checked = !!p.is_enabled;
  var btn = document.getElementById("sla-submit-btn");
  if (btn) btn.textContent = "Save Changes";
  document.getElementById("sla-name").scrollIntoView({ behavior: "smooth", block: "center" });
}

function toggleSlaPolicyEnabled(id) {
  var p = allSlaPolicies.find(function(x) { return x.id === id; });
  if (!p) return;
  api("PATCH", "/sla-policies/" + id, { is_enabled: !p.is_enabled }).then(function() {
    loadSlaPolicies();
  });
}

function deleteSlaPolicy(id) {
  if (!confirm("Delete this SLA policy?")) return;
  api("DELETE", "/sla-policies/" + id).then(function() {
    toast("Deleted");
    if (_editingSlaPolicyId === id) _clearSlaForm();
    loadSlaPolicies();
  });
}
