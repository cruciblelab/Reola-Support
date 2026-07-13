// app.bots.js — Auto-reply bots: list/CRUD, multi-level flow editor, keyword rules.
// Extracted from index.html; all files share one global scope and load in order.

var currentBotId = null;
var currentBotRules = [];
var botOptionsList = []; // greeting options for the bot being created/edited
var allBots = [];

function loadBots() {
  api("GET", "/bots").then(function(bots) {
    allBots = bots;
    var list = document.getElementById("bots-list");
    if (!bots.length) {
      list.innerHTML = '<p style="font-size:13px;color:#94a3b8;padding:16px 0">No bots created yet.</p>';
      return;
    }
    list.innerHTML = bots.map(function(b) {
      var badges = "";
      if (b.is_default) badges += ' <span style="background:#dcfce7;color:#16a34a;font-size:11px;font-weight:600;padding:2px 7px;border-radius:10px">Default</span>';
      if (!b.is_enabled) badges += ' <span style="background:#fee2e2;color:#dc2626;font-size:11px;font-weight:600;padding:2px 7px;border-radius:10px">Disabled</span>';
      return '<div style="background:#fff;border:1px solid ' + (b.is_default ? '#22c55e' : '#e2e8f0') + ';border-radius:12px;padding:14px 16px;display:flex;align-items:center;gap:12px">' +
        '<div style="flex:1">' +
          '<div style="font-size:14px;font-weight:700;color:#1e293b">' + escHtml(b.name) + badges + '</div>' +
          '<div style="font-size:12px;color:#94a3b8;margin-top:3px">' + b.rule_count + ' rule(s) · threshold ' + (b.similarity_threshold != null ? b.similarity_threshold : "default") + ' · priority ' + b.priority + '</div>' +
        '</div>' +
        '<button class="btn-sm" onclick="openBotDetail(' + b.id + ')">Edit</button>' +
        (!b.is_default ? '<button class="btn-sm success" onclick="setBotDefault(' + b.id + ')">Make Default</button>' : '') +
        '<button class="btn-sm" onclick="setBotEnabled(' + b.id + ',' + !b.is_enabled + ')">' + (b.is_enabled ? "Disable" : "Enable") + '</button>' +
        '<button class="btn-sm danger" onclick="deleteBot(' + b.id + ')">Delete</button>' +
      '</div>';
    }).join("");
  });
  loadBotDefaultThreshold();
}

function loadBotDefaultThreshold() {
  api("GET", "/bot-settings").then(function(s) {
    document.getElementById("bot-default-threshold").value = s.default_threshold;
  });
}

function saveBotDefaultThreshold() {
  var value = parseInt(document.getElementById("bot-default-threshold").value, 10);
  if (isNaN(value)) return;
  api("PUT", "/bot-settings", { default_threshold: value }).then(function() {
    toast("Default threshold saved");
  });
}

function showCreateBotPanel() {
  document.getElementById("create-bot-panel").style.display = "";
  document.getElementById("nb-name").focus();
}

function saveNewBot() {
  var name = document.getElementById("nb-name").value.trim();
  if (!name) { document.getElementById("nb-name").focus(); return; }
  var greeting = document.getElementById("nb-greeting").value.trim();
  api("POST", "/bots", { name: name, greeting: greeting }).then(function(res) {
    document.getElementById("create-bot-panel").style.display = "none";
    document.getElementById("nb-name").value = "";
    document.getElementById("nb-greeting").value = "";
    loadBots();
    openBotDetail(res.id, res.name);
  });
}

function setBotDefault(id) {
  api("PATCH", "/bots/" + id, { is_default: true }).then(function() {
    toast("Default bot updated");
    loadBots();
    if (currentBotId === id) refreshBotDetailHeader();
  });
}

function setBotEnabled(id, enabled) {
  api("PATCH", "/bots/" + id, { is_enabled: enabled }).then(function() {
    toast(enabled ? "Bot enabled" : "Bot disabled");
    loadBots();
    if (currentBotId === id) refreshBotDetailHeader();
  });
}

