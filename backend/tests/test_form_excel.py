"""Flow forms as Excel and back (app/form_excel.py, review of 30 Nov 2026)."""
import base64
import io
import os

import pytest

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

from app import form_excel as fx  # noqa: E402
from app.routers.admin_forms import _validate_schema  # noqa: E402
from app.seed_forms import build_schema  # noqa: E402


def _roundtrip(schema):
    buf = io.BytesIO()
    fx.build_workbook("Form", schema).save(buf)
    return _validate_schema("flow", fx.schema_from_rows(fx.read_workbook(buf.getvalue()), schema))


def _shape(schema):
    """What a learner meets: every node/child id, its kind, options (label, verdict, action, next)."""
    out = {}
    for n in schema["nodes"].values():
        for q in [n, *(n.get("children") or [])]:
            out[q["id"]] = (q.get("kind"), q.get("questionType"), q.get("title"), q.get("required"),
                            [(o["label"], o.get("verdict"), (o.get("action") or {}).get("type"),
                              (o.get("action") or {}).get("url"), o.get("next"), o.get("exclusive"))
                             for o in q.get("options") or []])
    return schema["startNodeId"], out


@pytest.mark.parametrize("form_key", ["breastfeeding", "complementary_feeding"])
def test_a_real_form_survives_excel_and_back(form_key):
    original = _validate_schema("flow", build_schema(form_key))
    assert _shape(_roundtrip(original)) == _shape(original)


def _rows(*rows):
    keys = [k for k, *_ in fx.COLUMNS]
    return [(i + 2, dict(zip(keys, r))) for i, r in enumerate(rows)]


def test_a_new_sheet_builds_branching_and_a_10_second_clip():
    sheet = _rows(
        ("q1", "", "", "Is the mother breastfeeding?", "", "single", "", "", "Yes", "", "green", "", "", "", "", "", "", ""),
        ("", "", "", "", "", "", "", "", "No", "", "red", "", "video", "Restart feeding", "https://youtu.be/abc", 95, 105, "q3"),
        ("q2", "", "", "How many times a day?", "", "number", "", "", "", "", "", "", "", "", "", "", "", ""),
        ("q3", "", "", "Date", "", "date", "No", "", "", "", "", "", "", "", "", "", "", ""),
    )
    schema = _validate_schema("flow", fx.schema_from_rows(sheet))
    q1 = schema["nodes"]["q1"]
    assert schema["startNodeId"] == "q1" and q1["next"] == "q2" and schema["nodes"]["q3"]["required"] is False
    no = q1["options"][1]
    assert (no["verdict"], no["next"], no["action"]["type"], no["action"]["startSeconds"], no["action"]["endSeconds"]) == \
        ("red", "q3", "video", 95.0, 105.0)


def test_every_problem_is_reported_with_its_row():
    sheet = _rows(
        ("q1", "", "", "Q", "", "single", "", "", "Yes", "", "purple", "", "", "", "", "", "", "nowhere"),
        ("q1", "", "", "Q again", "", "dropdown", "", "", "", "", "", "", "", "", "", "", "", ""),
    )
    with pytest.raises(fx.SheetError) as err:
        fx.schema_from_rows(sheet)
    text = " | ".join(err.value.problems)
    assert "Row 2: verdict 'purple'" in text and "answer type 'dropdown'" in text
    assert "used twice" in text and "Go to 'nowhere'" in text
