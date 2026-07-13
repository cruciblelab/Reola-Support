A language pack adds a new language to the widget and admin panel without replacing anything already built in.

## How overlaying works

The two built-in languages (English and Turkish) always work, with or without any pack installed. Installing a pack for a third language layers its translated strings **on top of** the built-in ones — anywhere the pack hasn't translated a particular string, the interface falls back to the built-in text instead of showing something blank or broken. A pack is never a complete replacement; it's an addition.

Only one language pack can be installed at a time. Applying a new one replaces whichever was installed before.

## Applying, importing, and reverting

Official packs work the same way official templates do: paid packs redeem their unlock key against the license server before the strings are fetched, and an **Update available** badge appears only when your installed pack's version differs from what the catalog currently serves.

You can also import a 3rd-party pack directly — paste a short language code (like `fr`) and a flat JSON object of translation strings. The JSON must be a simple flat key/value object with at least one entry; anything else is rejected before it's saved.

**Revert to default** removes the installed pack and falls back to whichever built-in language your site is set to use.
