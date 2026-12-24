"""Urban-design intent layer for Redline for Rhino (pure Python, std-lib only, Python 3.9+).

    from urban import Preset, compute_intent_review
    intent = compute_intent_review(review, baseline, current, Preset.load("greenfield_mixed_use"))

See urban/README.md.
"""
from __future__ import annotations

from .elements import Element, UrbanModel, element_from_record
from .intent import ChangeNote, IntentReview, RuleDelta, compute_intent_review
from .ledger import Ledger, agent_feedback, feedback_text, ledger_path_for
from .metrics import compute_metrics, fmt_metric, metric_deltas
from .preset import Preset, apply_profile
from .rules import RuleResult, evaluate

__all__ = ["Element", "UrbanModel", "element_from_record", "ChangeNote", "IntentReview", "RuleDelta",
           "compute_intent_review", "Ledger", "agent_feedback", "feedback_text", "ledger_path_for",
           "compute_metrics", "fmt_metric", "metric_deltas", "Preset", "apply_profile", "RuleResult", "evaluate"]
__version__ = "0.2.0"
