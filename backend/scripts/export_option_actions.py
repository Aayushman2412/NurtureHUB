"""
Write the "questions, options and LAP actions" workbook (review of 29 Nov 2026).

    cd backend && venv-win/Scripts/python.exe -m scripts.export_option_actions [OUT.xlsx]

Reads the default version of every form from the database (the version the
learners see; no learner-facing form is pinned per project) and writes:
  Read me · Options and actions · Number triggers · Visit schedule · App questions
The per-option rows come from app/option_actions.py; the other sheets restate
the rules in app/fieldplan.py, app/growth_entry_checks.py, app/visit_protocol.py
and docs/visit-protocol-2026-11.md, with their numbers read from that code.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app import fieldplan, growth_entry_checks as gec, models, visit_protocol as vp
from app.database import SessionLocal
from app.option_actions import COLUMNS, option_rows
from app.routers.forms import PROTEIN_HIGH_TOTAL_G

# Field forms first (the order of a visit), then the registration forms.
FORM_ORDER = ("growth_monitoring", "breastfeeding", "complementary_feeding", "antenatal",
              "mother_protein_intake", "mother_registration", "child_registration", "learner_registration")
DEFAULT_OUT = Path(__file__).resolve().parents[2] / "review_2026-11-29" / "EduPoshan_questions_options_LAP_actions.xlsx"

HEAD_FILL = PatternFill("solid", fgColor="0F5F5C")
HEAD_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(wrap_text=True, vertical="top")
FILLS = {"As per LAP (green)": "E5F4E4", "Needs tutorial (red)": "FBEBEB", "Danger sign": "F9D6D5"}


def number_triggers() -> list[tuple]:
    z_red, z_yellow = fieldplan.RED_BELOW_Z, fieldplan.YELLOW_BELOW_Z
    lo = gec.IMPOSSIBLE_Z
    return [
        ("Check growth", "Weight-for-age, length-for-age, weight-for-length (WHO 2006 z-score)",
         f"z below {z_red}", f"Red — 'Needs care now'. For weight-for-age or weight-for-length: see the baby again within {fieldplan.SEE_WITHIN_DAYS} days."),
        ("Check growth", "Same", f"z from {z_red} to {z_yellow}", "Yellow — 'Watch closely'."),
        ("Check growth", "Same", f"z {z_yellow} or above", "Green — 'Growing well'."),
        ("Check growth", "Weight compared with the last check", "Lower than last time",
         f"Red — 'Weight fell'; see again within {fieldplan.SEE_WITHIN_DAYS} days."),
        ("Check growth", "Weight-for-age percentile compared with the last check", "Lower percentile (weight not lower)",
         f"Yellow — 'Not gaining'; see again within {fieldplan.SEE_WITHIN_DAYS} days."),
        ("Check growth", "Danger box (act today)",
         f"Weight-for-age z below {fieldplan.SEVERE_Z} (very low weight), weight-for-length z below {fieldplan.SEVERE_Z} "
         f"(very thin), or {int(fieldplan.BIG_LOSS * 100)} % or more weight lost since the last check",
         "Red 'Act today' box: weigh again on the same scale; if right, take the baby to the PHC / NRC today; "
         "'Tell my supervisor' button."),
        ("Check growth (while typing)", "Impossible value",
         f"Weight-for-age z below {lo['wfa'][0]:g} or above +{lo['wfa'][1]:g}; length-for-age below {lo['lfa'][0]:g} or above "
         f"+{lo['lfa'][1]:g}; weight-for-length below {lo['wfl'][0]:g} or above +{lo['wfl'][1]:g}",
         "'This weight is not possible for the baby's age. Check the scale and weigh again.' The learner re-measures or confirms."),
        ("Check growth (while typing)", "Likely typing error",
         f"Weight more than {gec.TYPING_ERROR_ABOVE:g}× or less than {gec.TYPING_ERROR_BELOW:g}× the expected weight "
         "(the previous weight carried along the baby's own weight-for-age curve to today)",
         "Asks to check and re-weigh; the learner can confirm the value."),
        ("Check growth (while typing)", "Weight loss since the last check",
         f"{int(gec.LOSS_REFER_AT * 100)} % or more / {int(gec.LOSS_REVISIT_AT * 100)}–{int(gec.LOSS_REFER_AT * 100)} %",
         f"Re-weigh, check danger signs, refer today / ask about diarrhoea, fever and feeding, revisit within {gec.REVISIT_WITHIN_DAYS} days."),
        ("Check growth (while typing)", "Newborn rule", f"Baby under {gec.NEWBORN_UNDER_DAYS} days and more than "
         f"{int(gec.NEWBORN_MAX_LOSS * 100)} % below the birth weight", "Refer today."),
        ("Check growth (while typing)", "Length", f"More than {gec.LENGTH_SHORTER_CM:g} cm shorter than before",
         "Measure again with two people."),
        ("Breastfeeding", "Stop rule (babies under 6 months)",
         "Last 2 breastfeeding forms all green AND weight-for-age at or above the 30th percentile (z ≥ −0.52) AND "
         "weight-for-age z not falling", "Breastfeeding forms stop. They reopen, every question back, if the baby drops below "
         "the 30th percentile or the z-score falls. At 180 days they stop once 5 forms are done."),
        ("Mother's protein form", "Total protein, past 24 hours", "Σ (servings in the past 24 h × protein per serving)",
         f"Under {vp.PF_TOTAL_G:g} g, or high-quality protein under {vp.PF_HQ_G:g} g → repeat every {vp.PF_EVERY_DAYS} days "
         f"(never less than {vp.PF_MIN_GAP_DAYS} days apart, at the nearest child visit). Two forms in a row with "
         f"≥ {vp.PF_TOTAL_G:g} g total and ≥ {vp.PF_HQ_G:g} g high-quality → stops for good. Over "
         f"{PROTEIN_HIGH_TOTAL_G:g} g → flagged as implausibly high for a second look."),
        ("Pregnancy check", "Gestational age (from the LMP)", "35 weeks or more",
         "Every visit first asks 'Has the delivery happened?' (see 'App questions')."),
        ("Complementary feeding", "Baby's age", "Under 180 days", "The form cannot be filled; the app says when it is due."),
    ]


SCHEDULE = [
    ("ANC (registered pregnant)", "Day 0", "Mother form → pregnancy check → protein form"),
    ("ANC", "Every 15 days until delivery", "Pregnancy check + protein form"),
    ("ANC", "From 35 weeks", "'Has the delivery happened?' first. Yes → child form → growth check → breastfeeding; the mother "
     "moves to PNC <6M, counted from this visit."),
    ("PNC <6M (baby under 180 days)", "Day 0", "Mother form → child form → growth check → breastfeeding → protein form"),
    ("PNC <6M", "Days 0, 1, 2, 3, 5, 7, 10, 12, 14, 21, 28, 42, then every 30 days",
     "Growth check every visit; breastfeeding by the breastfeeding rule"),
    ("PNC <6M", "From the first visit at 180 days (CF day 0)",
     "CF day 0 · 5 · 10 · 15 · 30 · 45 · 60: growth check + CF-1 … CF-7; then monthly to 1 year; then every 3 months. "
     "Breastfeeding joins only while fewer than 5 are done."),
    ("PNC ≥6M (baby 180 days or older)", "Day 0", "Mother form · child form · growth check · BF-1 · CF-1 · protein form"),
    ("PNC ≥6M", "Days 1, 2, 3, 5", "Growth check + BF-2 … BF-5 (CF-2 on day 5)"),
    ("PNC ≥6M", "Days 10, 15, 30, 45, 60", "Growth check + CF-3 … CF-7"),
    ("PNC ≥6M", "After day 60", "Growth check + CF monthly to 1 year; then every 3 months"),
    ("All", "Any visit", "A visit within ±2 days of its day counts for that day. Missed breastfeeding forms are done at the next "
     "visits until 5 are complete."),
    ("All (mother's protein form)", "After the birth", "First at the adoption visit (or the first visit after delivery), then every "
     "15 days until two forms in a row meet both targets."),
]

APP_QUESTIONS = [
    ("Has the delivery happened?", "Every pregnancy visit from 35 weeks", "Yes",
     "Child form → growth check → breastfeeding (→ protein). No more pregnancy checks; the mother moves to PNC <6M."),
    ("Has the delivery happened?", "", "No", "Pregnancy check + protein form as usual; asked again at the next visit."),
    ("Confirm drop-out", "Mother still not breastfeeding at 2 visits after counselling", "Confirm",
     "The adoption ends with the reason 'not breastfeeding'; its visits stop."),
    ("Tell my supervisor", "Danger box on the baby's page", "Tap", "A notification goes to the learner's batch monitor / supervisor."),
]

README = [
    "EduPoshan — every question and answer option, and what the app does when it is picked",
    f"Made {date.today():%d %b %Y} from the forms learners see now (default versions).",
    "",
    "Options and actions — one row per answer option (one per food for the protein grid). Columns:",
    "  Verdict: As per LAP (green) / Needs tutorial (red) / Danger sign — how the answer is scored.",
    "  Shown to the learner when picked: the coaching message or video.",
    "  What the app does (LAP action): the schedule change, referral, drop-out or repeat that follows.",
    "  'Recorded for reports; no automatic action yet' = a place where a LAP trigger can be added.",
    "Number triggers — what weights, lengths, z-scores and protein totals set off (the basis of every check).",
    "Visit schedule — the November 2026 LAP for the three adoption types.",
    "App questions — questions the app asks outside the forms.",
    "",
    "Please write changes in the Comments column.",
]


def _sheet(wb: Workbook, title: str, headings: list[tuple], rows: list) -> None:
    ws = wb.create_sheet(title)
    ws.append([h for h, _ in headings])
    for cell in ws[1]:
        cell.fill, cell.font, cell.alignment = HEAD_FILL, HEAD_FONT, WRAP
    for i, (_, width) in enumerate(headings, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for r in rows:
        ws.append(list(r))
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = WRAP
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def build(forms: list[tuple[str, str, dict]]) -> Workbook:
    wb = Workbook()
    readme = wb.active
    readme.title = "Read me"
    for line in README:
        readme.append([line])
    readme["A1"].font = Font(bold=True, size=13)
    readme.column_dimensions["A"].width = 120

    rows = [r for key, title, schema in forms for r in option_rows(key, title, schema)]
    _sheet(wb, "Options and actions", [(h, w) for _, h, w in COLUMNS], [[r[k] for k, _, _ in COLUMNS] for r in rows])
    ws = wb["Options and actions"]
    verdict_col = [k for k, _, _ in COLUMNS].index("verdict") + 1
    for row in ws.iter_rows(min_row=2):
        fill = FILLS.get(row[verdict_col - 1].value or "")
        if fill:
            row[verdict_col - 1].fill = PatternFill("solid", fgColor=fill)

    _sheet(wb, "Number triggers", [("Form", 22), ("What is measured", 36), ("Rule", 48), ("What the app does", 70)],
           number_triggers())
    _sheet(wb, "Visit schedule", [("Adoption type", 30), ("When", 44), ("Forms", 80)], SCHEDULE)
    _sheet(wb, "App questions", [("Question", 28), ("Asked when", 40), ("Answer", 12), ("What the app does", 80)], APP_QUESTIONS)
    return wb


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    with SessionLocal() as db:
        defs = {d.form_key: d for d in db.query(models.FormDefinition).all()}
        forms = []
        for key in FORM_ORDER:
            d = defs.get(key)
            if d is None:
                continue
            schema = d.default_version.schema_json if d.default_version else d.schema_json
            forms.append((key, d.title, schema or {}))
    wb = build(forms)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print(f"wrote {out} ({sum(1 for _ in wb['Options and actions'].iter_rows()) - 1} option rows)")


if __name__ == "__main__":
    main()
