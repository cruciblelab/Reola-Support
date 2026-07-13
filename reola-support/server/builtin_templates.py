"""The 11 stock widget templates that ship built into the product.

This used to be marketplace content fetched over HTTP from
reola_license_server (see server/template_manager.py's git history) --
now it's just local data. Ported byte-for-byte from that service's
seed_templates.py (including the _skin(...) helper that built each
widget_css string), so every generated CSS string here is identical to
what the old marketplace catalog used to serve.

Classic is the zero-diff baseline: empty widget_css/admin_css, so applying
it is equivalent to clearing any template override and falling back to the
product's own built-in look (including the existing .st-bubble-pop
notification styling — see widget.js — which this intentionally leaves
untouched).

Everything else here is genuinely distinct CSS, not a recolor: each entry
reaches for a different *structural* device — real backdrop-filter glass
for Midnight, clip-path panel cuts for Neon Cyber, asymmetric blob radii
for Forest/Bubblegum, stacked-paper offset shadows for Soft Sand, a
double-ring frame for Royal Plum, a letterhead bar for Corporate Navy, a
hairline/no-shadow editorial look for Modern Beyaz — so templates read as
different *shapes*, not just different paint on the same card. A handful
target inline-styled elements (the launcher/header/send-button backgrounds
are set via JS using the admin's flat widget_color — see widget.js's
applyColor()), so those declarations use !important: per the CSS cascade,
an !important rule in an author stylesheet outranks a non-important inline
style, regardless of when the inline style was last written.
"""
from __future__ import annotations

_FONT_SYSTEM = "-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
_FONT_SERIF = "Georgia, 'Times New Roman', serif"
_FONT_MONO = "'SF Mono', 'Cascadia Code', Consolas, monospace"


def _skin(*, header_bg, accent_bg, window_bg="#fff", window_radius="16px",
          window_shadow="0 10px 30px rgba(15,23,42,.14), 0 2px 6px rgba(15,23,42,.08)",
          header_color="#fff",
          agent_bubble_bg="#f1f5f9", agent_bubble_color="#1e293b",
          visitor_bubble_color="#fff", bubble_radius="14px", font=_FONT_SYSTEM,
          scrollbar="#e2e8f0", pop_bg="#fff", pop_color="#1e293b",
          pop_shadow="0 8px 28px rgba(15,23,42,.14), 0 2px 6px rgba(15,23,42,.08)",
          pop_border="1px solid rgba(15,23,42,.06)", extra="") -> str:
    return f"""#st-wrapper * {{ font-family: {font}; }}
#st-window {{ background:{window_bg}; border-radius:{window_radius}; box-shadow:{window_shadow}; }}
#st-header {{ background:{header_bg} !important; color:{header_color}; }}
#st-header .st-avatar {{ background:rgba(255,255,255,.22); }}
#st-btn {{ background:{accent_bg} !important; }}
#st-send {{ background:{accent_bg} !important; }}
#st-rating-submit {{ background:{accent_bg} !important; }}
#st-start-btn {{ background:{accent_bg} !important; }}
#st-home-chat-btn, #st-home-save-btn {{ background:{accent_bg} !important; }}
.st-msg.visitor .st-bubble {{ background:{accent_bg} !important; color:{visitor_bubble_color}; }}
.st-msg.agent .st-bubble, .st-msg.bot .st-bubble {{ background:{agent_bubble_bg}; color:{agent_bubble_color}; }}
.st-msg .st-bubble {{ border-radius:{bubble_radius}; }}
#st-messages::-webkit-scrollbar-thumb {{ background:{scrollbar}; }}
.st-bubble-pop {{ background:{pop_bg}; color:{pop_color}; box-shadow:{pop_shadow}; border:{pop_border}; }}
{extra}""".strip() + "\n"


