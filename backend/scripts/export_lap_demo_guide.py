"""
The 15-minute LAP demo guide (review of 29 Nov 2026, for Dr Rupal's demo):
"for each type of option based on what is their status the next forms will get
automated … how EduPoshan has incorporated it and how it is taking me through
at each level for three different types of adoptions".

    cd backend && venv-win/Scripts/python.exe -m scripts.export_lap_demo_guide [OUT.xlsx]

It runs `scripts.seed_protocol_scenarios --verify` (the 17 local test mothers,
re-create them for the day first with --remove then --create) and writes what
each one proves, what the spec expects and what the app shows TODAY, as a
walk-through ordered by adoption type plus the full check list.
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT.parent / "review_2026-11-29" / "EduPoshan_LAP_demo_guide.xlsx"
HEAD = PatternFill("solid", fgColor="0F5F5C")
WRAP = Alignment(wrap_text=True, vertical="top")

# The walk-through: (step, minutes, adoption type, scenario names, what to point out).
STEPS = [
    ("1. Sign in", 1, "—", [], "Sign in as the test learner. Home shows To do and the 'See these babies soon' list."),
    ("2. Pregnancy (ANC)", 3, "ANC", ["Test ANC 20 weeks", "Test ANC 36 weeks"],
     "Day 0 runs Mother form → Pregnancy check → Protein form. From 35 weeks every visit first asks "
     "'Has the delivery happened?' — Yes moves her to PNC <6M."),
    ("3. Baby under 6 months (PNC <6M)", 5, "PNC <6M",
     ["Test PNC 20 days", "Test turning 180", "Test BF dropping points", "Test BF stopped", "Test BF reopens",
      "Test not breastfeeding"],
     "Visit days 0,1,2,3,5,7,10,12,14,21,28,42 then monthly; at 180 days the CF schedule takes over. "
     "Breastfeeding points green twice in a row drop out; BF stops when all green + weight at/above P30 and not "
     "falling, and reopens when the weight falls. Not breastfeeding at 2 visits after counselling → drop-out prompt."),
    ("4. Baby 6 months or older (PNC ≥6M)", 1, "PNC ≥6M", ["Test PNC 7 months"],
     "Day 5 carries Growth check + BF-5 + CF-2 — the schedule fills itself."),
    ("5. Mother's protein", 2, "PNC", ["Test protein met", "Test protein not met"],
     "Protein form every 15 days until two forms in a row have ≥80 g total and ≥40 g high-quality protein."),
    ("6. Growth and urgency", 3, "PNC",
     ["Test severely underweight", "Test wasted", "Test moderately stunted", "Test faltering", "Test growing well",
      "Test measurement check"],
     "Home lists babies to see soon in order of need (tier 1 refer today → tier 3 counsel). Typing 75 kg is "
     "caught as a typing error; a 12 % weight loss says 'weigh again, refer today'."),
]


def run_verify() -> list[dict]:
    out = subprocess.run([sys.executable, "-m", "scripts.seed_protocol_scenarios", "--verify"], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    rows, cur = [], None
    for line in out.splitlines():
        m = re.match(r"^\[(\w+)\] (.+?)  \((.+)\)$", line)
        if m:
            cur = {"result": m.group(1), "name": m.group(2), "proves": m.group(3), "expected": "", "shows": ""}
            rows.append(cur)
        elif cur and line.strip().startswith("expected:"):
            cur["expected"] = line.split("expected:", 1)[1].strip()
        elif cur and line.strip().startswith("app shows:"):
            cur["shows"] = line.split("app shows:", 1)[1].strip()
    for n, r in enumerate(rows, start=1):
        r["id"] = f"SCN-M{n:02d}"
    return rows


def _sheet(wb: Workbook, title: str, heads: list[tuple[str, int]], rows: list[list]) -> None:
    ws = wb.create_sheet(title)
    ws.append([h for h, _ in heads])
    for c in ws[1]:
        c.fill, c.font, c.alignment = HEAD, Font(bold=True, color="FFFFFF"), WRAP
    for i, (_, w) in enumerate(heads, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A2"


def build(checks: list[dict]) -> Workbook:
    by_name = {c["name"]: c for c in checks}
    wb = Workbook()
    ws = wb.active
    ws.title = "Read me"
    for line in [
        "EduPoshan — 15-minute demo of the Learning Action Protocol (LAP, November 2026)",
        f"Checked {date.today():%d %b %Y}: {sum(c['result'] == 'MATCH' for c in checks)} of {len(checks)} test mothers "
        "show exactly what the protocol says.",
        "",
        "Each test mother is one rule of the protocol, set up so that TODAY is the visit that proves it.",
        "Open her (Adoptions → the mother → her baby) and show the To do tab: the forms listed are the ones the "
        "protocol schedules for today, worked out by the app from her adoption type and her answers so far.",
        "The test mothers live on the demo laptop (IDs SCN-M01 … SCN-M17, learner 'Test Scenario Learner').",
        "Re-create them on the day of a demo so 'today' is right: python -m scripts.seed_protocol_scenarios --remove,",
        "then --create, then --verify (every line must say MATCH).",
    ]:
        ws.append([line])
    ws["A1"].font = Font(bold=True, size=13)
    ws.column_dimensions["A"].width = 120

    demo = []
    for step, mins, kind, names, point in STEPS:
        if not names:
            demo.append([step, mins, kind, "", point, "", ""])
        for i, name in enumerate(names):
            c = by_name.get(name, {})
            demo.append([step if i == 0 else "", mins if i == 0 else "", kind if i == 0 else "",
                         f"{c.get('id', '')} {name}", point if i == 0 else "", c.get("shows", ""), c.get("result", "")])
    _sheet(wb, "15-minute demo", [("Step", 26), ("Min", 6), ("Adoption type", 14), ("Open this mother", 30),
                                  ("What to point out (the LAP rule)", 60), ("What the app shows today", 70),
                                  ("Check", 9)], demo)
    _sheet(wb, "All 17 checks", [("ID", 10), ("Test mother", 26), ("What it proves", 46), ("The spec expects", 50),
                                 ("The app shows today", 70), ("Result", 10)],
           [[c["id"], c["name"], c["proves"], c["expected"], c["shows"], c["result"]] for c in checks])
    return wb


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    checks = run_verify()
    if not checks:
        raise SystemExit("No scenarios found — run seed_protocol_scenarios --create first.")
    out.parent.mkdir(parents=True, exist_ok=True)
    build(checks).save(out)
    print(f"wrote {out}: {sum(c['result'] == 'MATCH' for c in checks)}/{len(checks)} MATCH")


if __name__ == "__main__":
    main()
