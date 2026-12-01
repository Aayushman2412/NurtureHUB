"""breastfeeding: the cross-cradle-hold assessment, pinned to Chandrapur only

Revision ID: f3a8b1c6d2e9
Revises: e7b2c9d4a1f8
Create Date: 2026-12-01 19:00:00

Data only. The breastfeeding assessment as Dr Rupal's "English logical framework
— cross-cradle hold" (1 Dec 2026): 31 points in 5 sections (preparation,
position, contouring, latching, counselling), each with the favourable and the
unfavourable observation, and for the unfavourable one the improvement advice
with the YouTube clip at the framework's exact time window (further clips of the
same point are listed in the message).

Built from the framework through the Form Builder's own Excel import
(app/form_excel.py) and frozen in data/bf_cross_cradle_2026_12_01.json, so it
is the same on every database. Question ids are the breastfeeding form's own
(the LAP drop-out rule keys on them); "fingers 3 fingers away from the nipple"
is new (bf_finger_distance).

Added as a NEW, non-default version and pinned to the Chandrapur project only:
every other project keeps the version it had. Run twice, it changes nothing.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3a8b1c6d2e9"
down_revision: Union[str, Sequence[str], None] = "e7b2c9d4a1f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FORM_KEY = "breastfeeding"
PROJECT_SLUG = "chandrapur"
SNAPSHOT = Path(__file__).parent / "data" / "bf_cross_cradle_2026_12_01.json"
MARK = "cross-cradle framework (migration f3a8b1c6d2e9)"
DESCRIPTION = ("Cross-cradle hold — Dr Rupal's logical framework: 31 points, each wrong answer with its "
               "improvement and video clip. For Chandrapur.")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM form_definitions WHERE form_key = :k"), {"k": FORM_KEY}).first() is None:
        return  # fresh database without the form yet
    project = bind.execute(sa.text("SELECT id FROM program_districts WHERE slug = :s"), {"s": PROJECT_SLUG}).first()
    if project is None:
        return  # no Chandrapur project on this database
    version_id = bind.execute(sa.text(
        "SELECT id FROM form_versions WHERE form_key = :k AND created_by = :by"), {"k": FORM_KEY, "by": MARK}).scalar()
    if version_id is None:
        schema = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        number = (bind.execute(sa.text(
            "SELECT COALESCE(MAX(version_number), 0) FROM form_versions WHERE form_key = :k"),
            {"k": FORM_KEY}).scalar() or 0) + 1
        default = bind.execute(sa.text(
            "SELECT v.version_number FROM form_definitions d JOIN form_versions v ON v.id = d.default_version_id "
            "WHERE d.form_key = :k"), {"k": FORM_KEY}).scalar()
        version_id = bind.execute(sa.text(
            "INSERT INTO form_versions (form_key, version_number, created_on, description, "
            "detected_changes, diffed_from_version, schema_json, created_by) "
            "VALUES (:k, :n, :on, :d, CAST(:changes AS JSON), :frm, CAST(:s AS JSON), :by) RETURNING id"),
            {"k": FORM_KEY, "n": number, "on": date(2026, 12, 1), "d": DESCRIPTION,
             "changes": json.dumps(["Cross-cradle framework: 31 points with improvement and video clip per wrong answer",
                                    "Added “Distance of the fingers from the nipple”"], ensure_ascii=False),
             "frm": default, "s": json.dumps(schema, ensure_ascii=False), "by": MARK}).scalar()
    pinned = bind.execute(sa.text(
        "UPDATE form_district_assignments SET version_id = :v, assigned_by = :by "
        "WHERE form_key = :k AND program_district_id = :p"),
        {"v": version_id, "by": MARK, "k": FORM_KEY, "p": project.id}).rowcount
    if not pinned:
        bind.execute(sa.text(
            "INSERT INTO form_district_assignments (form_key, program_district_id, version_id, assigned_by) "
            "VALUES (:k, :p, :v, :by)"), {"k": FORM_KEY, "p": project.id, "v": version_id, "by": MARK})


def downgrade() -> None:
    # Data only: an admin can point Chandrapur back at any earlier version from the Form Builder.
    pass
