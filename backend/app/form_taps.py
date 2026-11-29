"""
How many taps each visit form takes, shortest path to longest, and what each
step costs. Asked for on 14 Nov 2026 (Dr Nandish): "how many clicks does it
take to fill a form, the minimum to maximum … a breakup of which section or
which question takes … that will help me reduce some unnecessary stuff".

A tap is one touch on the screen. The counts mirror the two learner runners
(AssessmentRunnerPage for flow forms, FlatAssessmentRunnerPage for flat ones):
  * one question per screen, and every screen ends with Next. The exception is
    a single-choice question in a flow form: it moves on by itself, so 1 tap;
  * a dropdown is 2 taps (open, pick). A typed box is 1 tap; the typing is
    counted apart, as a typed answer;
  * a visit date has a Today button (1 tap) or takes up to 3 to pick another
    day. A birth or LMP date has no Today button: 2 to 4 taps;
  * a multi-choice question takes at least 1 tap, at most every option except
    "None" (which clears the others);
  * a food grid asks every food it shows. "0 days" is one dropdown and locks
    the row; a food eaten on some days also needs its usual and past-24-hour
    quantities (the runner's quantityGap rule);
  * an optional question can be skipped with Next alone.
Opening a form is 1 tap and finishing it 2 (Review, then Confirm and submit).
Shortest = the answers that end or skip the most; longest = the answers that
show every question. Pure: schemas in, rows out.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.form_catalog import _flow_order
from app.option_actions import _conditions
from app.routers.forms import _flat_field_visible

OPEN_TAPS = 1      # the form's button on the To do list
FINISH_TAPS = 2    # Review, then Confirm and submit
NEXT = 1
DROPDOWN = 2       # open the list, pick
PHOTO = 3          # Add photo, take it, use it
MAX_COMBOS = 50_000

_NO_TODAY = re.compile(r"dob|birth|lmp|edd", re.I)   # FlatFieldInput: no Today button on these
_LEGACY_NONE = {"none", "none of the above", "nothing"}
_NONE_LIKE = re.compile(r"^no\b.*\b(used|added|given)$", re.I)   # flowTypes.isExclusiveOption


@dataclass(frozen=True, order=True)
class Taps:
    taps: int = 0
    typed: int = 0

    def __add__(self, other: "Taps") -> "Taps":
        return Taps(self.taps + other.taps, self.typed + other.typed)


@dataclass(frozen=True)
class Span:
    lo: Taps
    hi: Taps

    def __add__(self, other: "Span") -> "Span":
        return Span(self.lo + other.lo, self.hi + other.hi)


ZERO = Span(Taps(), Taps())


def _exclusive(opt: dict) -> bool:
    if opt.get("exclusive") is not None:
        return bool(opt["exclusive"])
    label = (opt.get("label") or "").strip()
    return label.lower() in _LEGACY_NONE or bool(_NONE_LIKE.match(label))


def _choices(opts: Iterable[Any]) -> List[dict]:
    return [o for o in opts or [] if isinstance(o, dict)]


def _date(field_id: str) -> Span:
    if _NO_TODAY.search(field_id or ""):
        return Span(Taps(2), Taps(4))
    return Span(Taps(1), Taps(3))


def _multi(opts: List[dict], allow_other: bool) -> Span:
    most = max(1, sum(1 for o in opts if not _exclusive(o)))
    hi = Taps(most) + (Taps(1, 1) if allow_other else Taps())
    return Span(Taps(1), hi)


def answer_span(kind: str, field_id: str, opts: List[dict], allow_other: bool = False) -> Span:
    """Taps to answer one question, Next not included. `kind` is a flat field
    type or a flow questionType."""
    other = Taps(1, 1) if allow_other else Taps()
    if kind in ("radio", "single"):
        return Span(Taps(1), Taps(1) + other)
    if kind == "dropdown":
        return Span(Taps(DROPDOWN), Taps(DROPDOWN) + other)
    if kind in ("checkbox", "multi"):
        return _multi(opts, allow_other)
    if kind == "date":
        return _date(field_id)
    if kind == "image":
        return Span(Taps(PHOTO), Taps(PHOTO))
    return Span(Taps(1, 1), Taps(1, 1))   # number, text, textarea


def _screen(answer: Span, required: bool, auto_next: bool = False) -> Span:
    """One screen: the answer plus Next. An optional screen can be skipped
    with Next alone."""
    nxt = Taps() if auto_next else Taps(NEXT)
    lo = answer.lo + nxt if required else Taps(NEXT)
    return Span(lo, answer.hi + nxt)


def _cell(col: dict) -> Taps:
    kind = col.get("type")
    if kind == "dropdown":
        return Taps(DROPDOWN)
    if kind == "date":
        return Taps(1)
    return Taps(1, 1)


def matrix_span(node: dict) -> Span:
    """A food grid: every row it always shows is asked; a row shown only for a
    picked supplement is 0 on the shortest path."""
    cols = [c for c in node.get("columns") or [] if isinstance(c, dict) and not c.get("learnerHidden")]
    freq = next((c for c in cols if c.get("zeroesRow")), None)
    full = sum((_cell(c) for c in cols), Taps())
    least = _cell(freq) if freq else full
    lo, hi = Taps(), Taps()
    for row in node.get("rows") or []:
        if not isinstance(row, dict):
            continue
        hi = hi + full
        if not row.get("visibleIf"):
            lo = lo + least
    return Span(lo + Taps(NEXT), hi + Taps(NEXT))


def flow_step_span(q: dict) -> Span:
    if q.get("kind") == "matrix":
        return matrix_span(q)
    if q.get("kind") == "info":
        return ZERO
    kind = q.get("questionType") or "text"
    answer = answer_span(kind, q.get("id") or "", _choices(q.get("options")))
    return _screen(answer, bool(q.get("required")), auto_next=kind == "single")


def flat_step_span(f: dict) -> Span:
    if f.get("computed"):
        return ZERO
    kind = f.get("type") or "text"
    answer = answer_span(kind, f.get("id") or "", _choices(f.get("options")), bool(f.get("allowOther")))
    return _screen(answer, bool(f.get("required")))


# ── Flow forms: the cheapest and the dearest route through the branches ──────

Route = Tuple[Taps, List[str]]


def _nodes(schema: dict) -> Dict[str, dict]:
    return {k: v for k, v in (schema.get("nodes") or {}).items() if isinstance(v, dict)}


def node_span(node: dict) -> Span:
    """A whole flow node: a section's questions are one screen each."""
    if node.get("kind") == "section":
        return sum((flow_step_span(c) for c in node.get("children") or [] if isinstance(c, dict)), ZERO)
    return flow_step_span(node)


