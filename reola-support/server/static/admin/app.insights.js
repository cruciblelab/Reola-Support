// app.insights.js — Dashboard stats, detailed analytics charts, CSV/XLSX export, data overview, live visitors.
// Extracted from index.html; all files share one global scope and load in order.

// ── Stats ─────────────────────────────────────────────────────────────────────
function loadStats() {
  api("GET", "/stats").then(function(s) {
    document.getElementById("stat-open").textContent = s.open + " open";
    document.getElementById("stat-assigned").textContent = s.assigned + " assigned";
    document.getElementById("stat-agents").textContent = s.agents_online + " agent(s)";
    document.getElementById("stat-visitors").textContent = s.visitors_online + " visitor(s)";
    if (document.getElementById("sc-closed")) {
      document.getElementById("sc-closed").textContent = (s.closed_today || 0) + " closed today";
    }
  });
}

// pct: % change vs previous period, or null/undefined if there's no
// previous-period baseline to compare against. invertGood=true means a
// negative change is the good direction (e.g. response time going down).
function renderTrend(elId, pct, invertGood) {
  var el = document.getElementById(elId);
  if (!el) return;
  if (pct === null || pct === undefined) { el.textContent = ""; return; }
  var good = invertGood ? pct < 0 : pct > 0;
  var arrow = pct > 0 ? "▲" : (pct < 0 ? "▼" : "▬");
  el.className = pct === 0 ? "" : (good ? "trend-up" : "trend-down");
  el.textContent = arrow + " " + Math.abs(pct) + "%";
}

var statsRange = 7;

function setStatsRange(days) {
  statsRange = days;
  document.querySelectorAll("#stats-range .range-btn").forEach(function(b) {
    b.classList.toggle("active", parseInt(b.dataset.days) === days);
  });
  loadDetailedStats();
}

