"""
A flow form (breastfeeding, complementary feeding, …) as an Excel sheet and
back. Review of 30 Nov 2026: Chandrapur needs the forms in two weeks and the
logic already exists as a spreadsheet (the Cuedwell sheet) — the team fills a
sheet, uploads it, and the Form Builder has the form, branching and clips
included, instead of someone re-typing 31 questions on the canvas.

One row per answer option (a question with no options — date, number, text —
is one row). Step IDs become the question ids, so a form exported, edited and
imported again keeps every id: past answers and the LAP rules keyed by
question id (the breastfeeding drop-out, for one) keep working. Number ranges,
display switches and custom verdicts, which the sheet does not carry, are kept
from the current form. Food grids and info blocks cannot be written in a sheet:
a form holding them (the protein form) is edited in the builder, and the
endpoint refuses to import over it. Pure: rows in, schema out.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# (key, heading, width, note for the Read me)
COLUMNS: List[Tuple[str, str, int, str]] = [
    ("step", "Step ID", 16, "Short unique id of the question, e.g. bf_latch. Leave blank on the rows that add more options to the question above."),
    ("section_id", "Section ID", 14, "Optional. Questions in a row with the same section are shown as one group (like the breastfeeding form)."),
    ("section", "Section", 22, "The section's title, written once is enough."),
    ("question", "Question", 46, "The question as the learner reads it."),
    ("help", "Help text", 30, "Optional short help under the question."),
    ("type", "Answer type", 12, "single (choose one) · multi (choose any) · number · date · text"),
    ("required", "Required", 9, "Yes or No (default Yes)."),
    ("picture", "Question picture URL", 28, "Optional picture shown with the question (https link or /uploads/… path)."),
    ("option", "Option", 30, "One answer option per row."),
    ("option_picture", "Option picture URL", 28, "Optional picture for this option."),
    ("verdict", "Verdict", 11, "green (as per LAP) · red (needs tutorial) · blank (neither)."),
    ("exclusive", "Clears others", 10, "Yes for 'None of the above' on a choose-any question."),
    ("action", "Action", 10, "none · notify · video · youtube · info — what the app does when this option is picked."),
    ("message", "Action message", 40, "The message the learner sees (also the caption of a video)."),
    ("url", "Video URL", 34, "YouTube link or uploaded video for a video action."),
    ("start", "Clip start (s)", 10, "Seconds into the video where the clip starts (e.g. a 10-second clip: 95 and 105)."),
    ("end", "Clip end (s)", 10, "Seconds where the clip ends."),
    ("goto", "Go to", 14, "Optional: the Step ID to jump to when this option is picked (branching). Blank = the next step."),
]
KEYS = [c[0] for c in COLUMNS]
HEADINGS = {c[1].lower(): c[0] for c in COLUMNS}
TYPES = {"single", "multi", "number", "date", "text"}
ACTIONS = {"none", "notify", "video", "youtube", "info"}
_VERDICT_WORDS = {"green": "green", "as per lap": "green", "red": "red", "needs tutorial": "red"}
_YES = {"yes", "y", "true", "1"}
_NO = {"no", "n", "false", "0"}
_ID = re.compile(r"^[A-Za-z0-9_\-]+$")


class SheetError(ValueError):
    """The sheet cannot become a form; `problems` says where (Excel row numbers)."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "section"


def _number(v: Any, row: int, what: str, problems: List[str]) -> Optional[float]:
    t = _text(v)
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        problems.append(f"Row {row}: {what} '{t}' is not a number of seconds")
        return None


# ── Sheet → schema ───────────────────────────────────────────────────────────

