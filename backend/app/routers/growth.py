"""Growth-monitoring (LAP) chart endpoints.

Derives per-child visit series from submitted form responses: a *visit* is the
set of responses sharing (child, assessment_date). Weight/length come from the
``growth_monitoring`` flat form; the breastfeeding / complementary_feeding
responses filed the same day determine the visit's "sources" combination, which
the charts color-code. Percentile backgrounds come from the WHO standards
tables (see app/who_growth.py).

Endpoints:
- GET /api/growth/standards            → WHO percentile curves (public reference data)
- GET /api/growth/my-cases             → the logged-in learner's cases
- GET /api/admin/growth/monitor        → all learner-mother-child cases (admin, ?district=)
- GET /api/admin/growth/responses/{id} → response detail for the visit modal (admin;
                                         learners use GET /api/forms/responses/{id})

Admin endpoints live under /api/admin/* because the frontend axios client
attaches the admin JWT only to that prefix.
"""

import threading
import weakref
from collections import defaultdict
from datetime import date
from io import BytesIO
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, joinedload

from app import growth_summary_mock as gsm  # MOCK: summary-table demo values (removable)
from app import levels, models, projects
from app.masd import rules as masd_rules
from app.masd.engine import ChildIn, MotherIn, classify
from app.database import get_db
from app.config import settings
from app.dependencies import get_verified_user, get_current_admin, require_phi_access
from app.rate_limit import limiter, principal_key
from app.security import phi
from app.security import pseudonym
from app.routers.forms import PROTEIN_HIGH_TOTAL_G, _serialize_detail
from app.who_growth import percentile_curves, zscore_for_value

router = APIRouter(
    prefix="/api/growth", tags=["growth"],
    dependencies=[Depends(require_phi_access)],
)
admin_router = APIRouter(
    prefix="/api/admin/growth", tags=["admin-growth"],
    dependencies=[Depends(require_phi_access)],
)

GROWTH_FORM_KEY = "growth_monitoring"
VISIT_FORM_KEYS = ("growth_monitoring", "breastfeeding", "complementary_feeding")

# Plausible measurement ranges (kg / cm) — reject a mis-matched number field
# (the admin can rename/re-create fields, so extraction is heuristic).
WEIGHT_RANGE = (0.5, 35.0)
LENGTH_RANGE = (25.0, 130.0)


# ── Visit-series assembly ────────────────────────────────────────────────────

def _extract_metrics(answers_json: Any) -> Dict[str, Optional[float]]:
    """Pull the weight/length measurements out of a growth response's answer
    snapshots. The growth form is admin-editable, so fields are matched by
    id/label (contains "weight" / "length"|"height") with a range sanity check
    rather than by a hardcoded field id."""
    metrics: Dict[str, Optional[float]] = {"weight": None, "length": None}
    for snap in answers_json or []:
        if not isinstance(snap, dict) or not snap.get("value"):
            continue
        if snap.get("questionType") not in (None, "number"):
            continue
        key = f"{snap.get('nodeId') or ''} {snap.get('question') or ''}".lower()
        try:
            value = float(snap["value"])
        except (TypeError, ValueError):
            continue
        if "weight" in key and metrics["weight"] is None:
            if WEIGHT_RANGE[0] <= value <= WEIGHT_RANGE[1]:
                metrics["weight"] = value
        elif ("length" in key or "height" in key) and metrics["length"] is None:
            if LENGTH_RANGE[0] <= value <= LENGTH_RANGE[1]:
                metrics["length"] = value
    return metrics


# Only the numeric answers of each growth response, pulled out in SQL: loading
# and JSON-decoding every whole answer blob in Python was most of the growth
# monitor's load time (~22k blobs → ~1.6 s of a ~3 s request).
_NUMERIC_ANSWERS_SQL = text("""
    SELECT fr.id, e->>'nodeId', e->>'question', e->>'questionType', e->>'value'
    FROM form_responses fr
    CROSS JOIN LATERAL json_array_elements(
        CASE WHEN json_typeof(fr.answers_json) = 'array' THEN fr.answers_json ELSE '[]'::json END
    ) AS e
    WHERE fr.id = ANY(:ids)
      AND COALESCE(e->>'questionType', 'number') = 'number'
      AND COALESCE(e->>'value', '') <> ''
""")


# engine -> response id -> (edit stamp, metrics). A submitted response's weight
# and length only change when the form is edited, which moves updated_at, so
# the stamp keeps one database's entries honest. Per worker process; bounded.
#
# Kept per engine because a response id is only unique within one database:
# the test suite builds a fresh SQLite file per test, each numbering its
# responses from 1, and SQLite's created_at has whole-second resolution — two
# tests in the same second shared (id, stamp), and the later one read the
# earlier one's weights. Weakly keyed, so a discarded engine's entries go too.
_MetricsCache = Dict[int, Tuple[Any, Dict[str, Optional[float]]]]
_METRICS_CACHE: "weakref.WeakKeyDictionary[Engine, _MetricsCache]" = weakref.WeakKeyDictionary()
_METRICS_CACHE_MAX = 250_000
_METRICS_LOCK = threading.Lock()


def _metrics_cache_for(db: Session) -> _MetricsCache:
    """This database's cache (its engine's), created on first use."""
    engine = db.get_bind().engine
    with _METRICS_LOCK:
        return _METRICS_CACHE.setdefault(engine, {})


