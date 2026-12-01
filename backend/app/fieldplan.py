"""What a health worker sees first: what to do today (launch review of 19 Oct 2026).

The stakeholders' main point: "as soon as they open the app, the app should
tell them — do this, do this", in one line each, with as few numbers as
possible. Everything here is the worker's OWN cases (mothers she registered).

* **Urgent** — a baby whose weight went down since the last visit, who has
  stopped gaining (fell on the weight-for-age chart), or whose latest
  measurement is low: "see within 2 days" (Dr Rupal: catch faltering "as it is
  happening", relative to the previous visit, not the adoption visit).
  Ordered by the priority score of the visit protocol of Nov 2026
  (app/growth_priority.py): refer-today babies first.
* **Today** — forms due today or already late, per mother / baby, from the
  same expected-forms rules the MASD dashboard uses (engine.field_plan).
* **Finish** — a mother registered without her protein-intake form, or a
  delivered mother whose baby is not registered yet.
* **Adopt** — "adopt 1 more pregnant mother", never a percentage.
* **Week** — what falls due in the next 7 days, by day.
* **Cases** — the line list: every mother and baby with a green / yellow /
  red status in words and the next visit.

Traffic light (Dr Rupal): green at or above −1 SD, yellow from −1 to −1.5,
red below −1.5 — stricter than the WHO grades on purpose, so the worker acts
before a baby is moderately low. Percentiles, not z-scores, are what the
worker is shown.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models
from app.growth_priority import assess, sort_key

RED_BELOW_Z = -1.5
YELLOW_BELOW_Z = -1.0
SEE_WITHIN_DAYS = 2
WEEK_DAYS = 7

GREEN, YELLOW, RED, NONE = "green", "yellow", "red", "none"
# The order a visit's forms are filled in: weigh and measure first, then
# breastfeeding, then complementary feeding (review of 30 Oct 2026).
FORM_ORDER = ("gm", "bf", "cf", "anc", "protein")
DRAFTS_SHOWN = 10
_RANK = {NONE: 0, GREEN: 1, YELLOW: 2, RED: 3}

# Activity key -> (form key, whose form it is)
FORMS = {
    "gm": ("growth_monitoring", "child"),
    "bf": ("breastfeeding", "child"),
    "cf": ("complementary_feeding", "child"),
    "anc": ("antenatal", "mother"),
    "protein": ("mother_protein_intake", "mother"),
}
# The November 2026 planner's buckets, as the adoption types the app shows.
_BUCKET_TYPE = {"anc": "anc", "pnc_lt": "pnc_lt5", "pnc_ge": "pnc_ge5"}


def percentile(z: Optional[float]) -> Optional[int]:
    """The WHO percentile for a z-score, 1–99."""
    if z is None:
        return None
    return max(1, min(99, round(50 * (1 + math.erf(z / math.sqrt(2))))))


def tone(z: Optional[float]) -> Optional[str]:
    if z is None:
        return None
    return RED if z < RED_BELOW_Z else YELLOW if z < YELLOW_BELOW_Z else GREEN


def _wfl_grade(z: Optional[float]) -> Optional[str]:
    if z is None:
        return None
    return "severe" if z < -3 else "moderate" if z < -2 else "mild" if z < -1 else "normal"


def baby_status(case: Dict[str, Any]) -> Dict[str, Any]:
    """One baby's latest growth check, as the worker reads it."""
    from app.routers.growth import _sex_key, _visit_z

    sex = _sex_key(case["child"].get("gender"))
    measured = sorted((v for v in case.get("visits") or [] if v.get("weight") is not None and v.get("age_days") is not None),
                      key=lambda v: v["date"])
    if not measured:
        return {"status": NONE, "reasons": ["no_growth_check"], "see_within_days": None,
                "danger": None, "latest": None, "previous": None}
    last = measured[-1]
    prev = measured[-2] if len(measured) > 1 else None
    z = {m: _visit_z(m, sex, last) for m in ("wfa", "lfa", "wfl")}
    prev_wfa = _visit_z("wfa", sex, prev) if prev else None
    reasons: List[str] = []
    status = GREEN
    weight_fell = prev is not None and last["weight"] < prev["weight"]
    fell_on_chart = (not weight_fell and prev_wfa is not None and z["wfa"] is not None
                     and percentile(z["wfa"]) < percentile(prev_wfa))
    if weight_fell:
        reasons.append("weight_fell")
        status = RED
    elif fell_on_chart:
        reasons.append("not_gaining")
        status = YELLOW
    for m in ("wfa", "lfa", "wfl"):
        t = tone(z[m])
        if t in (RED, YELLOW):
            reasons.append(f"low_{m}")
            if _RANK[t] > _RANK[status]:
                status = t
    # "See within 2 days" is for weight: it fell, stopped rising on the chart,
    # or is low for age or length. A low length-for-age alone is chronic — it
    # shows in the status, not as an emergency.
    weight_red = any(tone(z[m]) == RED for m in ("wfa", "wfl"))
    return {
        "status": status,
        "reasons": reasons,
        "danger": _danger(z, last, prev),
        "see_within_days": SEE_WITHIN_DAYS if (weight_fell or fell_on_chart or weight_red) else None,
        "latest": {
            "date": last["date"], "age_days": last["age_days"], "weight": last["weight"], "length": last.get("length"),
            "wfa": {"pct": percentile(z["wfa"]), "tone": tone(z["wfa"])},
            "lfa": {"pct": percentile(z["lfa"]), "tone": tone(z["lfa"])},
            "wfl": {"grade": _wfl_grade(z["wfl"]), "tone": tone(z["wfl"])},
        },
        "previous": {"date": prev["date"], "weight": prev["weight"], "wfa_pct": percentile(prev_wfa)} if prev else None,
    }


