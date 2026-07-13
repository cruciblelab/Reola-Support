// app.automation.js — Automation Rules: conditional routing on top of (not
// replacing) the existing Bots auto-reply matcher.
// Extracted from index.html; all files share one global scope and load in order.

var allAutomationRules = [];
var arEditState = null;
var arWebhooksCache = [];

var AUTOMATION_LEAF_TYPES = [
  { type: "message_contains", label: "Message contains" },
  { type: "department_equals", label: "Department is" },
  { type: "priority_equals", label: "Priority is" },
  { type: "channel_equals", label: "Channel is" },
  { type: "is_new_conversation", label: "Is new conversation" },
  { type: "time_of_day_between", label: "Time of day between" },
  { type: "day_of_week_in", label: "Day of week is" },
  { type: "time_since_last_message_minutes", label: "Time since last message" },
];

var AUTOMATION_ACTION_TYPES = [
  { type: "assign_agent", label: "Assign to agent" },
  { type: "assign_team", label: "Assign to team" },
  { type: "assign_by_skill", label: "Assign by skill (no team)" },
  { type: "set_department", label: "Set department" },
  { type: "set_priority", label: "Set priority" },
  { type: "add_tag", label: "Add tag" },
  { type: "set_sla_policy", label: "Override SLA policy" },
  { type: "send_webhook", label: "Send webhook" },
  { type: "auto_reply", label: "Auto-reply with text" },
  { type: "send_campaign_email", label: "Send campaign e-mail" },
  { type: "escalate", label: "Escalate (set priority to high)" },
];

var WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function loadAutomationRules() {
  return api("GET", "/automation/rules").then(function(data) {
    allAutomationRules = Array.isArray(data) ? data : [];
    renderAutomationList();
  });
}

function renderAutomationList() {
  var el = document.getElementById("automation-rules-list");
  if (!el) return;
  if (!allAutomationRules.length) {
    el.innerHTML = '<div style="color:#94a3b8;font-size:13px">No automation rules yet. Use "+ New Rule" to add one.</div>';
    return;
  }
  el.innerHTML = allAutomationRules.map(function(r) {
    var summary = 'Trigger: ' + escHtml(r.trigger) + ' · Priority: ' + r.priority +
      (r.stop_on_match ? ' · Stops further rules' : '');
    return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:10px">' +
      '<div style="display:flex;align-items:center;gap:10px">' +
        '<div style="flex:1">' +
          '<div style="font-weight:600;font-size:14px">' + escHtml(r.name) + (r.is_enabled ? '' : ' <span style="font-size:11px;color:#94a3b8">(disabled)</span>') + '</div>' +
          '<div style="font-size:12px;color:#64748b">' + summary + '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px">' +
          '<button class="btn-sm" onclick="openAutomationTestModal(' + r.id + ')">Test</button>' +
          '<button class="btn-sm" onclick="openAutomationRuleModal(' + r.id + ')">Edit</button>' +
          '<button class="btn-sm" onclick="toggleAutomationRuleEnabled(' + r.id + ',' + (!r.is_enabled) + ')">' + (r.is_enabled ? 'Disable' : 'Enable') + '</button>' +
          '<button class="btn-sm danger" onclick="deleteAutomationRule(' + r.id + ')">Delete</button>' +
        '</div>' +
      '</div>' +
    '</div>';
  }).join("");
}

function toggleAutomationRuleEnabled(id, enabled) {
  api("PATCH", "/automation/rules/" + id, { is_enabled: enabled }).then(function() { loadAutomationRules(); });
}

function deleteAutomationRule(id) {
  if (!confirm("Delete this automation rule?")) return;
  api("DELETE", "/automation/rules/" + id).then(function() { toast("Rule deleted"); loadAutomationRules(); });
}

function cloneCondition(c) { return JSON.parse(JSON.stringify(c)); }
function cloneAction(a) { return JSON.parse(JSON.stringify(a)); }

