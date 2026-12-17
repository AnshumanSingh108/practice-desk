from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.deps import COOKIE, get_current_user
from app.auth.security import create_token, hash_password, verify_password
from app.config import settings
from app.db.base import get_db
from app.db.models import OWNER, Firm, FirmMember, User

router = APIRouter(prefix="/auth", tags=["auth"])


class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=72)
    firm_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: str
    password: str


def _set_cookie(response: Response, user_id: str) -> str:
    token = create_token(user_id)
    response.set_cookie(
        COOKIE, token, httponly=True, samesite="lax",
        secure=settings.cookie_secure, max_age=12 * 3600,
    )
    return token


def _me(db: Session, user: User) -> dict:
    rows = db.execute(
        select(FirmMember.firm_id, Firm.name, FirmMember.role)
        .join(Firm, Firm.id == FirmMember.firm_id)
        .where(FirmMember.user_id == user.id)
    ).all()
    return {
        "id": user.id,
        "email": user.email,
        "firms": [{"firm_id": f, "firm_name": n, "role": r} for f, n, r in rows],
    }


@router.post("/signup", status_code=201)
def signup(body: SignupIn, response: Response, db: Session = Depends(get_db)):
    """Creates a user and a NEW firm they own. Never joins an existing firm."""
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Email already registered")
    user = User(email=email, password_hash=hash_password(body.password))
    firm = Firm(name=body.firm_name.strip())
    db.add_all([user, firm])
    db.flush()
    db.add(FirmMember(firm_id=firm.id, user_id=user.id, role=OWNER))
    db.commit()
    _set_cookie(response, user.id)
    return _me(db, user)


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    token = _set_cookie(response, user.id)
    return {**_me(db, user), "token": token}


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _me(db, user)