def _read_metrics(db: Session, response_ids: List[int]) -> Dict[int, Dict[str, Optional[float]]]:
    """Weight/length straight from the answers. On Postgres only the numeric
    answers leave the database; elsewhere (the SQLite tests) the whole blob is
    read. Both go through _extract_metrics, so they cannot disagree."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        snaps: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for start in range(0, len(response_ids), 5000):
            for rid, node, question, qtype, value in db.execute(
                _NUMERIC_ANSWERS_SQL, {"ids": response_ids[start:start + 5000]}
            ):
                snaps[rid].append({"nodeId": node, "question": question, "questionType": qtype, "value": value})
        return {rid: _extract_metrics(snaps.get(rid, [])) for rid in response_ids}
    out: Dict[int, Dict[str, Optional[float]]] = {}
    for start in range(0, len(response_ids), 2000):
        for rid, answers in (
            db.query(models.FormResponse.id, models.FormResponse.answers_json)
            .filter(models.FormResponse.id.in_(response_ids[start:start + 2000]))
            .all()
        ):
            out[rid] = _extract_metrics(answers)
    return out


def growth_metrics(db: Session, response_ids: List[int]) -> Dict[int, Dict[str, Optional[float]]]:
    """Weight and length of each growth response, keyed by response id.

    Reading them means parsing every growth form's answers — most of the growth
    monitor's (and the MASD report's) load time — so they are cached per
    response and re-read only for new or edited responses.
    """
    if not response_ids:
        return {}
    stamps: Dict[int, Any] = {}
    for start in range(0, len(response_ids), 5000):
        for rid, created, updated in (
            db.query(models.FormResponse.id, models.FormResponse.created_at, models.FormResponse.updated_at)
            .filter(models.FormResponse.id.in_(response_ids[start:start + 5000]))
            .all()
        ):
            stamps[rid] = updated or created
    cache = _metrics_cache_for(db)
    out: Dict[int, Dict[str, Optional[float]]] = {}
    missing: List[int] = []
    for rid in response_ids:
        hit = cache.get(rid)
        if hit is not None and rid in stamps and hit[0] == stamps[rid]:
            out[rid] = hit[1]
        else:
            missing.append(rid)
    if missing:
        fresh = _read_metrics(db, missing)
        out.update(fresh)
        with _METRICS_LOCK:
            if len(cache) + len(fresh) > _METRICS_CACHE_MAX:
                cache.clear()
            for rid, metrics in fresh.items():
                if rid in stamps:
                    cache[rid] = (stamps[rid], metrics)
    return out


def _build_cases(
    db: Session,
    *,
    user_id: Optional[int] = None,
    district_slug: Optional[str] = None,
    role: Optional[str] = None,
    department: Optional[str] = None,
    learner_category: Optional[str] = None,
    learner_id: Optional[int] = None,
    learner_ids: Optional[List[int]] = None,
    child_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """One case per child: identity of the learner-mother-child triple plus the
    chronological visit series. Children without visits are included (they show
    as empty cases and let the UI offer the pair in filters).

    The learner is LEFT-joined: a mother's registered_by_user_id is nullable
    (ondelete=SET NULL), so a child whose registering account was removed still
    appears — as an orphaned case with learner=None — rather than silently
    vanishing from the admin monitor.
    """
    rows = (
        db.query(
            models.Child.id, models.Child.child_uid, models.Child.child_name,
            models.Child.gender, models.Child.dob, models.Child.birth_weight,
            models.Child.birth_length, models.Child.adoption_date,
            models.Mother.id, models.Mother.mother_uid, models.Mother.mother_name,
            models.User.id, models.User.full_name, models.User.email,
            models.User.role, models.User.department,
            models.ProgramDistrict.name,
            models.Mother.adoption_date, models.Mother.lmp, models.User.program_district_id,
            models.Mother.created_at,
        )
        .join(models.Mother, models.Child.mother_id == models.Mother.id)
        .outerjoin(models.User, models.Mother.registered_by_user_id == models.User.id)
        .outerjoin(models.ProgramDistrict, models.User.program_district_id == models.ProgramDistrict.id)
    )
    if user_id is not None:
        # scope by the FK column so my-cases semantics are unchanged
        rows = rows.filter(models.Mother.registered_by_user_id == user_id)
    if learner_id is not None:
        rows = rows.filter(models.User.id == learner_id)
    if learner_ids:
        # Hand-picked set of learners (admin monitor multi-select). An empty
        # list means "no narrowing", never "match nothing".
        rows = rows.filter(models.User.id.in_(learner_ids))
    if child_id is not None:
        rows = rows.filter(models.Child.id == child_id)
    if learner_category:
        # Many learners share a category, so this narrows to that whole group.
        rows = rows.filter(models.User.learner_category == learner_category)
    if role:
        rows = rows.filter(models.User.role == role)
    # department is resolved (mock-fillable) after the query, so it's filtered below.
    if district_slug:
        pd = (
            db.query(models.ProgramDistrict)
            .filter(models.ProgramDistrict.slug == district_slug)
            .first()
        )
        if not pd:
            return []
        # A state project covers its district projects' learners too.
        rows = rows.filter(models.User.program_district_id.in_(projects.member_project_ids(db, pd)))
    rows = rows.order_by(models.User.full_name, models.Mother.mother_name, models.Child.id).all()

    cases: Dict[int, Dict[str, Any]] = {}
    for (child_id, child_uid, child_name, gender, dob, birth_weight, birth_length, adoption_date,
         mother_id, mother_uid, mother_name,
         l_user_id, learner_name, learner_email, learner_role, learner_department,
         district_name, mother_adopted, mother_lmp, project_id, mother_created) in rows:
        cases[child_id] = {
            "child": {
                "id": child_id,
                "uid": child_uid,
                "name": child_name,
                "gender": gender,
                "dob": dob.isoformat() if dob else None,
                "birth_weight": birth_weight,
                "birth_length": birth_length,
                "adoption_date": adoption_date.isoformat() if adoption_date else None,
            },
            "mother": {"id": mother_id, "uid": mother_uid, "name": mother_name,
                       "adoption_date": mother_adopted.isoformat() if mother_adopted else None,
                       # The day she was registered: the adoption date when none
                       # was entered, as the MASD rules take it (engine.classify).
                       "created_on": mother_created.date().isoformat() if mother_created else None,
                       "lmp": mother_lmp.isoformat() if mother_lmp else None},
            "project_id": project_id,
            # ANC / PNC <5M / PNC ≥5M by the MASD rule, for the learner's
            # adoption-type filter on the charts (review of 19 Oct 2026).
            "adoption_type": classify(
                MotherIn(id=mother_id, learner_id=l_user_id, adoption_date=mother_adopted or adoption_date,
                         lmp=mother_lmp, created_on=mother_created.date() if mother_created else None),
                [ChildIn(id=child_id, mother_id=mother_id, dob=dob, adoption_date=adoption_date)])[0],
            "learner": (
                {
                    "id": l_user_id,
                    "name": learner_name or learner_email,
                    "email": learner_email,
                    "role": learner_role,
                    "department": learner_department,
                    "district": district_name,
                }
                if l_user_id is not None
                else {"id": None, "name": None, "email": None,
                      "role": None, "department": None, "district": district_name}
            ),
            "visits": [],
        }

    # Department is mock-fillable (demo learners have none); resolve it here so the
    # value is identical across the table, the charts and the filter dropdown, then
    # apply the department filter on the resolved value.
    for case in cases.values():
        case["learner"]["department"] = gsm.resolved_department(  # MOCK: department fill
            case["learner"]["id"], case["learner"]["department"]
        )
    if department:
        cases = {cid: c for cid, c in cases.items() if c["learner"]["department"] == department}

    if not cases:
        return []

    child_ids = list(cases.keys())

    # Visit skeleton: which forms were filed per (child, date). Column-pruned —
    # the JSON answer blobs are NOT loaded here (they can be large, and BF/CF
    # blobs are never parsed for the chart).
    visit_rows = (
        db.query(
            models.FormResponse.child_id,
            models.FormResponse.assessment_date,
            models.FormResponse.form_key,
            models.FormResponse.id,
        )
        .filter(
            models.FormResponse.child_id.in_(child_ids),
            models.FormResponse.form_key.in_(VISIT_FORM_KEYS),
            models.FormResponse.status == "submitted",
        )
        .order_by(models.FormResponse.assessment_date, models.FormResponse.id)
        .all()
    )

    # Weight/length come only from growth responses, so load answers_json for
    # just those rows (one narrow query) instead of every visit form.
    growth_ids = [rid for (_, _, fk, rid) in visit_rows if fk == GROWTH_FORM_KEY]
    metrics_by_response = growth_metrics(db, growth_ids)

    # visit key = (child_id, assessment_date)
    visits: Dict[tuple, Dict[str, Any]] = defaultdict(lambda: {"forms": {}, "weight": None, "length": None})
    for child_id, assessment_date, form_key, response_id in visit_rows:
        if not assessment_date:
            continue
        visit = visits[(child_id, assessment_date)]
        visit["forms"][form_key] = response_id
        if form_key == GROWTH_FORM_KEY:
            metrics = metrics_by_response.get(response_id, {"weight": None, "length": None})
            visit["weight"] = metrics["weight"]
            visit["length"] = metrics["length"]

    for (child_id, visit_date), visit in sorted(visits.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        case = cases.get(child_id)
        if case is None:
            continue
        dob_iso = case["child"]["dob"]
        age_days = None
        if dob_iso:
            age_days = (visit_date - date.fromisoformat(dob_iso)).days
        case["visits"].append({
            "date": visit_date.isoformat(),
            "age_days": age_days,
            "weight": visit["weight"],
            "length": visit["length"],
            "sources": sorted(visit["forms"].keys()),
            "forms": visit["forms"],
        })

    return list(cases.values())


# ── Learner-level summary table ──────────────────────────────────────────────
#
# One row per learner-mother-child case. Everything below is REAL except the
# adoption *type*, the *expected* activity counts, and z-score fallbacks, which
# come from app.growth_summary_mock (grep "# MOCK:") and vanish when
# GROWTH_SUMMARY_MOCK=false.

_SEX_KEY = {"male": "boys", "boys": "boys", "female": "girls", "girls": "girls"}


def _sex_key(gender: Optional[str]) -> Optional[str]:
    return _SEX_KEY.get((gender or "").strip().lower())


def _pick_bal(items: List[Any]) -> tuple:
    """Baseline / Assessment (mid) / Last from a chronological list."""
    if not items:
        return (None, None, None)
    return (items[0], items[len(items) // 2], items[-1])


def _activity_block(expected: Optional[int], actual: int) -> Dict[str, Any]:
    """Expected / Actual / Incomplete counts + percentages for one form group."""
    incomplete = max(expected - actual, 0) if expected is not None else None
    return {
        "expected": expected,
        "actual": actual,
        "incomplete": incomplete,
        "actual_pct": round(100 * actual / expected) if expected else None,
        "incomplete_pct": round(100 * incomplete / expected) if expected else None,
    }


def _visit_z(indicator: str, sex: Optional[str], visit: Optional[Dict[str, Any]]) -> Optional[float]:
    """One visit's z for an indicator.

    wfa: weight at age; lfa: length at age; wfl: weight at LENGTH (the WHO
    weight-for-height table is indexed by length-cm, not age).
    """
    if not visit or not sex:
        return None
    if indicator == "wfa":
        x, value = visit["age_days"], visit["weight"]
    elif indicator == "lfa":
        x, value = visit["age_days"], visit["length"]
    else:  # wfl
        x, value = visit["length"], visit["weight"]
    if x is None:
        return None
    return zscore_for_value(indicator, sex, x, value)


def _z_triplet(child_id: int, sex: Optional[str], visits: List[Dict[str, Any]],
               indicator: str) -> Dict[str, Optional[float]]:
    """WFAz/HFAz/WFHz at Baseline / Assessment / Last visit.

    A case with no measurement yet gets None, never a stand-in: a z-score reads
    as a clinical finding, and inventing one made the outcomes chart show bars
    for a child whose z-trend plots (which only ever plot real visits) correctly
    said "no measurements yet". Demo fall-backs are fine for programme config
    like expected counts; they are not fine for anthropometry.
    """
    bv, av, lv = _pick_bal(visits)
    return {
        label: _visit_z(indicator, sex, visit)
        for label, visit in (("bv", bv), ("av", av), ("lv", lv))
    }


def _tranche_starts_by_project(db: Session) -> Dict[int, List[date]]:
    """The days each project's tranches of adoption opened — its MASD target
    steps, saved or default — so a case's tranche reads as on the dashboard."""
    saved = {s.program_district_id: s for s in db.query(models.MasdProjectSettings).all()}
    out: Dict[int, List[date]] = {}
    for p in db.query(models.ProgramDistrict).all():
        s = saved.get(p.id)
        steps = (s.targets_json if s and s.targets_json else
                 masd_rules.default_targets(p.slug, s.training_date if s else None, s.tranche2_start if s else None))
        days = sorted(date.fromisoformat(x["from"]) for x in steps if x.get("from"))
        if days:
            out[p.id] = days
    return out