function openAutomationRuleModal(id) {
  api("GET", "/webhooks").then(function(hooks) {
    arWebhooksCache = Array.isArray(hooks) ? hooks : [];
    var rule = id ? allAutomationRules.find(function(r) { return r.id === id; }) : null;
    if (rule) {
      var conditions = { op: "and", rules: [] };
      try { conditions = JSON.parse(rule.conditions_json || '{"op":"and","rules":[]}'); } catch (e) {}
      var actions = [];
      try { actions = JSON.parse(rule.actions_json || "[]"); } catch (e) {}
      var nested = (conditions.rules || []).some(function(r) { return r && r.rules; });
      arEditState = {
        id: rule.id,
        name: rule.name,
        trigger: rule.trigger,
        priority: rule.priority,
        stop_on_match: rule.stop_on_match,
        is_enabled: rule.is_enabled,
        conditionsMode: nested ? "json" : "builder",
        conditionsOp: conditions.op || "and",
        conditions: (conditions.rules || []).map(cloneCondition),
        conditionsJsonRaw: JSON.stringify(conditions, null, 2),
        actions: actions.map(cloneAction),
      };
    } else {
      arEditState = {
        id: null,
        name: "",
        trigger: "new_message",
        priority: 0,
        stop_on_match: false,
        is_enabled: true,
        conditionsMode: "builder",
        conditionsOp: "and",
        conditions: [],
        conditionsJsonRaw: '{\n  "op": "and",\n  "rules": []\n}',
        actions: [],
      };
    }
    document.getElementById("automation-rule-modal-title").textContent = rule ? "Edit Rule" : "New Rule";
    renderAutomationRuleModal();
    document.getElementById("automation-rule-modal").classList.add("open");
  });
}

function renderAutomationRuleModal() {
  var s = arEditState;
  var conditionsHtml;
  if (s.conditionsMode === "json") {
    conditionsHtml =
      '<p style="font-size:12px;color:#64748b;margin-bottom:8px">This rule has nested condition groups, which the simple builder can\'t edit. Edit the raw JSON below.</p>' +
      '<textarea id="ar-conditions-json" style="width:100%;min-height:120px;font-family:monospace;font-size:12px;padding:9px 12px;border:1px solid #e2e8f0;border-radius:8px;outline:none;margin-bottom:8px">' + escHtml(s.conditionsJsonRaw) + '</textarea>' +
      '<button class="btn-sm" onclick="arSwitchToBuilder()">Try simple builder</button>';
  } else {
    conditionsHtml =
      '<div class="form-row" style="margin-bottom:8px">' +
        '<span style="font-size:13px;color:#475569">Match</span>' +
        '<select id="ar-op" onchange="arUpdateOp(this.value)" style="width:auto">' +
          '<option value="and"' + (s.conditionsOp === "and" ? " selected" : "") + '>ALL</option>' +
          '<option value="or"' + (s.conditionsOp === "or" ? " selected" : "") + '>ANY</option>' +
        '</select>' +
        '<span style="font-size:13px;color:#475569">of the following conditions</span>' +
      '</div>' +
      '<div id="ar-conditions-rows">' + arRenderConditionRows() + '</div>' +
      '<div style="display:flex;gap:8px;margin:8px 0 4px">' +
        '<button class="btn-sm" onclick="arAddCondition()">+ Add condition</button>' +
        '<button class="btn-sm" onclick="arSwitchToJson()">Edit as raw JSON</button>' +
      '</div>';
  }

  document.getElementById("automation-rule-modal-body").innerHTML =
    '<div class="form-row"><input id="ar-name" placeholder="Rule name" value="' + escHtml(s.name) + '" style="flex:1"></div>' +
    '<div class="form-row">' +
      '<select id="ar-trigger" style="flex:1">' +
        '<option value="new_message"' + (s.trigger === "new_message" ? " selected" : "") + '>On new message</option>' +
        '<option value="new_conversation"' + (s.trigger === "new_conversation" ? " selected" : "") + '>On new conversation</option>' +
        '<option value="time_based"' + (s.trigger === "time_based" ? " selected" : "") + '>Time-based (polled)</option>' +
      '</select>' +
      '<input id="ar-priority" type="number" value="' + s.priority + '" title="Priority (higher runs first)" style="width:90px">' +
    '</div>' +
    '<label style="display:flex;align-items:center;gap:8px;font-size:13px;margin:6px 0;cursor:pointer"><input type="checkbox" id="ar-stop-on-match"' + (s.stop_on_match ? " checked" : "") + '> Stop evaluating further rules if this one matches</label>' +
    '<label style="display:flex;align-items:center;gap:8px;font-size:13px;margin:0 0 14px;cursor:pointer"><input type="checkbox" id="ar-is-enabled"' + (s.is_enabled ? " checked" : "") + '> Enabled</label>' +
    '<h4 style="margin:0 0 8px;font-size:13px">Conditions</h4>' +
    conditionsHtml +
    '<h4 style="margin:16px 0 8px;font-size:13px">Actions</h4>' +
    '<div id="ar-actions-rows">' + arRenderActionRows() + '</div>' +
    '<div style="margin:8px 0 16px"><button class="btn-sm" onclick="arAddAction()">+ Add action</button></div>' +
    '<div style="display:flex;gap:8px">' +
      '<button class="form-submit" onclick="saveAutomationRule()">Save</button>' +
      '<button class="btn-sm" onclick="closeModal(\'automation-rule-modal\')">Cancel</button>' +
    '</div>';
}