function deleteBot(id) {
  if (!confirm("Are you sure you want to delete this bot?")) return;
  api("DELETE", "/bots/" + id).then(function() {
    toast("Bot deleted");
    if (currentBotId === id) backToBotsList();
    else loadBots();
  });
}

function openBotDetail(botId, botName) {
  currentBotId = botId;
  document.getElementById("bots-list-view").style.display = "none";
  document.getElementById("bots-detail-view").style.display = "";
  document.getElementById("bd-bot-name").textContent = botName || "…";
  document.getElementById("add-rule-panel").style.display = "none";
  api("GET", "/bots").then(function(bots) {
    allBots = bots;
    var b = bots.find(function(x) { return x.id === botId; });
    if (!b) return;
    document.getElementById("bd-greeting").value = b.greeting || "";
    document.getElementById("bd-threshold").value = b.similarity_threshold != null ? b.similarity_threshold : "";
    document.getElementById("bd-priority").value = b.priority;
    try { botOptionsList = JSON.parse(b.options_json || "[]"); } catch(e) { botOptionsList = []; }
    _loadDeptsThenRender();
    refreshBotDetailHeader();
  });
  loadBotRules();
}

function refreshBotDetailHeader() {
  var b = allBots.find(function(x) { return x.id === currentBotId; });
  if (!b) return;
  document.getElementById("bd-bot-name").textContent = b.name + (b.is_default ? " ✅" : "");
  var defBtn = document.getElementById("bd-default-btn");
  defBtn.textContent = b.is_default ? "Default Bot" : "Make Default";
  defBtn.disabled = b.is_default;
  defBtn.style.opacity = b.is_default ? "0.6" : "1";
  var enBtn = document.getElementById("bd-enabled-btn");
  enBtn.textContent = b.is_enabled ? "Disable" : "Enable";
}

function toggleBotDefault() {
  if (!currentBotId) return;
  setBotDefault(currentBotId);
}

function toggleBotEnabled() {
  if (!currentBotId) return;
  var b = allBots.find(function(x) { return x.id === currentBotId; });
  if (!b) return;
  setBotEnabled(currentBotId, !b.is_enabled);
}

function backToBotsList() {
  currentBotId = null;
  document.getElementById("bots-list-view").style.display = "";
  document.getElementById("bots-detail-view").style.display = "none";
  loadBots();
}

// ── Multi-level bot flow editor ───────────────────────────────────────────────
// Each option: { label, reply, department_id, children: [...] }
// "children" makes the button show a sub-menu instead of ending the flow.

