"""Cross-channel Contact profile admin CRUD. Identity resolution/merge logic itself lives in server/contacts.py;
this module is just the HTTP surface over it.
"""
from __future__ import annotations
from fastapi import Depends, HTTPException

from ...clock import utcnow
from ...database import Agent, Contact, Conversation
from ...auth import require_permission
from ... import contacts as contacts_svc
from ._base import router, _audit, _conv_summaries_batch
from ._schemas import *  # noqa: F401,F403  (request models)


@router.get("/contacts")
def list_contacts(q: str = "", limit: int = 50, offset: int = 0,
                   admin: Agent = Depends(require_permission("manage_contacts"))):
    """Search/list contacts. name/email/phone are encrypted at rest, so we
    decrypt-and-scan in Python, mirroring visitor_lookup.search_visitors.
    Merged-away contacts are excluded — resolve() is what surfaces them."""
    needle = (q or "").strip().lower()
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    matches = []
    for c in Contact.select().where(Contact.merged_into.is_null()).order_by(Contact.updated_at.desc()):
        if needle:
            hay = " ".join([c.name or "", c.email or "", c.phone or ""]).lower()
            if needle not in hay:
                continue
        matches.append(c)
    total = len(matches)
    page = matches[offset:offset + limit]
    return {
        "total": total,
        "items": [
            {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone,
             "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat()}
            for c in page
        ],
    }


@router.get("/contacts/{contact_id}")
def get_contact(contact_id: int, admin: Agent = Depends(require_permission("manage_contacts"))):
    contact = Contact.get_or_none(Contact.id == contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    return contacts_svc.profile_dict(contact)


@router.patch("/contacts/{contact_id}")
def update_contact(contact_id: int, req: ContactUpdate,
                    admin: Agent = Depends(require_permission("manage_contacts"))):
    contact = Contact.get_or_none(Contact.id == contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    updates = {}
    if req.name is not None: updates["name"] = req.name
    if req.email is not None: updates["email"] = req.email
    if req.phone is not None: updates["phone"] = req.phone
    if req.notes is not None: updates["notes"] = req.notes
    if updates:
        updates["updated_at"] = utcnow()
        Contact.update(**updates).where(Contact.id == contact_id).execute()
        _audit(admin.display_name or admin.username, "contact_update", "contact", contact_id)
    return {"ok": True}


@router.post("/contacts/{contact_id}/merge")
def merge_contact(contact_id: int, req: ContactMergeRequest,
                   admin: Agent = Depends(require_permission("manage_contacts"))):
    try:
        survivor = contacts_svc.merge(contact_id, req.loser_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(admin.display_name or admin.username, "contact_merge", "contact", survivor.id,
           f"merged contact {req.loser_id} into {survivor.id}")
    return {"id": survivor.id, "name": survivor.name, "email": survivor.email}


@router.get("/contacts/{contact_id}/conversations")
def get_contact_conversations(contact_id: int, admin: Agent = Depends(require_permission("manage_contacts"))):
    contact = Contact.get_or_none(Contact.id == contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    # Filtered by visitor_id (the contact's identities), not Conversation.contact —
    # older conversations never got contact_id backfilled onto them, so this is
    # what actually catches every conversation belonging to this contact.
    vids = contacts_svc.identities_for(contact)
    if not vids:
        return []
    convs = list(Conversation.select()
                 .where(Conversation.visitor_id.in_(vids))
                 .order_by(Conversation.updated_at.desc())
                 .limit(500))
    return _conv_summaries_batch(convs)
