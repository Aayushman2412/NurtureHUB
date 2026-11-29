"""The per-option LAP action sheet (review of 29 Nov 2026): app/option_actions."""
from app.option_actions import RECORDED, option_rows


def _flat_schema():
    return {"fields": [
        {"id": "breastfed_24h", "label": "Breastfed in the past 24 hours?", "type": "radio",
         "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]},
        {"id": "pregnancy_symptoms", "label": "Symptoms", "type": "checkbox",
         "options": [{"value": "headache", "label": "Headache", "danger": True},
                     {"value": "nausea", "label": "Nausea"},
                     {"value": "none", "label": "None", "exclusive": True}]},
        {"id": "baby_weight", "label": "Weight (kg)", "type": "number", "min": 0.5, "max": 30},
    ]}


def test_flat_options_carry_the_protocol_action():
    rows = option_rows("growth_monitoring", "Check Growth", _flat_schema())
    by_option = {(r["question"], r["option"]): r for r in rows}
    no = by_option[("Breastfed in the past 24 hours?", "No")]
    assert "NOT breastfeeding" in no["action"] and "drop-out" in no["action"]
    headache = by_option[("Symptoms", "Headache")]
    assert headache["verdict"] == "Danger sign" and "Refer" in headache["action"]
    assert by_option[("Symptoms", "Nausea")]["action"] == RECORDED
    assert by_option[("Symptoms", "None")]["action"].startswith("Picking this clears the other choices")
    weight = [r for r in rows if r["question"] == "Weight (kg)"][0]
    assert weight["option"] == "Accepted 0.5–30" and "Number triggers" in weight["action"]


def _flow_schema():
    return {"startNodeId": "q1", "nodes": {
        "q1": {"id": "q1", "kind": "question", "questionType": "single", "title": "Hunger cues", "next": "grid",
               "options": [{"id": "g", "label": "Feeds on early cues", "verdict": "green", "action": {"type": "none"}},
                           {"id": "r", "label": "Feeds when crying", "verdict": "red",
                            "action": {"type": "notify", "message": "Feed before crying."}}]},
        "grid": {"id": "grid", "kind": "matrix", "title": "Pulses",
                 "rows": [{"id": "r1", "label": "1 cup dal", "proteinPerServing": 10, "highQuality": False},
                          {"id": "r2", "label": "1 egg", "proteinPerServing": 6, "highQuality": True}],
                 "columns": [{"id": "freq", "label": "Days/week"}, {"id": "qty24", "label": "Past 24 h"}]},
    }}


def test_breastfeeding_verdicts_and_the_drop_out_rule():
    rows = option_rows("breastfeeding", "Breastfeeding", _flow_schema())
    green, red = rows[0], rows[1]
    assert green["verdict"] == "As per LAP (green)" and "no longer asked" in green["action"]
    assert red["verdict"] == "Needs tutorial (red)" and red["shown"] == "Feed before crying."
    assert "continue" in red["action"]


def test_protein_grid_gives_one_row_per_food_with_its_grams():
    rows = option_rows("mother_protein_intake", "Protein", _flow_schema())
    foods = {r["option"]: r for r in rows if r["question"] == "Pulses"}
    assert "adds 10 g" in foods["1 cup dal"]["action"] and "HIGH-QUALITY" not in foods["1 cup dal"]["action"]
    assert "HIGH-QUALITY" in foods["1 egg"]["action"]
    assert foods["1 egg"]["answer_type"] == "Days/week; Past 24 h"
    assert "80 g" in foods["1 egg"]["action"]
