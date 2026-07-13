// app.departments.js — Departments: list, members, create/delete, conversation assignment.
// Extracted from index.html; all files share one global scope and load in order.

function loadDepartments() {
  api("GET", "/departments").then(function(data) {
    allDepartments = Array.isArray(data) ? data : [];
    renderDeptList();
    populateDeptSelects();
    // Show dept tab if agent has a department
    if (AGENT.department_id) {
      document.getElementById("tab-dept").style.display = "";
    }
  });
}

function renderDeptList() {
  var el = document.getElementById("dept-list");
  if (!el) return;
  if (!allDepartments.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No departments yet. Use "+ New Department" to add one.</div>';
    return;
  }
  el.innerHTML = allDepartments.map(function(d) {
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px">' +
      '<div style="display:flex;align-items:center;gap:10px;margin-bottom:10px">' +
        '<div style="width:36px;height:36px;border-radius:10px;background:' + escHtml(d.color) + ';display:flex;align-items:center;justify-content:center;font-size:18px">' + escHtml(d.icon) + '</div>' +
        '<div>' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(d.name) + '</div>' +
          '<div style="font-size:12px;color:#64748b">' + escHtml(d.description || "") + '</div>' +
        '</div>' +
        '<div style="margin-left:auto;display:flex;gap:6px">' +
          '<button class="btn-sm danger" onclick="deleteDept(' + d.id + ')">Delete</button>' +
        '</div>' +
      '</div>' +
      '<div style="display:flex;gap:16px;font-size:12px;color:#64748b;margin-bottom:10px">' +
        '<span>👤 ' + d.member_count + ' member(s)</span>' +
        '<span>💬 ' + d.open_conversations + ' open conversations</span>' +
      '</div>' +
      '<div id="dept-members-' + d.id + '" style="margin-bottom:8px"></div>' +
      '<div style="display:flex;gap:6px;align-items:center">' +
        '<select id="dept-add-agent-' + d.id + '" style="font-size:12px;padding:4px 8px;border:1px solid #e2e8f0;border-radius:6px;outline:none;flex:1">' +
          '<option value="">Add agent...</option>' +
          allAgents.filter(function(a){ return a.department_id !== d.id; }).map(function(a) {
            return '<option value="' + a.id + '">' + escHtml(a.display_name || a.username) + '</option>';
          }).join("") +
        '</select>' +
        '<button class="btn-sm primary" onclick="addAgentToDept(' + d.id + ')">Add</button>' +
      '</div>' +
    '</div>';
  }).join("");
  // Load members for each dept
  allDepartments.forEach(function(d) { loadDeptMembers(d.id); });
}

function loadDeptMembers(deptId) {
  api("GET", "/departments/" + deptId + "/agents").then(function(data) {
    var el = document.getElementById("dept-members-" + deptId);
    if (!el) return;
    var members = Array.isArray(data) ? data : [];
    el.innerHTML = members.map(function(a) {
      var dot = a.is_online ? '<span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:#22c55e;margin-right:4px"></span>' : '';
      return '<span style="display:inline-flex;align-items:center;background:#f1f5f9;border-radius:20px;padding:2px 10px 2px 6px;font-size:11px;margin:2px">' +
        dot + escHtml(a.display_name || a.username) +
        ' <button onclick="removeAgentFromDept(' + deptId + ',' + a.id + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;padding:0 0 0 6px;font-size:11px;line-height:1">✕</button>' +
      '</span>';
    }).join("") || '<span style="font-size:11px;color:#94a3b8">No members yet</span>';
  });
}

function showAddDeptForm() {
  document.getElementById("add-dept-form").style.display = "";
  document.getElementById("dept-name").focus();
}

function createDepartment() {
  var name = document.getElementById("dept-name").value.trim();
  var icon = document.getElementById("dept-icon").value.trim() || "💼";
  var color = document.getElementById("dept-color").value;
  var desc = document.getElementById("dept-desc").value.trim();
  if (!name) { toast("Department name is required", "error"); return; }
  api("POST", "/departments", {name: name, icon: icon, color: color, description: desc}).then(function() {
    document.getElementById("dept-name").value = "";
    document.getElementById("dept-desc").value = "";
    document.getElementById("add-dept-form").style.display = "none";
    toast("Department created");
    loadDepartments();
  }).catch(function() { toast("An error occurred", "error"); });
}

function deleteDept(id) {
  if (!confirm("Delete this department? Members and conversations will be unassigned.")) return;
  api("DELETE", "/departments/" + id).then(function() {
    toast("Department deleted");
    loadDepartments();
  });
}

function addAgentToDept(deptId) {
  var sel = document.getElementById("dept-add-agent-" + deptId);
  var agentId = parseInt(sel.value);
  if (!agentId) return;
  api("POST", "/departments/" + deptId + "/agents/" + agentId).then(function() {
    toast("Agent added");
    loadDepartments();
  });
}

function removeAgentFromDept(deptId, agentId) {
  api("DELETE", "/departments/" + deptId + "/agents/" + agentId).then(function() {
    toast("Agent removed");
    loadDepartments();
  });
}

function populateDeptSelects() {
  // Filter dropdown
  var filterDept = document.getElementById("filter-dept");
  var cur = filterDept.value;
  filterDept.innerHTML = '<option value="">All Depts.</option>' +
    allDepartments.map(function(d) {
      return '<option value="' + d.id + '">' + escHtml(d.icon + ' ' + d.name) + '</option>';
    }).join("");
  filterDept.value = cur;

  // Chat header dept select
  var deptSel = document.getElementById("dept-select");
  deptSel.innerHTML = '<option value="">🏢 Department</option>' +
    allDepartments.map(function(d) {
      return '<option value="' + d.id + '">' + escHtml(d.icon + ' ' + d.name) + '</option>';
    }).join("");
}

function setConvDept() {
  if (!currentConvId) return;
  var deptId = parseInt(document.getElementById("dept-select").value) || null;
  api("PATCH", "/conversations/" + currentConvId + "/department", {department_id: deptId}).then(function(res) {
    var conv = convs.find(function(c){ return c.id === currentConvId; });
    if (conv) conv.department = res.department;
    toast(deptId ? "Department assigned" : "Department removed");
    renderConvList();
  });
}
