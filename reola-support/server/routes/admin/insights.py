from __future__ import annotations
from datetime import timedelta
from ...clock import utcnow
from fastapi import Depends

from ...database import (
    Agent, Conversation, Message, Rating, Department, VisitorPageView,
    Note, VisitorField, OfflineMessage, FormSubmission, DeletedVisitorArchive,
    Form, FormField, KBCategory, KBArticle, CannedResponse, Tag, WorkSchedule,
    Bot, BotRule, WebhookConfig, Setting, BlacklistedIP, BanAppeal, AuditLog,
    CookieCategory, CookieDefinition, CookieConsentLog,
)
from ...auth import get_current_agent, require_permission
from ...ws_manager import manager

from ._base import router
from ._schemas import *  # noqa: F401,F403  (request models)


# ── Stats ─────────────────────────────────────────────────────────────────────

@router.get("/stats")
def get_stats(agent: Agent = Depends(get_current_agent)):
    return {
        "open": Conversation.select().where(Conversation.status == "open").count(),
        "assigned": Conversation.select().where(Conversation.status == "assigned").count(),
        "closed_today": Conversation.select().where(
            Conversation.status == "closed",
            Conversation.closed_at >= utcnow().date()
        ).count(),
        "agents_online": manager.agent_count(),
        "visitors_online": manager.visitor_count(),
    }


