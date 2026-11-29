"""The growth-metrics cache (routers/growth.growth_metrics) never serves one
database's weights for another database's response.

Response ids are only unique within one database. The test suite builds a
fresh SQLite file per test, each numbering its responses from 1, and SQLite's
created_at has whole-second resolution — so two tests a fraction of a second
apart produced the same (id, stamp) pair, and the second test read the first
one's weights (CI run 46311596811: a −3.5 SD baby read as growing well).

    cd backend && ./venv-win/Scripts/python.exe -m pytest tests/test_growth_metrics_cache.py -v
"""
from __future__ import annotations

import base64
import os
import tempfile
from datetime import date, datetime

import pytest

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

# Both databases' rows "created" in the same second, as CURRENT_TIMESTAMP gives them.
SAME_SECOND = datetime(2026, 11, 29, 21, 43, 40)


@pytest.fixture()
def database():
    """A factory of fresh SQLite databases, each with one growth response
    (id 1) of the given weight; all removed afterwards."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import models
    from app.database import Base
    import app.models_live  # noqa: F401
    import app.models_security  # noqa: F401

    made = []

    def make(weight: float):
        fd, path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine, expire_on_commit=False)()
        made.append((db, engine, path))
        worker = models.User(email="w@t.mock", full_name="Asha Worker", is_verified=True, role="ASHA")
        db.add(worker)
        db.flush()
        mother = models.Mother(mother_uid="T-M1", registered_by_user_id=worker.id, mother_name="Pallavi")
        db.add(mother)
        db.flush()
        child = models.Child(child_uid="T-C1", mother_id=mother.id, child_name="Riya", gender="Female")
        db.add(child)
        db.flush()
        response = models.FormResponse(
            form_key="growth_monitoring", child_id=child.id, submitted_by_user_id=worker.id,
            assessment_date=date(2026, 11, 10), status="submitted", created_at=SAME_SECOND,
            answers_json=[{"nodeId": "baby_weight", "question": "Baby's weight (kg)", "questionType": "number",
                           "value": str(weight)}])
        db.add(response)
        db.commit()
        assert response.id == 1
        return db

    yield make
    for db, engine, path in made:
        db.close()
        engine.dispose()
        os.unlink(path)


def test_the_same_response_id_in_two_databases_is_read_from_each(database):
    from app.routers.growth import growth_metrics

    first, second = database(7.5), database(4.2)
    assert growth_metrics(first, [1])[1]["weight"] == 7.5
    assert growth_metrics(second, [1])[1]["weight"] == 4.2
    # And the first database's entry is still its own, not overwritten.
    assert growth_metrics(first, [1])[1]["weight"] == 7.5