function arUpdateOp(v) { arEditState.conditionsOp = v; }

function arAddCondition() {
  arEditState.conditions.push({ type: "message_contains", value: "" });
  document.getElementById("ar-conditions-rows").innerHTML = arRenderConditionRows();
}

function arRemoveCondition(i) {
  arEditState.conditions.splice(i, 1);
  document.getElementById("ar-conditions-rows").innerHTML = arRenderConditionRows();
}

function arSetConditionType(i, type) {
  var defaults = {
    message_contains: { type: type, value: "" },
    department_equals: { type: type, value: null },
    priority_equals: { type: type, value: "normal" },
    channel_equals: { type: type, value: "website" },
    is_new_conversation: { type: type, value: true },
    time_of_day_between: { type: type, start: "09:00", end: "17:00" },
    day_of_week_in: { type: type, value: [0, 1, 2, 3, 4] },
    time_since_last_message_minutes: { type: type, op: ">=", value: 30 },
  };
  arEditState.conditions[i] = defaults[type] || { type: type };
  document.getElementById("ar-conditions-rows").innerHTML = arRenderConditionRows();
}

function arUpdateCondition(i, field, value) {
  arEditState.conditions[i][field] = value;
}

function arToggleConditionDay(i, day, checked) {
  var cond = arEditState.conditions[i];
  var set = (cond.value || []).slice();
  if (checked) {
    if (set.indexOf(day) === -1) set.push(day);
  } else {
    set = set.filter(function(d) { return d !== day; });
  }
  cond.value = set;
}

function arRenderConditionRows() {
  if (!arEditState.conditions.length) {
    return '<div style="color:#94a3b8;font-size:12px;margin-bottom:6px">No conditions — this rule always matches.</div>';
  }
  return arEditState.conditions.map(function(cond, i) {
    var typeOptions = AUTOMATION_LEAF_TYPES.map(function(t) {
      return '<option value="' + t.type + '"' + (cond.type === t.type ? " selected" : "") + '>' + escHtml(t.label) + '</option>';
    }).join("");
    return '<div style="display:flex;gap:6px;align-items:flex-start;margin-bottom:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px">' +
      '<select onchange="arSetConditionType(' + i + ',this.value)" style="width:170px;flex-shrink:0">' + typeOptions + '</select>' +
      '<div style="flex:1">' + arRenderConditionFields(i, cond) + '</div>' +
      '<button onclick="arRemoveCondition(' + i + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;font-size:14px;padding:4px">✕</button>' +
    '</div>';
  }).join("");
}

