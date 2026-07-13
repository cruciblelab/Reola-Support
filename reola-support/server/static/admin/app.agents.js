// app.agents.js — Agent accounts: permissions catalog, list, create/edit/activate/delete.
// Extracted from index.html; all files share one global scope and load in order.

var PERMISSIONS = [];  // [{key,label,desc}]
var allCustomRoles = [];  // [{id,key,name,permissions,agent_count,created_at}]

function loadPermissions() {
  return api("GET", "/permissions").then(function(data) {
    PERMISSIONS = Array.isArray(data) ? data : [];
  });
}

function loadCustomRoles() {
  return api("GET", "/custom-roles").then(function(data) {
    allCustomRoles = Array.isArray(data) ? data : [];
    renderCustomRoleSelect();
  });
}

function renderCustomRoleSelect(selectedKey) {
  var sel = document.getElementById("new-custom-role");
  if (!sel) return;
  selectedKey = selectedKey || sel.value || "";
  sel.innerHTML = '<option value="">No custom role</option>' + allCustomRoles.map(function(r) {
    return '<option value="' + escHtml(r.key) + '">' + escHtml(r.name) + '</option>';
  }).join("");
  sel.value = selectedKey;
}

function loadAgents() {
  api("GET", "/agents").then(function(data) {
    allAgents = Array.isArray(data) ? data : [];
  });
}

function renderAgentPerms(selected) {
  selected = selected || [];
  var grid = document.getElementById("agent-perms-grid");
  grid.innerHTML = PERMISSIONS.map(function(p) {
    var checked = selected.indexOf(p.key) >= 0 ? "checked" : "";
    // manage_agents lets its holder edit any agent's role/permissions —
    // including promoting themselves or anyone else to full Admin. Make
    // that explicit here so it isn't granted by accident.
    var isDangerous = p.key === "manage_agents";
    var warn = isDangerous
      ? ' <span style="color:#dc2626;font-weight:600">⚠ can grant Admin</span>'
      : '';
    return '<label style="display:flex;align-items:flex-start;gap:7px;font-size:12.5px;color:#374151;padding:6px 8px;border:1px solid ' + (isDangerous ? '#fecaca' : '#e2e8f0') + ';border-radius:7px;cursor:pointer" title="' + escHtml(p.desc) + '">' +
      '<input type="checkbox" class="perm-chk" data-dangerous="' + (isDangerous ? "1" : "0") + '" value="' + p.key + '" ' + checked + ' style="margin-top:2px;flex-shrink:0">' +
      '<span><span style="font-weight:600">' + escHtml(p.label) + '</span>' + warn + '</span>' +
      '</label>';
  }).join("");
  grid.querySelectorAll('.perm-chk[data-dangerous="1"]').forEach(function(chk) {
    chk.addEventListener("change", function() {
      if (chk.checked && !confirm(
        "manage_agents lets this agent add/edit/delete agents AND assign " +
        "roles — including promoting any agent (themselves included) to " +
        "full Administrator. Grant it?"
      )) {
        chk.checked = false;
      }
    });
  });
}

function onAgentRoleChange() {
  var role = document.getElementById("new-role").value;
  var isAdmin = role === "admin";
  document.getElementById("agent-perms-wrap").style.display = isAdmin ? "none" : "";
  document.getElementById("agent-admin-note").style.display = isAdmin ? "" : "none";
  // Admins already have every permission — a custom role would be redundant
  // (and confusing, since it'd have no visible effect), so it's only shown
  // for the "agent" role.
  var crWrap = document.getElementById("agent-customrole-wrap");
  if (crWrap) crWrap.style.display = isAdmin ? "none" : "";
}

function openAgentsModal() {
  resetAgentForm();
  loadCustomRoles();
  api("GET", "/agents").then(function(data) {
    allAgents = Array.isArray(data) ? data : [];
    document.getElementById("agents-list").innerHTML = data.map(function(a) {
      var permCount = (a.permissions || []).length;
      var roleLabel = a.role === "admin" ? "Administrator" : ("Agent" + (permCount ? " · " + permCount + " permission(s)" : ""));
      var roleBadge = a.custom_role_key ? (' · <span style="color:#7c3aed">' + escHtml(a.custom_role_key) + '</span>') : '';
      return '<div class="agent-row" style="flex-wrap:wrap">' +
        '<div class="agent-avatar">' + (a.display_name||a.username).charAt(0).toUpperCase() + '</div>' +
        '<div class="agent-info"><div class="an">' + escHtml(a.display_name||a.username) + '</div>' +
        '<div class="ar">@' + escHtml(a.username) + ' · ' + roleLabel + roleBadge + (a.is_active ? '' : ' · Inactive') + '</div></div>' +
        (a.is_online ? '<div class="online-dot" title="Online"></div>' : '<div class="offline-dot" title="Offline"></div>') +
        '<button class="btn-sm" onclick="editAgent(' + a.id + ')" style="margin-left:8px">Edit</button>' +
        '<button class="btn-sm" onclick="toggleAgentActive(' + a.id + ',' + !a.is_active + ')">' + (a.is_active ? 'Deactivate' : 'Activate') + '</button>' +
        (a.id !== (AGENT && AGENT.id) ? '<button class="btn-sm danger" onclick="deleteAgent(' + a.id + ')">Delete</button>' : '') +
        '</div>';
    }).join("");
  });
  document.getElementById("agents-modal").classList.add("open");
}