@router.get("/stats/detailed")
def get_detailed_stats(days: int = 30, agent: Agent = Depends(get_current_agent)):
    days = max(1, min(365, days))
    cutoff = utcnow() - timedelta(days=days)
    period_convs = list(Conversation.select().where(Conversation.created_at >= cutoff))

    # daily conversations
    daily: dict[str, int] = {}
    for i in range(days):
        d = (utcnow() - timedelta(days=i)).date()
        daily[str(d)] = 0
    for conv in period_convs:
        day_str = conv.created_at.date().isoformat()
        if day_str in daily:
            daily[day_str] = daily[day_str] + 1
    daily_list = [{"date": k, "count": v} for k, v in sorted(daily.items())]
    if daily_list and any(d["count"] > 0 for d in daily_list):
        busiest_day = max(daily_list, key=lambda x: x["count"])
    else:
        busiest_day = {"date": "", "count": 0}

    # avg + median response time (minutes)
    response_times: list[float] = []
    for conv in period_convs:
        first_visitor = (Message.select()
                         .where(Message.conversation == conv, Message.sender_type == "visitor")
                         .order_by(Message.created_at).first())
        first_agent = (Message.select()
                       .where(Message.conversation == conv, Message.sender_type == "agent")
                       .order_by(Message.created_at).first())
        if first_visitor and first_agent and first_agent.created_at > first_visitor.created_at:
            diff = (first_agent.created_at - first_visitor.created_at).total_seconds() / 60.0
            response_times.append(diff)
    avg_response = round(sum(response_times) / len(response_times), 1) if response_times else 0.0
    if response_times:
        srt = sorted(response_times)
        mid = len(srt) // 2
        median_response = round((srt[mid] if len(srt) % 2 else (srt[mid - 1] + srt[mid]) / 2), 1)
    else:
        median_response = 0.0

    # ratings: avg + distribution (1-5)
    ratings = list(Rating.select().where(Rating.created_at >= cutoff))
    avg_rating = round(sum(r.score for r in ratings) / len(ratings), 1) if ratings else 0.0
    rating_dist = {s: 0 for s in range(1, 6)}
    for r in ratings:
        if r.score in rating_dist:
            rating_dist[r.score] += 1
    rating_distribution = [{"score": s, "count": rating_dist[s]} for s in range(1, 6)]

    # total + status breakdown + resolution rate
    total = Conversation.select().count()
    period_total = len(period_convs)
    closed_count = sum(1 for c in period_convs if c.status == "closed")
    open_count = sum(1 for c in period_convs if c.status == "open")
    assigned_count = sum(1 for c in period_convs if c.status == "assigned")
    resolution_rate = round((closed_count / period_total) * 100, 1) if period_total else 0.0

    # total messages in period
    conv_ids = [c.id for c in period_convs]
    total_messages = (Message.select().where(Message.conversation.in_(conv_ids)).count()
                      if conv_ids else 0)

    # top agents (by closed convs assigned to them), plus their own avg
    # response time and avg rating so the panel can show quality alongside
    # volume rather than just a leaderboard count.
    agent_counts: dict[str, int] = {}
    agent_response_times: dict[str, list[float]] = {}
    agent_ratings: dict[str, list[int]] = {}
    rating_by_conv = {r.conversation_id: r.score for r in ratings}
    for conv in period_convs:
        if not conv.assigned_to_id:
            continue
        a = Agent.get_or_none(Agent.id == conv.assigned_to_id)
        if not a:
            continue
        name = a.display_name or a.username
        agent_counts[name] = agent_counts.get(name, 0) + 1
        first_visitor = (Message.select()
                         .where(Message.conversation == conv, Message.sender_type == "visitor")
                         .order_by(Message.created_at).first())
        first_agent = (Message.select()
                       .where(Message.conversation == conv, Message.sender_type == "agent")
                       .order_by(Message.created_at).first())
        if first_visitor and first_agent and first_agent.created_at > first_visitor.created_at:
            diff = (first_agent.created_at - first_visitor.created_at).total_seconds() / 60.0
            agent_response_times.setdefault(name, []).append(diff)
        score = rating_by_conv.get(conv.id)
        if score is not None:
            agent_ratings.setdefault(name, []).append(score)
    top_agents = sorted([
        {
            "agent_name": k,
            "count": v,
            "avg_response_minutes": round(sum(agent_response_times[k]) / len(agent_response_times[k]), 1) if agent_response_times.get(k) else None,
            "avg_rating": round(sum(agent_ratings[k]) / len(agent_ratings[k]), 1) if agent_ratings.get(k) else None,
        }
        for k, v in agent_counts.items()
    ], key=lambda x: -x["count"])[:8]

    # department breakdown
    dept_counts: dict[str, dict] = {}
    for conv in period_convs:
        dep_id = getattr(conv, "department_id", None)
        if dep_id:
            d = Department.get_or_none(Department.id == dep_id)
            if d:
                key = d.name
                if key not in dept_counts:
                    dept_counts[key] = {"name": d.name, "icon": d.icon, "color": d.color, "count": 0}
                dept_counts[key]["count"] += 1
    department_breakdown = sorted(dept_counts.values(), key=lambda x: -x["count"])

    # trend: this period vs the immediately preceding period of equal
    # length, so the cards can show whether things are improving or not
    # rather than just a snapshot.
    prev_cutoff = cutoff - timedelta(days=days)
    prev_convs = list(Conversation.select().where(
        Conversation.created_at >= prev_cutoff, Conversation.created_at < cutoff))
    prev_closed = sum(1 for c in prev_convs if c.status == "closed")
    prev_resolution_rate = round((prev_closed / len(prev_convs)) * 100, 1) if prev_convs else 0.0
    prev_response_times: list[float] = []
    for conv in prev_convs:
        first_visitor = (Message.select()
                         .where(Message.conversation == conv, Message.sender_type == "visitor")
                         .order_by(Message.created_at).first())
        first_agent = (Message.select()
                       .where(Message.conversation == conv, Message.sender_type == "agent")
                       .order_by(Message.created_at).first())
        if first_visitor and first_agent and first_agent.created_at > first_visitor.created_at:
            prev_response_times.append((first_agent.created_at - first_visitor.created_at).total_seconds() / 60.0)
    prev_avg_response = round(sum(prev_response_times) / len(prev_response_times), 1) if prev_response_times else 0.0
    prev_ratings = list(Rating.select().where(
        Rating.created_at >= prev_cutoff, Rating.created_at < cutoff))
    prev_avg_rating = round(sum(r.score for r in prev_ratings) / len(prev_ratings), 1) if prev_ratings else 0.0

    def _pct_change(curr: float, prev: float) -> float | None:
        if not prev:
            return None
        return round(((curr - prev) / prev) * 100, 1)

    trend = {
        "period_conversations_change_pct": _pct_change(period_total, len(prev_convs)),
        "avg_response_change_pct": _pct_change(avg_response, prev_avg_response),
        "resolution_rate_change_pct": _pct_change(resolution_rate, prev_resolution_rate),
        "avg_rating_change_pct": _pct_change(avg_rating, prev_avg_rating),
    }

    # hourly distribution
    hourly: dict[int, int] = {h: 0 for h in range(24)}
    for conv in period_convs:
        hourly[conv.created_at.hour] = hourly[conv.created_at.hour] + 1
    hourly_list = [{"hour": h, "count": hourly[h]} for h in range(24)]

    return {
        "days": days,
        "daily_conversations": daily_list,
        "avg_response_minutes": avg_response,
        "median_response_minutes": median_response,
        "avg_rating": avg_rating,
        "rating_distribution": rating_distribution,
        "rating_count": len(ratings),
        "total_conversations": total,
        "period_conversations": period_total,
        "status_breakdown": {"open": open_count, "assigned": assigned_count, "closed": closed_count},
        "resolution_rate": resolution_rate,
        "total_messages": total_messages,
        "busiest_day": busiest_day,
        "top_agents": top_agents,
        "department_breakdown": department_breakdown,
        "hourly_distribution": hourly_list,
        "trend": trend,
    }


