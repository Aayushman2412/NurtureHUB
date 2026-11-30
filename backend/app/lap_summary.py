"""
The Learning Action Protocol (LAP, November 2026) as numbers, for the admin
"LAP flow" chart shown to stakeholders (30 Nov 2026: "how can I show the
whole flow chart on the website").

Nothing here is typed twice: every number is read from the module that acts on
it (visit_protocol, growth_priority, growth_entry_checks, fieldplan), so the
chart on the screen is the rule the app runs — change a rule there and the
chart follows. The wording lives with the page; this sends numbers only.
"""
from __future__ import annotations

from typing import Any, Dict

from app import fieldplan as FP
from app import growth_entry_checks as GEC
from app import growth_priority as GP
from app import visit_protocol as VP


def _schedule() -> Dict[str, Any]:
    return {
        "tolerance_days": VP.TOLERANCE_DAYS,
        "split_days": VP.NEW_SPLIT_DAYS,
        "legacy_split_days": VP.LEGACY_SPLIT_DAYS,
        "anc_every_days": VP.ANC_EVERY_DAYS,
        "delivery_question_from_weeks": VP.DELIVERY_QUESTION_FROM_DAYS // 7,
        "pregnancy_days": VP.PREGNANCY_DAYS,
        "b2_days": list(VP.B2_DAYS),
        "b3_bf_days": list(VP.B3_BF_DAYS),
        "monthly_days": VP.MONTHLY_DAYS,
        "quarterly_days": VP.QUARTERLY_DAYS,
        "cf_switch_age_days": VP.CF_SWITCH_AGE_DAYS,
        "cf_days": list(VP.CF_DAYS),
        "one_year_days": VP.ONE_YEAR_DAYS,
        "registration": {kind: list(forms) for kind, forms in VP._REGISTRATION.items()},
        "delivery_path": list(VP.DELIVERY_PATH),
        "no_delivery_path": list(VP.NO_DELIVERY_PATH),
    }


def _feeding() -> Dict[str, Any]:
    return {
        "bf_forms_target": VP.BF_FORMS_TARGET,
        "bf_p30_z": VP.WFA_P30_Z,
        "drop_out_after_visits": VP.DROP_OUT_AFTER_VISITS,
        "pf_every_days": VP.PF_EVERY_DAYS,
        "pf_min_gap_days": VP.PF_MIN_GAP_DAYS,
        "pf_total_g": VP.PF_TOTAL_G,
        "pf_hq_g": VP.PF_HQ_G,
    }


def _growth() -> Dict[str, Any]:
    return {
        "trend_min_days": GP.TREND_MIN_DAYS,
        "faltering_below": GP.FALTERING_BELOW,
        "catch_up_above": GP.CATCH_UP_ABOVE,
        "newborn_under_days": GP.NEWBORN_UNDER_DAYS,
        "newborn_max_loss": GP.NEWBORN_MAX_LOSS,
        "hazard_ratio": GP.HAZARD_RATIO,
        "trend_multiplier": GP.TREND_MULTIPLIER,
        "all_three_multiplier": GP.ALL_THREE_MULTIPLIER,
        "tiers": [{"tier": tier, "min_score": score} for tier, score in GP.TIER_MIN_SCORE],
        "impossible_z": {k: list(v) for k, v in GEC.IMPOSSIBLE_Z.items()},
        "typing_above": GEC.TYPING_ERROR_ABOVE,
        "typing_below": GEC.TYPING_ERROR_BELOW,
        "loss_refer": GEC.LOSS_REFER_AT,
        "loss_revisit": GEC.LOSS_REVISIT_AT,
        "revisit_within_days": GEC.REVISIT_WITHIN_DAYS,
        "length_shorter_cm": GEC.LENGTH_SHORTER_CM,
        "see_within_days": FP.SEE_WITHIN_DAYS,
    }


def lap_summary() -> Dict[str, Any]:
    """Every number the LAP chart shows, read from the code that applies it."""
    return {"schedule": _schedule(), "feeding": _feeding(), "growth": _growth()}
