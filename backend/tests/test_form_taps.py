"""The taps-per-form counts (app/form_taps.py) on small hand-made forms."""
from app.form_taps import (
    FINISH_TAPS, OPEN_TAPS, Taps, flat_routes, flow_routes, form_rows, form_summary, matrix_span,
)

EXTRA = OPEN_TAPS + FINISH_TAPS


def _q(qid, kind="single", nxt=None, options=None, required=True):
    return {"id": qid, "kind": "question", "questionType": kind, "title": qid, "required": required,
            "next": nxt, "options": options or []}


def test_branch_that_ends_early_is_the_shortest_route():
    schema = {"startNodeId": "a", "nodes": {
        "a": _q("a", nxt="b", options=[{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No", "next": "end"}]),
        "b": _q("b", kind="multi", nxt="end", options=[{"id": "x", "label": "X"}, {"id": "y", "label": "Y"},
                                                        {"id": "n", "label": "None"}]),
        "end": _q("end", kind="date"),
    }}
    (lo, short), (hi, long) = flow_routes(schema)
    # Shortest: a (1 tap, moves on by itself) → end (Today 1 + Next 1).
    assert (lo, short) == (Taps(3), ["a", "end"])
    # Longest: a (1) → b (X, Y, Next — "None" clears the rest) → end (another day 3 + Next).
    assert (hi, long) == (Taps(1 + 3 + 4), ["a", "b", "end"])


def test_food_grid_zero_days_locks_the_row_and_supplement_rows_can_be_absent():
    grid = {"id": "g", "kind": "matrix", "columns": [
        {"id": "freq", "type": "dropdown", "zeroesRow": True},
        {"id": "usual", "type": "dropdown"}, {"id": "qty24", "type": "dropdown"},
        {"id": "brand", "type": "text"}, {"id": "note", "type": "text", "learnerHidden": True},
    ], "rows": [{"id": "dal"}, {"id": "ifa", "visibleIf": {"nodeId": "s", "anyOf": ["ifa"]}}]}
    span = matrix_span(grid)
    assert span.lo == Taps(2 + 1)                  # dal at 0 days, Next
    assert span.hi == Taps(2 * (6 + 1) + 1, 2)     # both rows: 3 dropdowns + brand each, Next


def test_flat_form_tries_every_answer_that_shows_or_hides_questions():
    no = [{"fieldId": "done", "anyOf": ["no"]}]
    schema = {"fields": [
        {"id": "done", "type": "radio", "required": True,
         "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]},
        {"id": "weight", "type": "number", "required": True, "showIf": [{"fieldId": "done", "anyOf": ["yes"]}]},
        {"id": "why", "type": "checkbox", "required": True, "showIf": no,
         "options": [{"value": "a", "label": "A"}, {"value": "b", "label": "B"}, {"value": "c", "label": "C"}]},
        {"id": "why_detail", "type": "text", "required": True, "showIf": no},
        {"id": "remarks", "type": "text"},
    ]}
    (lo, short), (hi, long) = flat_routes(schema)
    # Yes: done 2 + weight 2 + remarks skipped 1.
    assert (lo, short) == (Taps(5, 1), ["done", "weight", "remarks"])
    # No: done 2 + why (A, B, C, Next) 4 + why_detail 2 + remarks typed 2.
    assert (hi, long) == (Taps(10, 2), ["done", "why", "why_detail", "remarks"])


def test_rows_mark_the_paths_and_the_summary_adds_open_and_submit():
    schema = {"startNodeId": "a", "nodes": {
        "a": _q("a", nxt="b", options=[{"id": "1", "label": "1"}, {"id": "2", "label": "2"}]),
        "b": _q("b", kind="number"),
    }}
    rows = form_rows("F", schema)
    assert [(r["step"], r["on_short"], r["on_long"]) for r in rows] == [(1, "Yes", "Yes"), (2, "Yes", "Yes")]
    summary = form_summary("F", schema, rows)
    assert summary["lo"] == summary["hi"] == 1 + 2 + EXTRA
    assert summary["typed_hi"] == 1