function arRenderConditionFields(i, cond) {
  switch (cond.type) {
    case "message_contains":
      return '<input value="' + escHtml(cond.value) + '" placeholder="text to match" oninput="arUpdateCondition(' + i + ',\'value\',this.value)" style="width:100%">';
    case "department_equals":
      return '<select onchange="arUpdateCondition(' + i + ',\'value\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select department...</option>' +
        (allDepartments || []).map(function(d) {
          return '<option value="' + d.id + '"' + (cond.value === d.id ? " selected" : "") + '>' + escHtml(d.name) + '</option>';
        }).join("") + '</select>';
    case "priority_equals":
      return '<select onchange="arUpdateCondition(' + i + ',\'value\',this.value)" style="width:100%">' +
        ["low", "normal", "high"].map(function(p) {
          return '<option value="' + p + '"' + (cond.value === p ? " selected" : "") + '>' + p.charAt(0).toUpperCase() + p.slice(1) + '</option>';
        }).join("") + '</select>';
    case "channel_equals":
      return '<select onchange="arUpdateCondition(' + i + ',\'value\',this.value)" style="width:100%">' +
        ["website", "telegram", "api"].map(function(c) {
          return '<option value="' + c + '"' + (cond.value === c ? " selected" : "") + '>' + c.charAt(0).toUpperCase() + c.slice(1) + '</option>';
        }).join("") + '</select>';
    case "is_new_conversation":
      return '<select onchange="arUpdateCondition(' + i + ',\'value\',this.value===\'true\')" style="width:100%">' +
        '<option value="true"' + (cond.value !== false ? " selected" : "") + '>Yes</option>' +
        '<option value="false"' + (cond.value === false ? " selected" : "") + '>No</option>' +
      '</select>';
    case "time_of_day_between":
      return '<div style="display:flex;gap:6px;align-items:center">' +
        '<input type="time" value="' + escHtml(cond.start || "09:00") + '" onchange="arUpdateCondition(' + i + ',\'start\',this.value)">' +
        '<span style="font-size:12px;color:#64748b">to</span>' +
        '<input type="time" value="' + escHtml(cond.end || "17:00") + '" onchange="arUpdateCondition(' + i + ',\'end\',this.value)">' +
      '</div>';
    case "day_of_week_in":
      var days = cond.value || [];
      return '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
        WEEKDAY_LABELS.map(function(label, d) {
          return '<label style="display:flex;align-items:center;gap:3px;font-size:12px;cursor:pointer">' +
            '<input type="checkbox"' + (days.indexOf(d) !== -1 ? " checked" : "") + ' onchange="arToggleConditionDay(' + i + ',' + d + ',this.checked)">' + label + '</label>';
        }).join("") + '</div>';
    case "time_since_last_message_minutes":
      return '<div style="display:flex;gap:6px;align-items:center">' +
        '<select onchange="arUpdateCondition(' + i + ',\'op\',this.value)" style="width:auto">' +
          [">=", ">", "<=", "<", "=="].map(function(op) {
            return '<option value="' + op + '"' + ((cond.op || ">=") === op ? " selected" : "") + '>' + op + '</option>';
          }).join("") +
        '</select>' +
        '<input type="number" min="0" value="' + (cond.value === undefined ? 30 : cond.value) + '" oninput="arUpdateCondition(' + i + ',\'value\',parseFloat(this.value))" style="width:90px">' +
        '<span style="font-size:12px;color:#64748b">minutes</span>' +
      '</div>';
    default:
      return "";
  }
}

function arSwitchToJson() {
  arEditState.conditionsJsonRaw = JSON.stringify({ op: arEditState.conditionsOp, rules: arEditState.conditions }, null, 2);
  arEditState.conditionsMode = "json";
  renderAutomationRuleModal();
}

function arSwitchToBuilder() {
  var raw = document.getElementById("ar-conditions-json").value;
  var parsed;
  try { parsed = JSON.parse(raw); } catch (e) { toast("Invalid JSON", "error"); return; }
  var rules = parsed.rules || [];
  if (rules.some(function(r) { return r && r.rules; })) {
    toast("This rule has nested condition groups and can't be edited with the simple builder", "error");
    return;
  }
  arEditState.conditionsOp = parsed.op || "and";
  arEditState.conditions = rules;
  arEditState.conditionsMode = "builder";
  renderAutomationRuleModal();
}

