"""Business logic for the public status page: component health + incident
timeline, and the "overall" banner shown at the top of the page — derived
live from the worst component status each time the page renders, never
stored, so there's nothing that can drift out of sync with the components
themselves.
"""
from __future__ import annotations
from .database import (
    StatusComponent, StatusIncident, StatusIncidentComponent, StatusIncidentUpdate,
    STATUS_COMPONENT_STATES, STATUS_INCIDENT_STATES, STATUS_INCIDENT_IMPACTS,
)
from .clock import utcnow

# Worst-first — index is severity rank, used to pick the single worst
# component status to represent the whole page.
_SEVERITY_ORDER = ["operational", "maintenance", "degraded", "partial_outage", "major_outage"]

OVERALL_LABELS = {
    "operational": "All systems operational",
    "maintenance": "Scheduled maintenance in progress",
    "degraded": "Degraded performance",
    "partial_outage": "Partial outage",
    "major_outage": "Major outage",
}


def overall_status(components: list[StatusComponent] | None = None) -> str:
    """The single worst status across all components; "operational" when
    there are no components at all (nothing configured yet, or a fresh
    install with the feature just turned on)."""
    if components is None:
        components = list(StatusComponent.select())
    worst = "operational"
    worst_rank = 0
    for c in components:
        rank = _SEVERITY_ORDER.index(c.status) if c.status in _SEVERITY_ORDER else 0
        if rank > worst_rank:
            worst_rank = rank
            worst = c.status
    return worst


def active_incidents():
    """Incidents not yet resolved, newest first — what the page leads with."""
    return list(
        StatusIncident.select()
        .where(StatusIncident.status != "resolved")
        .order_by(StatusIncident.created_at.desc())
    )


def recent_resolved_incidents(limit: int = 10):
    return list(
        StatusIncident.select()
        .where(StatusIncident.status == "resolved")
        .order_by(StatusIncident.resolved_at.desc())
        .limit(limit)
    )


def incident_updates(incident_id: int):
    return list(
        StatusIncidentUpdate.select()
        .where(StatusIncidentUpdate.incident_id == incident_id)
        .order_by(StatusIncidentUpdate.created_at.desc())
    )


def incident_components(incident_id: int) -> list[StatusComponent]:
    return list(
        StatusComponent.select()
        .join(StatusIncidentComponent, on=(StatusIncidentComponent.component_id == StatusComponent.id))
        .where(StatusIncidentComponent.incident_id == incident_id)
    )


def create_incident(*, title: str, status: str, impact: str, component_ids: list[int], body: str) -> StatusIncident:
    if status not in STATUS_INCIDENT_STATES:
        raise ValueError(f"status must be one of {STATUS_INCIDENT_STATES}")
    if impact not in STATUS_INCIDENT_IMPACTS:
        raise ValueError(f"impact must be one of {STATUS_INCIDENT_IMPACTS}")
    incident = StatusIncident.create(
        title=title, status=status, impact=impact,
        resolved_at=utcnow() if status == "resolved" else None,
    )
    for cid in component_ids:
        comp = StatusComponent.get_or_none(StatusComponent.id == cid)
        if comp:
            StatusIncidentComponent.create(incident=incident, component=comp)
    StatusIncidentUpdate.create(incident=incident, status=status, body=body)
    return incident


def post_incident_update(incident_id: int, *, status: str, body: str) -> StatusIncidentUpdate:
    if status not in STATUS_INCIDENT_STATES:
        raise ValueError(f"status must be one of {STATUS_INCIDENT_STATES}")
    incident = StatusIncident.get_or_none(StatusIncident.id == incident_id)
    if not incident:
        raise ValueError("Incident not found")
    now = utcnow()
    updates = {"status": status, "updated_at": now}
    if status == "resolved" and not incident.resolved_at:
        updates["resolved_at"] = now
    StatusIncident.update(**updates).where(StatusIncident.id == incident_id).execute()
    return StatusIncidentUpdate.create(incident_id=incident_id, status=status, body=body)