def _targets(node: dict) -> List[Optional[str]]:
    """Where a node can lead: a single-choice question per option, else its next."""
    nxt = node.get("next")
    if node.get("kind") != "question" or node.get("questionType") != "single":
        return [nxt]
    outs = {o.get("next") or nxt for o in _choices(node.get("options"))}
    if not node.get("required"):
        outs.add(nxt)   # skipped with Next
    return sorted(outs, key=str) or [nxt]


def flow_routes(schema: dict) -> Tuple[Route, Route]:
    """(shortest, longest) route from the start node: taps and the node ids on it."""
    nodes = _nodes(schema)
    memo: Dict[str, Tuple[Route, Route]] = {}

    def best(node_id: Optional[str], stack: frozenset) -> Tuple[Route, Route]:
        if not node_id or node_id not in nodes or node_id in stack:
            return (Taps(), []), (Taps(), [])
        if node_id in memo:
            return memo[node_id]
        node, inner = nodes[node_id], stack | {node_id}
        own = node_span(node)
        rests = [best(t, inner) for t in _targets(node)]
        lo_rest = min((r[0] for r in rests), key=lambda r: r[0])
        hi_rest = max((r[1] for r in rests), key=lambda r: r[0])
        lo: Route = (own.lo + lo_rest[0], [node_id] + lo_rest[1])
        hi: Route = (own.hi + hi_rest[0], [node_id] + hi_rest[1])
        if node.get("visibleIf"):   # an answer earlier can hide it
            skip_lo, skip_hi = best(node.get("next"), inner)
            lo = min(lo, skip_lo, key=lambda r: r[0])
            hi = max(hi, skip_hi, key=lambda r: r[0])
        memo[node_id] = (lo, hi)
        return lo, hi

    return best(schema.get("startNodeId"), frozenset())