function resetAgentForm() {
  document.getElementById("edit-agent-id").value = "";
  document.getElementById("new-username").value = "";
  document.getElementById("new-username").disabled = false;
  document.getElementById("new-password").value = "";
  document.getElementById("new-password").placeholder = "Password";
  document.getElementById("new-displayname").value = "";
  document.getElementById("new-role").value = "agent";
  renderCustomRoleSelect("");
  document.getElementById("agent-form-title").textContent = "Add New Agent";
  document.getElementById("agent-save-btn").textContent = "Add";
  document.getElementById("agent-cancel-btn").style.display = "none";
  renderAgentPerms([]);
  onAgentRoleChange();
  // Skills need an existing agent id (they're saved immediately via their
  // own PUT, not batched into the create/update form submit) — hidden until
  // editing an agent that already exists.
  document.getElementById("agent-skills-wrap").style.display = "none";
}

function renderAgentSkills(agentId, selectedTagIds) {
  var grid = document.getElementById("agent-skills-grid");
  if (!(allTags || []).length) {
    grid.innerHTML = '<span style="font-size:12px;color:#94a3b8">No tags exist yet — create one on the Tags page first.</span>';
    return;
  }
  grid.innerHTML = allTags.map(function(t) {
    var checked = (selectedTagIds || []).indexOf(t.id) !== -1;
    return '<label style="display:flex;align-items:center;gap:5px;font-size:12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:4px 9px;cursor:pointer">' +
      '<input type="checkbox" class="agent-skill-chk" value="' + t.id + '"' + (checked ? " checked" : "") + ' onchange="saveAgentSkills(' + agentId + ')"> ' + escHtml(t.name) + '</label>';
  }).join("");
}

function saveAgentSkills(agentId) {
  var tagIds = [];
  document.querySelectorAll("#agent-skills-grid .agent-skill-chk:checked").forEach(function(c) { tagIds.push(parseInt(c.value)); });
  api("PUT", "/agents/" + agentId + "/skills", { tag_ids: tagIds }).then(function() {
    toast("Skills updated");
    loadAgents();
  });
}

function editAgent(id) {
  var a = allAgents.find(function(x){ return x.id === id; });
  if (!a) return;
  document.getElementById("edit-agent-id").value = id;
  document.getElementById("new-username").value = a.username;
  document.getElementById("new-username").disabled = true;
  document.getElementById("new-password").value = "";
  document.getElementById("new-password").placeholder = "New password (leave blank to keep)";
  document.getElementById("new-displayname").value = a.display_name || "";
  document.getElementById("new-role").value = a.role;
  renderCustomRoleSelect(a.custom_role_key || "");
  document.getElementById("agent-form-title").textContent = "Edit Agent: @" + a.username;
  document.getElementById("agent-save-btn").textContent = "Save";
  document.getElementById("agent-cancel-btn").style.display = "";
  renderAgentPerms(a.permissions || []);
  onAgentRoleChange();
  document.getElementById("agent-skills-wrap").style.display = "";
  renderAgentSkills(id, a.skill_tag_ids || []);
  document.getElementById("agent-form-title").scrollIntoView({behavior:"smooth", block:"center"});
}

function _collectPerms() {
  var perms = [];
  document.querySelectorAll("#agent-perms-grid .perm-chk:checked").forEach(function(c){ perms.push(c.value); });
  return perms;
}

function saveAgent() {
  var editId = document.getElementById("edit-agent-id").value;
  var username = document.getElementById("new-username").value.trim();
  var password = document.getElementById("new-password").value.trim();
  var display_name = document.getElementById("new-displayname").value.trim();
  var role = document.getElementById("new-role").value;
  var perms = role === "admin" ? [] : _collectPerms();
  var customRoleSel = document.getElementById("new-custom-role");
  var custom_role_key = (role === "admin" || !customRoleSel) ? "" : customRoleSel.value;
  if (editId) {
    var payload = { display_name: display_name, role: role, permissions: perms, custom_role_key: custom_role_key };
    if (password) payload.password = password;
    api("PATCH", "/agents/" + editId, payload).then(function() {
      toast("Agent updated");
      openAgentsModal();
      loadAgents();
    });
  } else {
    if (!username || !password) { toast("Username and password are required", "error"); return; }
    api("POST", "/agents", { username: username, password: password, display_name: display_name, role: role, permissions: perms, custom_role_key: custom_role_key }).then(function() {
      toast("Agent added");
      openAgentsModal();
      loadAgents();
    });
  }
}

function toggleAgentActive(id, active) {
  api("PATCH", "/agents/" + id, { is_active: active }).then(function() {
    toast(active ? "Agent activated" : "Agent deactivated");
    openAgentsModal();
    loadAgents();
  }).catch(function() { toast("An error occurred", "error"); });
}

