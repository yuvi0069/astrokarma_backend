"""The session lifecycle as one table.

    unassigned -> assigned -> accepted_by_provider -> in_progress -> completed
    (assigned | accepted_by_provider) -> unassigned        provider rejects
    (unassigned | assigned | accepted_by_provider) -> cancelled

Any (status, action) pair not listed here raises InvalidTransition (HTTP 400).
"""

from config.exceptions import InvalidTransition

from .models import ConsultationSession

S = ConsultationSession.Status

TRANSITIONS: dict[str, tuple[frozenset[str], str]] = {
    "assign": (frozenset({S.UNASSIGNED}), S.ASSIGNED),
    "accept": (frozenset({S.ASSIGNED}), S.ACCEPTED_BY_PROVIDER),
    "reject": (frozenset({S.ASSIGNED, S.ACCEPTED_BY_PROVIDER}), S.UNASSIGNED),
    "start": (frozenset({S.ACCEPTED_BY_PROVIDER}), S.IN_PROGRESS),
    "end": (frozenset({S.IN_PROGRESS}), S.COMPLETED),
    "cancel": (frozenset({S.UNASSIGNED, S.ASSIGNED, S.ACCEPTED_BY_PROVIDER}), S.CANCELLED),
}


def ensure_allowed(session: ConsultationSession, action: str) -> str:
    """Return the target status, or raise InvalidTransition."""
    sources, target = TRANSITIONS[action]
    if session.status not in sources:
        allowed = ", ".join(sorted(str(s) for s in sources))
        raise InvalidTransition(
            f"Cannot {action} a session that is '{session.status}'. '{action}' is only allowed from: {allowed}."
        )
    return target


def transition(session: ConsultationSession, action: str) -> None:
    session.status = ensure_allowed(session, action)
