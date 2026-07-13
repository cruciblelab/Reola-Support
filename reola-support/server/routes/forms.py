from __future__ import annotations
import json
from datetime import datetime
from ..clock import utcnow
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional

from ..database import Form, FormField, FormSubmission, Conversation, Message
from ..config import config

router = APIRouter(prefix="/api")


def _public_form(form: Form) -> dict:
    fields = []
    for f in (FormField.select()
              .where(FormField.form_id == form.id)
              .order_by(FormField.order, FormField.id)):
        try:
            options = json.loads(f.options_json or "[]")
        except Exception:
            options = []
        fields.append({
            "id": f.id,
            "order": f.order,
            "label": f.label,
            "field_type": f.field_type,
            "required": f.required,
            "placeholder": f.placeholder,
            "options": options,
        })
    return {
        "id": form.id,
        "name": form.name,
        "description": form.description,
        "welcome_text": form.welcome_text,
        "submit_text": form.submit_text,
        "fields": fields,
    }


@router.get("/form")
def get_active_form():
    form = Form.get_or_none(Form.is_active == True)
    if not form:
        return None
    return _public_form(form)


class FormSubmitRequest(BaseModel):
    form_id: int
    visitor_id: str
    conversation_id: Optional[int] = None
    answers: dict  # {field_id_str: value_str}


@router.post("/form/submit")
async def submit_form(req: FormSubmitRequest, request: Request):
    from .. import seclog as _seclog
    from .. import ratelimit
    client_ip = _seclog.client_ip(request)

    # Public, unauthenticated endpoint that writes a row, posts a chat message
    # and broadcasts to agents — cap it per IP like the other public endpoints.
    if not ratelimit.allow(
        f"form-submit:{client_ip}",
        max_count=config.rate_limits.form_submit_max,
        window_seconds=config.rate_limits.form_submit_window_seconds,
    ):
        raise HTTPException(429, "Too many submissions — please try again later.")

    form = Form.get_or_none(Form.id == req.form_id)
    if not form:
        raise HTTPException(404, "Form not found")

    # Bound the answers payload before storing. answers is an arbitrary
    # visitor-supplied dict; without a cap a caller could submit thousands of
    # huge values to bloat the DB. Keep a sane number of fields, truncate each.
    safe_answers = {}
    if isinstance(req.answers, dict):
        for k, v in list(req.answers.items())[:50]:
            safe_answers[str(k)[:64]] = str(v)[:2000]

    sub = FormSubmission.create(
        form_id=form.id,
        conversation_id=req.conversation_id,
        visitor_id=req.visitor_id,
        answers_json=json.dumps(safe_answers, ensure_ascii=False),
        submitted_at=utcnow(),
    )

    # Build formatted summary for the chat
    fields = list(FormField.select()
                  .where(FormField.form_id == form.id)
                  .order_by(FormField.order, FormField.id))
    lines = ["📋 **" + form.name + "** — Form Responses\n"]
    for f in fields:
        answer = safe_answers.get(str(f.id), "")
        if answer:
            lines.append("**" + f.label + ":** " + str(answer))
    summary = "\n".join(lines)[:config.limits.max_message_length]

    if req.conversation_id:
        conv = Conversation.get_or_none(Conversation.id == req.conversation_id)
        # Ownership check: only attach the form summary if this conversation
        # actually belongs to the submitting visitor. Without it, a caller could
        # walk the sequential conversation_id space and inject a "Form" system
        # message into anyone else's conversation (broadcast to all agents).
        if conv and conv.visitor_id == req.visitor_id:
            msg = Message.create(
                conversation_id=conv.id,
                sender_type="system",
                sender_id="form",
                sender_name="Form",
                content=summary,
                created_at=utcnow(),
            )
            updates = {"updated_at": utcnow()}
            if getattr(form, "department_id", None):
                updates["department_id"] = form.department_id
            Conversation.update(**updates).where(Conversation.id == conv.id).execute()

            from ..ws_manager import manager
            await manager.broadcast_to_agents({
                "type": "message",
                "conversation_id": conv.id,
                "message": {
                    "id": msg.id,
                    "sender_type": "system",
                    "sender_name": "Form",
                    "content": summary,
                    "created_at": msg.created_at.isoformat(),
                },
            })

    return {"ok": True, "submission_id": sub.id}
