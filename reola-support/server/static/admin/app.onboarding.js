// app.onboarding.js — First-login "getting started" checklist card shown on
// the Conversations dashboard's empty state (see app.conversations.js's
// renderNoConvDashboard). Backed by server/onboarding.py.

var _onboardingStatus = null;

function loadOnboardingStatus() {
  return api("GET", "/onboarding").then(function(data) {
    _onboardingStatus = data;
    return data;
  });
}

function renderOnboardingCard() {
  var s = _onboardingStatus;
  if (!s || s.dismissed || s.complete) return "";
  var pct = s.total ? Math.round(100 * s.done_count / s.total) : 0;
  var stepsHtml = s.steps.map(function(st) {
    return '<div class="onb-step' + (st.done ? ' done' : '') + '"' +
      (st.done ? '' : ' onclick="' + st.action + '"') + '>' +
      '<span class="onb-check">' + (st.done ? '✓' : '') + '</span>' +
      '<div class="onb-step-text">' +
        '<div class="onb-step-title">' + escHtml(st.title) + '</div>' +
        '<div class="onb-step-desc">' + escHtml(st.description) + '</div>' +
      '</div>' +
    '</div>';
  }).join("");
  return '<div class="onb-card" id="onboarding-card">' +
    '<div class="onb-card-header">' +
      '<div><div class="onb-card-title">Getting started</div><div class="onb-card-sub">' + s.done_count + ' of ' + s.total + ' done</div></div>' +
      '<button class="onb-dismiss" onclick="dismissOnboarding()" title="Dismiss">✕</button>' +
    '</div>' +
    '<div class="onb-progress"><div class="onb-progress-bar" style="width:' + pct + '%"></div></div>' +
    '<div class="onb-steps">' + stepsHtml + '</div>' +
  '</div>';
}

function dismissOnboarding() {
  api("POST", "/onboarding/dismiss").then(function() {
    _onboardingStatus = null;
    if (typeof renderNoConvDashboard === "function") renderNoConvDashboard();
  });
}
