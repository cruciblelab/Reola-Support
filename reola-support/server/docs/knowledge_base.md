Articles and static pages, organized into categories, published as a real crawlable website — not just a JSON feed the chat widget reads from.

## Articles, categories, and pages

Articles live inside categories; a category with no published articles simply doesn't show up to visitors — it's treated as a work in progress until you publish something into it. Static pages (Privacy Policy, Terms of Service, or a blank page you write yourself) are independent of the article/category structure and live at their own URL, for the kind of content that isn't really "help" content.

Article and page bodies use a deliberately small set of formatting: headings, bold, italic, code, and plain text — no images, no raw links pasted as HTML. It keeps every article rendering identically everywhere it's shown, including inside the SEO audit.

## The public portal

Beyond the widget's own Articles tab, everything published here also renders as real server-side HTML at `/kb` — a proper website with its own sitemap, RSS feed, and robots.txt, not a single-page app that search engines struggle to index. Each article gets a breadcrumb, an automatically generated table of contents once it has enough headings, other-article mentions turned into links automatically, and a handful of related articles from the same category. It shows your own site's name, logo, and SEO settings — never anything about the product itself.

## Feedback

Visitors can mark an article helpful or not. A second vote from the same visitor updates their existing answer rather than adding a duplicate, so the tally always reflects one vote per visitor. How a "visitor" is recognized for this — and for the separate unique-view count — is configurable: either by IP, or by visitor identity when it's known (their pre-chat name/email), never by storing the raw IP or email itself.

## Analytics

The dashboard shows, per article: total raw views, deduplicated unique views, and helpful/not-helpful counts — enough to spot a popular-but-unhelpful article that needs a rewrite, separately from an article nobody's finding at all.

## Relation to SEO Tools

This is the actual content the separate SEO Tools feature grades and link-checks — the Knowledge Base doesn't need SEO Tools turned on to work, but SEO Tools has nothing to audit without it.
