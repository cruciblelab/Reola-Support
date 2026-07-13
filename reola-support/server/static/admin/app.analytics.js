// app.analytics.js — Analytics & Reporting: conversations-per-team, automation
// rule hit counts, contact growth, SLA compliance rollups.
// Reuses the .stat-card/.chart-section/.bar-chart/.ta-row CSS classes already
// defined for the Statistics page, so no new styling is needed.

var analyticsRange = 30;

function setAnalyticsRange(days) {
  analyticsRange = days;
  document.querySelectorAll("#analytics-range .range-btn").forEach(function(b) {
    b.classList.toggle("active", parseInt(b.dataset.days) === days);
  });
  loadAnalytics();
}

function loadAnalytics() {
  api("GET", "/analytics/overview?days=" + analyticsRange).then(function(s) {
    s = s || {};
    document.getElementById("an-title").textContent = "Analytics (" + (s.days || analyticsRange) + " days)";

    var sla = s.sla_compliance || {};
    document.getElementById("an-sla-rate").textContent =
      (sla.compliance_rate_pct === null || sla.compliance_rate_pct === undefined) ? "-" : sla.compliance_rate_pct + "%";
    document.getElementById("an-sla-sub").textContent = sla.applicable + " conversation(s) with an applicable SLA policy";
    document.getElementById("an-sla-breach").textContent = sla.any_breach || 0;
    document.getElementById("an-sla-breach-sub").textContent =
      (sla.first_response_breached || 0) + " first-response · " + (sla.resolution_breached || 0) + " resolution";
    document.getElementById("an-contacts").textContent = s.total_contacts || 0;

    // Contact growth — daily bar chart (same shape as the Statistics page's daily chart)
    var growth = s.contact_growth || [];
    var maxG = Math.max.apply(null, growth.map(function(d){ return d.count; }).concat([1]));
    document.getElementById("an-contact-growth-chart").innerHTML = growth.map(function(d) {
      var h = Math.max(4, Math.round((d.count / maxG) * 100));
      var label = d.date ? d.date.slice(5) : "";
      return '<div class="bar-wrap"><div class="bar" style="height:' + h + 'px" title="' + d.date + ': ' + d.count + '"></div>' +
        '<div class="bar-label">' + label + '</div></div>';
    }).join("") || '<p style="color:#94a3b8;font-size:13px">No new contacts in this period.</p>';

    // Conversations per team
    var perTeam = s.conversations_per_team || [];
    var maxT = perTeam.length ? perTeam[0].count : 1;
    document.getElementById("an-team-list").innerHTML = perTeam.length ? perTeam.map(function(t) {
      var pct = Math.round((t.count / maxT) * 100);
      return '<div class="ta-row"><span style="font-size:13px;font-weight:500;width:140px;flex-shrink:0">' + escHtml(t.team_name) + '</span>' +
        '<div class="ta-bar-wrap"><div class="ta-bar" style="width:' + pct + '%"></div></div>' +
        '<span style="font-size:12px;color:#64748b;margin-left:8px">' + t.count + '</span></div>';
    }).join("") : '<p style="color:#94a3b8;font-size:13px">No conversations in this period.</p>';

    // Automation rule hit counts (all-time match_count)
    var hits = s.automation_rule_hits || [];
    var maxH = hits.length ? Math.max.apply(null, hits.map(function(r){ return r.match_count; }).concat([1])) : 1;
    document.getElementById("an-rule-list").innerHTML = hits.length ? hits.map(function(r) {
      var pct = Math.round((r.match_count / maxH) * 100);
      return '<div class="ta-row"><span style="font-size:13px;font-weight:500;width:140px;flex-shrink:0">' +
        escHtml(r.rule_name) + (r.is_enabled ? '' : ' <span style="color:#94a3b8;font-size:11px">(disabled)</span>') + '</span>' +
        '<div class="ta-bar-wrap"><div class="ta-bar" style="width:' + pct + '%"></div></div>' +
        '<span style="font-size:12px;color:#64748b;margin-left:8px">' + r.match_count + '</span></div>';
    }).join("") : '<p style="color:#94a3b8;font-size:13px">No automation rules yet.</p>';
  });
}