# ── Live visitors ─────────────────────────────────────────────────────────────

@router.get("/live-visitors")
def live_visitors(agent: Agent = Depends(get_current_agent)):
    from ...ws_manager import manager
    from ... import geoip
    visitor_ids = list(manager.live_visitors().keys())
    result = []
    for vid in visitor_ids:
        conv = (Conversation.select()
                .where(Conversation.visitor_id == vid, Conversation.status != "closed")
                .order_by(Conversation.updated_at.desc())
                .first())
        last_page = (VisitorPageView.select()
                     .where(VisitorPageView.visitor_id == vid)
                     .order_by(VisitorPageView.created_at.desc())
                     .first())
        # Geography: a conversation already carries a resolved country/city
        # (looked up once, at conversation-creation time — see visitor_ws.py)
        # so prefer that over a fresh lookup. A visitor still just "browsing"
        # (no conversation yet) has no stored geo anywhere, so fall back to a
        # live lookup — only possible if this same process holds their socket
        # (see ws_manager.visitor_ip's docstring); otherwise both are blank.
        if conv and (conv.country or conv.city):
            country, city = conv.country, conv.city
        else:
            ip = manager.visitor_ip(vid)
            geo = geoip.lookup(ip) if ip else {}
            country, city = geo.get("country", ""), geo.get("city", "")
        result.append({
            "visitor_id": vid,
            "conversation_id": conv.id if conv else None,
            "visitor_name": conv.visitor_name if conv else "Visitor",
            "current_url": last_page.url if last_page else (conv.page_url if conv else ""),
            "current_title": last_page.title if last_page else "",
            "status": conv.status if conv else "browsing",
            "connected_at": manager.live_visitors()[vid],
            "country": country,
            "city": city,
        })
    return result


# ── Data tab — whole-database overview ──────────────────────────────────────────
# Plain row counts only. Anything with its own management screen (agents,
# departments, bots, KB, forms, cookies, audit log, moderation) is just
# counted here, not re-editable — that avoids a second, less-safe path to
# the same rows. Only the visitor-scoped data above (search/profile/delete)
# is mutable from this tab.

@router.get("/data/overview")
def data_overview(admin: Agent = Depends(require_permission("delete_data"))):
    return {
        "distinct_visitors": Conversation.select(Conversation.visitor_id).distinct().count(),
        "conversations": Conversation.select().count(),
        "messages": Message.select().count(),
        "notes": Note.select().count(),
        "ratings": Rating.select().count(),
        "visitor_fields": VisitorField.select().count(),
        "visitor_page_views": VisitorPageView.select().count(),
        "offline_messages": OfflineMessage.select().count(),
        "form_submissions": FormSubmission.select().count(),
        "deleted_visitor_archives": DeletedVisitorArchive.select().count(),
        "forms": Form.select().count(),
        "form_fields": FormField.select().count(),
        "kb_categories": KBCategory.select().count(),
        "kb_articles": KBArticle.select().count(),
        "agents": Agent.select().count(),
        "departments": Department.select().count(),
        "canned_responses": CannedResponse.select().count(),
        "tags": Tag.select().count(),
        "work_schedules": WorkSchedule.select().count(),
        "bots": Bot.select().count(),
        "bot_rules": BotRule.select().count(),
        "webhooks": WebhookConfig.select().count(),
        "settings": Setting.select().count(),
        "blacklisted_ips": BlacklistedIP.select().count(),
        "ban_appeals": BanAppeal.select().count(),
        "audit_logs": AuditLog.select().count(),
        "cookie_categories": CookieCategory.select().count(),
        "cookie_definitions": CookieDefinition.select().count(),
        "cookie_consent_logs": CookieConsentLog.select().count(),
    }