MOTHER_FORM_KEYS = {masd_rules.ACTIVITY_FORMS["anc"]: "anc", masd_rules.ACTIVITY_FORMS["protein"]: "protein"}


def _mother_form_counts(db: Session, mother_ids: List[int]) -> Dict[int, Dict[str, int]]:
    """Submitted antenatal and protein checks per mother (mother-level forms,
    so they are not among a child's visits)."""
    out: Dict[int, Dict[str, int]] = defaultdict(lambda: {"anc": 0, "protein": 0})
    for start in range(0, len(mother_ids), 1000):
        chunk = mother_ids[start:start + 1000]
        for mid, key, n in (
            db.query(models.FormResponse.mother_id, models.FormResponse.form_key,
                     func.count(models.FormResponse.id))
            .filter(models.FormResponse.mother_id.in_(chunk),
                    models.FormResponse.status == "submitted",
                    models.FormResponse.form_key.in_(tuple(MOTHER_FORM_KEYS)))
            .group_by(models.FormResponse.mother_id, models.FormResponse.form_key)
        ):
            out[mid][MOTHER_FORM_KEYS[key]] += n
    return out


def _identifiers(db: Session, cases: List[Dict[str, Any]]) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """Who and where each case is (review of 5 Oct 2026): the learner's user
    ID, mobile, cadre, block and district; the mother's ID, village, block,
    district and health facility. Names only — read once for the whole table."""
    learner_ids = sorted({c["learner"]["id"] for c in cases if c["learner"].get("id")})
    mother_ids = sorted({c["mother"]["id"] for c in cases if c.get("mother")})
    learners: Dict[int, Dict[str, Any]] = {}
    for u in (db.query(models.User).options(
            joinedload(models.User.designation_rel), joinedload(models.User.block),
            joinedload(models.User.district_rel), joinedload(models.User.facility),
    ).filter(models.User.id.in_(learner_ids)).all() if learner_ids else []):
        learners[u.id] = {
            "mobile": u.phone,
            "cadre": (u.designation_rel.name if u.designation_rel else None) or u.designation_other or u.role,
            "block": u.block.name if u.block else None,
            "district": (u.district_rel.name if u.district_rel else None) or u.district,
            "facility": (u.facility.name if u.facility else None) or u.work_center_name,
        }
    mothers: Dict[int, Dict[str, Any]] = {}
    for m in (db.query(models.Mother).options(
            joinedload(models.Mother.district), joinedload(models.Mother.taluk),
            joinedload(models.Mother.hwc), joinedload(models.Mother.phc),
    ).filter(models.Mother.id.in_(mother_ids)).all() if mother_ids else []):
        mothers[m.id] = {
            "village": m.village,
            "block": m.taluk.name if m.taluk else None,
            "district": m.district.name if m.district else None,
            "hwc": (m.hwc.name if m.hwc else None) or m.hwc_other,
            "phc": m.phc.name if m.phc else None,
        }
    return {"learners": learners, "mothers": mothers}


