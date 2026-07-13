// Site-wide SEO & site-identity settings (server/routes/admin/seo.py).
// Per-article SEO fields (meta title/description/noindex) live in the KB
// article editor instead — see app.kb.js.

function loadSeoSettings() {
  api("GET", "/seo/settings").then(function(data) {
    document.getElementById("seo-site-description").value = data.seo_site_description || "";
    document.getElementById("seo-org-name").value = data.seo_org_name || "";
    document.getElementById("seo-og-image-url").value = data.seo_og_image_url || "";
    document.getElementById("seo-twitter-card").value = data.seo_twitter_card || "summary";
    document.getElementById("seo-google-verification").value = data.seo_google_verification || "";
    document.getElementById("seo-bing-verification").value = data.seo_bing_verification || "";
    document.getElementById("seo-analytics-code").value = data.seo_analytics_code || "";
    document.getElementById("seo-robots-txt").value = data.seo_robots_txt_custom || "";
    document.getElementById("seo-favicon-url").value = data.seo_favicon_url || "";
    document.getElementById("seo-apple-touch-icon-url").value = data.seo_apple_touch_icon_url || "";
    document.getElementById("seo-theme-color").value = data.seo_theme_color || "#6366f1";
    applySeoIdentityLockUI();
    updateSeoPreview();
  });
}

function applySeoIdentityLockUI() {
  // Site identity is always available — nothing to lock.
}

function updateSeoPreview() {
  var desc = document.getElementById("seo-site-description").value.trim() || "Browse help articles and find answers.";
  document.getElementById("seo-preview-desc").textContent = desc;
}

function saveSeoSettings() {
  var payload = {
    seo_site_description: document.getElementById("seo-site-description").value.trim(),
    seo_org_name: document.getElementById("seo-org-name").value.trim(),
    seo_og_image_url: document.getElementById("seo-og-image-url").value.trim(),
    seo_twitter_card: document.getElementById("seo-twitter-card").value,
    seo_google_verification: document.getElementById("seo-google-verification").value.trim(),
    seo_bing_verification: document.getElementById("seo-bing-verification").value.trim(),
    seo_analytics_code: document.getElementById("seo-analytics-code").value,
    seo_robots_txt_custom: document.getElementById("seo-robots-txt").value,
    seo_favicon_url: document.getElementById("seo-favicon-url").value.trim(),
    seo_apple_touch_icon_url: document.getElementById("seo-apple-touch-icon-url").value.trim(),
    seo_theme_color: document.getElementById("seo-theme-color").value,
  };
  api("PUT", "/seo/settings", payload).then(function() {
    toast("SEO settings saved");
  });
}