function arAddAction() {
  arEditState.actions.push({ type: "auto_reply", text: "" });
  document.getElementById("ar-actions-rows").innerHTML = arRenderActionRows();
}

function arRemoveAction(i) {
  arEditState.actions.splice(i, 1);
  document.getElementById("ar-actions-rows").innerHTML = arRenderActionRows();
}

function arSetActionType(i, type) {
  var defaults = {
    assign_agent: { type: type, agent_id: null },
    assign_team: { type: type, team_id: null, strategy: "round_robin", required_skill_ids: [] },
    assign_by_skill: { type: type, skill_tag_ids: [], department_id: null },
    set_department: { type: type, department_id: null },
    set_priority: { type: type, value: "normal" },
    add_tag: { type: type, tag_id: null },
    set_sla_policy: { type: type, policy_id: null },
    send_webhook: { type: type, webhook_id: null },
    auto_reply: { type: type, text: "" },
    send_campaign_email: { type: type, subject: "", body_text: "" },
    escalate: { type: type },
  };
  arEditState.actions[i] = defaults[type] || { type: type };
  document.getElementById("ar-actions-rows").innerHTML = arRenderActionRows();
}

function arUpdateAction(i, field, value) {
  arEditState.actions[i][field] = value;
}

function arToggleSkillTag(i, field, tagId, checked) {
  var action = arEditState.actions[i];
  var list = Array.isArray(action[field]) ? action[field].slice() : [];
  if (checked) {
    if (list.indexOf(tagId) === -1) list.push(tagId);
  } else {
    list = list.filter(function(id) { return id !== tagId; });
  }
  action[field] = list;
}

function arSkillTagCheckboxes(i, field, selected) {
  if (!(allTags || []).length) {
    return '<div style="font-size:11px;color:#94a3b8">No tags exist yet — create one on the Tags page to use as a skill.</div>';
  }
  return '<div style="display:flex;flex-wrap:wrap;gap:6px">' + allTags.map(function(t) {
    var checked = (selected || []).indexOf(t.id) !== -1;
    return '<label style="display:flex;align-items:center;gap:4px;font-size:12px;background:#fff;border:1px solid #e2e8f0;border-radius:6px;padding:3px 8px;cursor:pointer">' +
      '<input type="checkbox"' + (checked ? " checked" : "") + ' onchange="arToggleSkillTag(' + i + ',\'' + field + '\',' + t.id + ',this.checked)"> ' + escHtml(t.name) + '</label>';
  }).join("") + '</div>';
}

function arRenderActionRows() {
  if (!arEditState.actions.length) {
    return '<div style="color:#94a3b8;font-size:12px;margin-bottom:6px">No actions — this rule won\'t do anything when matched.</div>';
  }
  return arEditState.actions.map(function(action, i) {
    var typeOptions = AUTOMATION_ACTION_TYPES.map(function(t) {
      return '<option value="' + t.type + '"' + (action.type === t.type ? " selected" : "") + '>' + escHtml(t.label) + '</option>';
    }).join("");
    return '<div style="display:flex;gap:6px;align-items:flex-start;margin-bottom:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px">' +
      '<select onchange="arSetActionType(' + i + ',this.value)" style="width:170px;flex-shrink:0">' + typeOptions + '</select>' +
      '<div style="flex:1">' + arRenderActionFields(i, action) + '</div>' +
      '<button onclick="arRemoveAction(' + i + ')" style="background:none;border:none;color:#dc2626;cursor:pointer;font-size:14px;padding:4px">✕</button>' +
    '</div>';
  }).join("");
}