_TEMPLATES = [
    {
        "key": "classic",
        "name": "Classic",
        "description": "The original look — clean blue accent, soft rounded corners.",
        "category": "Default",
        "widget_css": "",
        "admin_css": "",
    },
    {
        "key": "modern-beyaz",
        "name": "Modern Beyaz",
        "description": "Refined white-on-white with one graphite accent and outlined buttons — quiet and editorial, not another generic SaaS gradient card.",
        "category": "Editorial",
        "widget_css": _skin(
            header_bg="#ffffff",
            accent_bg="#ffffff",
            window_bg="#ffffff",
            window_radius="14px",
            window_shadow="0 1px 2px rgba(15,23,42,.04)",
            header_color="#0f172a",
            agent_bubble_bg="#f8fafc",
            agent_bubble_color="#1e293b",
            visitor_bubble_color="#0f172a",
            bubble_radius="14px",
            scrollbar="#e2e8f0",
            pop_bg="#ffffff",
            pop_color="#0f172a",
            pop_shadow="0 1px 2px rgba(15,23,42,.04)",
            pop_border="1px solid #e7e9ee",
            extra=(
                "#st-window { border:1px solid #e7e9ee; }\n"
                "#st-header { border-bottom:1px solid #e7e9ee; }\n"
                "#st-header .st-avatar { background:#f1f3f6; color:#0f172a; }\n"
                "#st-header .st-status { text-transform:uppercase; letter-spacing:.08em; font-size:10px; }\n"
                "#st-header .st-close { color:#475569; }\n"
                "#st-header .st-close:hover { background:#f1f3f6; }\n"
                "#st-btn { border:1.5px solid #0f172a; box-shadow:0 1px 2px rgba(15,23,42,.06); }\n"
                "#st-btn svg path { fill:#0f172a !important; }\n"
                "#st-send { border:1.5px solid #0f172a; color:#0f172a; }\n"
                "#st-send:disabled { border-color:#cbd5e1; color:#cbd5e1; }\n"
                "#st-rating-submit, #st-start-btn, #st-home-chat-btn, #st-home-save-btn { border:1.5px solid #0f172a; color:#0f172a; }\n"
                ".st-msg.visitor .st-bubble { background:#f1f3f6 !important; border:1px solid #e7e9ee; border-bottom-right-radius:3px; }\n"
                ".st-msg.agent .st-bubble, .st-msg.bot .st-bubble { border-bottom-left-radius:3px; }\n"
                "#st-badge { background:#0f172a; }\n"
                "#st-input { border:1px solid #e7e9ee; }\n"
                "#st-input-area { border-top:1px solid #e7e9ee; }\n"
                "#st-rating-form { border-top:1px solid #e7e9ee; }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#0f172a; --st-admin-accent-dark:#000000; "
            "--st-admin-bg-active:#f1f3f6; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "midnight",
        "name": "Midnight",
        "description": "Dark glassmorphic chat window — translucent backdrop blur over a cool indigo glow.",
        "category": "Dark",
        "widget_css": _skin(
            header_bg="linear-gradient(135deg, #1e1b4b 0%, #0f172a 100%)",
            accent_bg="#6366f1",
            window_bg="rgba(15,23,42,.86)",
            window_shadow="0 20px 60px rgba(0,0,0,.55), 0 0 0 1px rgba(99,102,241,.15)",
            agent_bubble_bg="rgba(30,41,59,.7)",
            agent_bubble_color="#e2e8f0",
            scrollbar="#334155",
            pop_bg="rgba(30,41,59,.92)",
            pop_color="#e2e8f0",
            pop_shadow="0 10px 30px rgba(0,0,0,.5)",
            pop_border="1px solid rgba(99,102,241,.25)",
            extra=(
                "#st-window { backdrop-filter:blur(18px) saturate(140%); -webkit-backdrop-filter:blur(18px) saturate(140%); }\n"
                "#st-header { backdrop-filter:blur(6px); -webkit-backdrop-filter:blur(6px); border-bottom:1px solid rgba(99,102,241,.18); }\n"
                "#st-messages { background:transparent; }\n"
                "#st-input-area { background:rgba(15,23,42,.5); border-top:1px solid rgba(99,102,241,.15); backdrop-filter:blur(8px); }\n"
                "#st-input { background:rgba(30,41,59,.6); border:1px solid rgba(99,102,241,.25); color:#e2e8f0; }\n"
                ".st-msg.agent .st-bubble, .st-msg.bot .st-bubble { border:1px solid rgba(99,102,241,.14); }\n"
                "#st-typing { color:#64748b; }\n"
                "#st-rating-form { background:transparent; border-top:1px solid rgba(99,102,241,.18); }\n"
                "#st-rating-form p { color:#e2e8f0; }\n"
                ".st-bubble-pop { backdrop-filter:blur(10px); -webkit-backdrop-filter:blur(10px); }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#6366f1; --st-admin-accent-dark:#4338ca; "
            "--st-admin-bg-active:#eef2ff; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "sunrise-gradient",
        "name": "Sunrise Gradient",
        "description": "Warm orange-to-pink gradient header with a soft sun-glow flare — energetic without feeling generic.",
        "category": "Vibrant",
        "widget_css": _skin(
            header_bg="linear-gradient(120deg, #f97316 0%, #ec4899 100%)",
            accent_bg="linear-gradient(120deg, #f97316 0%, #ec4899 100%)",
            window_radius="22px",
            window_shadow="0 16px 48px rgba(236,72,153,.25)",
            agent_bubble_bg="#fff7ed",
            agent_bubble_color="#7c2d12",
            bubble_radius="18px",
            scrollbar="#fed7aa",
            pop_shadow="0 10px 30px rgba(236,72,153,.22)",
            pop_border="1px solid rgba(249,115,22,.15)",
            extra=(
                "#st-window { background:#fffaf5; }\n"
                "#st-badge { background:#dc2626; }\n"
                "#st-header { position:relative; overflow:hidden; }\n"
                "#st-header::before { content:''; position:absolute; top:-60%; right:-8%; width:130px; height:130px; "
                "background:radial-gradient(circle, rgba(255,255,255,.4), transparent 70%); border-radius:50%; pointer-events:none; }\n"
                "#st-header .st-avatar { background:rgba(255,255,255,.3); position:relative; z-index:1; }\n"
                "#st-header .st-title, #st-header .st-status, #st-header .st-close { position:relative; z-index:1; }\n"
                ".st-msg.visitor .st-bubble { background:linear-gradient(120deg,#f97316,#ec4899) !important; }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#f97316; --st-admin-accent-dark:#ea580c; "
            "--st-admin-bg-active:#fff7ed; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "minimal-mono",
        "name": "Minimal Mono",
        "description": "Flat black, white and grey with hard square corners and zero blur — pure brutalist restraint.",
        "category": "Minimal",
        "widget_css": _skin(
            header_bg="#111111",
            accent_bg="#111111",
            window_radius="0px",
            window_shadow="none",
            agent_bubble_bg="#f4f4f5",
            agent_bubble_color="#18181b",
            visitor_bubble_color="#fff",
            bubble_radius="0px",
            scrollbar="#d4d4d8",
            pop_shadow="none",
            pop_border="2px solid #111111",
            extra=(
                "#st-window { border:2px solid #111111; }\n"
                "#st-btn { border-radius:0; border:2px solid #111111; box-shadow:none; }\n"
                "#st-header .st-avatar { background:rgba(255,255,255,.15); border-radius:0; }\n"
                "#st-header .st-title { text-transform:uppercase; letter-spacing:.06em; font-size:13px; }\n"
                "#st-badge { background:#111111; border-radius:0; }\n"
                "#st-send { border-radius:0; }\n"
                "#st-input { border-radius:0; }\n"
                ".st-bubble-pop { border-radius:0; }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#111111; --st-admin-accent-dark:#000000; "
            "--st-admin-bg-active:#f4f4f5; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "bubblegum",
        "name": "Bubblegum",
        "description": "Playful pastel pink and purple with a blob-shaped window and a bouncier wiggle-and-pop animation.",
        "category": "Playful",
        "widget_css": _skin(
            header_bg="linear-gradient(120deg, #f0abfc 0%, #c084fc 100%)",
            accent_bg="#ec4899",
            window_shadow="0 16px 40px rgba(236,72,153,.22)",
            header_color="#581c87",
            agent_bubble_bg="#fae8ff",
            agent_bubble_color="#701a75",
            bubble_radius="20px",
            scrollbar="#f5d0fe",
            pop_shadow="0 10px 28px rgba(192,132,252,.3)",
            pop_border="1px solid rgba(236,72,153,.18)",
            extra=(
                "#st-window { background:#fdf4ff; border-radius:34px 14px 34px 14px; }\n"
                "#st-badge { background:#f43f5e; }\n"
                "#st-btn { border-radius:42% 58% 60% 40% / 50% 45% 55% 50%; }\n"
                "#st-btn:hover { animation:st-wiggle .5s ease; }\n"
                "@keyframes st-wiggle {\n"
                "  0%, 100% { transform:scale(1.1) rotate(0deg); }\n"
                "  25% { transform:scale(1.1) rotate(-8deg); }\n"
                "  75% { transform:scale(1.1) rotate(8deg); }\n"
                "}\n"
                ".st-bubble-pop { border-radius:20px 20px 6px 20px; }\n"
                "@keyframes st-pop {\n"
                "  0% { transform:scale(.3) translateY(24px); opacity:0; }\n"
                "  55% { transform:scale(1.1) translateY(-6px); opacity:1; }\n"
                "  75% { transform:scale(.95) translateY(2px); }\n"
                "  100% { transform:scale(1) translateY(0); opacity:1; }\n"
                "}"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#ec4899; --st-admin-accent-dark:#db2777; "
            "--st-admin-bg-active:#fae8ff; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "corporate-navy",
        "name": "Corporate Navy",
        "description": "Conservative navy and steel-blue with squared lines and a letterhead accent bar across the top.",
        "category": "Professional",
        "widget_css": _skin(
            header_bg="#0f2a4a",
            accent_bg="#1d4ed8",
            window_radius="6px",
            window_shadow="0 6px 28px rgba(15,42,74,.22)",
            font=_FONT_SYSTEM,
            agent_bubble_bg="#eff4fb",
            agent_bubble_color="#0f2a4a",
            bubble_radius="6px",
            scrollbar="#cbd5e1",
            pop_shadow="0 8px 24px rgba(15,42,74,.18)",
            pop_border="1px solid #dbe5f0",
            extra=(
                "#st-btn { border-radius:8px; }\n"
                "#st-window { border:1px solid #dbe5f0; position:relative; }\n"
                "#st-window::before { content:''; position:absolute; top:0; left:0; right:0; height:3px; "
                "background:linear-gradient(90deg,#1d4ed8,#0f2a4a); z-index:5; pointer-events:none; }\n"
                "#st-header .st-avatar { border-radius:6px; }\n"
                "#st-header .st-title { text-transform:uppercase; letter-spacing:.05em; font-size:13px; }\n"
                ".st-bubble-pop { border-radius:8px; }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#1d4ed8; --st-admin-accent-dark:#1e3a8a; "
            "--st-admin-bg-active:#eff4fb; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "forest",
        "name": "Forest",
        "description": "Deep, organic greens with an asymmetric leaf-shaped window and a subtle leaf watermark in the header.",
        "category": "Nature",
        "widget_css": _skin(
            header_bg="linear-gradient(135deg, #14532d 0%, #166534 100%)",
            accent_bg="#15803d",
            window_shadow="0 14px 36px rgba(20,83,45,.22)",
            agent_bubble_bg="#f0fdf4",
            agent_bubble_color="#14532d",
            bubble_radius="18px",
            scrollbar="#bbf7d0",
            pop_shadow="0 10px 26px rgba(20,83,45,.2)",
            pop_border="1px solid rgba(21,128,61,.15)",
            extra=(
                "#st-window { background:#f7fdf9; border-radius:30px 16px 30px 14px; }\n"
                "#st-header { position:relative; overflow:hidden; }\n"
                "#st-header::after { content:''; position:absolute; width:54px; height:54px; right:-16px; top:-16px; "
                "background:rgba(255,255,255,.14); border-radius:0% 50% 50% 50%; transform:rotate(45deg); pointer-events:none; }\n"
                "#st-header .st-avatar { background:rgba(255,255,255,.25); position:relative; z-index:1; }\n"
                "#st-header .st-title, #st-header .st-status, #st-header .st-close { position:relative; z-index:1; }\n"
                "#st-badge { background:#b45309; }\n"
                ".st-msg.agent .st-bubble, .st-msg.bot .st-bubble { border-top-left-radius:3px; }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#15803d; --st-admin-accent-dark:#166534; "
            "--st-admin-bg-active:#f0fdf4; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "neon-cyber",
        "name": "Neon Cyber",
        "description": "Near-black with electric cyan and magenta glow — angular clip-path panel cuts and a scanline texture.",
        "category": "Futuristic",
        "widget_css": _skin(
            header_bg="#08080c",
            accent_bg="linear-gradient(120deg, #06b6d4 0%, #d946ef 100%)",
            window_bg="#0a0a0f",
            window_radius="4px",
            window_shadow="0 0 0 1px rgba(6,182,212,.3), 0 0 36px rgba(217,70,239,.18), 0 0 60px rgba(6,182,212,.12)",
            font=_FONT_MONO,
            agent_bubble_bg="#13131a",
            agent_bubble_color="#67e8f9",
            bubble_radius="2px",
            scrollbar="#3f3f50",
            pop_bg="#0d0d14",
            pop_color="#67e8f9",
            pop_shadow="0 0 24px rgba(6,182,212,.35), 0 0 40px rgba(217,70,239,.2)",
            pop_border="1px solid rgba(6,182,212,.35)",
            extra=(
                "#st-messages { background:#0a0a0f; background-image:repeating-linear-gradient(0deg, rgba(6,182,212,.025) 0px, "
                "rgba(6,182,212,.025) 1px, transparent 1px, transparent 3px); }\n"
                "#st-input-area { background:#0a0a0f; border-top:1px solid #1f1f2b; }\n"
                "#st-input { background:#13131a; border:1px solid #3f3f50; color:#67e8f9; border-radius:2px; }\n"
                "#st-btn { box-shadow:0 0 18px rgba(6,182,212,.55), 0 0 32px rgba(217,70,239,.3); border-radius:4px; "
                "clip-path:polygon(15% 0,100% 0,100% 85%,85% 100%,0 100%,0 15%); }\n"
                "#st-header { clip-path:polygon(0 0,100% 0,100% 100%,12px 100%,0 calc(100% - 12px)); }\n"
                "#st-typing { color:#3f3f50; }\n"
                ".st-bubble-pop { border-radius:2px; clip-path:polygon(0 0,calc(100% - 10px) 0,100% 10px,100% 100%,0 100%); }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#06b6d4; --st-admin-accent-dark:#0891b2; "
            "--st-admin-bg-active:#ecfeff; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "soft-sand",
        "name": "Soft Sand",
        "description": "Warm beige and cream tones, gentle corners, and a stacked-postcard layered shadow instead of a single blur.",
        "category": "Warm",
        "widget_css": _skin(
            header_bg="#b08968",
            accent_bg="#a16207",
            window_bg="#fdf8f0",
            window_radius="20px",
            window_shadow=(
                "0 1px 0 rgba(255,255,255,.6), 0 12px 32px rgba(160,98,7,.16), "
                "7px 7px 0 rgba(160,98,7,.07), 14px 14px 0 rgba(160,98,7,.04)"
            ),
            header_color="#fff",
            agent_bubble_bg="#f5ebdd",
            agent_bubble_color="#6b4423",
            bubble_radius="16px",
            scrollbar="#e7d8c2",
            pop_bg="#fdf8f0",
            pop_color="#6b4423",
            pop_shadow="0 8px 24px rgba(160,98,7,.14)",
            pop_border="1px solid #e7d8c2",
            extra=(
                "#st-messages { background:#fdf8f0; }\n"
                "#st-input-area { background:#fdf8f0; border-top:1px dashed #e7d8c2; }\n"
                "#st-input { background:#fff; border:1px solid #e7d8c2; }\n"
                "#st-header { border-bottom:1px dashed rgba(255,255,255,.35); }"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#a16207; --st-admin-accent-dark:#854d0e; "
            "--st-admin-bg-active:#f5ebdd; --st-admin-accent-text:#fff; }"
        ),
    },
    {
        "key": "royal-plum",
        "name": "Royal Plum",
        "description": "Deep purple and gold framed by a double-ring border, small-caps serif title, and a shimmering launcher hover.",
        "category": "Elegant",
        "widget_css": _skin(
            header_bg="linear-gradient(135deg, #4a044e 0%, #6b21a8 100%)",
            accent_bg="#6b21a8",
            window_radius="14px",
            window_shadow="0 16px 42px rgba(74,4,78,.28), 0 0 0 1px #f59e0b, 0 0 0 4px rgba(74,4,78,.9)",
            font=_FONT_SERIF,
            agent_bubble_bg="#f5f0fa",
            agent_bubble_color="#4a044e",
            bubble_radius="12px",
            scrollbar="#d8b4fe",
            pop_bg="#fff",
            pop_color="#4a044e",
            pop_shadow="0 10px 30px rgba(74,4,78,.22)",
            pop_border="1px solid rgba(245,158,11,.25)",
            extra=(
                "#st-header .st-avatar { background:rgba(245,158,11,.3); }\n"
                "#st-header .st-title { font-variant:small-caps; letter-spacing:.03em; }\n"
                "#st-badge { background:#f59e0b; color:#4a044e; }\n"
                "#st-btn:hover { background:linear-gradient(120deg, #6b21a8, #f59e0b, #6b21a8) !important; "
                "background-size:200% 100%; animation:st-shimmer 1.4s linear infinite; }\n"
                "@keyframes st-shimmer {\n"
                "  0% { background-position:0% 50%; }\n"
                "  100% { background-position:200% 50%; }\n"
                "}"
            ),
        ),
        "admin_css": (
            ":root { --st-admin-accent:#6b21a8; --st-admin-accent-dark:#4a044e; "
            "--st-admin-bg-active:#f5f0fa; --st-admin-accent-text:#fff; }"
        ),
    },
]


BUILTIN_TEMPLATES: list[dict] = [
    {
        "key": spec["key"],
        "name": spec["name"],
        "description": spec["description"],
        "category": spec["category"],
        "widget_css": spec["widget_css"],
        "admin_css": spec["admin_css"],
        "preview_image_url": f"/static/template-previews/{spec['key']}.svg",
    }
    for spec in _TEMPLATES
]
