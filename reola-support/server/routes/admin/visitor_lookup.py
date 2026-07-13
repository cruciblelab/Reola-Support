"""Visitor history/profile lookup.

Permission-gated with "delete_data" (not a new key) because this is the same
"Data" admin page that exposes single/bulk visitor delete — the nav tab is
already hidden client-side (see app.core.js's featureMap) for agents without
that permission, so every route here matches that gate rather than being
reachable by any authenticated agent.
"""
from __future__ import annotations
import json
from fastapi import Depends

from ...database import Agent, Conversation, Form, FormSubmission, VisitorField, VisitorPageView
from ...auth import require_permission
from ._base import router, _conv_summaries_batch
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/visitors/{visitor_id}/history")
def visitor_history(visitor_id: str, agent: Agent = Depends(require_permission("delete_data"))):
    convs = (Conversation.select()
             .where(Conversation.visitor_id == visitor_id)
             .order_by(Conversation.created_at.desc())
             .limit(20))
    return _conv_summaries_batch(list(convs))

@router.get("/visitors/{visitor_id}/pages")
def visitor_pages(visitor_id: str, agent: Agent = Depends(require_permission("delete_data"))):
    pages = (VisitorPageView.select()
             .where(VisitorPageView.visitor_id == visitor_id)
             .order_by(VisitorPageView.created_at.desc())
             .limit(50))
    return [{"url": p.url, "title": p.title, "created_at": p.created_at.isoformat()} for p in pages]

@router.get("/visitors/{visitor_id}/forms")
def visitor_form_submissions(visitor_id: str, agent: Agent = Depends(require_permission("delete_data"))):
    """Every form this visitor submitted, with answers mapped to field labels."""
    subs = (FormSubmission.select()
            .where(FormSubmission.visitor_id == visitor_id)
            .order_by(FormSubmission.submitted_at.desc())
            .limit(50))
    out = []
    for s in subs:
        form = Form.get_or_none(Form.id == s.form_id)
        labels = {}
        if form:
            for ff in form.fields:
                labels[str(ff.id)] = ff.label
        try:
            answers = json.loads(s.answers_json or "{}")
        except Exception:
            answers = {}
        out.append({
            "id": s.id,
            "form_name": form.name if form else "Form",
            "submitted_at": s.submitted_at.isoformat(),
            "answers": [{"label": labels.get(str(k), str(k)), "value": v} for k, v in answers.items()],
        })
    return out


@router.get("/visitors/search")
def search_visitors(q: str = "", admin: Agent = Depends(require_permission("delete_data"))):
    """Find visitors by id, name or email. Name/email are encrypted at rest, so
    we decrypt-and-match in Python over the most recent conversations."""
    needle = (q or "").strip().lower()
    results: dict[str, dict] = {}
    convs = Conversation.select().order_by(Conversation.updated_at.desc()).limit(500)
    for c in convs:
        vid = c.visitor_id or ""
        hay = " ".join([vid, c.visitor_name or "", c.visitor_email or ""]).lower()
        if needle and needle not in hay:
            continue
        r = results.get(vid)
        if not r:
            r = results[vid] = {
                "visitor_id": vid,
                "visitor_name": c.visitor_name,
                "visitor_email": c.visitor_email,
                "last_seen": c.updated_at.isoformat(),
                "conversation_count": 0,
            }
        r["conversation_count"] += 1
    out = sorted(results.values(), key=lambda x: x["last_seen"], reverse=True)
    return out[:100]


@router.get("/visitors/{visitor_id}/fields")
def get_visitor_fields(visitor_id: str, agent: Agent = Depends(require_permission("delete_data"))):
    return [{"key": f.key, "value": f.value} for f in VisitorField.select().where(VisitorField.visitor_id == visitor_id)]

@router.post("/visitors/{visitor_id}/fields")
def set_visitor_field(visitor_id: str, req: VisitorFieldCreate, agent: Agent = Depends(require_permission("delete_data"))):
    (VisitorField.insert(visitor_id=visitor_id, key=req.key, value=req.value)
     .on_conflict(conflict_target=[VisitorField.visitor_id, VisitorField.key],
                  update={VisitorField.value: req.value})
     .execute())
    return {"ok": True}

@router.delete("/visitors/{visitor_id}/fields/{key}")
def delete_visitor_field(visitor_id: str, key: str, agent: Agent = Depends(require_permission("delete_data"))):
    VisitorField.delete().where(VisitorField.visitor_id == visitor_id, VisitorField.key == key).execute()
    return {"ok": True}
