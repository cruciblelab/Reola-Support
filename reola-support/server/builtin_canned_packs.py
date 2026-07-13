"""The 3 stock Canned Response Packs that ship built into the product.

Ported byte-for-byte from reola_license_server's seed_canned_packs.py, which
used to be fetched over HTTP by server/canned_pack_manager.py -- now it's
just local data.
"""
from __future__ import annotations

BUILTIN_CANNED_PACKS: list[dict] = [
    {
        "key": "ecommerce",
        "name": "E-commerce",
        "category": "ecommerce",
        "description": "Order status, returns, and shipping replies for an online store's support inbox.",
        "items": [
            {"shortcut": "order-status", "title": "Order status", "body": "Thanks for reaching out! Could you share your order number so I can check its current status for you?"},
            {"shortcut": "refund-policy", "title": "Refund policy", "body": "We offer a full refund within 30 days of delivery, as long as the item is unused and in its original packaging. Would you like me to start that for you?"},
            {"shortcut": "shipping-delay", "title": "Shipping delay", "body": "I'm sorry for the delay — I've flagged your order with our logistics team and will follow up as soon as I have an updated delivery estimate."},
            {"shortcut": "wrong-item", "title": "Wrong item received", "body": "I'm really sorry you received the wrong item. I'll arrange a replacement (or refund, whichever you prefer) right away — no need to return the incorrect item first."},
            {"shortcut": "discount-code", "title": "Discount code not working", "body": "Sorry about that! Could you tell me exactly which code you tried and what error you saw at checkout? I'll check if it's still valid."},
        ],
    },
    {
        "key": "saas_support",
        "name": "SaaS Support",
        "category": "saas",
        "description": "Account, billing, and bug-report replies for a subscription software product's support inbox.",
        "items": [
            {"shortcut": "reset-password", "title": "Password reset help", "body": "You can reset your password from the login screen using \"Forgot password\" — if the reset email doesn't arrive within a few minutes, check your spam folder and let me know if it's still missing."},
            {"shortcut": "upgrade-plan", "title": "Upgrade plan", "body": "Happy to help you upgrade! You can change your plan any time from Settings → Billing, and the price difference is prorated automatically for the rest of your billing cycle."},
            {"shortcut": "cancel-subscription", "title": "Cancel subscription", "body": "I'm sorry to see you go. I can cancel your subscription right away — you'll keep access until the end of your current billing period. Would you like me to proceed?"},
            {"shortcut": "bug-report", "title": "Bug report acknowledgment", "body": "Thanks for the detailed report — I've logged this with our engineering team. Could you also share your browser/OS version and, if possible, a screenshot? That helps them reproduce it faster."},
            {"shortcut": "api-limit", "title": "API rate limit reached", "body": "Your plan's API rate limit has been reached for this period. It resets at the start of your next billing cycle, or you can upgrade your plan for a higher limit right away."},
        ],
    },
    {
        "key": "real_estate",
        "name": "Real Estate",
        "category": "real_estate",
        "description": "Viewing scheduling and listing-inquiry replies for a real estate agency's support inbox.",
        "items": [
            {"shortcut": "schedule-viewing", "title": "Schedule a viewing", "body": "I'd be glad to arrange a viewing for you! What days/times work best this week, and I'll confirm availability with the listing agent."},
            {"shortcut": "listing-status", "title": "Listing still available?", "body": "Let me check the current status of that listing for you — one moment please."},
            {"shortcut": "price-negotiable", "title": "Is the price negotiable?", "body": "Offers are considered on a case-by-case basis. If you'd like, I can pass your offer along to the seller's agent and get back to you with a response."},
            {"shortcut": "mortgage-info", "title": "Financing/mortgage question", "body": "I'm not a mortgage advisor, but I can connect you with a few lending partners we regularly work with who can walk you through your options."},
            {"shortcut": "application-status", "title": "Rental application status", "body": "Thanks for applying! Applications are typically reviewed within 2-3 business days — I'll follow up as soon as there's an update on yours."},
        ],
    },
]
