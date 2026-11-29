"""
Write the "taps per form" workbook (review of 14 Nov 2026: "how many clicks
does it take to fill a form, the minimum to maximum … a breakup of which
section or which question takes").

    cd backend && venv-win/Scripts/python.exe -m scripts.export_form_taps [OUT.xlsx]

Reads the default version of the five visit forms from the database (the
version learners see) and writes: Read me · Summary · Every step. The counting
rules live in app/form_taps.py. The registration pages are not counted: they
are built by hand (MotherFormPage / ChildFormPage), not from a form schema.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app import models
from app.database import SessionLocal
from app.form_taps import FINISH_TAPS, OPEN_TAPS, STEP_COLUMNS, form_rows, form_summary

FORMS = ("growth_monitoring", "breastfeeding", "complementary_feeding", "antenatal", "mother_protein_intake")
DEFAULT_OUT = Path(__file__).resolve().parents[2] / "review_2026-11-29" / "EduPoshan_taps_per_form.xlsx"
HEAD = PatternFill("solid", fgColor="0F5F5C")
LONG = PatternFill("solid", fgColor="FFF4D6")
WRAP = Alignment(wrap_text=True, vertical="top")

SUMMARY_COLUMNS = [
    ("form", "Form", 30), ("lo", "Taps — least", 11), ("hi", "Taps — most", 11),
    ("screens_lo", "Screens — least", 11), ("screens_hi", "Screens — most", 11),
    ("typed_lo", "Typed answers — least", 11), ("typed_hi", "Typed answers — most", 11),
    ("heaviest", "Heaviest steps on the longest path (taps)", 80),
]

README = [
    "EduPoshan — how many taps each visit form takes",
    "",
    "Least = the answers that end or skip the most (No, 0 days, optional questions skipped).",
    "Most = the answers that show every question, every option ticked, every food eaten.",
    f"Both include {OPEN_TAPS} tap to open the form and {FINISH_TAPS} to finish it (Review, then Confirm and submit).",
    "",
    "How a tap is counted (the same way the app behaves on a phone):",
    "• One question per screen. Every screen ends with Next, except a 'choose one' question in the "
    "Breastfeeding, Complementary feeding and Protein forms: it moves on by itself (1 tap).",
    "• Dropdown = 2 taps (open, pick). A box you type into = 1 tap; the typing itself is in 'Typed answers'.",
    "• A visit date: 1 tap with the Today button, up to 3 for another day. A birth date or LMP: 2 to 4.",
    "• 'Choose any': at least 1 tap, at most every option except 'None' (it clears the others).",
    "• Food grids (Protein form): each food is asked. '0 days' = 2 taps and the rest of the row fills itself; "
    "a food eaten on some days also needs its usual quantity and the past-24-hour quantity (2 taps each).",
    "",
    "'Every step' lists the screens in the order the learner meets them. 'On the longest path' rows are "
    "shaded; 'Share of the longest path' shows which steps to cut first if a form must be shorter.",
    "Mother and child registration are not counted here: they are fixed pages, not built from a form.",
]


def _sheet(wb: Workbook, title: str, columns: list[tuple], rows: list[dict]) -> None:
    ws = wb.create_sheet(title)
    ws.append([h for _, h, _ in columns])
    for c in ws[1]:
        c.fill, c.font, c.alignment = HEAD, Font(bold=True, color="FFFFFF"), WRAP
    for i, (_, _, w) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for r in rows:
        ws.append([r.get(k, "") for k, _, _ in columns])
        if r.get("on_long"):
            for c in ws[ws.max_row]:
                c.fill = LONG
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A2"


def build(forms: list[tuple[str, dict]]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Read me"
    for line in [README[0], f"Made {date.today():%d %b %Y} from the forms learners see now.", *README[1:]]:
        ws.append([line])
    ws["A1"].font = Font(bold=True, size=13)
    ws.column_dimensions["A"].width = 120
    summary, steps = [], []
    for title, schema in forms:
        rows = form_rows(title, schema)
        summary.append(form_summary(title, schema, rows))
        steps.extend(rows)
    _sheet(wb, "Summary", SUMMARY_COLUMNS, summary)
    _sheet(wb, "Every step", STEP_COLUMNS, steps)
    return wb


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    with SessionLocal() as db:
        defs = {d.form_key: d for d in db.query(models.FormDefinition).filter(models.FormDefinition.form_key.in_(FORMS))}
        forms = []
        for key in FORMS:
            d = defs.get(key)
            if d is None:
                continue
            schema = d.default_version.schema_json if d.default_version else d.schema_json
            forms.append((d.title, schema or {}))
    out.parent.mkdir(parents=True, exist_ok=True)
    build(forms).save(out)
    print(f"wrote {out}: {len(forms)} forms")


if __name__ == "__main__":
    main()