def _rules_context(db: Session, cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the summary rows need beyond the cases: the days each project's
    tranches opened, the expected-forms table, the mothers' own checks and
    the cases' identifiers."""
    from app.masd.data import expected_forms_for
    mother_ids = sorted({c["mother"]["id"] for c in cases if c.get("mother")})
    return {"tranches": _tranche_starts_by_project(db), "table": expected_forms_for(db)[0],
            "mother_counts": _mother_form_counts(db, mother_ids), "ids": _identifiers(db, cases)}


def _adoption(case: Dict[str, Any], tranche_starts: Optional[List[date]], today: date,
              table: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Adoption type, tranche and expected counts for one case, by the MASD
    programme rules (app/masd/rules.py) — the same rules the MASD dashboard
    applies, so the two screens agree on what a case "should" have had.

    Expected counts follow the case's OWN follow-up (masd_rules.case_expected):
    antenatal and protein checks every 15 days while pregnant, growth and
    breastfeeding by the expected-forms table from the baby's adoption (breast-
    feeding only before 195 days of age), complementary feeding by age from 195
    days. The follow-up segments come back too.
    """
    child, mother, learner = case["child"], case["mother"], case["learner"]
    d = lambda iso: date.fromisoformat(iso) if iso else None  # noqa: E731
    # No adoption date entered: the day the mother was registered, exactly as the
    # MASD dashboard and the learner's My work take it — otherwise the case page
    # shows no expected counts for a case the dashboard counts (review of 18
    # Oct 2026: "why is expected count nil?").
    m_in = MotherIn(id=mother["id"], learner_id=learner.get("id"),
                    adoption_date=d(mother.get("adoption_date")) or d(child["adoption_date"]),
                    lmp=d(mother.get("lmp")), created_on=d(mother.get("created_on")))
    c_in = ChildIn(id=child["id"], mother_id=mother["id"], dob=d(child["dob"]),
                   adoption_date=d(child["adoption_date"]))
    atype, _ = classify(m_in, [c_in])
    anchor = m_in.adoption_date or m_in.created_on
    if atype == masd_rules.UNKNOWN or anchor is None:
        return {"type": None, "tranche": None, "expected": None, "anchor": anchor, "segments": {}}
    tranche = max(1, sum(1 for d in tranche_starts or [] if d <= anchor))
    is_nurse = masd_rules.role_group(learner.get("role")) == masd_rules.NURSING_STAFF
    e = masd_rules.case_expected(
        table or masd_rules.default_expected_forms(), mother_adopted=anchor, lmp=m_in.lmp,
        dob=c_in.dob, baby_adopted=c_in.adoption_date, end=today, is_nurse=is_nurse)
    expected = {"cg": e["gm"], "bf": e["bf"], "cf": e["cf"], "anc": e["anc"], "protein": e["protein"]}
    segments = {k: e[k] for k in ("fu_pregnancy", "fu_baby", "fu_to_195", "fu_from_195", "fu_from_150")}
    return {"type": atype, "tranche": tranche, "expected": expected, "anchor": anchor, "segments": segments}


# The analysts' grading of a z-score (as in the raw-data files): normal from
# −1, mild below −1, moderate below −2, severe below −3.
Z_CATEGORY_NAMES = {
    "wfaz": ("Normal", "Mild underweight", "Moderate underweight (MUW)", "Severe underweight (SUW)"),
    "hfaz": ("Normal", "Mild stunting", "Moderate stunting", "Severe stunting"),
    "wfhz": ("Normal", "Mild wasting", "Moderate wasting (MAM)", "Severe wasting (SAM)"),
}


def z_category(metric: str, z: Optional[float]) -> Optional[str]:
    if z is None:
        return None
    names = Z_CATEGORY_NAMES[metric]
    return names[3] if z < -3 else names[2] if z < -2 else names[1] if z < -1 else names[0]


def _summary_rows(cases: List[Dict[str, Any]], context: Optional[Dict[str, Any]] = None,
                  allow_mock: bool = True) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    today = date.today()
    context = context or {}
    tranche_starts = context.get("tranches") or {}
    table = context.get("table")
    mother_counts = context.get("mother_counts") or {}
    ids = context.get("ids") or {"learners": {}, "mothers": {}}
    for case in cases:
        child, mother, learner = case["child"], case["mother"], case["learner"]
        visits = case["visits"]
        child_id = child["id"]
        sex = _sex_key(child["gender"])

        # Adoption type, tranche and expected counts — REAL, by the MASD rules.
        adoption = _adoption(case, tranche_starts.get(case.get("project_id")), today, table)

        # Adoption timing — REAL, from stored dates. For an ANC adoption the
        # case began before birth, so its age at adoption is negative.
        dob = date.fromisoformat(child["dob"]) if child["dob"] else None
        adopted = date.fromisoformat(child["adoption_date"]) if child["adoption_date"] else None
        if adoption["type"] == masd_rules.ANC and dob and adoption["anchor"]:
            adopted = adoption["anchor"]
        elif adopted is None:
            adopted = adoption["anchor"]   # the mother's adoption (or registration) day
        age_at_adoption = (adopted - dob).days if (dob and adopted) else None
        duration_days = (today - adopted).days if adopted else None
        timing_is_mock = False
        if allow_mock and gsm.MOCK_ENABLED and (age_at_adoption is None or duration_days is None):
            m_age, m_duration = gsm.mock_adoption_timing(child_id)  # MOCK: adoption timing
            age_at_adoption = m_age if age_at_adoption is None else age_at_adoption
            duration_days = m_duration if duration_days is None else duration_days
            timing_is_mock = True

        # Actual activity counts — REAL, one per (visit date) a form was filed.
        cg_actual = sum(1 for v in visits if GROWTH_FORM_KEY in v["forms"])
        bf_actual = sum(1 for v in visits if "breastfeeding" in v["forms"])
        cf_actual = sum(1 for v in visits if "complementary_feeding" in v["forms"])
        mine = mother_counts.get(mother["id"]) or {"anc": 0, "protein": 0}
        anc_actual, protein_actual = mine["anc"], mine["protein"]

        adoption_type = adoption["type"]
        expected = adoption["expected"] or {"cg": None, "bf": None, "cf": None, "anc": None, "protein": None}
        expected_is_mock = False
        if adoption_type is None and allow_mock and gsm.MOCK_ENABLED:
            # No dates to type the case by: the demo layer fills in (removable).
            mock_type = gsm.adoption_type(child_id, age_at_adoption)   # MOCK: adoption type
            expected = {**gsm.expected_counts(child_id, mock_type, duration_days),  # MOCK: expected rules
                        "anc": 0, "protein": 0}
            adoption_type = {gsm.ADOPTION_ANTENATAL: masd_rules.ANC, gsm.ADOPTION_NEWBORN: masd_rules.PNC_LT5,
                             gsm.ADOPTION_OLDER: masd_rules.PNC_GE5}.get(mock_type, mock_type)
            expected_is_mock = True

        cg, bf, cf = (_activity_block(expected["cg"], cg_actual),
                      _activity_block(expected["bf"], bf_actual),
                      _activity_block(expected["cf"], cf_actual))
        anc, protein = (_activity_block(expected["anc"], anc_actual),
                        _activity_block(expected["protein"], protein_actual))
        total_expected = (sum(expected.values())
                          if all(v is not None for v in expected.values()) else None)
        total = _activity_block(total_expected, cg_actual + bf_actual + cf_actual + anc_actual + protein_actual)

        # Outcomes — REAL z-scores computed from measurements; null when there
        # are none. Never mock-filled (see _z_triplet).
        w_visits = [v for v in visits if v["weight"] and v["age_days"] is not None]
        l_visits = [v for v in visits if v["length"] and v["age_days"] is not None]
        wl_visits = [v for v in visits if v["weight"] and v["length"]]
        wfaz = _z_triplet(child_id, sex, w_visits, "wfa")
        hfaz = _z_triplet(child_id, sex, l_visits, "lfa")
        wfhz = _z_triplet(child_id, sex, wl_visits, "wfl")

        rows.append({
            "case_id": child_id,
            "learner_id": learner["id"],
            "identity": {
                "learner_name": learner["name"],
                "role_group": learner.get("role"),
                "mother_name": mother["name"],
                "child_uid": child["uid"],
            },
            # Identifiers (shown or hidden with the table's Layout; always in the
            # download): who the learner is and where the case lives.
            "ids": {
                "learner_id": learner["id"],
                **{f"learner_{k}": v for k, v in (ids["learners"].get(learner["id"]) or {}).items()},
                "mother_uid": mother.get("uid"),
                "child_name": child.get("name"),
                **{f"case_{k}": v for k, v in (ids["mothers"].get(mother["id"]) or {}).items()},
            },
            "case_details": {
                "adoption_type": adoption_type,
                "tranche": adoption["tranche"],
                "age_of_adoption_days": age_at_adoption,
                "adoption_duration_days": duration_days,
                # Follow-up segments the expected counts come from (days).
                **{k: adoption.get("segments", {}).get(k) for k in
                   ("fu_pregnancy", "fu_baby", "fu_to_195", "fu_from_195", "fu_from_150")},
            },
            "activities": {"total": total, "cg": cg, "bf": bf, "cf": cf, "anc": anc, "protein": protein},
            "outcomes": {"wfaz": wfaz, "hfaz": hfaz, "wfhz": wfhz},
            "categories": {m: {v: z_category(m, trip[v]) for v in ("bv", "av", "lv")}
                           for m, trip in (("wfaz", wfaz), ("hfaz", hfaz), ("wfhz", wfhz))},
            "meta": {
                "sex": sex,
                "district": learner.get("district"),
                "department": learner.get("department"),
                "expected_is_mock": expected_is_mock,
                "adoption_type_is_mock": bool(timing_is_mock or expected_is_mock),
                "timing_is_mock": bool(timing_is_mock),
                "z_is_mock": False,   # z-scores are always real or absent
            },
        })
    return rows


def _summary_filter_options(db: Session) -> Dict[str, Any]:
    """Distinct roles / departments / learner categories present among cases —
    feeds the growth-monitor filter dropdowns so they only offer values that
    return rows. `learners` is still returned for the case-drill lookups."""
    query = (
        db.query(
            models.User.id, models.User.full_name, models.User.email,
            models.User.role, models.User.department, models.ProgramDistrict.name,
            models.User.learner_category,
        )
        .join(models.Mother, models.Mother.registered_by_user_id == models.User.id)
        .join(models.Child, models.Child.mother_id == models.Mother.id)
        .outerjoin(models.ProgramDistrict, models.User.program_district_id == models.ProgramDistrict.id)
        .distinct()
    )
    learners: Dict[int, Dict[str, Any]] = {}
    roles, departments, categories = set(), set(), set()
    for uid, full_name, email, role, department, district, category in query:
        department = gsm.resolved_department(uid, department)  # MOCK: department fill
        learners[uid] = {
            "id": uid, "name": full_name or email,
            "role": role, "department": department, "district": district,
            "learner_category": category,
        }
        if role:
            roles.add(role)
        if department:
            departments.add(department)
        if category:
            categories.add(category)
    return {
        "learners": sorted(learners.values(), key=lambda x: (x["name"] or "").lower()),
        "roles": sorted(roles),
        "departments": sorted(departments),
        "learner_categories": sorted(categories),
    }


# (group label, sub label, value getter, cell-fill getter) — mirrors the
# on-screen summary table, including its spectrum cell colours.
_ColSpec = Tuple[str, str, Callable[[Dict[str, Any]], Any], Optional[Callable[[Dict[str, Any]], Optional[str]]]]


def _months(days: Optional[int]) -> Optional[int]:
    return round(days / 30.44) if days is not None else None


# ── Excel-style spectrum fills (mirror frontend/src/lib/growthDisplay.ts) ────

# 7-stop ramp: deep red → red → orange → amber → lime → green → deep green.
# Keep in sync with SPECTRUM_STOPS in frontend/src/lib/growthDisplay.ts.
_SPECTRUM_STOPS = [
    (176, 0, 32), (226, 61, 40), (245, 124, 0), (245, 197, 24),
    (168, 201, 58), (76, 175, 80), (27, 127, 59),
]
_DEFAULT_ALPHA = 0.55


def _spectrum_hex(t: float, alpha: float = _DEFAULT_ALPHA) -> str:
    """Interpolate the ramp and flatten it over white by the same alpha the UI
    composites with, so the spreadsheet tint matches the on-screen cell."""
    t = max(0.0, min(1.0, t))
    scaled = t * (len(_SPECTRUM_STOPS) - 1)
    i = min(int(scaled), len(_SPECTRUM_STOPS) - 2)
    f = scaled - i
    lo, hi = _SPECTRUM_STOPS[i], _SPECTRUM_STOPS[i + 1]
    channels = (lo[c] + (hi[c] - lo[c]) * f for c in range(3))
    return "".join(f"{round(alpha * ch + (1 - alpha) * 255):02X}" for ch in channels)


def _z_fill(z: Optional[float]) -> Optional[str]:
    """Deep red at ≤ −3, red around −2, through amber, green at 0 and above."""
    if z is None:
        return None
    # ±3 SD and beyond is painted near-solid so the flag is unmistakable
    # (mirrors zAlpha in frontend/src/lib/growthDisplay.ts).
    return _spectrum_hex((z + 3) / 3, 0.92 if abs(z) >= 3 else _DEFAULT_ALPHA)


def _pct_fill(pct: Optional[float], invert: bool = False) -> Optional[str]:
    """AC: 0 % of expected = red → 100 %+ = green. IC (invert): 0 % = green."""
    if pct is None:
        return None
    return _spectrum_hex(((100 - pct) if invert else pct) / 100)


def _xlsx_columns() -> List[_ColSpec]:
    def activity(group: str, key: str) -> List[_ColSpec]:
        def ac_fill(r: Dict[str, Any], k: str = key) -> Optional[str]:
            return _pct_fill(r["activities"][k]["actual_pct"])

        def ic_fill(r: Dict[str, Any], k: str = key) -> Optional[str]:
            return _pct_fill(r["activities"][k]["incomplete_pct"], invert=True)

        return [
            (group, "EC", lambda r, k=key: r["activities"][k]["expected"], None),
            (group, "AC", lambda r, k=key: r["activities"][k]["actual"], ac_fill),
            (group, "AC %", lambda r, k=key: r["activities"][k]["actual_pct"], ac_fill),
            (group, "IC", lambda r, k=key: r["activities"][k]["incomplete"], ic_fill),
            (group, "IC %", lambda r, k=key: r["activities"][k]["incomplete_pct"], ic_fill),
        ]

    def zcol(sub: str, metric: str, visit: str) -> _ColSpec:
        return (
            "Outcomes (z)",
            sub,
            lambda r, m=metric, v=visit: r["outcomes"][m][v],
            lambda r, m=metric, v=visit: _z_fill(r["outcomes"][m][v]),
        )

    return [
        ("Identity", "Learner", lambda r: r["identity"]["learner_name"], None),
        ("Identity", "Role", lambda r: r["identity"]["role_group"], None),
        ("Identity", "Mother", lambda r: r["identity"]["mother_name"], None),
        ("Identity", "Child ID", lambda r: r["identity"]["child_uid"], None),
        ("Learner", "User ID", lambda r: r["ids"].get("learner_id"), None),
        ("Learner", "Mobile", lambda r: r["ids"].get("learner_mobile"), None),
        ("Learner", "Cadre", lambda r: r["ids"].get("learner_cadre"), None),
        ("Learner", "Block", lambda r: r["ids"].get("learner_block"), None),
        ("Learner", "District", lambda r: r["ids"].get("learner_district"), None),
        ("Learner", "Facility", lambda r: r["ids"].get("learner_facility"), None),
        ("Case", "Mother ID", lambda r: r["ids"].get("mother_uid"), None),
        ("Case", "Child", lambda r: r["ids"].get("child_name"), None),
        ("Case", "Village", lambda r: r["ids"].get("case_village"), None),
        ("Case", "Block", lambda r: r["ids"].get("case_block"), None),
        ("Case", "District", lambda r: r["ids"].get("case_district"), None),
        ("Case", "HWC", lambda r: r["ids"].get("case_hwc"), None),
        ("Case", "PHC", lambda r: r["ids"].get("case_phc"), None),
        ("Case details", "Adoption type",
         lambda r: masd_rules.ADOPTION_TYPE_LABELS.get(r["case_details"]["adoption_type"],
                                                       r["case_details"]["adoption_type"]), None),
        ("Case details", "Tranche", lambda r: r["case_details"].get("tranche"), None),
        ("Case details", "Adopt age (mo)", lambda r: _months(r["case_details"]["age_of_adoption_days"]), None),
        ("Case details", "Duration (mo)", lambda r: _months(r["case_details"]["adoption_duration_days"]), None),
        ("Follow-up (days)", "Pregnancy", lambda r: r["case_details"].get("fu_pregnancy"), None),
        ("Follow-up (days)", "Baby", lambda r: r["case_details"].get("fu_baby"), None),
        ("Follow-up (days)", "Till 195 d", lambda r: r["case_details"].get("fu_to_195"), None),
        ("Follow-up (days)", "From 195 d", lambda r: r["case_details"].get("fu_from_195"), None),
        ("Follow-up (days)", "From 150 d", lambda r: r["case_details"].get("fu_from_150"), None),
        *activity("Total activities", "total"),
        # Outcomes sit between Total and the per-form groups (client request);
        # headers put the visit code before the z (W·BVz), and weight-for-height
        # (WH) completes the WHO triad.
        zcol("W·BVz", "wfaz", "bv"),
        zcol("W·AVz", "wfaz", "av"),
        zcol("W·LVz", "wfaz", "lv"),
        zcol("H·BVz", "hfaz", "bv"),
        zcol("H·AVz", "hfaz", "av"),
        zcol("H·LVz", "hfaz", "lv"),
        zcol("WH·BVz", "wfhz", "bv"),
        zcol("WH·AVz", "wfhz", "av"),
        zcol("WH·LVz", "wfhz", "lv"),
        *[("Outcome categories", f"{lab}·{v.upper()}", (lambda r, m=m, v=v: r["categories"][m][v]),
           (lambda r, m=m, v=v: _z_fill(r["outcomes"][m][v])))
          for m, lab in (("wfaz", "W"), ("hfaz", "H"), ("wfhz", "WH")) for v in ("bv", "av", "lv")],
        *activity("CG (Check Growth)", "cg"),
        *activity("BF (Breastfeeding)", "bf"),
        *activity("CF (Compl. Feeding)", "cf"),
        *activity("ANC (Antenatal)", "anc"),
        *activity("Protein count", "protein"),
    ]


def _summary_xlsx(rows: List[Dict[str, Any]]) -> BytesIO:
    """Render the summary rows to an .xlsx with a merged two-row grouped header,
    frozen identity block + header, and an auto-filter — mirroring the UI table."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    cols = _xlsx_columns()
    wb = Workbook()
    ws = wb.active
    ws.title = "Growth Summary"

    bold = Font(bold=True)
    group_fill = PatternFill("solid", fgColor="E8E0D8")
    sub_fill = PatternFill("solid", fgColor="F4EFE9")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Row 2: per-column sub-headers.
    for ci, (_group, sub, _getter, _fill) in enumerate(cols, start=1):
        cell = ws.cell(row=2, column=ci, value=sub)
        cell.font = bold
        cell.fill = sub_fill
        cell.alignment = center

    # Row 1: group headers, merged across their sub-columns.
    ci = 1
    while ci <= len(cols):
        group = cols[ci - 1][0]
        span = 1
        while ci + span <= len(cols) and cols[ci - 1 + span][0] == group:
            span += 1
        cell = ws.cell(row=1, column=ci, value=group)
        cell.font = bold
        cell.fill = group_fill
        cell.alignment = center
        if span > 1:
            ws.merge_cells(start_row=1, start_column=ci, end_row=1, end_column=ci + span - 1)
        ci += span

    # Data rows — value cells carry the same spectrum fills as the UI table.
    for ri, row in enumerate(rows, start=3):
        for ci, (_group, _sub, getter, fill) in enumerate(cols, start=1):
            cell = ws.cell(row=ri, column=ci, value=getter(row))
            color = fill(row) if fill else None
            if color:
                cell.fill = PatternFill("solid", fgColor=color)

    for ci, (_group, sub, _getter, _fill) in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(ci)].width = max(9, min(22, len(sub) + 3))
    ws.freeze_panes = "E3"  # freeze the 4 Identity columns + the two header rows
    ws.auto_filter.ref = f"A2:{get_column_letter(len(cols))}{len(rows) + 2}"

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/standards")
def get_standards():
    """WHO percentile curves for all indicators/sexes — public reference data
    (published WHO tables, nothing user-specific); the frontend caches this."""
    return percentile_curves()


