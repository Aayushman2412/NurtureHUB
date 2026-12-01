"""Growth check: each photo before its value, both required (review of 30 Nov 2026).

Pins the migration's transform (alembic e7b2c9d4a1f8) and the seed, so a fresh
install and an upgraded database ask the same thing in the same order.
"""
import base64
import importlib.util
import os
from pathlib import Path

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

from app.seed_forms import build_schema  # noqa: E402

_MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "e7b2c9d4a1f8_growth_photo_before_value.py"
_spec = importlib.util.spec_from_file_location("photo_first_migration", _MIGRATION)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)


def _order(schema):
    return [f["id"] for f in schema["fields"] if f["id"] in ("growth_photo", "baby_length", "weight_photo", "baby_weight")]


def test_photos_move_before_their_values_and_become_required():
    old = {"fields": [
        {"id": "measurement_date"}, {"id": "baby_length", "required": True}, {"id": "baby_weight", "required": True},
        {"id": "growth_photo", "required": False}, {"id": "weight_photo", "required": False}, {"id": "breastfed_24h"},
    ]}
    new, changed = migration.photo_first(old)
    assert changed
    assert [f["id"] for f in new["fields"]] == [
        "measurement_date", "growth_photo", "baby_length", "weight_photo", "baby_weight", "breastfed_24h"]
    assert all(f["required"] for f in new["fields"] if f["id"].endswith("_photo"))
    assert old["fields"][3]["required"] is False          # the input is not mutated
    again, changed_again = migration.photo_first(new)
    assert not changed_again and again == new            # a second run changes nothing


def test_the_seed_asks_each_photo_first_and_requires_it():
    schema = build_schema("growth_monitoring")
    assert _order(schema) == ["growth_photo", "baby_length", "weight_photo", "baby_weight"]
    assert all(f["required"] for f in schema["fields"] if f["id"] in ("growth_photo", "weight_photo"))
    assert migration.photo_first(schema)[1] is False      # the seed is already what the migration makes
