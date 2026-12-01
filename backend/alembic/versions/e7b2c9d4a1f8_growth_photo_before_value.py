"""growth check: each photo before its value, both photos required

Revision ID: e7b2c9d4a1f8
Revises: c4d2e8a1f6b3
Create Date: 2026-12-01 14:00:00

Data only. Review of 30 Nov 2026, Dr Rupal: "length photo first then length,
then weight photo first then weight … don't keep a picture as optional" — the
reviewer tallies every value against its photo.

Transforms the growth check's CURRENT default version (whatever questions a
database holds) rather than pasting a frozen copy: `growth_photo` moves to just
before `baby_length`, `weight_photo` to just before `baby_weight`, and both
become required. The result is appended as a new version and made the default;
projects that followed the old default move with it, a project deliberately
pinned to some other version is left alone. A form already in this order with
required photos is left as it is, so the migration is a no-op the second time.
"""
from __future__ import annotations

import copy
import json
from datetime import date
from typing import Sequence, Tuple, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7b2c9d4a1f8"
down_revision: Union[str, Sequence[str], None] = "c4d2e8a1f6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FORM_KEY = "growth_monitoring"
PAIRS = (("growth_photo", "baby_length"), ("weight_photo", "baby_weight"))
DESCRIPTION = "Each photo before its value (length photo → length, scale photo → weight); both photos required."


def photo_first(schema: dict) -> Tuple[dict, bool]:
    """The schema with each photo just before its value and required; and whether anything changed."""
    out = copy.deepcopy(schema or {})
    fields = list(out.get("fields") or [])
    changed = False
    for photo_id, value_id in PAIRS:
        ids = [f.get("id") for f in fields]
        if photo_id not in ids or value_id not in ids:
            continue
        photo = fields.pop(ids.index(photo_id))
        if not photo.get("required"):
            photo = {**photo, "required": True}
            changed = True
        at = [f.get("id") for f in fields].index(value_id)
        if ids.index(photo_id) != at:
            changed = True
        fields.insert(at, photo)
    out["fields"] = fields
    return out, changed


def upgrade() -> None:
    bind = op.get_bind()
    row = bind.execute(sa.text(
        "SELECT d.id, d.default_version_id, v.version_number, v.schema_json "
        "FROM form_definitions d LEFT JOIN form_versions v ON v.id = d.default_version_id "
        "WHERE d.form_key = :k"), {"k": FORM_KEY}).first()
    if row is None or row.default_version_id is None:
        return  # fresh database: the seed already has the photos first
    current = json.loads(row.schema_json) if isinstance(row.schema_json, str) else row.schema_json
    schema, changed = photo_first(current)
    if not changed:
        return
    number = (bind.execute(sa.text(
        "SELECT COALESCE(MAX(version_number), 0) FROM form_versions WHERE form_key = :k"),
        {"k": FORM_KEY}).scalar() or 0) + 1
    changes = ["Moved “Upload photograph of the length measurement” before the length; now required",
               "Moved the weighing-scale photo before the weight; now required"]
    version_id = bind.execute(sa.text(
        "INSERT INTO form_versions (form_key, version_number, created_on, description, "
        "detected_changes, diffed_from_version, schema_json, created_by) "
        "VALUES (:k, :n, :on, :d, CAST(:changes AS JSON), :frm, CAST(:s AS JSON), :by) RETURNING id"),
        {"k": FORM_KEY, "n": number, "on": date(2026, 12, 1), "d": DESCRIPTION,
         "changes": json.dumps(changes, ensure_ascii=False), "frm": row.version_number,
         "s": json.dumps(schema, ensure_ascii=False), "by": "review of 30 Nov 2026 (migration e7b2c9d4a1f8)"}).scalar()
    bind.execute(sa.text(
        "UPDATE form_definitions SET default_version_id = :v, schema_json = CAST(:s AS JSON), version = :n "
        "WHERE id = :id"), {"v": version_id, "s": json.dumps(schema, ensure_ascii=False), "n": number, "id": row.id})
    bind.execute(sa.text(
        "UPDATE form_district_assignments SET version_id = :v WHERE form_key = :k AND version_id = :old"),
        {"v": version_id, "k": FORM_KEY, "old": row.default_version_id})


def downgrade() -> None:
    # Data only; the earlier version stays in the history and an admin can
    # point projects back at it from the Form Builder.
    pass