# ── Flat forms: every answer to the questions that show or hide others ───────

_AGE_KINDS = ("ageLtDays", "ageGteDays")


def _fields(schema: dict) -> List[dict]:
    return [f for f in schema.get("fields") or [] if isinstance(f, dict) and f.get("id")]


def _picks(f: dict) -> List[List[str]]:
    vals = [o.get("value") for o in _choices(f.get("options")) if o.get("value") is not None]
    picks = [[v] for v in vals]
    if f.get("type") == "checkbox":
        picks.append([o.get("value") for o in _choices(f.get("options")) if not _exclusive(o)])
    if not f.get("required"):
        picks.append([])
    return picks or [[]]


def _controllers(fields: List[dict]) -> Dict[str, List[List[str]]]:
    used = {c.get("fieldId") for f in fields for c in f.get("showIf") or []
            if isinstance(c, dict) and c.get("kind") not in _AGE_KINDS}
    return {f["id"]: _picks(f) for f in fields if f["id"] in used}


def _ages(fields: List[dict]) -> List[Optional[int]]:
    days = {int(c["days"]) for f in fields for c in f.get("showIf") or []
            if isinstance(c, dict) and c.get("kind") in _AGE_KINDS and c.get("days") is not None}
    if not days:
        return [None]
    return sorted({0, *days, *(d - 1 for d in days if d > 0)})


def visible_fields(fields: List[dict], values: Dict[str, List[str]], age: Optional[int]) -> List[dict]:
    """The fields shown for these answers; a hidden field's answer counts for nothing."""
    live, shown = dict(values), []
    for f in fields:
        if _flat_field_visible(f, live, age):
            shown.append(f)
        else:
            live.pop(f["id"], None)
    return shown


def flat_routes(schema: dict) -> Tuple[Route, Route]:
    fields = _fields(schema)
    ctrl = _controllers(fields)
    keys = list(ctrl)
    lo: Optional[Route] = None
    hi: Optional[Route] = None
    for age in _ages(fields):
        combos = itertools.islice(itertools.product(*(ctrl[k] for k in keys)), MAX_COMBOS)
        for combo in combos:
            shown = [f for f in visible_fields(fields, dict(zip(keys, combo)), age) if not f.get("computed")]
            total = sum((flat_step_span(f) for f in shown), ZERO)
            ids = [f["id"] for f in shown]
            if lo is None or total.lo < lo[0]:
                lo = (total.lo, ids)
            if hi is None or total.hi > hi[0]:
                hi = (total.hi, ids)
    empty: Route = (Taps(), [])
    return lo or empty, hi or empty


# ── Rows for the workbook ────────────────────────────────────────────────────

# (key, heading, width) — the order of the "Every step" sheet.
STEP_COLUMNS: List[tuple] = [
    ("form", "Form", 22), ("step", "Step", 6), ("section", "Section", 22), ("question", "Question / food grid", 48),
    ("type", "Answer type", 16), ("shown", "Shown", 36), ("lo", "Taps (least)", 9), ("hi", "Taps (most)", 9),
    ("typed", "Typed answers (most)", 10), ("on_short", "On the shortest path", 10),
    ("on_long", "On the longest path", 10), ("share", "Share of the longest path", 11),
]
_KIND = {"single": "Choose one", "radio": "Choose one", "multi": "Choose any", "checkbox": "Choose any",
         "dropdown": "Dropdown", "date": "Date", "number": "Number", "text": "Text", "textarea": "Long text",
         "image": "Photo"}


def _default_chain(schema: dict) -> set:
    nodes, seen, cur = _nodes(schema), set(), schema.get("startNodeId")
    while cur and cur in nodes and cur not in seen:
        seen.add(cur)
        cur = nodes[cur].get("next")
    return seen


