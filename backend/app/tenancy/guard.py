"""The single place that decides who may touch which firm/client.

Rules
- A user sees a firm only if they have a firm_members row.
- owner/admin: every client in their firm.
- accountant/client_user: only clients with a client_assignments row.
- Anything the user may not see answers 404 (not 403), so ids don't leak
  whether a firm/client exists. A member who lacks an admin *action* on a
  firm they can already see gets 403.
Every route that touches client data must call require_client_access().
"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ADMIN_ROLES, Client, ClientAssignment, FirmMember, User


def not_found() -> HTTPException:
    return HTTPException(404, "Not found")


def require_firm_member(db: Session, user: User, firm_id: str) -> FirmMember:
    m = db.get(FirmMember, (firm_id, user.id))
    if m is None:
        raise not_found()
    return m


def require_firm_admin(db: Session, user: User, firm_id: str) -> FirmMember:
    m = require_firm_member(db, user, firm_id)
    if m.role not in ADMIN_ROLES:
        raise HTTPException(403, "Firm owner or admin required")
    return m


def require_client_access(db: Session, user: User, client_id: str) -> Client:
    client = db.get(Client, client_id)
    if client is None:
        raise not_found()
    m = db.get(FirmMember, (client.firm_id, user.id))
    if m is None:
        raise not_found()
    if m.role in ADMIN_ROLES:
        return client
    if db.get(ClientAssignment, (client_id, user.id)) is None:
        raise not_found()
    return client


def accessible_clients(db: Session, user: User, firm_id: str) -> list[Client]:
    m = require_firm_member(db, user, firm_id)
    q = select(Client).where(Client.firm_id == firm_id).order_by(Client.name)
    if m.role not in ADMIN_ROLES:
        q = q.join(ClientAssignment, ClientAssignment.client_id == Client.id).where(
            ClientAssignment.user_id == user.id
        )
    return list(db.scalars(q))
