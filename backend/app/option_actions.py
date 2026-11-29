"""
Every answer option of every form, with what the app does when it is picked.

Asked for on 29 Nov 2026 (Dr Nandish, for Devji sir's review): "all of them,
questions with options of different forms, in an Excel sheet, and possible
triggers for the action protocol for each option".

`form_catalog.py` lists one row per QUESTION; this lists one row per OPTION
(and one per protein-grid food), so a reviewer can read, answer by answer,
the verdict, the message the learner sees and the Learning Action Protocol
(LAP) action that follows — the schedule, a referral, a drop-out, a repeat.

The per-option actions come from the code that acts on them:
  * verdicts and coaching messages      — the form schemas themselves
  * breastfeeding drop-out / stop rules  — app/visit_protocol.py
  * growth colours, danger, entry checks — app/fieldplan.py, app/growth_entry_checks.py
  * pregnancy danger signs → referral    — app/care_alerts.py (on_anc_danger)
  * protein totals and the 15-day repeat — app/routers/forms.py, app/visit_protocol.py
so a change there must be mirrored here. Pure: schemas in, rows out.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.form_catalog import _flow_order

# (key, heading, width) — the order of the Options sheet.
COLUMNS: List[tuple] = [
    ("form", "Form", 20),
    ("no", "Q. no.", 7),
    ("section", "Section", 20),
    ("question", "Question", 46),
    ("answer_type", "Answer type", 14),
    ("option", "Answer option", 42),
    ("offered", "Option offered only when", 22),
    ("asked_if", "Question asked only when", 30),
    ("verdict", "Verdict", 18),
    ("shown", "Shown to the learner when picked", 46),
    ("action", "What the app does (LAP action)", 60),
    ("goes_to", "Then goes to", 24),
    ("comments", "Comments", 30),
]

RECORDED = "Recorded for reports; no automatic action yet."
_TYPES = {
    "text": "Text", "textarea": "Long text", "number": "Number", "date": "Date", "dropdown": "Choose one",
    "radio": "Choose one", "checkbox": "Choose any", "image": "Photo", "single": "Choose one", "multi": "Choose any",
}
_VERDICT = {"green": "As per LAP (green)", "red": "Needs tutorial (red)"}

# What a verdict does, per form. Breastfeeding has the LAP drop-out rule.
_BF_GREEN = ("Listed under 'Doing well'. Babies under 6 months: green in 2 breastfeeding forms in a row → "
             "this question is no longer asked. All questions green in the last 2 forms AND weight-for-age at or "
             "above the 30th percentile AND not falling → breastfeeding forms stop (they restart, every question "
             "back, if the baby drops below the 30th percentile or the weight-for-age z-score falls).")
_BF_RED = ("Listed under 'Not doing well' with the message. The question stays in every breastfeeding form "
           "and breastfeeding forms continue.")
_GREEN = "Listed under 'Doing well' on the result page."
_RED = "Listed under 'Not doing well' on the result page, with the message."
_CF_NOTE = " The complementary-feeding schedule itself is fixed (CF-1 … CF-7, then monthly); answers do not change it yet."

# Flat-form answers the protocol reacts to: (form, field id) → {option value: action}.
_FLAT_ACTIONS: Dict[tuple, Dict[str, str]] = {
    ("growth_monitoring", "measurement_completed"): {
        "yes": "Weight and length are asked next. From them the app works out weight-for-age, length-for-age and "
               "weight-for-length, sets the baby's colour (Needs care / Watch / Fine) and checks for danger "
               "— see the 'Number triggers' sheet.",
        "no": "The reasons are asked. No growth status is worked out from this visit.",
    },
    ("growth_monitoring", "breastfed_24h"): {
        "yes": "Breastfeeding forms continue as the breastfeeding rule decides.",
        "no": "The mother is taken as NOT breastfeeding: breastfeeding forms stop and the learner is asked to counsel "
              "her to restart. Still not breastfeeding at 2 consecutive visits after counselling → the learner "
              "confirms the adoption as a drop-out.",
    },
}

# Number / date questions: field id → what follows from the value.
_FIELD_ACTIONS: Dict[str, str] = {
    "baby_weight": "Growth status, danger box and entry checks — see the 'Number triggers' sheet.",
    "baby_length": "Length-for-age and weight-for-length — see the 'Number triggers' sheet.",
    "measurement_date": "Day of the visit: counts for a due visit within ±2 days.",
    "current_weight": "Weight gain since the previous pregnancy check is worked out (shown read-only).",
    "assessment_date": "Day of the visit: counts for a due visit within ±2 days.",
    "lmp": "Sets the expected delivery date (LMP + 280 days). From 35 weeks every visit first asks "
           "'Has the delivery happened?' (see 'App questions').",
    "adoption_date": "Day 0 of the visit schedule (see 'Visit schedule').",
    "dob": "Decides the adoption type: baby under 180 days at adoption → PNC <6M, else PNC ≥6M. "
           "Complementary feeding starts at 180 days.",
    "birth_weight": "Babies under 3 weeks: more than 10 % below the birth weight → refer today.",
}


def _row(**kw: Any) -> Dict[str, Any]:
    row = {key: "" for key, _, _ in COLUMNS}
    row.update({k: v for k, v in kw.items() if v is not None})
    return row


def _condition(c: dict, fields: Dict[str, dict]) -> str:
    kind = c.get("kind")
    if kind == "ageLtDays":
        return f"baby younger than {c.get('days')} days"
    if kind == "ageGteDays":
        return f"baby {c.get('days')} days or older"
    target = fields.get(c.get("fieldId")) or {}
    labels = {o.get("value"): o.get("label") for o in target.get("options") or [] if isinstance(o, dict)}
    answers = " or ".join(f"'{labels.get(v, v)}'" for v in c.get("anyOf") or [])
    return f"'{target.get('label') or c.get('fieldId')}' is {answers}"


def _conditions(rules: Any, fields: Dict[str, dict]) -> str:
    return " and ".join(_condition(c, fields) for c in rules or [] if isinstance(c, dict))


def _flat_option_action(form_key: str, field: dict, opt: dict, mother_word: str) -> str:
    special = _FLAT_ACTIONS.get((form_key, field.get("id")), {})
    if opt.get("value") in special:
        return special[opt["value"]]
    if opt.get("danger"):
        return (f"DANGER SIGN. The learner gets a notification 'Refer {mother_word} today': take her to the PHC / FRU "
                "today and tell the supervisor. Shown in red on the form.")
    if opt.get("exclusive"):
        return "Picking this clears the other choices. " + RECORDED
    return RECORDED


def flat_rows(form_key: str, title: str, schema: dict) -> List[Dict[str, Any]]:
    fields = [f for f in schema.get("fields") or [] if isinstance(f, dict)]
    by_id = {f.get("id"): f for f in fields}
    rows: List[Dict[str, Any]] = []
    for no, f in enumerate(fields, start=1):
        ftype = f.get("type") or "text"
        base = dict(form=title, no=no, question=f.get("label") or f.get("id") or "",
                    answer_type=_TYPES.get(ftype, ftype), asked_if=_conditions(f.get("showIf"), by_id))
        opts = [o for o in f.get("options") or [] if isinstance(o, dict)]
        if not opts:
            action = _FIELD_ACTIONS.get(f.get("id") or "", "Computed by the app (read only)." if f.get("computed") else RECORDED)
            limits = ""
            if ftype == "number" and (f.get("min") is not None or f.get("max") is not None):
                limits = f"Accepted {f.get('min', '')}–{f.get('max', '')}"
            rows.append(_row(**base, option=limits or "(typed answer)", action=action))
            continue
        for o in opts:
            rows.append(_row(**base, option=o.get("label") or o.get("value") or "",
                             offered=_conditions(o.get("showIf"), by_id),
                             verdict="Danger sign" if o.get("danger") else "",
                             action=_flat_option_action(form_key, f, o, "the mother")))
        if f.get("allowOther"):
            rows.append(_row(**base, option="Other (please specify)", action=RECORDED))
    return rows


def _shown(opt: dict) -> str:
    act = opt.get("action") or {}
    kind = act.get("type")
    if kind == "notify":
        return act.get("message") or ""
    if kind == "video":
        span = ""
        if act.get("startSeconds") is not None or act.get("endSeconds") is not None:
            span = f" ({act.get('startSeconds') or 0}–{act.get('endSeconds') or 'end'} s)"
        return _join_text(act.get("message"), f"Video: {act.get('url') or ''}{span}")
    if kind and kind != "none":
        return _join_text(f"[{kind}]", act.get("message"))
    return ""


def _join_text(*parts: Optional[str]) -> str:
    return " — ".join(p for p in parts if p)


def _flow_option_action(form_key: str, opt: dict) -> str:
    verdict = opt.get("verdict")
    if form_key == "breastfeeding":
        text = _BF_GREEN if verdict == "green" else _BF_RED if verdict == "red" else RECORDED
    else:
        text = _GREEN if verdict == "green" else _RED if verdict == "red" else RECORDED
        if form_key == "complementary_feeding" and verdict:
            text += _CF_NOTE
    if opt.get("exclusive"):
        text = "Picking this clears the other choices. " + text
    return text


def _matrix_rows(base: dict, node: dict) -> List[Dict[str, Any]]:
    cols = "; ".join(c.get("label") or c.get("id") or "" for c in node.get("columns") or [] if isinstance(c, dict))
    base = {**base, "answer_type": cols}
    out = []
    for r in node.get("rows") or []:
        if not isinstance(r, dict):
            continue
        grams = r.get("proteinPerServing")
        if grams is None:
            out.append(_row(**base, option=r.get("label") or "", action=RECORDED))
            continue
        hq = " It is a HIGH-QUALITY protein, so it also adds to high-quality protein." if r.get("highQuality") else ""
        action = (f"Each serving eaten in the past 24 hours adds {grams:g} g to the mother's total protein.{hq} "
                  "Total under 80 g OR high-quality under 40 g → the protein form is repeated every 15 days; two forms "
                  "in a row with both met → it stops for good (see 'Number triggers').")
        out.append(_row(**base, option=r.get("label") or "", action=action))
    return out


def flow_rows(form_key: str, title: str, schema: dict) -> List[Dict[str, Any]]:
    nodes = {k: v for k, v in (schema.get("nodes") or {}).items() if isinstance(v, dict)}
    for n in list(nodes.values()):
        for c in n.get("children") or []:
            if isinstance(c, dict) and c.get("id"):
                nodes.setdefault(c["id"], c)
    titles = {k: v.get("title") or k for k, v in nodes.items()}
    rows: List[Dict[str, Any]] = []
    counter = {"no": 0}

    def add_question(q: dict, section: str) -> None:
        counter["no"] += 1
        base = dict(form=title, no=counter["no"], section=section, question=q.get("title") or q.get("id") or "",
                    answer_type=_TYPES.get(q.get("questionType") or "", "Grid" if q.get("kind") == "matrix" else ""))
        if q.get("kind") == "matrix":
            rows.extend(_matrix_rows(base, q))
            return
        opts = [o for o in q.get("options") or [] if isinstance(o, dict)]
        if not opts:
            rows.append(_row(**base, option="(typed answer)", action=RECORDED))
            return
        for o in opts:
            nxt = o.get("next")
            rows.append(_row(**base, option=o.get("label") or o.get("id") or "",
                             verdict=_VERDICT.get(o.get("verdict") or "", o.get("verdict") or ""),
                             shown=_shown(o), action=_flow_option_action(form_key, o),
                             goes_to=("Ends the form" if nxt == "end" else f"'{titles.get(nxt, nxt)}'") if nxt else ""))

    for node in _flow_order(schema):
        if node.get("kind") == "section":
            for child in node.get("children") or []:
                if isinstance(child, dict):
                    add_question(child, node.get("title") or "")
        elif node.get("kind") in ("question", "matrix"):
            add_question(node, "")
    return rows


def option_rows(form_key: str, title: str, schema: dict) -> List[Dict[str, Any]]:
    """One row per answer option of one form (flat or flow)."""
    schema = schema or {}
    return flow_rows(form_key, title, schema) if schema.get("nodes") else flat_rows(form_key, title, schema)
