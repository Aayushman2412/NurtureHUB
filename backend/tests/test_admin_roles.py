"""View-only Monitor administrators and team accounts (review of 29 Nov 2026).

    cd backend && ./venv-win/Scripts/python.exe -m pytest tests/test_admin_roles.py -v
"""
from __future__ import annotations

import base64
import os
import tempfile

import pytest

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from starlette.requests import Request  # noqa: E402

from app.auth import get_password_hash  # noqa: E402
from app.database import Base  # noqa: E402
from app.dependencies import _guard_monitor, admin_role_of  # noqa: E402
from app.models import User  # noqa: E402
from app.routers import admin_team  # noqa: E402
import app.models_live  # noqa: F401,E402
import app.models_security  # noqa: F401,E402

STRONG = "Monitor-Account-Strong-2026!"
SUPER = {"email": "super@example.org"}


def _request(method: str, path: str) -> Request:
    return Request({"type": "http", "method": method, "path": path, "raw_path": path.encode(), "root_path": "",
                    "scheme": "http", "query_string": b"", "headers": [(b"host", b"testserver")],
                    "client": ("127.0.0.1", 1), "server": ("testserver", 80)})


@pytest.fixture()
def db():
    fd, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        User(email="super@example.org", password_hash=get_password_hash(STRONG), full_name="Super Admin",
             is_verified=True, is_admin=True),
        User(email="mon@example.org", password_hash=get_password_hash(STRONG), full_name="Sheetal Monitor",
             is_verified=True, is_admin=True, admin_role="monitor"),
    ])
    session.commit()
    yield session
    session.close()
    engine.dispose()
    os.unlink(path)


def test_role_defaults_to_super_admin_for_existing_accounts(db):
    assert admin_role_of(db, "super@example.org") == "super_admin"
    assert admin_role_of(db, "mon@example.org") == "monitor"


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/admin/masd"), ("GET", "/api/admin/results"), ("GET", "/api/admin/users"),
    ("POST", "/api/admin/masd/cumulative"),
])
def test_monitor_can_read(method, path):
    _guard_monitor(_request(method, path), "mon@example.org")


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/admin/users"), ("PUT", "/api/admin/forms/breastfeeding"), ("DELETE", "/api/admin/users/5"),
    ("POST", "/api/admin/tests/3/start"), ("GET", "/api/admin/security/audit"), ("GET", "/api/admin/rawdata/masd"),
    ("GET", "/api/admin/team"),
])
def test_monitor_cannot_change_or_open_closed_pages(method, path):
    with pytest.raises(HTTPException) as exc:
        _guard_monitor(_request(method, path), "mon@example.org")
    assert exc.value.status_code == 403


def test_super_admin_adds_a_monitor(db):
    out = admin_team.add_member(admin_team.TeamMemberIn(name="Dipali T", email="Dipali@Example.org", password=STRONG,
                                                        role="monitor"), db=db, admin=SUPER)
    assert out["role"] == "monitor" and out["email"] == "dipali@example.org"
    made = db.query(User).filter(User.email == "dipali@example.org").one()
    assert made.is_admin and made.is_verified and made.admin_role == "monitor"
    with pytest.raises(HTTPException) as dup:
        admin_team.add_member(admin_team.TeamMemberIn(name="Dipali T", email="dipali@example.org", password=STRONG),
                              db=db, admin=SUPER)
    assert dup.value.status_code == 409


def test_weak_password_is_refused(db):
    with pytest.raises(HTTPException) as exc:
        admin_team.add_member(admin_team.TeamMemberIn(name="Weak One", email="weak@example.org", password="abc"),
                              db=db, admin=SUPER)
    assert exc.value.status_code == 422


def test_the_last_super_admin_and_yourself_are_protected(db):
    me = db.query(User).filter(User.email == "super@example.org").one()
    with pytest.raises(HTTPException):
        admin_team.remove_member(me.id, db=db, admin=SUPER)
    with pytest.raises(HTTPException):
        admin_team.change_role(me.id, admin_team.RoleIn(role="monitor"), db=db, admin={"email": "other@example.org"})


def test_removing_a_monitor_ends_admin_access(db):
    mon = db.query(User).filter(User.email == "mon@example.org").one()
    assert admin_team.remove_member(mon.id, db=db, admin=SUPER) == {"removed": mon.id}
    db.refresh(mon)
    assert mon.is_admin is False and mon.admin_role is None
    assert [m["email"] for m in admin_team.list_team(db=db, admin=SUPER)] == ["super@example.org"]