function _renderOptNode(node, path) {
  // path: array of indices, e.g. [0, 1] means botOptionsList[0].children[1]
  var pathStr = JSON.stringify(path);
  var hasChildren = node.children && node.children.length;
  var indent = (path.length - 1) * 16;
  var deptOptions = '<option value="">No dept</option>' +
    (window._allDepts || []).map(function(d) {
      return '<option value="' + d.id + '"' + (node.department_id == d.id ? " selected" : "") + '>' + escHtml(d.name) + '</option>';
    }).join("");

  var childRows = hasChildren
    ? node.children.map(function(c, ci) { return _renderOptNode(c, path.concat(ci)); }).join("")
    : "";

  var ag = node.agreement || {};
  var agBlock = '<label style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:#7c3aed;margin-top:2px;cursor:pointer">' +
    '<input type="checkbox" ' + (ag.enabled ? "checked" : "") + ' onchange="_toggleBotAgreement(' + pathStr + ',this.checked)"> ' +
    '📜 Requires legal agreement (Legal Consent Button feature)' +
  '</label>';
  if (ag.enabled) {
    var mode = ag.mode || "static_page";
    agBlock += '<div style="border:1px solid #ddd6fe;background:#f5f3ff;border-radius:6px;padding:8px;margin-top:4px;display:flex;flex-direction:column;gap:6px">' +
      '<div style="display:flex;gap:12px;font-size:12px">' +
        '<label style="display:flex;align-items:center;gap:4px;cursor:pointer"><input type="radio" name="agmode' + pathStr + '" ' + (mode === "static_page" ? "checked" : "") + ' onchange="_setBotAgreementField(' + pathStr + ',\'mode\',\'static_page\')"> Static Page</label>' +
        '<label style="display:flex;align-items:center;gap:4px;cursor:pointer"><input type="radio" name="agmode' + pathStr + '" ' + (mode === "custom_text" ? "checked" : "") + ' onchange="_setBotAgreementField(' + pathStr + ',\'mode\',\'custom_text\')"> Custom Text</label>' +
      '</div>' +
      (mode === "static_page"
        ? '<input type="text" value="' + escHtml(ag.static_page_slug || "") + '" placeholder="Static page slug (e.g. terms-of-service)" ' +
          'oninput="_setBotAgreementField(' + pathStr + ',\'static_page_slug\',this.value)" ' +
          'style="padding:6px 9px;border:1px solid #ddd6fe;border-radius:6px;font-size:12.5px;outline:none;width:100%">'
        : '<textarea placeholder="Agreement text shown in the popup" ' +
          'oninput="_setBotAgreementField(' + pathStr + ',\'custom_text\',this.value)" ' +
          'style="padding:6px 9px;border:1px solid #ddd6fe;border-radius:6px;font-size:12.5px;outline:none;width:100%;min-height:60px;resize:vertical">' + escHtml(ag.custom_text || "") + '</textarea>') +
      '<label style="display:flex;align-items:center;gap:6px;font-size:12px;color:#4c1d95;cursor:pointer">' +
        '<input type="checkbox" ' + (ag.require_acceptance !== false ? "checked" : "") + ' onchange="_setBotAgreementField(' + pathStr + ',\'require_acceptance\',this.checked)"> ' +
        'Block continuing until accepted' +
      '</label>' +
    '</div>';
  }

  return '<div style="margin-left:' + indent + 'px;margin-bottom:6px">' +
    '<div style="display:flex;gap:6px;align-items:center;background:' + (path.length > 1 ? "#f8fafc" : "#fff") + ';border:1px solid #e2e8f0;border-radius:8px;padding:8px">' +
      '<div style="flex:1;display:flex;flex-direction:column;gap:4px">' +
        '<input type="text" value="' + escHtml(node.label) + '" placeholder="Button label" ' +
          'oninput="_setBotNodeField(' + pathStr + ',\'label\',this.value)" ' +
          'style="padding:6px 9px;border:1px solid #e2e8f0;border-radius:6px;font-size:13px;outline:none;width:100%">' +
        '<input type="text" value="' + escHtml(node.reply || "") + '" placeholder="Bot reply (optional if has sub-options)" ' +
          'oninput="_setBotNodeField(' + pathStr + ',\'reply\',this.value)" ' +
          'style="padding:6px 9px;border:1px solid #e2e8f0;border-radius:6px;font-size:13px;outline:none;width:100%;color:#64748b">' +
        '<select onchange="_setBotNodeField(' + pathStr + ',\'department_id\',this.value?parseInt(this.value):null)" ' +
          'style="padding:5px 8px;border:1px solid #e2e8f0;border-radius:6px;font-size:12px;outline:none">' + deptOptions + '</select>' +
        agBlock +
      '</div>' +
      '<div style="display:flex;flex-direction:column;gap:4px;flex-shrink:0">' +
        '<button title="Add sub-option" onclick="_addBotChild(' + pathStr + ')" ' +
          'style="padding:4px 8px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:6px;font-size:11px;font-weight:600;color:#2563eb;cursor:pointer;white-space:nowrap">+ Sub</button>' +
        '<button title="Delete" onclick="_deleteBotNode(' + pathStr + ')" ' +
          'style="padding:4px 8px;background:none;border:1px solid #fca5a5;border-radius:6px;font-size:11px;color:#dc2626;cursor:pointer">✕ Del</button>' +
      '</div>' +
    '</div>' +
    childRows +
  '</div>';
}

function _toggleBotAgreement(path, enabled) {
  var node = _getNodeAt(path);
  if (!node.agreement) node.agreement = { mode: "static_page", require_acceptance: true };
  node.agreement.enabled = enabled;
  renderBotOptions();
}