def _option(r: Dict[str, Any], step: str, n: int, row: int, problems: List[str]) -> Dict[str, Any]:
    verdict_word = _text(r.get("verdict")).lower()
    verdict = _VERDICT_WORDS.get(verdict_word) if verdict_word else None
    if verdict_word and verdict is None:
        problems.append(f"Row {row}: verdict '{r.get('verdict')}' — use green, red or leave it blank")
    action = (_text(r.get("action")) or "none").lower()
    if action not in ACTIONS:
        problems.append(f"Row {row}: action '{action}' — use one of {', '.join(sorted(ACTIONS))}")
        action = "none"
    url = _text(r.get("url"))
    if action in ("video", "youtube") and not url:
        problems.append(f"Row {row}: a {action} action needs a Video URL")
    picture = _text(r.get("option_picture"))
    return {
        "id": f"{step}_{n}", "label": _text(r.get("option")),
        "media": [{"type": "image", "url": picture}] if picture else [],
        "verdict": verdict, "exclusive": True if _text(r.get("exclusive")).lower() in _YES else None,
        "action": {"type": action, "message": _text(r.get("message")), "url": url,
                   "startSeconds": _number(r.get("start"), row, "clip start", problems),
                   "endSeconds": _number(r.get("end"), row, "clip end", problems)},
        "next": _text(r.get("goto")) or None,
    }


def _question(rows: List[Tuple[int, Dict[str, Any]]], problems: List[str]) -> Dict[str, Any]:
    row, first = rows[0]
    step = _text(first.get("step"))
    qtype = (_text(first.get("type")) or "single").lower()
    if qtype not in TYPES:
        problems.append(f"Row {row}: answer type '{qtype}' — use single, multi, number, date or text")
        qtype = "single"
    if not _text(first.get("question")):
        problems.append(f"Row {row}: step '{step}' has no question text")
    required = _text(first.get("required")).lower()
    picture = _text(first.get("picture"))
    options = [_option(r, step, i + 1, rn, problems) for i, (rn, r) in enumerate(rows) if _text(r.get("option"))]
    if qtype in ("single", "multi") and not options:
        problems.append(f"Row {row}: '{step}' is a choice question with no options")
    if qtype not in ("single", "multi") and options:
        problems.append(f"Row {row}: '{step}' is a {qtype} question — options are only for single / multi")
    return {
        "id": step, "kind": "question", "questionType": qtype, "title": _text(first.get("question")),
        "helpText": _text(first.get("help")), "required": required not in _NO,
        "media": [{"type": "image", "url": picture}] if picture else [], "options": options,
        "section_id": _text(first.get("section_id")), "section": _text(first.get("section")),
    }


def _group_steps(rows: List[Tuple[int, Dict[str, Any]]], problems: List[str]) -> List[Dict[str, Any]]:
    """Rows → questions in sheet order (a blank Step ID continues the step above)."""
    steps: List[List[Tuple[int, Dict[str, Any]]]] = []
    for rn, r in rows:
        if not any(_text(r.get(k)) for k in KEYS):
            continue
        step = _text(r.get("step"))
        if step:
            if not _ID.match(step):
                problems.append(f"Row {rn}: Step ID '{step}' — use letters, digits, _ or - only")
            steps.append([(rn, r)])
        elif steps:
            steps[-1].append((rn, r))
        else:
            problems.append(f"Row {rn}: the first row needs a Step ID")
    questions = [_question(s, problems) for s in steps]
    seen: Dict[str, int] = {}
    for (rn, _), q in zip((s[0] for s in steps), questions):
        if q["id"] in seen:
            problems.append(f"Row {rn}: Step ID '{q['id']}' is used twice (first on row {seen[q['id']]})")
        seen.setdefault(q["id"], rn)
    return questions