function arRenderActionFields(i, action) {
  switch (action.type) {
    case "assign_agent":
      return '<select onchange="arUpdateAction(' + i + ',\'agent_id\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select agent...</option>' +
        (allAgents || []).map(function(a) {
          return '<option value="' + a.id + '"' + (action.agent_id === a.id ? " selected" : "") + '>' + escHtml(a.display_name || a.username) + '</option>';
        }).join("") + '</select>';
    case "assign_team":
      return '<select onchange="arUpdateAction(' + i + ',\'team_id\',parseInt(this.value))" style="width:100%;margin-bottom:6px">' +
        '<option value="">Select team...</option>' +
        (allTeams || []).map(function(t) {
          return '<option value="' + t.id + '"' + (action.team_id === t.id ? " selected" : "") + '>' + escHtml(t.name) + '</option>';
        }).join("") + '</select>' +
        '<select onchange="arUpdateAction(' + i + ',\'strategy\',this.value)" style="width:100%;margin-bottom:6px">' +
          '<option value="round_robin"' + (action.strategy !== "least_loaded" ? " selected" : "") + '>Round-robin</option>' +
          '<option value="least_loaded"' + (action.strategy === "least_loaded" ? " selected" : "") + '>Least-loaded member</option>' +
        '</select>' +
        '<div style="font-size:11px;color:#94a3b8;margin-bottom:4px">Optional: only assign to a member with all of these skill tags</div>' +
        arSkillTagCheckboxes(i, "required_skill_ids", action.required_skill_ids);
    case "assign_by_skill":
      return '<div style="font-size:11px;color:#94a3b8;margin-bottom:4px">Required skill tags (assigns the least-loaded qualifying agent)</div>' +
        arSkillTagCheckboxes(i, "skill_tag_ids", action.skill_tag_ids) +
        '<select onchange="arUpdateAction(' + i + ',\'department_id\',this.value?parseInt(this.value):null)" style="width:100%;margin-top:6px">' +
          '<option value="">Any department</option>' +
          (allDepartments || []).map(function(d) {
            return '<option value="' + d.id + '"' + (action.department_id === d.id ? " selected" : "") + '>' + escHtml(d.name) + '</option>';
          }).join("") + '</select>';
    case "set_department":
      return '<select onchange="arUpdateAction(' + i + ',\'department_id\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select department...</option>' +
        (allDepartments || []).map(function(d) {
          return '<option value="' + d.id + '"' + (action.department_id === d.id ? " selected" : "") + '>' + escHtml(d.name) + '</option>';
        }).join("") + '</select>';
    case "set_priority":
      return '<select onchange="arUpdateAction(' + i + ',\'value\',this.value)" style="width:100%">' +
        ["low", "normal", "high"].map(function(p) {
          return '<option value="' + p + '"' + (action.value === p ? " selected" : "") + '>' + p.charAt(0).toUpperCase() + p.slice(1) + '</option>';
        }).join("") + '</select>';
    case "add_tag":
      return '<select onchange="arUpdateAction(' + i + ',\'tag_id\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select tag...</option>' +
        (allTags || []).map(function(t) {
          return '<option value="' + t.id + '"' + (action.tag_id === t.id ? " selected" : "") + '>' + escHtml(t.name) + '</option>';
        }).join("") + '</select>';
    case "set_sla_policy":
      return '<select onchange="arUpdateAction(' + i + ',\'policy_id\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select SLA policy...</option>' +
        (allSlaPolicies || []).map(function(p) {
          return '<option value="' + p.id + '"' + (action.policy_id === p.id ? " selected" : "") + '>' + escHtml(p.name) + '</option>';
        }).join("") + '</select>' +
        '<div style="font-size:11px;color:#94a3b8;margin-top:4px">Overrides the conversation\'s department/priority-matched SLA policy.</div>';
    case "send_webhook":
      return '<select onchange="arUpdateAction(' + i + ',\'webhook_id\',parseInt(this.value))" style="width:100%">' +
        '<option value="">Select webhook...</option>' +
        (arWebhooksCache || []).map(function(w) {
          return '<option value="' + w.id + '"' + (action.webhook_id === w.id ? " selected" : "") + '>' + escHtml(w.name) + '</option>';
        }).join("") + '</select>';
    case "auto_reply":
      return '<input value="' + escHtml(action.text) + '" placeholder="Reply text" oninput="arUpdateAction(' + i + ',\'text\',this.value)" style="width:100%">';
    case "send_campaign_email":
      return '<input value="' + escHtml(action.subject) + '" placeholder="Subject" oninput="arUpdateAction(' + i + ',\'subject\',this.value)" style="width:100%;margin-bottom:6px">' +
        '<textarea placeholder="Body text" oninput="arUpdateAction(' + i + ',\'body_text\',this.value)" style="width:100%;min-height:60px;font-family:inherit;font-size:13px;padding:7px 10px;border:1px solid #e2e8f0;border-radius:6px">' + escHtml(action.body_text) + '</textarea>' +
        '<div style="font-size:11px;color:#94a3b8;margin-top:4px">Only sends to the conversation\'s contact e-mail if it\'s opted in and verified.</div>';
    case "escalate":
      return '<span style="font-size:12px;color:#64748b">Sets this conversation\'s priority to High.</span>';
    default:
      return "";
  }
}

