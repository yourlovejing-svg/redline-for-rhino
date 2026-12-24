"""Redline for Rhino — pure-Python diff engine (no Rhino needed; Python 3.9+, std-lib only).

Public API (see core/README.md):
    compute_review, plan_ops, advance_baseline, ReviewSession,
    ObjectRecord, Snapshot, Step, Change, Review, compute_attr_hash
"""
from __future__ import annotations

from .diff import compute_review, greedy_nearest, resolve_tol
from .model import (ASPECTS, CHANGE_TYPES, DECISIONS, KINDS, Change, ObjectRecord, Review, Snapshot, Step,
                    canonical_json, compute_attr_hash)
from .plan import advance_baseline, plan_ops
from .session import ReviewSession

__all__ = [
    "compute_review", "plan_ops", "advance_baseline", "ReviewSession",
    "ObjectRecord", "Snapshot", "Step", "Change", "Review",
    "compute_attr_hash", "canonical_json", "greedy_nearest", "resolve_tol",
    "ASPECTS", "CHANGE_TYPES", "DECISIONS", "KINDS",
]
__version__ = "0.1.0"