function loadDetailedStats() {
  api("GET", "/stats/detailed?days=" + statsRange).then(function(s) {
    document.getElementById("sc-period").textContent = s.period_conversations || 0;
    document.getElementById("sc-total-sub").textContent = "total: " + (s.total_conversations || 0);
    document.getElementById("sc-resp").textContent = s.avg_response_minutes || 0;
    document.getElementById("sc-median-sub").textContent = "median: " + (s.median_response_minutes || 0) + " min";
    document.getElementById("sc-resolution").textContent = (s.resolution_rate || 0) + "%";
    document.getElementById("sc-rating").textContent = s.avg_rating || 0;
    document.getElementById("sc-rating-sub").textContent = "/ 5 · " + (s.rating_count || 0) + " votes";
    document.getElementById("sc-messages").textContent = s.total_messages || 0;
    var bd = s.busiest_day || {};
    document.getElementById("sc-busiest").textContent = bd.date ? bd.date.slice(5) : "-";
    document.getElementById("sc-busiest-sub").textContent = bd.count ? bd.count + " conversations" : "";
    document.getElementById("daily-title").textContent = "Daily Conversations (" + s.days + " days)";

    // Trend vs previous equal-length period. Lower is better for response
    // time, so its arrow direction is inverted relative to the others.
    var trend = s.trend || {};
    renderTrend("sc-period-trend", trend.period_conversations_change_pct, false);
    renderTrend("sc-resp-trend", trend.avg_response_change_pct, true);
    renderTrend("sc-resolution-trend", trend.resolution_rate_change_pct, false);
    renderTrend("sc-rating-trend", trend.avg_rating_change_pct, false);

    // Daily chart
    var daily = s.daily_conversations || [];
    var maxCount = Math.max.apply(null, daily.map(function(d){ return d.count; }).concat([1]));
    var chart = document.getElementById("daily-chart");
    chart.innerHTML = daily.map(function(d) {
      var h = Math.max(4, Math.round((d.count / maxCount) * 100));
      var label = d.date ? d.date.slice(5) : "";
      return '<div class="bar-wrap"><div class="bar" style="height:' + h + 'px" title="' + d.date + ': ' + d.count + '"></div>' +
        '<div class="bar-label">' + label + '</div></div>';
    }).join("");

    // Hourly chart
    var hourly = s.hourly_distribution || [];
    var maxH = Math.max.apply(null, hourly.map(function(h){ return h.count; }).concat([1]));
    document.getElementById("hourly-chart").innerHTML = hourly.map(function(h) {
      var ht = Math.max(2, Math.round((h.count / maxH) * 70));
      return '<div class="h-bar" style="height:' + ht + 'px" title="' + h.hour + ':00 — ' + h.count + ' conversations"></div>';
    }).join("");

    // Rating distribution
    var rd = s.rating_distribution || [];
    var maxRd = Math.max.apply(null, rd.map(function(r){ return r.count; }).concat([1]));
    document.getElementById("rating-dist-chart").innerHTML = rd.slice().reverse().map(function(r) {
      var pct = Math.round((r.count / maxRd) * 100);
      return '<div class="rating-row"><span class="rr-label">' + r.score + ' ⭐</span>' +
        '<div class="rr-bar-wrap"><div class="rr-bar" style="width:' + pct + '%"></div></div>' +
        '<span class="rr-count">' + r.count + '</span></div>';
    }).join("") || '<p style="color:#94a3b8;font-size:13px">No ratings yet.</p>';

    // Status breakdown
    var sb = s.status_breakdown || {open:0, assigned:0, closed:0};
    var sbTotal = (sb.open + sb.assigned + sb.closed) || 1;
    var statusRows = [
      {label: "🟢 Open", count: sb.open, color: "#22c55e"},
      {label: "🔵 Assigned", count: sb.assigned, color: "#3b82f6"},
      {label: "⚪ Closed", count: sb.closed, color: "#94a3b8"},
    ];
    document.getElementById("status-chart").innerHTML = statusRows.map(function(r) {
      var pct = Math.round((r.count / sbTotal) * 100);
      return '<div class="rating-row"><span class="rr-label" style="width:90px">' + r.label + '</span>' +
        '<div class="rr-bar-wrap"><div class="rr-bar" style="width:' + pct + '%;background:' + r.color + '"></div></div>' +
        '<span class="rr-count">' + r.count + '</span></div>';
    }).join("");

    // Top agents
    var ta = s.top_agents || [];
    var maxA = ta.length ? ta[0].count : 1;
    document.getElementById("top-agents-list").innerHTML = ta.length ? ta.map(function(a) {
      var pct = Math.round((a.count / maxA) * 100);
      var meta = [];
      if (a.avg_response_minutes !== null && a.avg_response_minutes !== undefined) meta.push(a.avg_response_minutes + "m resp");
      if (a.avg_rating !== null && a.avg_rating !== undefined) meta.push(a.avg_rating + "★");
      return '<div class="ta-row"><span style="font-size:13px;font-weight:500;width:140px;flex-shrink:0">' + escHtml(a.agent_name) + '</span>' +
        '<div class="ta-bar-wrap"><div class="ta-bar" style="width:' + pct + '%"></div></div>' +
        '<span style="font-size:12px;color:#64748b;margin-left:8px">' + a.count + '</span>' +
        (meta.length ? '<span class="ta-meta">' + escHtml(meta.join(" · ")) + '</span>' : '') + '</div>';
    }).join("") : '<p style="color:#94a3b8;font-size:13px">No data yet.</p>';

    // Department breakdown
    var db = s.department_breakdown || [];
    var maxD = db.length ? db[0].count : 1;
    document.getElementById("dept-breakdown-list").innerHTML = db.length ? db.map(function(d) {
      var pct = Math.round((d.count / maxD) * 100);
      return '<div class="ta-row"><span style="font-size:13px;font-weight:500;width:140px;flex-shrink:0">' + escHtml(d.icon + " " + d.name) + '</span>' +
        '<div class="ta-bar-wrap"><div class="ta-bar" style="width:' + pct + '%;background:' + escHtml(d.color) + '"></div></div>' +
        '<span style="font-size:12px;color:#64748b;margin-left:8px">' + d.count + '</span></div>';
    }).join("") : '<p style="color:#94a3b8;font-size:13px">No department assignments.</p>';
  });
}

function exportAllConvs(days) {
  fetch("/api/admin/conversations/export?days=" + days, {
    headers: { "Authorization": "Bearer " + TOKEN }
  }).then(function(r) { return r.blob(); }).then(function(blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "conversations_" + days + "days.csv";
    a.click();
    URL.revokeObjectURL(url);
  });
}

function exportAllXlsx(days) {
  fetch("/api/admin/conversations/export-xlsx?days=" + days, {
    headers: { "Authorization": "Bearer " + TOKEN }
  }).then(function(r) {
    if (!r.ok) { toast("openpyxl is not installed on the server. Use CSV instead.", "error"); return null; }
    return r.blob();
  }).then(function(blob) {
    if (!blob) return;
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "conversations_" + days + "days.xlsx";
    a.click();
    URL.revokeObjectURL(url);
  });
}