function saveAutomationRule() {
  var s = arEditState;
  var name = document.getElementById("ar-name").value.trim();
  if (!name) { toast("Rule name is required", "error"); return; }

  var conditionsJson;
  if (s.conditionsMode === "json") {
    var raw = document.getElementById("ar-conditions-json").value;
    try { JSON.parse(raw); } catch (e) { toast("Conditions JSON is invalid", "error"); return; }
    conditionsJson = raw;
  } else {
    conditionsJson = JSON.stringify({ op: s.conditionsOp, rules: s.conditions });
  }

  var body = {
    name: name,
    trigger: document.getElementById("ar-trigger").value,
    priority: parseInt(document.getElementById("ar-priority").value) || 0,
    stop_on_match: document.getElementById("ar-stop-on-match").checked,
    is_enabled: document.getElementById("ar-is-enabled").checked,
    conditions_json: conditionsJson,
    actions_json: JSON.stringify(s.actions),
  };

  var req = s.id ? api("PATCH", "/automation/rules/" + s.id, body) : api("POST", "/automation/rules", body);
  req.then(function() {
    toast(s.id ? "Rule updated" : "Rule created");
    closeModal("automation-rule-modal");
    loadAutomationRules();
  });
}

function openAutomationTestModal(id) {
  var rule = allAutomationRules.find(function(r) { return r.id === id; });
  if (!rule) return;
  document.getElementById("automation-test-modal-title").textContent = "Test: " + rule.name;
  document.getElementById("at-message").value = "";
  document.getElementById("at-priority").value = "normal";
  document.getElementById("at-channel").value = "website";
  document.getElementById("at-is-new").checked = false;
  document.getElementById("at-minutes").value = "";
  var deptSel = document.getElementById("at-dept");
  deptSel.innerHTML = '<option value="">Any department</option>' +
    (allDepartments || []).map(function(d) { return '<option value="' + d.id + '">' + escHtml(d.name) + '</option>'; }).join("");
  document.getElementById("at-result").innerHTML = "";
  document.getElementById("automation-test-modal").dataset.ruleId = id;
  document.getElementById("automation-test-modal").classList.add("open");
}

function runAutomationTest() {
  var id = parseInt(document.getElementById("automation-test-modal").dataset.ruleId);
  var body = {
    message_text: document.getElementById("at-message").value,
    department_id: parseInt(document.getElementById("at-dept").value) || null,
    priority: document.getElementById("at-priority").value,
    channel: document.getElementById("at-channel").value,
    is_new_conversation: document.getElementById("at-is-new").checked,
    minutes_since_last_message: document.getElementById("at-minutes").value === "" ? null : parseFloat(document.getElementById("at-minutes").value),
  };
  api("POST", "/automation/rules/" + id + "/test", body).then(function(res) {
    var el = document.getElementById("at-result");
    if (res.matched) {
      el.style.color = "#16a34a";
      el.textContent = "✅ Matched";
    } else {
      el.style.color = "#dc2626";
      el.textContent = "❌ Not matched";
    }
  });
}