def _nodes(questions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Questions → flow nodes: consecutive questions of one section become one section node."""
    nodes: List[Dict[str, Any]] = []
    section_title: Dict[str, str] = {}
    for q in questions:
        sid = q.pop("section_id") or (_slug(q["section"]) if q["section"] else "")
        title = q.pop("section")
        if title:
            section_title[sid] = title
        if sid and nodes and nodes[-1]["kind"] == "section" and nodes[-1]["id"] == sid:
            nodes[-1]["children"].append(q)
        elif sid:
            nodes.append({"id": sid, "kind": "section", "title": section_title.get(sid, ""), "children": [q],
                          "required": True, "options": [], "media": []})
        else:
            nodes.append(q)
    for n in nodes:
        if n["kind"] == "section" and not n["title"]:
            n["title"] = section_title.get(n["id"], n["id"])
    return nodes


def _link(nodes: List[Dict[str, Any]], problems: List[str]) -> None:
    """Default next = the following node; an option's Go to names a step (a step
    inside a section leads to that section)."""
    owner = {n["id"]: n["id"] for n in nodes}
    for n in nodes:
        for c in n.get("children", []):
            owner[c["id"]] = n["id"]
    for i, n in enumerate(nodes):
        n["next"] = nodes[i + 1]["id"] if i + 1 < len(nodes) else None
        n["position"] = {"x": 120 + i * 340, "y": 120}
        for q in [n, *n.get("children", [])]:
            for o in q.get("options", []):
                if not o["next"]:
                    continue
                if o["next"] not in owner:
                    problems.append(f"'{q['id']}' → '{o['label']}': Go to '{o['next']}' is not a Step ID in the sheet")
                    o["next"] = None
                elif n["kind"] == "section":
                    problems.append(f"'{q['id']}' is inside a section: its options cannot jump (Go to) — the whole section moves on together")
                    o["next"] = None
                else:
                    o["next"] = owner[o["next"]]


def _carry_over(nodes: List[Dict[str, Any]], current: Dict[str, Any]) -> None:
    """Keep what the sheet does not carry, by id: number ranges and display switches."""
    old: Dict[str, Dict[str, Any]] = {}
    for n in (current or {}).get("nodes", {}).values():
        old[n.get("id")] = n
        for c in n.get("children") or []:
            old[c.get("id")] = c
    for n in nodes:
        for q in [n, *n.get("children", [])]:
            for key in ("numeric", "display"):
                if old.get(q["id"], {}).get(key) is not None:
                    q[key] = old[q["id"]][key]


def schema_from_rows(rows: List[Tuple[int, Dict[str, Any]]], current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Sheet rows (Excel row number, {column key: value}) → a flow schema; SheetError lists every problem."""
    problems: List[str] = []
    questions = _group_steps(rows, problems)
    if not questions:
        problems.append("The sheet has no questions")
    nodes = _nodes(questions)
    _link(nodes, problems)
    if problems:
        raise SheetError(problems)
    _carry_over(nodes, current or {})
    schema = {k: v for k, v in (current or {}).items() if k not in ("nodes", "startNodeId")}
    schema.update({"startNodeId": nodes[0]["id"], "nodes": {n["id"]: n for n in nodes}})
    return schema


def rows_from_sheet(header: List[Any], body: List[Tuple[int, List[Any]]]) -> List[Tuple[int, Dict[str, Any]]]:
    """Map the sheet's columns by heading (any order; unknown columns ignored)."""
    keys = [HEADINGS.get(_text(h).lower()) for h in header]
    if "step" not in keys or "question" not in keys:
        raise SheetError(["The first row must hold the column headings — at least 'Step ID' and 'Question' "
                          "(download the Excel template to start from)"])
    return [(rn, {k: v for k, v in zip(keys, values) if k}) for rn, values in body]


# ── Schema → sheet rows ──────────────────────────────────────────────────────