function deleteAgent(id) {
  if (!confirm("Delete this agent permanently? This cannot be undone.")) return;
  api("DELETE", "/agents/" + id).then(function() {
    toast("Agent deleted");
    openAgentsModal();
    loadAgents();
  }).catch(function() { toast("An error occurred", "error"); });
}

// ── Custom Roles ─────────────────────────────────────────────────────────────

function openRolesModal() {
  resetRoleForm();
  loadCustomRoles().then(function() {
    document.getElementById("roles-list").innerHTML = allCustomRoles.map(function(r) {
      return '<div class="agent-row" style="flex-wrap:wrap">' +
        '<div class="agent-info"><div class="an">' + escHtml(r.name) + '</div>' +
        '<div class="ar">' + escHtml(r.key) + ' · ' + r.permissions.length + ' permission(s) · ' + r.agent_count + ' agent(s)</div></div>' +
        '<button class="btn-sm" onclick="editRole(\'' + r.key + '\')" style="margin-left:8px">Edit</button>' +
        '<button class="btn-sm danger" onclick="deleteRole(\'' + r.key + '\')">Delete</button>' +
        '</div>';
    }).join("") || '<p style="font-size:12px;color:#94a3b8">No custom roles yet.</p>';
  });
  document.getElementById("roles-modal").classList.add("open");
}

function resetRoleForm() {
  document.getElementById("edit-role-key").value = "";
  document.getElementById("new-role-key").value = "";
  document.getElementById("new-role-key").disabled = false;
  document.getElementById("new-role-name").value = "";
  document.getElementById("role-form-title").textContent = "Add New Role";
  document.getElementById("role-save-btn").textContent = "Add";
  document.getElementById("role-cancel-btn").style.display = "none";
  renderRolePerms([]);
}

function renderRolePerms(selected) {
  selected = selected || [];
  var grid = document.getElementById("role-perms-grid");
  grid.innerHTML = PERMISSIONS.map(function(p) {
    var checked = selected.indexOf(p.key) >= 0 ? "checked" : "";
    var isDangerous = p.key === "manage_agents";
    var warn = isDangerous
      ? ' <span style="color:#dc2626;font-weight:600">⚠ can grant Admin</span>'
      : '';
    return '<label style="display:flex;align-items:flex-start;gap:7px;font-size:12.5px;color:#374151;padding:6px 8px;border:1px solid ' + (isDangerous ? '#fecaca' : '#e2e8f0') + ';border-radius:7px;cursor:pointer" title="' + escHtml(p.desc) + '">' +
      '<input type="checkbox" class="role-perm-chk" data-dangerous="' + (isDangerous ? "1" : "0") + '" value="' + p.key + '" ' + checked + ' style="margin-top:2px;flex-shrink:0">' +
      '<span><span style="font-weight:600">' + escHtml(p.label) + '</span>' + warn + '</span>' +
      '</label>';
  }).join("");
  grid.querySelectorAll('.role-perm-chk[data-dangerous="1"]').forEach(function(chk) {
    chk.addEventListener("change", function() {
      if (chk.checked && !confirm(
        "manage_agents lets every agent assigned this role add/edit/delete " +
        "agents AND assign roles — including promoting anyone to full " +
        "Administrator. Grant it?"
      )) {
        chk.checked = false;
      }
    });
  });
}

function editRole(key) {
  var r = allCustomRoles.find(function(x){ return x.key === key; });
  if (!r) return;
  document.getElementById("edit-role-key").value = key;
  document.getElementById("new-role-key").value = r.key;
  document.getElementById("new-role-key").disabled = true;
  document.getElementById("new-role-name").value = r.name;
  document.getElementById("role-form-title").textContent = "Edit Role: " + r.name;
  document.getElementById("role-save-btn").textContent = "Save";
  document.getElementById("role-cancel-btn").style.display = "";
  renderRolePerms(r.permissions || []);
}

function _collectRolePerms() {
  var perms = [];
  document.querySelectorAll("#role-perms-grid .role-perm-chk:checked").forEach(function(c){ perms.push(c.value); });
  return perms;
}

function saveRole() {
  var editKey = document.getElementById("edit-role-key").value;
  var key = document.getElementById("new-role-key").value.trim();
  var name = document.getElementById("new-role-name").value.trim();
  var perms = _collectRolePerms();
  if (editKey) {
    api("PATCH", "/custom-roles/" + editKey, { name: name, permissions: perms }).then(function() {
      toast("Role updated");
      openRolesModal();
    }).catch(function() { toast("An error occurred", "error"); });
  } else {
    if (!key || !name) { toast("Key and name are required", "error"); return; }
    api("POST", "/custom-roles", { key: key, name: name, permissions: perms }).then(function() {
      toast("Role added");
      openRolesModal();
    }).catch(function() { toast("An error occurred", "error"); });
  }
}

function deleteRole(key) {
  if (!confirm("Delete this role permanently? Agents assigned it must be reassigned first if it's in use.")) return;
  api("DELETE", "/custom-roles/" + key).then(function() {
    toast("Role deleted");
    openRolesModal();
  }).catch(function() { toast("An error occurred", "error"); });
}
