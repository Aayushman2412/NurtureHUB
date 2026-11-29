"""
The level drill-down (review of 29 Nov 2026, Dr Nandish: "a page where state
level matrixes are there, next district, next block, next an individual
learner and ultimately one learner one case summary").

One row per learner: where the learner works (state → district → block) and
their adoptions rolled up from the growth summary rows (routers/growth.py
`_summary_rows`): mothers, babies by adoption type, forms done against the
forms the programme rules expect, and how many babies' latest measurement is
moderately or severely underweight, stunted or wasted. The admin page groups
these rows level by level; its last two levels are the existing learner
summary and case pages. Only counts leave this module — no mother or child
identifier.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import case, exists, func
from sqlalchemy.orm import Session, joinedload

from app import models

# The growth grade of the latest visit that counts as a problem: the analysts'
# "Moderate …" and "Severe …" categories (routers/growth.py Z_CATEGORY_NAMES).
LOW_GRADES = ("Moderate", "Severe")
GRADE_COUNTS = {"wfaz": "underweight", "hfaz": "stunted", "wfhz": "wasted"}
ADOPTION_TYPES = ("anc", "pnc_lt5", "pnc_ge5")


def learner_places(db: Session) -> List[Dict[str, Any]]:
    """Every learner (non-admin user) with the names of where they work."""
    users = (db.query(models.User)
             .options(joinedload(models.User.state), joinedload(models.User.district_rel),
                      joinedload(models.User.block))
             .filter(models.User.is_admin.is_(False)).all())
    return [{
        "id": u.id, "name": u.full_name or u.email,
        "state_id": u.state_id, "state": u.state.name if u.state else None,
        "district_id": u.district_id,
        "district": (u.district_rel.name if u.district_rel else None) or u.district,
        "block_id": u.block_id, "block": u.block.name if u.block else None,
    } for u in users]


def mother_counts(db: Session) -> Dict[int, Dict[str, int]]:
    """Per learner: mothers adopted, still pregnant (no baby yet), dropped out."""
    no_baby = ~exists().where(models.Child.mother_id == models.Mother.id)
    rows = (db.query(models.Mother.registered_by_user_id,
                     func.count(models.Mother.id),
                     func.sum(case((no_baby, 1), else_=0)),
                     func.sum(case((models.Mother.dropped_out_on.isnot(None), 1), else_=0)))
            .filter(models.Mother.registered_by_user_id.isnot(None))
            .group_by(models.Mother.registered_by_user_id).all())
    return {lid: {"mothers": int(n or 0), "pregnant": int(p or 0), "dropped": int(d or 0)}
            for lid, n, p, d in rows}


def _blank(place: Dict[str, Any], mothers: Optional[Dict[str, int]]) -> Dict[str, Any]:
    return {**place, **(mothers or {"mothers": 0, "pregnant": 0, "dropped": 0}),
            "babies": 0, "types": {t: 0 for t in ADOPTION_TYPES},
            "forms_expected": 0, "forms_done": 0, "measured": 0,
            **{name: 0 for name in GRADE_COUNTS.values()}}


def _is_low(grade: Optional[str]) -> bool:
    return bool(grade) and grade.startswith(LOW_GRADES)


def _add_case(acc: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    """`acc` with one more baby (a growth summary row) counted in."""
    total = row["activities"]["total"]
    kind = row["case_details"].get("adoption_type")
    latest = {m: ((row.get("categories") or {}).get(m) or {}).get("lv") for m in GRADE_COUNTS}
    expected_known = total.get("expected") is not None
    return {
        **acc,
        "babies": acc["babies"] + 1,
        "types": {**acc["types"], **({kind: acc["types"][kind] + 1} if kind in acc["types"] else {})},
        # Done is counted only where expected is known, so done ÷ expected is a fair share.
        "forms_expected": acc["forms_expected"] + (total["expected"] if expected_known else 0),
        "forms_done": acc["forms_done"] + (total["actual"] if expected_known else 0),
        "measured": acc["measured"] + (1 if any(latest.values()) else 0),
        **{name: acc[name] + (1 if _is_low(latest[m]) else 0) for m, name in GRADE_COUNTS.items()},
    }


def learner_levels(places: List[Dict[str, Any]], summary_rows: List[Dict[str, Any]],
                   mothers: Dict[int, Dict[str, int]]) -> List[Dict[str, Any]]:
    """One row per learner: their place plus their adoptions rolled up."""
    out = {p["id"]: _blank(p, mothers.get(p["id"])) for p in places}
    for row in summary_rows:
        lid = row.get("learner_id")
        if lid in out:
            out[lid] = _add_case(out[lid], row)
    return list(out.values())