def _visible_if_text(rule: dict, nodes: Dict[str, dict]) -> str:
    src = nodes.get(rule.get("nodeId") or "") or {}
    labels = {o.get("id"): o.get("label") for o in _choices(src.get("options"))}
    answers = " or ".join(f"'{labels.get(v, v)}'" for v in rule.get("anyOf") or [])
    return f"Only when '{src.get('title') or rule.get('nodeId')}' is {answers}"


def _step(form: str, section: str, question: str, kind: str, shown: str, span: Span) -> Dict[str, Any]:
    return {"form": form, "section": section, "question": question, "type": kind, "shown": shown,
            "lo": span.lo.taps, "hi": span.hi.taps, "typed": span.hi.typed}


def _mark(rows: List[Dict[str, Any]], keys: List[str], short: set, long: set, long_total: int) -> None:
    for n, (row, key) in enumerate(zip(rows, keys), start=1):
        row["step"] = n
        row["on_short"] = "Yes" if key in short else ""
        row["on_long"] = "Yes" if key in long else ""
        row["share"] = f"{round(100 * row['hi'] / long_total)} %" if key in long and long_total else ""


def flow_step_rows(title: str, schema: dict) -> Tuple[List[Dict[str, Any]], List[str]]:
    nodes, chain = _nodes(schema), _default_chain(schema)
    rows, keys = [], []
    for node in _flow_order(schema):
        nid, kind = node.get("id") or "", node.get("kind")
        if kind == "info":
            continue
        shown = (_visible_if_text(node["visibleIf"], nodes) if node.get("visibleIf")
                 else "Always" if nid in chain else "Only after a branch")
        children = node.get("children") if kind == "section" else [node]
        for q in children or []:
            if not isinstance(q, dict) or q.get("kind") == "info":
                continue
            qkind = "Food grid" if q.get("kind") == "matrix" else _KIND.get(q.get("questionType") or "", "")
            if q.get("kind") == "matrix":
                qkind += f" ({len(q.get('rows') or [])} items)"
            rows.append(_step(title, node.get("title") or "" if kind == "section" else "", q.get("title") or "",
                              qkind, shown, flow_step_span(q)))
            keys.append(nid)
    return rows, keys


def flat_step_rows(title: str, schema: dict) -> Tuple[List[Dict[str, Any]], List[str]]:
    fields = _fields(schema)
    by_id = {f["id"]: f for f in fields}
    rows, keys = [], []
    for f in fields:
        if f.get("computed"):
            continue
        cond = _conditions(f.get("showIf"), by_id)
        rows.append(_step(title, "", f.get("label") or f["id"], _KIND.get(f.get("type") or "", f.get("type") or ""),
                          f"Only when {cond}" if cond else "Always", flat_step_span(f)))
        keys.append(f["id"])
    return rows, keys


def _routes(schema: dict) -> Tuple[Route, Route]:
    return flow_routes(schema) if schema.get("nodes") else flat_routes(schema)


def form_rows(title: str, schema: dict) -> List[Dict[str, Any]]:
    """One row per screen of one form, in the order the learner meets them."""
    schema = schema or {}
    rows, keys = (flow_step_rows if schema.get("nodes") else flat_step_rows)(title, schema)
    (_, short), (long_taps, long) = _routes(schema)
    _mark(rows, keys, set(short), set(long), long_taps.taps + OPEN_TAPS + FINISH_TAPS)
    return rows


def form_summary(title: str, schema: dict, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Least and most taps for the whole form, opening and submitting included."""
    (lo, _), (hi, _) = _routes(schema or {})
    extra = OPEN_TAPS + FINISH_TAPS
    on_long = sorted((r for r in rows if r["on_long"]), key=lambda r: -r["hi"])
    heavy = " · ".join(f"{r['question'][:40]} ({r['hi']})" for r in on_long[:3])
    return {"form": title, "lo": lo.taps + extra, "hi": hi.taps + extra, "typed_lo": lo.typed,
            "typed_hi": hi.typed, "screens_lo": sum(1 for r in rows if r["on_short"]),
            "screens_hi": len(on_long), "heaviest": heavy}