function _setBotAgreementField(path, field, value) {
  var node = _getNodeAt(path);
  if (!node.agreement) node.agreement = {};
  node.agreement[field] = value;
  renderBotOptions();
}

function _getNodeAt(path) {
  var node = { children: botOptionsList };
  for (var i = 0; i < path.length; i++) {
    node = node.children[path[i]];
  }
  return node;
}

function _setBotNodeField(path, field, value) {
  _getNodeAt(path)[field] = value;
}

function _addBotChild(path) {
  var node = _getNodeAt(path);
  if (!node.children) node.children = [];
  node.children.push({ label: "", reply: "", children: [] });
  renderBotOptions();
}

function _deleteBotNode(path) {
  var parentPath = path.slice(0, -1);
  var idx = path[path.length - 1];
  if (!parentPath.length) {
    botOptionsList.splice(idx, 1);
  } else {
    var parent = _getNodeAt(parentPath);
    parent.children.splice(idx, 1);
  }
  renderBotOptions();
}

function _loadDeptsThenRender() {
  if (window._allDepts) { renderBotOptions(); return; }
  api("GET", "/departments").then(function(depts) {
    window._allDepts = depts;
    renderBotOptions();
  });
}

function renderBotOptions() {
  var el = document.getElementById("bd-opts-list");
  if (!botOptionsList.length) {
    el.innerHTML = '<div style="font-size:12px;color:#94a3b8">No options yet. Add a top-level option to start the flow.</div>';
    return;
  }
  el.innerHTML = botOptionsList.map(function(o, i) { return _renderOptNode(o, [i]); }).join("");
}

function addBotOption() {
  botOptionsList.push({ label: "", reply: "", children: [] });
  _loadDeptsThenRender();
}

function saveBotDetails() {
  if (!currentBotId) return;
  var greeting = document.getElementById("bd-greeting").value.trim();
  var thresholdRaw = document.getElementById("bd-threshold").value.trim();
  var priority = parseInt(document.getElementById("bd-priority").value, 10) || 0;

  function cleanNode(o) {
    var n = { label: (o.label || "").trim(), reply: (o.reply || "").trim() };
    if (o.department_id) n.department_id = o.department_id;
    if (o.agreement && o.agreement.enabled) {
      var ag = { enabled: true, mode: o.agreement.mode === "custom_text" ? "custom_text" : "static_page",
                 require_acceptance: o.agreement.require_acceptance !== false };
      if (ag.mode === "static_page") ag.static_page_slug = (o.agreement.static_page_slug || "").trim();
      else ag.custom_text = (o.agreement.custom_text || "").trim();
      n.agreement = ag;
    }
    if (o.children && o.children.length) {
      n.children = o.children.filter(function(c){ return c.label && c.label.trim(); }).map(cleanNode);
    }
    return n;
  }
  var validOpts = botOptionsList.filter(function(o) { return o.label && o.label.trim(); }).map(cleanNode);
  var payload = {
    greeting: greeting,
    options_json: JSON.stringify(validOpts),
    similarity_threshold: thresholdRaw === "" ? null : parseInt(thresholdRaw, 10),
    priority: priority,
  };
  api("PATCH", "/bots/" + currentBotId, payload).then(function() {
    toast("Bot saved");
    loadBots();
  });
}

function loadBotRules() {
  if (!currentBotId) return;
  api("GET", "/bots/" + currentBotId + "/rules").then(function(rules) {
    currentBotRules = rules;
    renderRulesList(rules);
  });
}

function populateRuleDeptSelect(selectedId) {
  var sel = document.getElementById("br-department");
  sel.innerHTML = '<option value="">No department</option>' +
    allDepartments.map(function(d) {
      return '<option value="' + d.id + '">' + escHtml(d.icon + " " + d.name) + '</option>';
    }).join("");
  sel.value = selectedId || "";
}