@router.get("/my-cases")
def my_growth_cases(
    current_user: models.User = Depends(get_verified_user),
    db: Session = Depends(get_db),
):
    cases = _build_cases(db, user_id=current_user.id)
    phi.log_list(
        resource_type="growth_case",
        count=len(cases),
        subject_type=phi.CHILD,
        subject_ids=[c["child"]["id"] for c in cases if c.get("child")],
        detail={"scope": "own_cases"},
    )
    return {"cases": cases}


@router.get("/my-cases/{child_id}/detail")
def my_case_detail(
    child_id: int,
    current_user: models.User = Depends(get_verified_user),
    db: Session = Depends(get_db),
):
    """The learner's own case page — the same page the supervisors see, for a
    child the learner registered (review of 17 Oct 2026). Anyone else's case
    answers 404, and the refusal is recorded with the true reason."""
    child = db.query(models.Child).filter(models.Child.id == child_id).first()
    mother = db.query(models.Mother).filter(models.Mother.id == child.mother_id).first() if child else None
    if child is None or mother is None or mother.registered_by_user_id != current_user.id:
        phi.log_denied(
            resource_type="growth_case", resource_id=child_id,
            subject_type=phi.CHILD, subject_id=child_id,
            reason="no_such_record" if child is None else "not_owner",
        )
        raise HTTPException(status_code=404, detail="Child not found")
    phi.log_read(
        resource_type="growth_case",
        resource_id=child_id,
        subject_type=phi.CHILD,
        subject_id=child_id,
        fields=["child_name", "dob", "mother_name", "mobile", "measurements", "assessments"],
        detail={"mother_id": child.mother_id, "scope": "own_case_page"},
    )
    detail = _case_detail(db, child, mother, current_user, department=current_user.department)
    # The summary block (adoption type, expected vs done, outcomes) for this
    # one case, from the MASD rules — never the demo layer.
    cases = _own_cases(db, current_user, child_id=child_id)
    rows = _summary_rows(cases, _rules_context(db, cases), allow_mock=False)
    detail["summary"] = rows[0] if rows else None
    detail["who_case"] = cases[0] if cases else None
    # The baby page reads the latest check in words and colour (launch review
    # of 19 Oct 2026): percentiles, a traffic light and what to do.
    from app.fieldplan import baby_status
    detail["status"] = baby_status(cases[0]) if cases else None
    return detail