// ── Data overview ─────────────────────────────────────────────────────────────
var DATA_OVERVIEW_LABELS = {
  distinct_visitors: "👤 Visitors",
  conversations: "💬 Conversations",
  messages: "✉️ Messages",
  notes: "📝 Notes",
  ratings: "⭐ Ratings",
  visitor_fields: "🏷️ Custom Fields",
  visitor_page_views: "🧭 Page Views",
  offline_messages: "📭 Offline Messages",
  form_submissions: "📋 Form Submissions",
  deleted_visitor_archives: "🗄️ Archived Deletions",
  agents: "🧑‍💼 Agents",
  departments: "🏢 Departments",
  canned_responses: "💡 Canned Responses",
  tags: "🏷️ Tags",
  work_schedules: "🕐 Work Schedules",
  forms: "📋 Forms",
  form_fields: "📋 Form Fields",
  kb_categories: "📚 KB Categories",
  kb_articles: "📚 KB Articles",
  bots: "🤖 Bots",
  bot_rules: "🤖 Bot Rules",
  webhooks: "🔗 Webhooks",
  settings: "⚙️ Settings",
  blacklisted_ips: "🚫 Blocklist Entries",
  ban_appeals: "⚖️ Ban Appeals",
  audit_logs: "📋 Audit Log Entries",
  cookie_categories: "🍪 Cookie Categories",
  cookie_definitions: "🍪 Cookie Definitions",
  cookie_consent_logs: "🍪 Cookie Consent Logs",
};

function loadDataOverview() {
  var box = document.getElementById("data-overview-grid");
  if (!box) return;
  box.innerHTML = '<p style="font-size:12px;color:#94a3b8">Loading…</p>';
  api("GET", "/data/overview").then(function(data) {
    data = data || {};
    box.innerHTML = Object.keys(DATA_OVERVIEW_LABELS).map(function(key) {
      var val = data[key];
      return '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px">' +
        '<div style="font-size:11px;color:#94a3b8;margin-bottom:4px">' + DATA_OVERVIEW_LABELS[key] + '</div>' +
        '<div style="font-size:20px;font-weight:700;color:#1e293b">' + (val === undefined ? "-" : val) + '</div></div>';
    }).join("");
  }).catch(function() { box.innerHTML = '<p style="font-size:12px;color:#dc2626">Failed to load overview.</p>'; });
}

// ── Live Visitors ─────────────────────────────────────────────────────────────
function loadLiveVisitors() {
  api("GET", "/live-visitors").then(function(data) {
    var list = Array.isArray(data) ? data : [];
    document.getElementById("visitors-tbody").innerHTML = list.map(function(v) {
      var loc = [v.city, v.country].filter(Boolean).join(", ") || "-";
      return '<tr>' +
        '<td><strong>' + escHtml(v.visitor_name) + '</strong><br><small style="color:#94a3b8;font-size:10px">' + escHtml(v.visitor_id) + '</small></td>' +
        '<td style="max-width:200px;word-break:break-all"><a href="' + escHtml(v.current_url) + '" target="_blank" style="color:#2563eb;font-size:12px">' + escHtml(v.current_title || v.current_url || "-") + '</a></td>' +
        '<td style="font-size:12px;color:#64748b">' + escHtml(loc) + '</td>' +
        '<td><span style="color:' + (v.status==="open"?"#f59e0b":v.status==="assigned"?"#22c55e":"#94a3b8") + '">' + escHtml(v.status) + '</span></td>' +
        '<td>' + (v.conversation_id ? '<button class="btn-sm primary" onclick="openConvFromVisitors(' + v.conversation_id + ')">Open</button>' : '-') + '</td>' +
        '</tr>';
    }).join("") || '<tr><td colspan="5" style="text-align:center;color:#94a3b8;padding:20px">No active visitors right now.</td></tr>';

    renderVisitorsByCountry(list);
  });
}

// Grouped magnitude bar-list (same .ta-row/.ta-bar shape as the Analytics
// page's "conversations per team" / "automation rule hits" panels) — one
// series (visitor count), so a single hue and direct labels, no legend.
function renderVisitorsByCountry(list) {
  var el = document.getElementById("visitors-by-country");
  if (!el) return;
  var counts = {};
  list.forEach(function(v) {
    var key = v.country || "Unknown";
    counts[key] = (counts[key] || 0) + 1;
  });
  var rows = Object.keys(counts).map(function(k) { return { country: k, count: counts[k] }; })
    .sort(function(a, b) { return b.count - a.count; });
  if (!rows.length) {
    el.innerHTML = '<p style="color:#94a3b8;font-size:13px">No active visitors right now.</p>';
    return;
  }
  var max = rows[0].count;
  el.innerHTML = rows.map(function(r) {
    var pct = Math.round((r.count / max) * 100);
    return '<div class="ta-row"><span style="font-size:13px;font-weight:500;width:140px;flex-shrink:0">' + escHtml(r.country) + '</span>' +
      '<div class="ta-bar-wrap"><div class="ta-bar" style="width:' + pct + '%"></div></div>' +
      '<span style="font-size:12px;color:#64748b;margin-left:8px">' + r.count + '</span></div>';
  }).join("");
}

function openConvFromVisitors(convId) {
  showPage("convs");
  setTimeout(function() { openConv(convId); }, 200);
}
