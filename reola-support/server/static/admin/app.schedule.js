// app.schedule.js — Per-agent work schedule (weekly hours, timezone).
// Extracted from index.html; all files share one global scope and load in order.

var DAYS = [
  {key:"mon",label:"Monday"},
  {key:"tue",label:"Tuesday"},
  {key:"wed",label:"Wednesday"},
  {key:"thu",label:"Thursday"},
  {key:"fri",label:"Friday"},
  {key:"sat",label:"Saturday"},
  {key:"sun",label:"Sunday"},
];

function loadScheduleAgents() {
  api("GET", "/agents").then(function(data) {
    allAgents = Array.isArray(data) ? data : [];
    var sel = document.getElementById("sched-agent-select");
    sel.innerHTML = '<option value="">Select an agent...</option>' +
      allAgents.map(function(a) {
        return '<option value="' + a.id + '">' + escHtml(a.display_name || a.username) + '</option>';
      }).join("");
  });
}

function loadSchedule() {
  var agentId = document.getElementById("sched-agent-select").value;
  if (!agentId) { document.getElementById("sched-form").style.display="none"; return; }
  api("GET", "/schedule/" + agentId).then(function(data) {
    document.getElementById("sched-form").style.display = "block";
    document.getElementById("sched-tz").value = data.timezone || "Europe/Istanbul";
    var sched = {};
    try { sched = JSON.parse(data.schedule_json || "{}"); } catch(e) {}
    scheduleData = sched;
    renderDayRows(sched);
  });
}

function renderDayRows(sched) {
  var container = document.getElementById("day-rows");
  container.innerHTML = DAYS.map(function(d) {
    var day = sched[d.key] || { active: false, start: "09:00", end: "18:00" };
    return '<div class="day-row">' +
      '<div class="day-name">' + d.label + '</div>' +
      '<label class="day-toggle">' +
      '<input type="checkbox" data-day="' + d.key + '"' + (day.active ? " checked" : "") + ' onchange="updateScheduleDay(\'' + d.key + '\')">' +
      '<span class="day-toggle-slider"></span>' +
      '</label>' +
      '<input type="time" class="time-input" data-day-start="' + d.key + '" value="' + (day.start||"09:00") + '" onchange="updateScheduleDay(\'' + d.key + '\')">' +
      '<span style="font-size:12px;color:#94a3b8">—</span>' +
      '<input type="time" class="time-input" data-day-end="' + d.key + '" value="' + (day.end||"18:00") + '" onchange="updateScheduleDay(\'' + d.key + '\')">' +
      '</div>';
  }).join("");
}

function updateScheduleDay(dayKey) {
  var cb = document.querySelector('[data-day="' + dayKey + '"]');
  var start = document.querySelector('[data-day-start="' + dayKey + '"]');
  var end = document.querySelector('[data-day-end="' + dayKey + '"]');
  if (!scheduleData[dayKey]) scheduleData[dayKey] = {};
  scheduleData[dayKey].active = cb ? cb.checked : false;
  scheduleData[dayKey].start = start ? start.value : "09:00";
  scheduleData[dayKey].end = end ? end.value : "18:00";
}

function saveSchedule() {
  var agentId = document.getElementById("sched-agent-select").value;
  if (!agentId) return;
  var tz = document.getElementById("sched-tz").value.trim() || "Europe/Istanbul";
  api("PUT", "/schedule/" + agentId, {
    schedule_json: JSON.stringify(scheduleData),
    timezone: tz,
  }).then(function() { toast("Work schedule saved"); });
}