function renderRulesList(rules) {
  var list = document.getElementById("rules-list");
  var empty = document.getElementById("rules-empty");
  if (!rules.length) {
    list.innerHTML = "";
    empty.style.display = "";
    return;
  }
  empty.style.display = "none";
  list.innerHTML = rules.map(function(r) {
    var triggers = [];
    try { triggers = JSON.parse(r.triggers_json || "[]"); } catch (e) {}
    var dept = allDepartments.find(function(d) { return d.id === r.department_id; });
    return '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:9px;padding:10px 14px;display:flex;align-items:center;gap:10px">' +
      '<div style="flex:1">' +
        '<div style="font-size:13px;font-weight:600;color:#1e293b">' + triggers.map(function(t) { return escHtml(t); }).join(", ") + (!r.is_enabled ? ' <span style="color:#dc2626;font-size:11px">(disabled)</span>' : "") + '</div>' +
        '<div style="font-size:11px;color:#94a3b8;margin-top:2px">' + escHtml(r.reply.slice(0, 80)) + (dept ? " · " + escHtml(dept.icon + " " + dept.name) : "") + '</div>' +
      '</div>' +
      '<button class="btn-sm" onclick="editRuleInline(' + r.id + ')">Edit</button>' +
      '<button class="btn-sm danger" onclick="deleteRule(' + r.id + ')">Delete</button>' +
    '</div>';
  }).join("");
}

function showAddRulePanel() {
  document.getElementById("br-triggers").value = "";
  document.getElementById("br-reply").value = "";
  document.getElementById("br-enabled").checked = true;
  populateRuleDeptSelect();
  var panel = document.getElementById("add-rule-panel");
  panel.style.display = "";
  var saveBtn = panel.querySelector(".form-submit");
  saveBtn.textContent = "Add";
  saveBtn.onclick = saveRule;
  document.getElementById("br-triggers").focus();
}

function saveRule() {
  var triggers = document.getElementById("br-triggers").value.split("\n").map(function(s) { return s.trim(); }).filter(Boolean);
  if (!triggers.length) { document.getElementById("br-triggers").focus(); return; }
  var reply = document.getElementById("br-reply").value.trim();
  if (!reply) { document.getElementById("br-reply").focus(); return; }
  var deptId = parseInt(document.getElementById("br-department").value, 10) || null;
  var payload = {
    triggers_json: JSON.stringify(triggers),
    reply: reply,
    department_id: deptId,
    is_enabled: document.getElementById("br-enabled").checked,
  };
  api("POST", "/bots/" + currentBotId + "/rules", payload).then(function() {
    toast("Rule added");
    document.getElementById("add-rule-panel").style.display = "none";
    loadBotRules();
  });
}

function editRuleInline(ruleId) {
  var r = currentBotRules.find(function(x) { return x.id === ruleId; });
  if (!r) return;
  var triggers = [];
  try { triggers = JSON.parse(r.triggers_json || "[]"); } catch (e) {}
  document.getElementById("br-triggers").value = triggers.join("\n");
  document.getElementById("br-reply").value = r.reply;
  document.getElementById("br-enabled").checked = r.is_enabled;
  populateRuleDeptSelect(r.department_id);
  var panel = document.getElementById("add-rule-panel");
  panel.style.display = "";
  var saveBtn = panel.querySelector(".form-submit");
  saveBtn.textContent = "Update";
  saveBtn.onclick = function() {
    var newTriggers = document.getElementById("br-triggers").value.split("\n").map(function(s) { return s.trim(); }).filter(Boolean);
    if (!newTriggers.length) return;
    var newReply = document.getElementById("br-reply").value.trim();
    if (!newReply) return;
    var deptId = parseInt(document.getElementById("br-department").value, 10) || null;
    api("PATCH", "/bots/" + currentBotId + "/rules/" + ruleId, {
      triggers_json: JSON.stringify(newTriggers),
      reply: newReply,
      department_id: deptId,
      is_enabled: document.getElementById("br-enabled").checked,
    }).then(function() {
      toast("Rule updated");
      document.getElementById("add-rule-panel").style.display = "none";
      loadBotRules();
    });
  };
}

function deleteRule(ruleId) {
  if (!confirm("Are you sure you want to delete this rule?")) return;
  api("DELETE", "/bots/" + currentBotId + "/rules/" + ruleId).then(function() {
    toast("Rule deleted");
    loadBotRules();
  });
}
