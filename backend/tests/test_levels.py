"""The level drill-down roll-up (app/levels.py, review of 29 Nov 2026).

    cd backend && ./venv-win/Scripts/python.exe -m pytest tests/test_levels.py -v
"""
from __future__ import annotations

import base64
import os
import tempfile
from datetime import date

import pytest

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import levels  # noqa: E402
from app.database import Base  # noqa: E402
from app.models import Block, Child, District, Mother, State, User  # noqa: E402
import app.models_live  # noqa: F401,E402
import app.models_security  # noqa: F401,E402


def _row(learner_id, kind, expected, actual, wfaz=None, hfaz=None):
    block = {"expected": expected, "actual": actual}
    return {"learner_id": learner_id, "case_details": {"adoption_type": kind}, "activities": {"total": block},
            "categories": {"wfaz": {"lv": wfaz}, "hfaz": {"lv": hfaz}, "wfhz": {"lv": None}}}


def test_cases_roll_up_per_learner_and_unknown_expected_is_left_out_of_the_share():
    places = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]
    rows = [
        _row(1, "pnc_lt5", 10, 7, wfaz="Moderate underweight (MUW)", hfaz="Mild stunting"),
        _row(1, "anc", None, 3),
        _row(2, "pnc_ge5", 4, 4, wfaz="Normal"),
        _row(99, "anc", 5, 5),   # a learner no longer listed (removed account) — not counted
    ]
    out = {r["id"]: r for r in levels.learner_levels(places, rows, {1: {"mothers": 3, "pregnant": 1, "dropped": 0}})}
    a, b = out[1], out[2]
    assert (a["mothers"], a["pregnant"], a["babies"]) == (3, 1, 2)
    assert a["types"] == {"anc": 1, "pnc_lt5": 1, "pnc_ge5": 0}
    assert (a["forms_expected"], a["forms_done"]) == (10, 7)
    assert (a["measured"], a["underweight"], a["stunted"], a["wasted"]) == (1, 1, 0, 0)
    assert (b["mothers"], b["babies"], b["underweight"], b["forms_done"]) == (0, 1, 0, 4)


@pytest.fixture()
def db():
    fd, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()
    os.unlink(path)


def test_places_and_mother_counts_come_from_the_database(db):
    state = State(name="Maharashtra")
    district = District(name="Chandrapur", state=state)
    block = Block(name="Warora", district=district)
    learner = User(email="w@example.org", password_hash="x", full_name="Worker", is_admin=False,
                   state=state, district_rel=district, block=block)
    admin = User(email="a@example.org", password_hash="x", full_name="Admin", is_admin=True)
    db.add_all([state, district, block, learner, admin])
    db.flush()
    with_baby = Mother(mother_uid="MR-1", mother_name="M1", registered_by_user_id=learner.id)
    pregnant = Mother(mother_uid="MR-2", mother_name="M2", registered_by_user_id=learner.id)
    dropped = Mother(mother_uid="MR-3", mother_name="M3", registered_by_user_id=learner.id,
                     dropped_out_on=date(2026, 11, 1))
    db.add_all([with_baby, pregnant, dropped])
    db.flush()
    db.add(Child(child_uid="CR-1", child_name="C1", mother_id=with_baby.id))
    db.commit()

    places = levels.learner_places(db)
    assert [(p["name"], p["state"], p["district"], p["block"]) for p in places] == [
        ("Worker", "Maharashtra", "Chandrapur", "Warora")]   # admins are not learners
    assert levels.mother_counts(db) == {learner.id: {"mothers": 3, "pregnant": 2, "dropped": 1}}
