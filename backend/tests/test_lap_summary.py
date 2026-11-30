"""The LAP chart's numbers (app/lap_summary.py) are the spec's numbers
(docs/visit-protocol-2026-11.md). A rule changed in code fails here, so the
spec — and what stakeholders are shown — is updated with it."""
import base64
import os

os.environ.setdefault("APP_ENV", "development")
_TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode().rstrip("=")
os.environ.setdefault("PHI_ENCRYPTION_KEYS", f"v1:{_TEST_KEY}")
os.environ.setdefault("PHI_ENCRYPTION_ACTIVE_KEY", "v1")
os.environ.setdefault("PHI_INDEX_KEY", "test-index-key-not-for-production")
os.environ.setdefault("AUDIT_HMAC_KEY", "test-audit-key-not-for-production-0123456789")

from app.lap_summary import lap_summary  # noqa: E402


def test_schedule_matches_the_spec():
    s = lap_summary()["schedule"]
    assert s["b2_days"] == [0, 1, 2, 3, 5, 7, 10, 12, 14, 21, 28, 42]
    assert s["cf_days"] == [0, 5, 10, 15, 30, 45, 60]
    assert (s["split_days"], s["anc_every_days"], s["delivery_question_from_weeks"], s["tolerance_days"]) == (180, 15, 35, 2)
    # The code's form keys: mf = MF, chf = ChF, gm = CG, anc = AF, protein = PF.
    assert s["registration"] == {"anc": ["mf", "anc", "protein"], "pnc_lt": ["mf", "chf", "gm", "bf", "protein"],
                                 "pnc_ge": ["mf", "chf", "gm", "bf", "cf", "protein"]}
    assert (s["delivery_path"], s["no_delivery_path"]) == (["chf", "gm", "bf", "protein"], ["anc", "protein"])


def test_feeding_and_growth_rules_match_the_spec():
    summary = lap_summary()
    f, g = summary["feeding"], summary["growth"]
    assert (f["bf_forms_target"], f["bf_p30_z"], f["drop_out_after_visits"]) == (5, -0.52, 2)
    assert (f["pf_every_days"], f["pf_min_gap_days"], f["pf_total_g"], f["pf_hq_g"]) == (15, 10, 80.0, 40.0)
    assert [t["min_score"] for t in g["tiers"]] == [9.0, 3.0, 1.5]
    assert (g["faltering_below"], g["catch_up_above"], g["loss_refer"], g["loss_revisit"]) == (-0.67, 0.67, 0.10, 0.05)
