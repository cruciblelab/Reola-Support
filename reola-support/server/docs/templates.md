A template restyles both the visitor-facing chat widget and this entire admin panel — layout, colors, and typography, not just a single accent color swapped in.

## Applying an official template

Pick a template from the catalog and click Apply. If it's a paid template, your unlock key is redeemed against the license server before any content is fetched, so a bad or already-used key fails clearly instead of leaving you with a template that looks locked. Once applied, the change reaches every open browser tab immediately — agents' admin panels and visitors' chat widgets alike.

Applying an official template always sets its source to "official," which is what lets the **Update available** badge work: it appears only when the version you have installed differs from what the catalog currently serves for that same template, so you're never notified about updates to a template you're not using.

## Reverting

**Revert to default** removes the installed template entirely — one click, back to the built-in look. Nothing about the removed template is preserved; if you want it back, reapply it from the catalog.

## Importing a 3rd-party template

You can also paste in your own CSS/JS, either as a `.zip` package (containing `widget.css`, `admin.css`, `widget.js`, `admin.js` — any subset) or by fetching CSS from a URL. Before importing you must explicitly acknowledge a warning: unlike official templates, imported code is not reviewed by anyone and any JavaScript it contains runs with full access to your admin session and your visitors' data, exactly like any other code in this product.

A few safety limits apply regardless of source:

- Package uploads are capped at 1MB; CSS at 200,000 characters; JS at 100,000 characters.
- Fetching CSS from a URL is CSS-only by construction — there is no way to inject JavaScript through the URL-fetch path, only through an uploaded package.
- A URL fetch is capped at 200KB and protected against being pointed at your own internal network.

Imported templates are always marked "3rd-party" in the UI and can never appear as "official" — that distinction is what lets you tell trusted and untrusted templates apart at a glance.