def _question_rows(q: Dict[str, Any], section: Optional[Dict[str, Any]], first_child: Dict[str, str]) -> List[Dict[str, Any]]:
    head = {"step": q.get("id"), "question": q.get("title"), "help": q.get("helpText"),
            "type": q.get("questionType") or "single", "required": "Yes" if q.get("required", True) else "No",
            "picture": next((m.get("url") for m in q.get("media") or []), "")}
    if section:
        head.update({"section_id": section.get("id"), "section": section.get("title")})
    options = q.get("options") or []
    if not options:
        return [head]
    rows = []
    for i, o in enumerate(options):
        a = o.get("action") or {}
        row = dict(head) if i == 0 else {}
        row.update({
            "option": o.get("label"), "option_picture": next((m.get("url") for m in o.get("media") or []), ""),
            "verdict": o.get("verdict") or "", "exclusive": "Yes" if o.get("exclusive") else "",
            "action": a.get("type") if a.get("type") not in (None, "none") else "",
            "message": a.get("message") or "", "url": a.get("url") or "",
            "start": a.get("startSeconds"), "end": a.get("endSeconds"),
            "goto": first_child.get(o.get("next"), o.get("next")) or "",
        })
        rows.append(row)
    return rows


def rows_from_schema(schema: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """A flow schema → sheet rows in the order the learner meets them, plus the
    titles of blocks the sheet cannot hold (food grids, info blocks)."""
    from app.form_catalog import _flow_order

    nodes = (schema or {}).get("nodes") or {}
    first_child = {n["id"]: (n.get("children") or [{}])[0].get("id", n["id"])
                   for n in nodes.values() if n.get("kind") == "section"}
    rows: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for n in _flow_order(schema or {}):
        kind = n.get("kind")
        if kind == "section":
            for c in n.get("children") or []:
                rows.extend(_question_rows(c, n, first_child))
        elif kind == "question":
            rows.extend(_question_rows(n, None, first_child))
        else:
            skipped.append(n.get("title") or n.get("id") or kind)
    return rows, skipped


# ── Workbook in and out ──────────────────────────────────────────────────────

SHEET = "Questions"
MAX_ROWS = 5000


def build_workbook(title: str, schema: Dict[str, Any]):
    """Read me + the form's rows: the starting point the team edits and uploads back."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    rows, skipped = rows_from_schema(schema)
    wb = Workbook()
    readme = wb.active
    readme.title = "Read me"
    lines = [
        f"{title}: questions, options and what the app does for each answer",
        "",
        f"Edit the '{SHEET}' sheet and upload it in the Form Builder (Versions → Upload Excel).",
        "The upload becomes a NEW version of the form; nothing changes for learners until it is made the default.",
        "One row per answer option. On the rows that add more options to a question, leave the Step ID blank.",
        "Keep a Step ID when you edit a question: past answers and the LAP rules are tied to it.",
        "",
        "Columns:",
        *[f"• {heading}: {note}" for _, heading, _, note in COLUMNS],
    ]
    if skipped:
        lines += ["", "Not in this sheet (food grids / info blocks, edited in the builder): " + ", ".join(skipped)]
    for line in lines:
        readme.append([line])
    readme["A1"].font = Font(bold=True, size=13)
    readme.column_dimensions["A"].width = 130

    ws = wb.create_sheet(SHEET)
    ws.append([heading for _, heading, _, _ in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F5F5C")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i, (_, _, width, _) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for r in rows:
        ws.append([r.get(k, "") for k in KEYS])
    ws.freeze_panes = "B2"
    wb.active = 1
    return wb


def read_workbook(data: bytes) -> List[Tuple[int, Dict[str, Any]]]:
    """The 'Questions' sheet (or the first sheet with the headings) as numbered rows."""
    import io

    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # not an .xlsx at all
        raise SheetError([f"Could not read the file as an Excel workbook (.xlsx): {exc.__class__.__name__}"]) from exc
    sheets = [wb[SHEET]] if SHEET in wb.sheetnames else list(wb.worksheets)
    last_error: Optional[SheetError] = None
    for ws in sheets:
        values = list(ws.iter_rows(values_only=True, max_row=MAX_ROWS + 1))
        if not values:
            continue
        try:
            return rows_from_sheet(list(values[0]), [(i + 2, list(v)) for i, v in enumerate(values[1:])])
        except SheetError as exc:
            last_error = exc
    raise last_error or SheetError(["The workbook is empty"])
