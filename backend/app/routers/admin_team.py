"""Team accounts: who can use the admin pages, and as what (review of 29 Nov 2026).

"Tomorrow you may get a request to create a few accounts for team members to
review it … the word 'monitor' … monitor must be able to see test results,
live monitor, tutorial tracking, learner details, dashboard … they can't edit
forms … edit features must be there only with the super admin."

A super admin adds an account as Super admin (everything) or Monitor (view
only — enforced for every admin route in dependencies.get_current_admin),
changes its role, or removes its access. Monitors cannot reach this router at
all (it is in the closed list), and nobody can remove or demote themselves or
the last super admin, so the platform can never be left without one.
"""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_password_hash
from app.database import get_db
from app.dependencies import MONITOR_ROLE, SUPER_ADMIN_ROLE, get_current_admin
from app.models import User
from app.security import audit, passwords, sessions

router = APIRouter(prefix="/api/admin/team", tags=["admin-team"], dependencies=[Depends(get_current_admin)])

Role = Literal["super_admin", "monitor"]


class TeamMemberIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    role: Role = "monitor"


class RoleIn(BaseModel):
    role: Role


def _role(u: User) -> str:
    return MONITOR_ROLE if u.admin_role == MONITOR_ROLE else SUPER_ADMIN_ROLE


def _out(u: User, me: Optional[str]) -> dict:
    return {"id": u.id, "name": u.full_name, "email": u.email, "role": _role(u),
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "is_me": (u.email or "").lower() == (me or "").lower()}


def _admins(db: Session) -> List[User]:
    return db.query(User).filter(User.is_admin.is_(True)).order_by(User.created_at, User.id).all()


def _member(db: Session, member_id: int) -> User:
    u = db.query(User).filter(User.id == member_id, User.is_admin.is_(True)).first()
    if u is None:
        raise HTTPException(status_code=404, detail="Team member not found")
    return u


def _keep_a_super_admin(db: Session, u: User, admin: dict) -> None:
    if (u.email or "").lower() == (admin.get("email") or "").lower():
        raise HTTPException(status_code=400, detail="You cannot change or remove your own access.")
    supers = [a for a in _admins(db) if _role(a) == SUPER_ADMIN_ROLE]
    if _role(u) == SUPER_ADMIN_ROLE and len(supers) <= 1:
        raise HTTPException(status_code=400, detail="This is the last super admin; add another one first.")


def _log(db: Session, change: str, u: User, admin: dict, **extra) -> None:
    audit.record_sync(audit.Action.ADMIN_USER_CHANGE, db=db, resource_type="account", resource_id=u.email,
                      outcome="success", is_phi=False,
                      detail={"change": change, "by": admin.get("email"), **extra})


@router.get("")
def list_team(db: Session = Depends(get_db), admin: dict = Depends(get_current_admin)):
    return [_out(u, admin.get("email")) for u in _admins(db)]


@router.post("", status_code=201)
def add_member(body: TeamMemberIn, db: Session = Depends(get_db), admin: dict = Depends(get_current_admin)):
    email = body.email.strip().lower()
    if db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    try:
        passwords.validate(body.password, is_admin=True, email=email, full_name=body.name)
    except passwords.PasswordPolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    u = User(email=email, full_name=body.name.strip(), password_hash=get_password_hash(body.password),
             is_admin=True, is_verified=True, admin_role=body.role,
             avatar_initials="".join(p[0] for p in body.name.split()[:2]).upper() or "AD")
    db.add(u)
    db.flush()
    _log(db, "created", u, admin, role=body.role)
    db.commit()
    return _out(u, admin.get("email"))


@router.put("/{member_id}")
def change_role(member_id: int, body: RoleIn, db: Session = Depends(get_db), admin: dict = Depends(get_current_admin)):
    u = _member(db, member_id)
    if body.role != _role(u):
        if body.role == MONITOR_ROLE:
            _keep_a_super_admin(db, u, admin)
        u.admin_role = body.role
        # Rights change at once: the next request re-reads the role, and
        # ending the sessions makes the new role visible in the menu too.
        sessions.revoke_all_for(db, u.email, reason="role_change", by=admin.get("email"), commit=False)
        _log(db, "role", u, admin, role=body.role)
        db.commit()
    return _out(u, admin.get("email"))


@router.delete("/{member_id}")
def remove_member(member_id: int, db: Session = Depends(get_db), admin: dict = Depends(get_current_admin)):
    u = _member(db, member_id)
    _keep_a_super_admin(db, u, admin)
    u.is_admin = False
    u.admin_role = None
    sessions.revoke_all_for(db, u.email, reason="access_removed", by=admin.get("email"), commit=False)
    _log(db, "removed", u, admin)
    db.commit()
    return {"removed": u.id}
