from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.auth.security import hash_password
from app.db.base import get_db
from app.db.models import ROLES, Client, ClientAssignment, FirmMember, User
from app.tenancy import guard

router = APIRouter(tags=["tenancy"])


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class MemberIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: str
    password: str | None = Field(default=None, min_length=8, max_length=72)


class AssignIn(BaseModel):
    user_id: str


def _client(c: Client) -> dict:
    return {"id": c.id, "firm_id": c.firm_id, "name": c.name}


@router.get("/firms/{firm_id}/clients")
def list_clients(firm_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [_client(c) for c in guard.accessible_clients(db, user, firm_id)]


@router.post("/firms/{firm_id}/clients", status_code=201)
def create_client(firm_id: str, body: ClientIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    guard.require_firm_admin(db, user, firm_id)
    c = Client(firm_id=firm_id, name=body.name.strip())
    db.add(c)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A client with this name already exists")
    return _client(c)


@router.get("/clients/{client_id}")
def get_client(client_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _client(guard.require_client_access(db, user, client_id))


@router.get("/firms/{firm_id}/members")
def list_members(firm_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    guard.require_firm_admin(db, user, firm_id)
    rows = db.execute(
        select(User.id, User.email, FirmMember.role)
        .join(FirmMember, FirmMember.user_id == User.id)
        .where(FirmMember.firm_id == firm_id)
        .order_by(User.email)
    ).all()
    return [{"user_id": i, "email": e, "role": r} for i, e, r in rows]


@router.post("/firms/{firm_id}/members", status_code=201)
def add_member(firm_id: str, body: MemberIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Admin adds a person to THIS firm. Creates the account if it doesn't exist
    (password required then). Only a firm admin can do this, never self-service."""
    guard.require_firm_admin(db, user, firm_id)
    if body.role not in ROLES or body.role == "owner":
        raise HTTPException(422, "role must be admin, accountant or client_user")
    email = body.email.strip().lower()
    target = db.scalar(select(User).where(User.email == email))
    if target is None:
        if not body.password:
            raise HTTPException(422, "password required to create a new account")
        target = User(email=email, password_hash=hash_password(body.password))
        db.add(target)
        db.flush()
    if db.get(FirmMember, (firm_id, target.id)):
        raise HTTPException(409, "Already a member of this firm")
    db.add(FirmMember(firm_id=firm_id, user_id=target.id, role=body.role))
    db.commit()
    return {"user_id": target.id, "email": target.email, "role": body.role}


@router.post("/clients/{client_id}/assignments", status_code=201)
def assign(client_id: str, body: AssignIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    client = guard.require_client_access(db, user, client_id)
    guard.require_firm_admin(db, user, client.firm_id)
    # the assignee must already belong to the same firm
    if db.get(FirmMember, (client.firm_id, body.user_id)) is None:
        raise HTTPException(422, "User is not a member of this firm")
    if db.get(ClientAssignment, (client_id, body.user_id)) is None:
        db.add(ClientAssignment(client_id=client_id, user_id=body.user_id))
        db.commit()
    return {"client_id": client_id, "user_id": body.user_id}


@router.delete("/clients/{client_id}/assignments/{user_id}", status_code=204)
def unassign(client_id: str, user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    client = guard.require_client_access(db, user, client_id)
    guard.require_firm_admin(db, user, client.firm_id)
    a = db.get(ClientAssignment, (client_id, user_id))
    if a:
        db.delete(a)
        db.commit()
