// app.teams.js — Teams: CRUD, membership, and manual "assign to team" on a conversation.
// Extracted from index.html; all files share one global scope and load in order.

var allTeams = [];

function loadTeams() {
  return api("GET", "/teams").then(function(data) {
    allTeams = Array.isArray(data) ? data : [];
    renderTeamsList();
    populateTeamSelects();
  });
}

function renderTeamsList() {
  var el = document.getElementById("teams-list");
  if (!el) return;
  if (!allTeams.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No teams yet. Use "+ New Team" to add one.</div>';
    return;
  }
  el.innerHTML = allTeams.map(function(t) {
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px">' +
      '<div style="display:flex;align-items:center;gap:10px;margin-bottom:10px">' +
        '<div style="width:36px;height:36px;border-radius:10px;background:' + escHtml(t.color) + '"></div>' +
        '<div style="flex:1">' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(t.name) + (t.is_enabled ? '' : ' <span style="font-size:11px;color:#94a3b8">(disabled)</span>') + '</div>' +
          '<div style="font-size:12px;color:#64748b">' + escHtml(t.description || "") + '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px">' +
          '<button class="btn-sm" onclick="toggleTeamEnabled(' + t.id + ',' + (!t.is_enabled) + ')">' + (t.is_enabled ? 'Disable' : 'Enable') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteTeam(' + t.id + ')">Delete</button>' +
        '</div>' +
      '</div>' +
      '<div style="font-size:12px;color:#64748b;margin-bottom:10px">👤 ' + t.member_count + ' member(s)</div>' +
      '<div id="team-members-' + t.id + '" style="margin-bottom:8px"></div>' +
      '<div style="display:flex;gap:6px;align-items:center">' +
        '<select id="team-add-agent-' + t.id + '" style="font-size:12px;padding:4px 8px;border:1px solid #e2e8f0;border-radius:6px;outline:none;flex:1">' +
          '<option value="">Add agent...</option>' +
          (allAgents || []).map(function(a) {
            return '<option value="' + a.id + '">' + escHtml(a.display_name || a.username) + '</option>';
          }).join("") +
        '</select>' +
        '<button class="btn-sm primary" onclick="addAgentToTeam(' + t.id + ')">Add</button>' +
      '</div>' +
    '</div>';
  }).join("");
  allTeams.forEach(function(t) { loadTeamMembers(t.id); });
}

function loadTeamMembers(teamId) {
  api("GET", "/teams/" + teamId + "/members").then(function(data) {
    var el = document.getElementById("team-members-" + teamId);
    if (!el) return;
    var members = Array.isArray(data) ? data : [];
    el.innerHTML = members.map(function(a) {
      return '<span style="display:inline-flex;align-items:center;background:#f1f5f9;border-radius:20px;padding:2px 10px 2px 6px;font-size:11px;margin:2px">' +
        escHtml(a.display_name || a.username) +
        ' <button onclick="removeAgentFromTeam(' + teamId + ',' + a.agent_id + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;padding:0 0 0 6px;font-size:11px;line-height:1">✕</button>' +
      '</span>';
    }).join("") || '<span style="font-size:11px;color:#94a3b8">No members yet</span>';
  });
}

function showAddTeamForm() {
  document.getElementById("add-team-form").style.display = "";
  document.getElementById("team-name").focus();
}

function createTeam() {
  var name = document.getElementById("team-name").value.trim();
  var color = document.getElementById("team-color").value;
  var desc = document.getElementById("team-desc").value.trim();
  if (!name) { toast("Team name is required", "error"); return; }
  api("POST", "/teams", { name: name, color: color, description: desc }).then(function() {
    document.getElementById("team-name").value = "";
    document.getElementById("team-desc").value = "";
    document.getElementById("add-team-form").style.display = "none";
    toast("Team created");
    loadTeams();
  });
}

function toggleTeamEnabled(id, enabled) {
  api("PATCH", "/teams/" + id, { is_enabled: enabled }).then(function() { loadTeams(); });
}

function deleteTeam(id) {
  if (!confirm("Delete this team? Conversations assigned to it will be unassigned from the team.")) return;
  api("DELETE", "/teams/" + id).then(function() { toast("Team deleted"); loadTeams(); });
}

function addAgentToTeam(teamId) {
  var sel = document.getElementById("team-add-agent-" + teamId);
  var agentId = parseInt(sel.value);
  if (!agentId) return;
  api("POST", "/teams/" + teamId + "/members", { agent_id: agentId }).then(function() {
    toast("Agent added");
    loadTeams();
  });
}

function removeAgentFromTeam(teamId, agentId) {
  api("DELETE", "/teams/" + teamId + "/members/" + agentId).then(function() {
    toast("Agent removed");
    loadTeams();
  });
}

// Populates the "Team" dropdown in the conversation chat header — kept in
// sync with loadTeams() the same way app.departments.js keeps dept-select
// in sync, so it's usable even if the agent never opens the Teams page.
function populateTeamSelects() {
  var sel = document.getElementById("team-select");
  if (!sel) return;
  var cur = sel.value;
  sel.innerHTML = '<option value="">🧑‍🤝‍🧑 Team</option>' +
    allTeams.filter(function(t) { return t.is_enabled; }).map(function(t) {
      return '<option value="' + t.id + '">' + escHtml(t.name) + '</option>';
    }).join("");
  sel.value = cur;
}

function setConvTeam() {
  if (!currentConvId) return;
  var teamId = parseInt(document.getElementById("team-select").value) || null;
  if (!teamId) return;
  api("POST", "/conversations/" + currentConvId + "/assign-team", { team_id: teamId }).then(function(res) {
    toast(res.assigned_agent_id ? "Assigned to team and routed to an online agent" : "Assigned to team (no online member to route to yet)");
  });
}