SEVERE_Z = -3.0
BIG_LOSS = 0.10


def _danger(z: Dict[str, Optional[float]], last: Dict[str, Any], prev: Optional[Dict[str, Any]]
            ) -> Optional[Dict[str, Any]]:
    """A baby to act on today (Learner Redesign review, 30 Oct 2026: an
    8-month-old saved at 3 kg got only "see again within 2 days"): severely
    low weight for age, severely thin for length, or 10 % of the weight lost
    since the last check. The baby page then says: weigh again on the same
    scale; if it is right, take the baby to the PHC / NRC today; tell the
    supervisor."""
    loss = None
    if prev is not None and prev.get("weight") and last.get("weight") is not None:
        loss = (prev["weight"] - last["weight"]) / prev["weight"]
    kind = ("very_low_weight" if z.get("wfa") is not None and z["wfa"] < SEVERE_Z
            else "very_thin" if z.get("wfl") is not None and z["wfl"] < SEVERE_Z
            else "big_loss" if loss is not None and loss >= BIG_LOSS else None)
    if kind is None:
        return None
    return {"kind": kind, "weight": last.get("weight"), "age_days": last.get("age_days"),
            "loss_pct": round(loss * 100) if loss is not None and loss > 0 else None}


def _priority(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The tier and score of app/growth_priority.py for one baby's latest
    check; None before the first weighing."""
    assessed = assess(case)
    if assessed is None:
        return None
    # The grades and faltering go with it, for the words on the Home list
    # (review of 30 Nov 2026: "they understand what is SAM, SUW, MUW … write
    # S-A-M … rather than guessing what is red, what is yellow").
    return {"tier": assessed["priority"]["tier"], "score": assessed["priority"]["score"],
            "grades": dict(assessed["grades"]), "faltering": "faltering" in assessed["groups"]}


def _baby_forms(age_days: Optional[int]) -> List[str]:
    """What a baby's visit is: a growth check, with breastfeeding before six
    and a half months and complementary feeding after six months."""
    from app.masd import rules as R

    forms = ["gm"]
    if age_days is None or age_days < R.BF_UNTIL_AGE_DAYS:
        forms.append("bf")
    if age_days is not None and age_days >= R.CF_FIRST_AGE_DAYS:
        forms.append("cf")
    return forms


def _age_days(dob: Optional[date], on: date) -> Optional[int]:
    return (on - dob).days if dob else None


PREGNANCY_DAYS = 280


def _pregnancy_weeks(m: models.Mother, on: date) -> Optional[int]:
    """Completed weeks of pregnancy on `on`, from the LMP (or the EDD)."""
    if m.lmp:
        days = (on - m.lmp).days
    elif m.edd_records or m.edd_lmp:
        days = (on - ((m.edd_records or m.edd_lmp) - timedelta(days=PREGNANCY_DAYS))).days
    else:
        return None
    return days // 7 if 0 <= days <= 45 * 7 else None


def today_view(db: Session, user: models.User, as_of: Optional[date] = None) -> Dict[str, Any]:
    from app.masd import data as D, engine as E
    from app.routers.dashboard import _masd_project
    from app.routers.growth import _build_cases

    as_of = as_of or date.today()
    mothers = (db.query(models.Mother)
               .filter(models.Mother.registered_by_user_id == user.id)
               .order_by(models.Mother.created_at.desc()).all())
    children: Dict[int, List[models.Child]] = defaultdict(list)
    if mothers:
        for c in (db.query(models.Child).filter(models.Child.mother_id.in_([m.id for m in mothers]))
                  .order_by(models.Child.dob)):
            children[c.mother_id].append(c)

    from app import visit_plan

    project = _masd_project(db, user)
    view = plan = None
    # The November 2026 protocol, when her project runs it (app/visit_plan.py):
    # the visits, their forms and dates come from app/visit_protocol.py; the
    # targets and warnings still come from the MASD view.
    protocol = visit_plan.settings_for(user, db)[0]
    new_protocol = protocol == visit_plan.VP.LAP_2026_11
    child_plans: Dict[int, Dict[str, Any]] = {}
    if project is not None:
        data = D.load(db, project, only_learners=[user.id], with_growth=False)
        view = E.learner_view(data, as_of, user.id, due_days=WEEK_DAYS)
        if not new_protocol:
            plan = E.field_plan(data, as_of, user.id, WEEK_DAYS)
    protocol_progress = None
    if new_protocol:
        built_cases = visit_plan.learner_cases(db, user, as_of, mothers, children)
        plan, child_plans = visit_plan.field_plan(db, user, mothers, children, as_of, WEEK_DAYS, cases=built_cases)
        protocol_progress = visit_plan.learner_progress(db, user, as_of, cases=built_cases)
    plan = plan or {}
    types = {c["mother_id"]: c["type"] for c in (view or {}).get("cases", [])}
    warnings = {c["mother_id"]: c["warnings"] for c in (view or {}).get("cases", [])}

    built = _build_cases(db, user_id=user.id)
    babies = {c["child"]["id"]: baby_status(c) for c in built}
    # Who is seen first: the priority score of the visit protocol (Nov 2026).
    ranked = {c["child"]["id"]: _priority(c) for c in built}
    protein_done = {mid for (mid,) in db.query(models.FormResponse.mother_id).filter(
        models.FormResponse.mother_id.in_([m.id for m in mothers]),
        models.FormResponse.form_key == "mother_protein_intake",
        models.FormResponse.status == "submitted")} if mothers else set()

    # What each baby already had today, and the drafts waiting (review of 30
    # Oct 2026): coming back to a baby must not start the growth check again —
    # "I should get the complementary feeding form or the breastfeeding form,
    # whichever is pending" — and "a partially filled visit … kindly fill it up"
    # comes on top, with any draft.
    code_of = {form_key: code for code, (form_key, _who) in FORMS.items()}
    child_by_id = {c.id: c for kids in children.values() for c in kids}
    mother_by_id = {m.id: m for m in mothers}
    done_today: Dict[int, set] = defaultdict(set)
    if child_by_id:
        for child_id, form_key in db.query(models.FormResponse.child_id, models.FormResponse.form_key).filter(
                models.FormResponse.child_id.in_(list(child_by_id)),
                models.FormResponse.status == "submitted",
                models.FormResponse.assessment_date == as_of):
            if form_key in code_of:
                done_today[child_id].add(code_of[form_key])
    drafts: List[Dict[str, Any]] = []
    if mothers:
        owned = [models.FormResponse.mother_id.in_(list(mother_by_id))]
        if child_by_id:
            owned.append(models.FormResponse.child_id.in_(list(child_by_id)))
        for r in (db.query(models.FormResponse)
                  .filter(models.FormResponse.status == "draft",
                          models.FormResponse.form_key.in_(list(code_of)), or_(*owned))
                  .order_by(models.FormResponse.id.desc()).limit(DRAFTS_SHOWN)):
            kid = child_by_id.get(r.child_id) if r.child_id else None
            mom = mother_by_id.get(kid.mother_id if kid else r.mother_id)
            if mom is None:
                continue
            drafts.append({"response_id": r.id, "form": code_of[r.form_key],
                           "mother_id": mom.id, "mother_name": mom.mother_name,
                           "child_id": kid.id if kid else None, "child_name": kid.child_name if kid else None,
                           "saved_on": r.assessment_date.isoformat()})
    unfinished: List[Dict[str, Any]] = []

    def person(m: models.Mother, key: str) -> Optional[models.Child]:
        return children[m.id][0] if FORMS[key][1] == "child" and children[m.id] else None

    urgent: List[Dict[str, Any]] = []
    today: List[Dict[str, Any]] = []
    finish: List[Dict[str, Any]] = []
    week: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    week_ends = as_of + timedelta(days=WEEK_DAYS)
    cases: List[Dict[str, Any]] = []

    for m in mothers:
        kids = children[m.id]
        mtype = types.get(m.id) or m.declared_adoption_type or ("anc" if not kids else None)
        if new_protocol and kids and kids[0].id in child_plans:
            mtype = _BUCKET_TYPE.get(child_plans[kids[0].id]["bucket"], mtype)
        kid_rows = []
        for k in kids:
            st = babies.get(k.id) or {"status": NONE, "reasons": ["no_growth_check"], "latest": None}
            kid_rows.append({"id": k.id, "name": k.child_name, "uid": k.child_uid, "gender": k.gender,
                             "age_days": _age_days(k.dob, as_of), **st})
        if m.dropped_out_on is not None:
            # A confirmed drop-out leaves Today; she stays on the line list.
            cases.append({"mother_id": m.id, "mother_name": m.mother_name, "mother_uid": m.mother_uid,
                          "type": mtype, "status": NONE, "reason": "dropped_out", "next": None,
                          "children": kid_rows})
            continue
        for k in kids:
            st = babies.get(k.id) or {"status": NONE, "reasons": ["no_growth_check"], "latest": None}
            had = done_today.get(k.id, set())
            if new_protocol:
                today_plan = (child_plans.get(k.id) or {}).get("today") or {"visited": False, "pending": []}
                had = set(today_plan.get("done") or []) if today_plan["visited"] else set()
                pending = list(today_plan["pending"])
            else:
                pending = [f for f in _baby_forms(_age_days(k.dob, as_of)) if f not in had]
            if had and pending:
                # Today's visit begun but not finished: carry on from here.
                unfinished.append({"mother_id": m.id, "mother_name": m.mother_name, "child_id": k.id,
                                   "child_name": k.child_name,
                                   "done": [f for f in FORM_ORDER if f in had], "pending": pending})
            elif st.get("see_within_days") and not had:
                # Seen today already: not "see soon" again until tomorrow.
                last_check = (st.get("latest") or {}).get("date")
                by = (date.fromisoformat(last_check[:10]) + timedelta(days=st["see_within_days"])
                      if last_check else as_of)
                urgent.append({"mother_id": m.id, "mother_name": m.mother_name, "child_id": k.id,
                               "child_name": k.child_name, "status": st["status"], "reasons": st["reasons"],
                               "see_within_days": st["see_within_days"],
                               "forms": pending,
                               "last_check": last_check,
                               # "Weight went down · visit by Sun" (Learner Redesign review).
                               "visit_by": max(by, as_of).isoformat(),
                               "danger": st.get("danger"),
                               "priority": ranked.get(k.id)})

        # Registration not finished: no protein form, or a birth with no baby yet.
        delivered = mtype in ("pnc_lt5", "pnc_ge5", "sn") or bool(kids)
        # A mother whose baby was adopted at the split age or older: the visits
        # are about the child, not her protein intake (review of 30 Oct 2026:
        # "this is not a priority for a mother who has a five month or older
        # baby — neglect protein count form for that, focus only on the child").
        # The November 2026 protocol asks it of every mother again (PF on day
        # 0 of each bucket) — docs/visit-protocol-2026-11.md.
        protein_asked = new_protocol or mtype != "pnc_ge5"
        # The November protocol puts PF on the visit itself (day 0 of every
        # bucket): when the visit due now already asks for it, a "finish:
        # protein" row would ask a second time.
        pf_in_visit = new_protocol and any(
            i["key"] == "protein" and date.fromisoformat(i["due_on"]) <= as_of for i in plan.get(m.id, []))
        if new_protocol and not kids and m.declared_adoption_type in visit_plan.POSTNATAL_TYPES:
            # Day 0 there is MF → ChF → CG → BF → PF: the baby first, her
            # protein form after it.
            finish.append({"mother_id": m.id, "mother_name": m.mother_name, "missing": "baby",
                           "then": ["protein"] if m.id not in protein_done else []})
        elif protein_asked and m.id not in protein_done and not pf_in_visit:
            finish.append({"mother_id": m.id, "mother_name": m.mother_name, "missing": "protein",
                           "then": ["baby"] if delivered and not kids else []})
        elif delivered and not kids:
            finish.append({"mother_id": m.id, "mother_name": m.mother_name, "missing": "baby", "then": []})

        # Forms due today or late, and the coming week — grouped by person.
        groups: Dict[tuple, Dict[str, Any]] = {}
        for item in plan.get(m.id, []):
            if item["key"] == "protein" and not protein_asked:
                continue
            due = date.fromisoformat(item["due_on"])
            # The new protocol names the baby a visit is for, and the
            # mother's protein form rides on that baby's visit.
            kid = child_by_id.get(item["child_id"]) if "child_id" in item else person(m, item["key"])
            if FORMS[item["key"]][1] == "child" and kid is None:
                continue          # the baby is not registered yet: "finish" covers it
            gkey = ("today" if due <= as_of else item["due_on"], kid.id if kid else None)
            g = groups.setdefault(gkey, {
                "mother_id": m.id, "mother_name": m.mother_name,
                "child_id": kid.id if kid else None, "child_name": kid.child_name if kid else None,
                # "Baby of Komal · 5 mo", "Sunita · Pregnant 36 weeks" (Learner Redesign review).
                "age_days": _age_days(kid.dob, as_of) if kid else None,
                "weeks": None if kid else _pregnancy_weeks(m, as_of),
                "forms": [], "late_days": 0, "due_on": item["due_on"]})
            if "ask_delivery" in item:
                g["ask_delivery"] = bool(g.get("ask_delivery") or item["ask_delivery"])
            g["forms"].append({"key": item["key"], "late_days": item["late_days"], "missing": item["missing"]})
            g["late_days"] = max(g["late_days"], item["late_days"])
            g["due_on"] = min(g["due_on"], item["due_on"])
        for (when, _kid), g in groups.items():
            if when == "today":
                today.append(g)
            elif date.fromisoformat(when) <= week_ends:
                # "This week" is the next 7 days, where engine.field_plan stops
                # too; the November protocol's next visit may be further off,
                # and stays the case's next visit on the line list below.
                week[when].append(g)

        # The line list row: worst status of the babies, then late visits.
        status, reason = GREEN, "all_done"
        for k in kid_rows:
            if _RANK[k["status"]] > _RANK[status]:
                status, reason = k["status"], (k["reasons"] or ["low"])[0]
        late = max((g["late_days"] for (w, _), g in groups.items() if w == "today"), default=None)
        if any(w["code"] == "edd_passed" for w in warnings.get(m.id, [])):
            status, reason = RED, "edd_passed"
        elif late is not None and _RANK[status] < _RANK[YELLOW]:
            status, reason = YELLOW, "late" if late > 0 else "due_today"
        if any(f["mother_id"] == m.id for f in finish) and _RANK[status] < _RANK[YELLOW]:
            status, reason = YELLOW, "finish_registration"
        upcoming = sorted((g for (w, _), g in groups.items()), key=lambda g: g["due_on"])
        cases.append({
            "mother_id": m.id, "mother_name": m.mother_name, "mother_uid": m.mother_uid,
            "type": mtype, "status": status, "reason": reason,
            "next": {"due_on": upcoming[0]["due_on"], "forms": [f["key"] for f in upcoming[0]["forms"]],
                     "child_id": upcoming[0]["child_id"]} if upcoming else None,
            "children": kid_rows,
        })

    urgent.sort(key=lambda u: (sort_key(u["priority"]), -_RANK[u["status"]], u["last_check"] or ""))
    today.sort(key=lambda g: (-g["late_days"], g["mother_name"] or ""))
    cases.sort(key=lambda c: (-_RANK[c["status"]], (c["next"] or {}).get("due_on") or "9999", c["mother_name"] or ""))

    targets: List[Dict[str, Any]] = []
    if view:
        for t in ("anc", "pnc_lt5", "pnc_ge5"):
            target = int((view.get("targets") or {}).get(t) or 0)
            adopted = int((view.get("adoptions") or {}).get(t) or 0)
            if target or adopted:
                targets.append({"type": t, "target": target, "adopted": adopted, "more": max(0, target - adopted)})

    since = as_of - timedelta(days=as_of.weekday())          # this week, from Monday
    done_week = db.query(models.FormResponse.id).filter(
        models.FormResponse.submitted_by_user_id == user.id,
        models.FormResponse.status == "submitted",
        models.FormResponse.assessment_date >= since,
        models.FormResponse.assessment_date <= as_of).count()
    progress = _progress(view, protocol_progress, today, week, as_of, done_week)

    return {
        "available": True,
        "as_of": as_of.isoformat(),
        "protocol": protocol,
        "project": {"name": project.name, "slug": project.slug} if project is not None else None,
        "urgent": urgent,
        "unfinished": unfinished,
        "drafts": drafts,
        "today": today,
        "finish": finish,
        "targets": targets,
        "week": [{"date": d, "items": week[d]} for d in sorted(week)],
        "cases": cases,
        "done_this_week": done_week,
        "nil_days": (view or {}).get("nil_days"),
        "progress": progress,
    }


# "My progress" (Learner Redesign review, 30 Oct 2026): the forms of a visit
# shown as bars, with the pregnancy check and protein form as one bar.
PROGRESS_BARS = (("gm", ("gm",)), ("bf", ("bf",)), ("cf", ("cf",)), ("anc_pf", ("anc", "protein")))
BEHIND_NAMES = 3


def _progress(view: Optional[Dict[str, Any]], protocol_progress: Optional[Dict[str, Any]],
              today: List[Dict[str, Any]], week: Dict[str, List[Dict[str, Any]]],
              as_of: date, done_week: int) -> Dict[str, Any]:
    """Where the worker stands: visits made against visits due (and on time),
    each form's done against expected by today and what falls due in the next
    7 days, and this week's forms. On the November 2026 protocol from its
    planner (app/visit_protocol.progress); on the older one from the MASD
    expected-forms table, the same numbers the supervisors see."""
    if protocol_progress is not None:
        expected, done = protocol_progress["expected"], protocol_progress["done"]
        visits = protocol_progress["visits"]
    else:
        own = (view or {}).get("own") or {}
        expected, done = own.get("expected") or {}, own.get("actual") or {}
        visits = None
    soon: Counter = Counter()
    for items in week.values():
        for g in items:
            soon.update(f["key"] for f in g["forms"])
    bars = []
    for key, codes in PROGRESS_BARS:
        e = sum(int(expected.get(c) or 0) for c in codes)
        d = sum(int(done.get(c) or 0) for c in codes)
        s = sum(soon[c] for c in codes)
        if e or d or s:
            bars.append({"key": key, "done": d, "expected": e, "soon": s})
    sunday = as_of + timedelta(days=6 - as_of.weekday())
    left = sum(len(g["forms"]) for g in today)
    left += sum(len(g["forms"]) for day, items in week.items() if date.fromisoformat(day) <= sunday for g in items)
    behind = sorted(today, key=lambda g: -g["late_days"])
    names: List[str] = []
    for g in behind:
        name = g.get("child_name") or g.get("mother_name")
        if name and name not in names:
            names.append(name)
    return {
        "visits": visits,
        "forms": bars,
        "week": {"done": done_week, "due": done_week + left, "finish": names[:BEHIND_NAMES],
                 "more": max(0, len(names) - BEHIND_NAMES)},
    }