def _own_cases(db: Session, user: models.User, child_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """The learner's own cases, with their own department — never the demo
    layer's fill-in (they see their own row)."""
    cases = _build_cases(db, user_id=user.id, child_id=child_id)
    for case in cases:
        if case.get("learner"):
            case["learner"]["department"] = user.department
    return cases


@router.get("/my-summary")
def my_growth_summary(
    current_user: models.User = Depends(get_verified_user),
    db: Session = Depends(get_db),
):
    """All the learner's own cases in one table (review of 17 Oct 2026) — the
    supervisors' Learner Activities summary, one row per baby, real values
    only: forms done against due by the MASD rules, and the babies' z-scores
    at the first, adoption and latest visits."""
    cases = _own_cases(db, current_user)
    rows = _summary_rows(cases, _rules_context(db, cases), allow_mock=False)
    phi.log_list(
        resource_type="growth_summary",
        count=len(rows),
        subject_type=phi.CHILD,
        subject_ids=[c["child"]["id"] for c in cases if c.get("child")],
        detail={"scope": "own_cases", "fields": ["mother_name", "mother_uid", "child_uid", "child_name",
                                                 "case_village", "case_block", "case_district"]},
    )
    return {"rows": rows, "mock": False}


def _parse_learner_ids(raw: str) -> Optional[List[int]]:
    """`learner_ids=3,7,12` -> [3, 7, 12]. Blank/garbage entries are dropped and
    an empty result becomes None, so a stray comma cannot silently filter the
    monitor down to nothing."""
    ids = [int(part) for part in (raw or "").split(",") if part.strip().lstrip("-").isdigit()]
    return ids or None


@admin_router.get("/monitor")
def admin_growth_monitor(
    district: str = Query("", description="Program-district slug; empty = all districts"),
    role: str = Query("", description="Learner role/designation; empty = all"),
    department: str = Query("", description="Learner department; empty = all"),
    learner_category: str = Query("", description="Learner category (a group of learners); empty = all"),
    learner_id: Optional[int] = Query(None, description="Single learner id; null = all"),
    learner_ids: str = Query("", description="Comma-separated learner ids; empty = all"),
    child_id: Optional[int] = Query(None, description="Single case (child) id; null = all"),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    cases = _build_cases(
        db, district_slug=district or None, role=role or None,
        department=department or None, learner_category=learner_category or None, learner_id=learner_id,
        learner_ids=_parse_learner_ids(learner_ids), child_id=child_id,
    )
    # A supervisory view reaches across every health worker's caseload, so the
    # filters are recorded with the count: "who looked at this district's
    # children, and how many" is the question a later investigation asks.
    phi.log_list(
        resource_type="growth_case",
        count=len(cases),
        subject_type=phi.CHILD,
        subject_ids=[c["child"]["id"] for c in cases if c.get("child")],
        detail={
            "scope": "supervisory",
            "filters": {
                "district": district or None, "role": role or None,
                "department": department or None, "learner_category": learner_category or None,
                "learner_id": learner_id, "child_id": child_id,
            },
        },
    )
    return {"cases": pseudonym.cases(cases)}


@admin_router.get("/summary")
def admin_growth_summary(
    district: str = Query(""),
    role: str = Query(""),
    department: str = Query(""),
    learner_category: str = Query(""),
    learner_id: Optional[int] = Query(None),
    learner_ids: str = Query("", description="Comma-separated learner ids; empty = all"),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Learner-level summary table: EC/AC/IC per form group + WFAz/HFAz outcomes,
    one row per learner-mother-child case, honouring the shared filters
    (district, role, department, category and the hand-picked learner set)."""
    cases = _build_cases(
        db, district_slug=district or None, role=role or None,
        department=department or None, learner_category=learner_category or None, learner_id=learner_id,
        learner_ids=_parse_learner_ids(learner_ids),
    )
    rows = _summary_rows(cases, _rules_context(db, cases))
    phi.log_list(
        resource_type="growth_summary",
        count=len(rows),
        subject_type=phi.CHILD,
        subject_ids=[c["child"]["id"] for c in cases if c.get("child")],
        detail={"scope": "supervisory_summary", "mock": bool(gsm.MOCK_ENABLED),
                "fields": ["mother_name", "mother_uid", "child_uid", "child_name", "case_village",
                           "case_block", "case_district", "case_hwc", "case_phc", "learner_mobile"]},
    )
    return {"rows": pseudonym.summary_rows(rows), "mock": bool(gsm.MOCK_ENABLED)}


@admin_router.get("/levels")
def admin_growth_levels(
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """The level drill-down (review of 29 Nov 2026): every learner with where
    they work and their adoptions rolled up — counts only, never mock-filled.
    The page groups these by state → district → block; a learner opens the
    summary rows above, a case the case page."""
    cases = _build_cases(db)
    rows = _summary_rows(cases, _rules_context(db, cases), allow_mock=False)
    learners = levels.learner_levels(levels.learner_places(db), rows, levels.mother_counts(db))
    phi.log_list(
        resource_type="growth_levels",
        count=len(cases),
        subject_type=phi.CHILD,
        subject_ids=[c["child"]["id"] for c in cases if c.get("child")],
        detail={"scope": "level_drilldown", "fields": []},
    )
    return {"learners": learners}


@admin_router.get("/alerts")
def admin_growth_alerts(
    limit: int = Query(20, ge=1, le=100),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Submitted protein assessments whose 24-hour total was flagged as
    implausibly high (see forms.PROTEIN_HIGH_TOTAL_G).

    The learner and every admin also get a notification at submit time; this is
    the durable list the team can work through, newest first.
    """
    responses = (
        db.query(models.FormResponse)
        .filter(
            models.FormResponse.form_key == "mother_protein_intake",
            models.FormResponse.status == "submitted",
        )
        .order_by(models.FormResponse.assessment_date.desc(), models.FormResponse.id.desc())
        .limit(500)
        .all()
    )
    alerts: List[Dict[str, Any]] = []
    for r in responses:
        protein = ((r.summary_json or {}).get("protein") or {})
        if not protein.get("high24"):
            continue
        mother = db.query(models.Mother).filter(models.Mother.id == r.mother_id).first()
        learner = (
            db.query(models.User).filter(models.User.id == mother.registered_by_user_id).first()
            if mother is not None else None
        )
        alerts.append({
            "response_id": r.id,
            "assessment_date": r.assessment_date.isoformat() if r.assessment_date else None,
            "mother_id": r.mother_id,
            "mother_name": (mother.mother_name if pseudonym.names_shown() else mother.mother_uid) if mother else None,
            "learner_name": (learner.full_name or learner.email) if learner else None,
            "total24": protein.get("total24"),
        })
        if len(alerts) >= limit:
            break
    phi.log_list(
        resource_type="protein_alert",
        count=len(alerts),
        subject_type=phi.MOTHER,
        subject_ids=[a["mother_id"] for a in alerts if a.get("mother_id")],
        detail={"threshold": PROTEIN_HIGH_TOTAL_G},
    )
    return {"alerts": alerts, "threshold": PROTEIN_HIGH_TOTAL_G}


@admin_router.get("/summary/filters")
def admin_growth_summary_filters(
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return _summary_filter_options(db)


@admin_router.get("/summary/export")
# Keyed by the signed-in ACCOUNT, not the source address, so a shared
# office connection is many buckets and a legitimate cohort is unaffected -
# while one stolen token cannot pull the database at machine speed. An
# export is the moment data leaves this system's custody (SECURITY.md).
@limiter.limit(lambda: settings.RATE_LIMIT_EXPORT, key_func=principal_key)
def admin_growth_summary_export(
    request: Request,
    district: str = Query(""),
    role: str = Query(""),
    department: str = Query(""),
    learner_category: str = Query(""),
    learner_id: Optional[int] = Query(None),
    learner_ids: str = Query("", description="Comma-separated learner ids; empty = all"),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """The (filtered) summary table as an .xlsx download."""
    cases = _build_cases(
        db, district_slug=district or None, role=role or None,
        department=department or None, learner_category=learner_category or None, learner_id=learner_id,
        learner_ids=_parse_learner_ids(learner_ids),
    )
    rows = pseudonym.summary_rows(_summary_rows(cases, _rules_context(db, cases)))
    buffer = _summary_xlsx(rows)
    # Written synchronously: at this moment the data leaves the platform's
    # custody, and under the MOU custody is what responsibility follows. The
    # record of the export must be durable before the bytes go out.
    phi.log_export(
        resource_type="growth_summary",
        record_count=len(rows),
        fmt="xlsx",
        subject_type=phi.CHILD,
        db=db,
        detail={
            "filters": {
                "district": district or None, "role": role or None,
                "department": department or None,
                "learner_category": learner_category or None, "learner_id": learner_id,
            },
            "custody_note": "the exported file is in the custody of whoever holds it",
            # Names of the identifying fields the file carries, never their values.
            "fields": ["mother_name", "mother_uid", "child_uid", "child_name", "case_village",
                       "case_block", "case_district", "case_hwc", "case_phc", "learner_mobile"],
        },
    )
    db.commit()
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="growth-summary.xlsx"'},
    )


# ── Faltering cases (review of 18 Oct 2026) ─────────────────────────────────

def _faltering_rows(db: Session, district: str, conditions: str, monitor: str, batch: str,
                    block: str, cadre: str, learner_id: Optional[int],
                    department: str = "", tier: str = "") -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[str]]:
    from app import faltering

    chosen = [c for c in (conditions or "").split(",") if c in faltering.CONDITION_KEYS] or faltering.CONDITION_KEYS
    tiers = [t for t in (tier or "").split(",") if t in faltering.TIER_KEYS]
    built = faltering.build(db, district or None)
    rows = faltering.apply_filters(
        built["rows"], conditions=chosen,
        monitor_id=int(monitor) if monitor.isdigit() else None, no_monitor=monitor == "none",
        batch=batch or None, block=block or None, cadre=cadre or None, department=department or None,
        learner_id=learner_id, tiers=tiers or None)
    return built, [pseudonym.falter_row(r) for r in rows], chosen


_FALTER_FIELDS = ["mother_name", "mother_uid", "child_name", "child_uid", "case_village", "learner_mobile"]


# ── One learner's recent activity (review of 19 Oct 2026) ──────────────────
#
# Sir: "whenever I go into a user monitoring page I want to see this ... in
# the recent activity I will see date, time, what she did" — which forms, for
# which mother, when; not just whether she was active. A batch monitor's
# probing question ("you adopted but filled nothing — why?") starts here.

def _iso_utc(dt) -> Optional[str]:
    from app.timeutils import to_utc

    v = to_utc(dt)
    return v.isoformat() if v else None


@admin_router.get("/learners/{user_id}/activity")
def admin_learner_activity(
    user_id: int,
    limit: int = Query(60, ge=1, le=300),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """The learner's latest actions, newest first: forms filled (with the
    mother and baby they were for), adoptions, videos finished, tests taken."""
    user = db.get(models.User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Learner not found")

    events: List[Dict[str, Any]] = []
    responses = (
        db.query(models.FormResponse)
        .filter(models.FormResponse.submitted_by_user_id == user_id,
                models.FormResponse.status == "submitted")
        .order_by(func.coalesce(models.FormResponse.updated_at, models.FormResponse.created_at).desc())
        .limit(limit).all()
    )
    mother_ids = {r.mother_id for r in responses if r.mother_id}
    child_ids = {r.child_id for r in responses if r.child_id}
    children = {c.id: c for c in db.query(models.Child).filter(models.Child.id.in_(child_ids))} if child_ids else {}
    mother_ids |= {c.mother_id for c in children.values()}
    adopted = (db.query(models.Mother).filter(models.Mother.registered_by_user_id == user_id)
               .order_by(models.Mother.created_at.desc()).limit(limit).all())
    mother_ids |= {m.id for m in adopted}
    mothers = {m.id: m for m in db.query(models.Mother).filter(models.Mother.id.in_(mother_ids))} if mother_ids else {}

    def mother_of(mid):
        m = mothers.get(mid)
        return pseudonym.person({"id": m.id, "name": m.mother_name, "uid": m.mother_uid}) if m else None

    for r in responses:
        child = children.get(r.child_id) if r.child_id else None
        events.append({
            "kind": "form", "at": _iso_utc(r.updated_at or r.created_at),
            "form_key": r.form_key, "assessment_date": r.assessment_date.isoformat() if r.assessment_date else None,
            "mother": mother_of(r.mother_id or (child.mother_id if child else None)),
            "child": pseudonym.person({"id": child.id, "name": child.child_name, "uid": child.child_uid}) if child else None,
        })
    for m in adopted:
        events.append({"kind": "adoption", "at": _iso_utc(m.created_at), "mother": mother_of(m.id),
                       "adoption_date": m.adoption_date.isoformat() if m.adoption_date else None})
    for p, title in (db.query(models.UserTutorialProgress, models.Tutorial.title)
                     .join(models.Tutorial, models.Tutorial.id == models.UserTutorialProgress.tutorial_id)
                     .filter(models.UserTutorialProgress.user_id == user_id,
                             models.UserTutorialProgress.completed_at.isnot(None))
                     .order_by(models.UserTutorialProgress.completed_at.desc()).limit(limit)):
        events.append({"kind": "video", "at": _iso_utc(p.completed_at), "title": title})
    for a, title in (db.query(models.TestAttempt, models.Test.title)
                     .join(models.Test, models.Test.id == models.TestAttempt.test_id)
                     .filter(models.TestAttempt.user_id == user_id, models.TestAttempt.submitted_at.isnot(None))
                     .order_by(models.TestAttempt.submitted_at.desc()).limit(limit)):
        events.append({"kind": "test", "at": _iso_utc(a.submitted_at), "title": title,
                       "score": a.score, "passed": bool(a.is_passed)})

    events = [e for e in events if e["at"]]
    events.sort(key=lambda e: e["at"], reverse=True)
    events = events[:limit]
    shown = sorted({e["mother"]["id"] for e in events if e.get("mother")})
    if shown:
        phi.log_list(
            resource_type="learner_activity", count=len(shown), subject_type=phi.MOTHER, subject_ids=shown,
            detail={"scope": "supervisory_activity", "learner_id": user_id,
                    "fields": ["mother_name", "mother_uid", "child_name", "child_uid"]},
        )
    return {
        "learner": {"id": user.id, "name": user.full_name or user.email},
        "last_active": events[0]["at"] if events else None,
        "events": events,
    }


@admin_router.get("/faltering")
def admin_faltering_cases(
    district: str = Query(""),
    conditions: str = Query("", description="Comma-separated condition keys; empty = all"),
    monitor: str = Query("", description="Batch monitor's user id, or 'none'"),
    batch: str = Query(""),
    block: str = Query(""),
    cadre: str = Query(""),
    department: str = Query(""),
    learner_id: Optional[int] = Query(None),
    tier: str = Query("", description="Comma-separated priority tiers 1,2,3 or 'none'; empty = all"),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Every case whose baby's latest measurement is faltering, moderately or
    severely low — see app/faltering.py — most urgent first by the priority
    tier. The filter options come from the whole project's list, so they
    never offer a value that returns nothing."""
    from app.faltering import TIER_KEYS, tier_key

    built, rows, chosen = _faltering_rows(db, district, conditions, monitor, batch, block, cadre, learner_id,
                                          department, tier)
    every = built["rows"]
    monitors = {}
    for r in every:
        if r["monitor"]:
            monitors[r["monitor"]["id"]] = r["monitor"]["name"]
    counts = {k: sum(1 for r in every if k in r["flags"]) for k in [c["key"] for c in built["conditions"]]}
    phi.log_list(
        resource_type="faltering_cases", count=len(rows), subject_type=phi.CHILD,
        subject_ids=[r["case_id"] for r in rows],
        detail={"scope": "supervisory_faltering", "district": district or None, "conditions": chosen,
                "tier": tier or None, "fields": _FALTER_FIELDS},
    )
    return {
        "rows": rows,
        "total": len(every),
        "conditions": built["conditions"],
        "counts": counts,
        "tier_counts": {k: sum(1 for r in every if tier_key(r.get("priority")) == k) for k in TIER_KEYS},
        "options": {
            "monitors": [{"id": k, "name": v} for k, v in sorted(monitors.items(), key=lambda kv: (kv[1] or ""))],
            "no_monitor": any(not r["monitor"] for r in every),
            "batches": sorted({r["batch"] for r in every if r["batch"]}),
            "blocks": sorted({r["learner"]["block"] for r in every if r["learner"]["block"]}),
            "cadres": sorted({r["learner"]["cadre"] for r in every if r["learner"]["cadre"]}),
            "departments": sorted({r["learner"].get("department") for r in every if r["learner"].get("department")}),
            "learners": sorted({(r["learner"]["id"], r["learner"]["name"]) for r in every if r["learner"]["id"]},
                               key=lambda x: (x[1] or "")),
        },
    }


@admin_router.get("/faltering/export")
@limiter.limit(lambda: settings.RATE_LIMIT_EXPORT, key_func=principal_key)
def admin_faltering_export(
    request: Request,
    district: str = Query(""),
    conditions: str = Query(""),
    monitor: str = Query(""),
    batch: str = Query(""),
    block: str = Query(""),
    cadre: str = Query(""),
    department: str = Query(""),
    learner_id: Optional[int] = Query(None),
    tier: str = Query(""),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """The filtered faltering list as .xlsx: every case, then one sheet per
    batch monitor (a trainer's "break-up by batch monitor")."""
    from app import faltering

    _built, rows, chosen = _faltering_rows(db, district, conditions, monitor, batch, block, cadre, learner_id,
                                           department, tier)
    project = db.query(models.ProgramDistrict.name).filter(models.ProgramDistrict.slug == district).scalar() if district else None
    buffer = faltering.xlsx(rows, project=project, conditions=chosen)
    # Synchronous, committed with the action: the file leaves our custody now.
    phi.log_export(
        resource_type="faltering_cases", record_count=len(rows), fmt="xlsx", subject_type=phi.CHILD, db=db,
        detail={"filters": {"district": district or None, "conditions": chosen, "monitor": monitor or None,
                            "batch": batch or None, "block": block or None, "cadre": cadre or None,
                            "learner_id": learner_id, "tier": tier or None},
                "custody_note": "the exported file is in the custody of whoever holds it",
                "fields": _FALTER_FIELDS},
    )
    db.commit()
    name = f"faltering-cases-{district or 'all'}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _case_detail(db: Session, child: models.Child, mother: Optional[models.Mother],
                 learner: Optional[models.User], *, department: Optional[str]) -> Dict[str, Any]:
    """Everything on one case's page: identity, every submitted form (child
    visits by date, mother-level forms) and the per-visit z-scores. Shared by
    the supervisors' drill-down and the learner's own case page."""
    child_id = child.id
    child_responses = (
        db.query(models.FormResponse)
        .filter(models.FormResponse.child_id == child_id, models.FormResponse.status == "submitted")
        .order_by(models.FormResponse.assessment_date, models.FormResponse.id)
        .all()
    )
    by_date: Dict[Any, List[models.FormResponse]] = defaultdict(list)
    for response in child_responses:
        by_date[response.assessment_date].append(response)

    dob = child.dob
    sex = _sex_key(child.gender)
    visits: List[Dict[str, Any]] = []
    for visit_date in sorted(k for k in by_date if k is not None):
        responses = by_date[visit_date]
        weight = length = checks = None
        for response in responses:
            if response.form_key == GROWTH_FORM_KEY:
                metrics = _extract_metrics(response.answers_json)
                weight, length = metrics["weight"], metrics["length"]
                # The measurement checks flagged when it was saved, and whether
                # the worker confirmed the value (app/growth_entry_checks.py).
                checks = (response.summary_json or {}).get("entry_checks")
        visits.append({
            "date": visit_date.isoformat(),
            "age_days": (visit_date - dob).days if dob else None,
            "weight": weight,
            "length": length,
            "checks": checks,
            "responses": [_serialize_detail(r, child, mother) for r in responses],
        })

    # Per-visit z (this visit's own measurements) and cumulative BV/AV/LV
    # triplets over the visits up to and including each one. REAL values only —
    # the drill-down never mock-fills; missing measurements stay null.
    for i, visit in enumerate(visits):
        visit["z"] = {
            "wfaz": _visit_z("wfa", sex, visit if visit["weight"] and visit["age_days"] is not None else None),
            "hfaz": _visit_z("lfa", sex, visit if visit["length"] and visit["age_days"] is not None else None),
            "wfhz": _visit_z("wfl", sex, visit if visit["weight"] and visit["length"] else None),
        }
        upto = visits[: i + 1]
        to_date: Dict[str, Any] = {}
        for out_key, indicator, keep in (
            ("wfaz", "wfa", lambda v: v["weight"] and v["age_days"] is not None),
            ("hfaz", "lfa", lambda v: v["length"] and v["age_days"] is not None),
            ("wfhz", "wfl", lambda v: v["weight"] and v["length"]),
        ):
            measured = [v for v in upto if keep(v)]
            bv, av, lv = _pick_bal(measured)
            to_date[out_key] = {
                "bv": _visit_z(indicator, sex, bv),
                "av": _visit_z(indicator, sex, av),
                "lv": _visit_z(indicator, sex, lv),
            }
        visit["z_to_date"] = to_date

    mother_forms: List[Dict[str, Any]] = []
    if mother:
        mother_responses = (
            db.query(models.FormResponse)
            .filter(
                models.FormResponse.mother_id == mother.id,
                models.FormResponse.child_id.is_(None),
                models.FormResponse.status == "submitted",
            )
            .order_by(models.FormResponse.assessment_date, models.FormResponse.id)
            .all()
        )
        mother_forms = [_serialize_detail(r, None, mother) for r in mother_responses]

    return {
        "child": {
            "id": child.id, "uid": child.child_uid, "name": child.child_name,
            "gender": child.gender,
            "dob": dob.isoformat() if dob else None,
            "birth_weight": child.birth_weight, "birth_length": child.birth_length,
            "adoption_date": child.adoption_date.isoformat() if child.adoption_date else None,
        },
        "mother": {
            "id": mother.id, "uid": mother.mother_uid, "name": mother.mother_name,
            "mobile": mother.mobile, "village": mother.village, "age": mother.mother_age,
        } if mother else None,
        "learner": {
            "id": learner.id,
            "name": learner.full_name or learner.email,
            "role": learner.role,
            "department": department,
            "email": learner.email,
        } if learner else None,
        "visits": visits,
        "mother_forms": mother_forms,
    }


@admin_router.get("/cases/{child_id}/detail")
def admin_growth_case_detail(
    child_id: int,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Full drill-down for one learner-mother-child case: identity plus EVERY
    submitted form — child-level responses grouped by visit date, and mother-level
    forms (antenatal, protein intake) — each with its complete answer detail."""
    child = db.query(models.Child).filter(models.Child.id == child_id).first()
    if not child:
        phi.log_denied(
            resource_type="growth_case", resource_id=child_id,
            subject_type=phi.CHILD, subject_id=child_id, reason="no_such_record",
        )
        raise HTTPException(status_code=404, detail="Child not found")
    mother = db.query(models.Mother).filter(models.Mother.id == child.mother_id).first()
    learner = None
    if mother and mother.registered_by_user_id:
        learner = db.query(models.User).filter(models.User.id == mother.registered_by_user_id).first()

    # The drill-down is the most identifying view in the platform: one named
    # child, her mother, their contact details and every assessment ever taken.
    phi.log_read(
        resource_type="growth_case",
        resource_id=child_id,
        subject_type=phi.CHILD,
        subject_id=child_id,
        fields=["child_name", "dob", "mother_name", "mobile", "measurements", "assessments"],
        detail={"mother_id": child.mother_id, "scope": "supervisory_drilldown"},
    )

    return pseudonym.case_detail(_case_detail(
        db, child, mother, learner,
        department=gsm.resolved_department(learner.id, learner.department) if learner else None))  # MOCK: department fill


@admin_router.get("/responses/{response_id}")
def admin_response_detail(
    response_id: int,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    response = (
        db.query(models.FormResponse)
        .filter(models.FormResponse.id == response_id)
        .first()
    )
    if not response:
        raise HTTPException(status_code=404, detail="Response not found")
    child = db.query(models.Child).filter(models.Child.id == response.child_id).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    return pseudonym.response_detail(_serialize_detail(response, child), child.child_uid, None)
