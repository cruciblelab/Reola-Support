"""Cross-channel contact identity: resolve which Contact owns a visitor_id,
and merge two Contacts together. See Contact/ContactIdentity in database.py
for the schema rationale.

visitor_id keeps its existing meaning everywhere else unchanged — this module
is the only place that looks "above" it. There is no automatic cross-channel
matching: merge() is always an explicit admin action (an unverified
visitor_email is not a safe auto-merge signal).
"""
from __future__ import annotations
from typing import List
from peewee import IntegrityError

from .database import database, Contact, ContactIdentity, Conversation, VisitorField


def resolve(contact: Contact) -> Contact:
    """Follow merged_into chains to the live survivor. Cycle-safe."""
    seen = set()
    cur = contact
    while cur.merged_into_id and cur.id not in seen:
        seen.add(cur.id)
        nxt = Contact.get_or_none(Contact.id == cur.merged_into_id)
        if not nxt:
            break
        cur = nxt
    return cur


def get_or_create_for_visitor(visitor_id: str, channel: str = "website", name: str = "", email: str = "") -> Contact:
    """Hot-path entry point called from conversation creation. Only ever
    creates a brand-new 1:1 Contact the first time a visitor_id is seen —
    an existing identity is always reused, never duplicated."""
    identity = ContactIdentity.get_or_none(ContactIdentity.visitor_id == visitor_id)
    if identity:
        return resolve(identity.contact)
    try:
        with database.atomic():
            contact = Contact.create(name=name or "", email=email or "")
            ContactIdentity.create(contact=contact, visitor_id=visitor_id, channel=channel)
        return contact
    except IntegrityError:
        # Lost a race with a concurrent first-contact for the same visitor_id.
        identity = ContactIdentity.get(ContactIdentity.visitor_id == visitor_id)
        return resolve(identity.contact)


def identities_for(contact: Contact) -> List[str]:
    contact = resolve(contact)
    return [ci.visitor_id for ci in ContactIdentity.select().where(ContactIdentity.contact == contact)]


def merge(survivor_id: int, loser_id: int) -> Contact:
    """Merge loser into survivor: repoints every ContactIdentity and every
    Conversation that belonged to the loser, fills any blank survivor field
    from the loser without overwriting anything already set, then stamps
    loser.merged_into so stale references redirect via resolve().

    Conversations are repointed by visitor_id (the loser's identities), not
    by their current contact_id — older conversations created before Phase 1
    shipped never had contact_id backfilled onto them, so matching on
    visitor_id is what actually catches every conversation that belongs to
    this contact.
    """
    if survivor_id == loser_id:
        raise ValueError("Cannot merge a contact into itself")
    survivor = Contact.get_or_none(Contact.id == survivor_id)
    loser = Contact.get_or_none(Contact.id == loser_id)
    if not survivor or not loser:
        raise ValueError("Contact not found")
    survivor = resolve(survivor)
    loser = resolve(loser)
    if survivor.id == loser.id:
        raise ValueError("Cannot merge a contact into itself")

    with database.atomic():
        loser_vids = [ci.visitor_id for ci in ContactIdentity.select().where(ContactIdentity.contact == loser)]
        ContactIdentity.update(contact=survivor).where(ContactIdentity.contact == loser).execute()
        if loser_vids:
            Conversation.update(contact=survivor).where(Conversation.visitor_id.in_(loser_vids)).execute()
        if not survivor.name and loser.name:
            survivor.name = loser.name
        if not survivor.email and loser.email:
            survivor.email = loser.email
        if not survivor.phone and loser.phone:
            survivor.phone = loser.phone
        survivor.save()
        loser.merged_into = survivor
        loser.save()
    return survivor


def profile_dict(contact: Contact) -> dict:
    """Full admin-UI profile: identities, every VisitorField across those
    identities, conversation count. Looked up by visitor_id (via
    identities_for), not Conversation.contact_id, for the same
    not-everything-is-backfilled reason as merge() above."""
    contact = resolve(contact)
    vids = identities_for(contact)

    fields_by_visitor: dict = {}
    if vids:
        for f in VisitorField.select().where(VisitorField.visitor_id.in_(vids)):
            fields_by_visitor.setdefault(f.visitor_id, []).append({"key": f.key, "value": f.value})

    conversation_count = Conversation.select().where(Conversation.visitor_id.in_(vids)).count() if vids else 0

    identities = (ContactIdentity.select()
                  .where(ContactIdentity.contact == contact)
                  .order_by(ContactIdentity.created_at))

    return {
        "id": contact.id,
        "name": contact.name,
        "email": contact.email,
        "phone": contact.phone,
        "notes": contact.notes,
        "created_at": contact.created_at.isoformat(),
        "updated_at": contact.updated_at.isoformat(),
        "identities": [
            {"visitor_id": ci.visitor_id, "channel": ci.channel, "created_at": ci.created_at.isoformat()}
            for ci in identities
        ],
        "fields": fields_by_visitor,
        "conversation_count": conversation_count,
    }
