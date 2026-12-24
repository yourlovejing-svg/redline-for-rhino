"""ReviewSession: baseline + steps + current review + the designer's decisions, JSON round-trippable.

Typical flow (rhino/ commands):

    s = ReviewSession(); s.checkpoint(snapshot_doc(doc))          # RedlineStart
    ... agent works ...
    s.refresh(snapshot_doc(doc), recorder.steps())                # Redline -> panel
    s.decide("c3", "reject"); s.decide_all("accept", step_id="s2")
    ops = s.plan()                       # ops that revert rejected changes
    apply_ops(doc, ops)                  # rhino/executor.py, one undo record
    s.commit()                           # accepted -> baseline; decided changes leave the review
    s.refresh(snapshot_doc(doc))         # remaining (undecided) changes stay pending

Decisions are stored by change_id (contract) but are carried across refresh() by a stable key
(type, before_id, after_id, after-state hashes), so re-numbered change ids keep their decision,
while a change whose after-state changed (agent edited it again) loses its now-stale decision.

Pure Python, std-lib only, Python 3.9+.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from .diff import compute_review
from .model import DECISIONS, Change, Review, Snapshot, Step
from .plan import advance_baseline, plan_ops

SESSION_FORMAT = 1


class ReviewSession:
    def __init__(self, baseline: Optional[Snapshot] = None, steps: Optional[List[Step]] = None,
                 review: Optional[Review] = None, decisions: Optional[Dict[str, str]] = None,
                 current: Optional[Snapshot] = None, tol: Optional[float] = None):
        self.baseline = baseline
        self.steps: List[Step] = [Step.coerce(s) for s in (steps or [])]
        self.review = review
        self.decisions: Dict[str, str] = dict(decisions or {})
        self.current = current          # snapshot the current review was computed from
        self.tol = tol                  # None -> snapshot tolerance
        self._keys: Dict[str, str] = {}  # change_id -> stable key
        if review is not None:
            self._rebuild_keys()

    # ------------------------------------------------------------------ lifecycle
    @property
    def active(self) -> bool:
        return self.baseline is not None

    def checkpoint(self, snapshot: Snapshot) -> None:
        """Start (or restart) a review: snapshot becomes the baseline; steps/review/decisions reset."""
        self.baseline = snapshot
        self.current = snapshot
        self.steps = []
        self.decisions = {}
        self.review = compute_review(snapshot, snapshot, [], self.tol)
        self._rebuild_keys()

    def refresh(self, current_snapshot: Snapshot, steps: Optional[List[Any]] = None) -> Review:
        """Recompute the review against the baseline; carry decisions over by stable key."""
        if self.baseline is None:
            raise RuntimeError("ReviewSession.refresh() before checkpoint()")
        if steps is not None:
            self.steps = [Step.coerce(s) for s in steps]
        old_by_key = {self._keys[cid]: val for cid, val in self.decisions.items() if cid in self._keys}
        self.current = current_snapshot
        self.review = compute_review(self.baseline, current_snapshot, self.steps, self.tol)
        self._rebuild_keys()
        self.decisions = {}
        for cid, key in self._keys.items():
            if key in old_by_key:
                self.decisions[cid] = old_by_key[key]
        return self.review

    # ------------------------------------------------------------------ decisions
    def change(self, change_id: str) -> Change:
        ch = self.review.get(change_id) if self.review else None
        if ch is None:
            raise KeyError("no change {!r} in the current review".format(change_id))
        return ch

    def decide(self, change_id: str, value: Optional[str]) -> None:
        """value: 'accept' | 'reject' | None (clear)."""
        if value is not None and value not in DECISIONS:
            raise ValueError("decision must be 'accept', 'reject' or None, got {!r}".format(value))
        self.change(change_id)  # raises KeyError for unknown ids
        if value is None:
            self.decisions.pop(change_id, None)
        else:
            self.decisions[change_id] = value

    def decide_all(self, value: Optional[str], step_id: Optional[str] = None) -> int:
        """Apply value to every change (or every change of one step). Returns how many were set."""
        if value is not None and value not in DECISIONS:
            raise ValueError("decision must be 'accept', 'reject' or None, got {!r}".format(value))
        n = 0
        for ch in (self.review.changes if self.review else []):
            if step_id is not None and ch.step_id != step_id:
                continue
            if value is None:
                self.decisions.pop(ch.change_id, None)
            else:
                self.decisions[ch.change_id] = value
            n += 1
        return n

    def decision(self, change_id: str) -> Optional[str]:
        return self.decisions.get(change_id)

    def pending(self) -> List[Change]:
        return [c for c in (self.review.changes if self.review else []) if c.change_id not in self.decisions]

    def decided(self) -> List[Change]:
        return [c for c in (self.review.changes if self.review else []) if c.change_id in self.decisions]

    # ------------------------------------------------------------------ applying
    def plan(self) -> List[Dict[str, Any]]:
        """Ops reverting the rejected changes of the current review (see core.plan.plan_ops)."""
        if self.review is None or self.baseline is None:
            return []
        return plan_ops(self.review, self.decisions, self.baseline, self.current)

    def commit(self, new_current: Optional[Snapshot] = None, steps: Optional[List[Any]] = None) -> Snapshot:
        """Move decided changes out of the review: accepted ones into the baseline; rejected ones are
        assumed reverted in the document (apply plan() first). Undecided changes remain pending.

        Pass ``new_current`` = a fresh snapshot of the document taken AFTER the ops were applied
        (recommended); the review is then recomputed from it. Without it the review is recomputed
        from the pre-apply snapshot, so rejected changes show up again until you refresh().
        """
        if self.baseline is None or self.review is None or self.current is None:
            raise RuntimeError("nothing to commit")
        self.baseline = advance_baseline(self.baseline, self.current, self.review, self.decisions)
        self.decisions = {}
        self._keys = {}
        if steps is not None:
            self.steps = [Step.coerce(s) for s in steps]
        target = new_current if new_current is not None else self.current
        self.current = target
        self.review = compute_review(self.baseline, target, self.steps, self.tol)
        self._rebuild_keys()
        return self.baseline

    # ------------------------------------------------------------------ keys
    def stable_key(self, ch: Change) -> str:
        rec = self.current.get(ch.after_id) if (self.current is not None and ch.after_id) else None
        gh = rec.geom_hash if rec is not None else ""
        ah = rec.effective_attr_hash() if rec is not None else ""
        return "|".join([ch.type, ch.before_id or "-", ch.after_id or "-", gh, ah])

    def _rebuild_keys(self) -> None:
        self._keys = {c.change_id: self.stable_key(c) for c in (self.review.changes if self.review else [])}

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": SESSION_FORMAT,
            "baseline": self.baseline.to_dict() if self.baseline is not None else None,
            "current": self.current.to_dict() if self.current is not None else None,
            "steps": [s.to_dict() for s in self.steps],
            "review": self.review.to_dict() if self.review is not None else None,
            "decisions": dict(self.decisions),
            "tol": self.tol,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ReviewSession":
        s = cls(
            baseline=Snapshot.from_dict(d["baseline"]) if d.get("baseline") else None,
            steps=[Step.from_dict(x) for x in d.get("steps") or []],
            review=None,
            decisions=dict(d.get("decisions") or {}),
            current=Snapshot.from_dict(d["current"]) if d.get("current") else None,
            tol=d.get("tol"),
        )
        if d.get("review"):
            s.review = Review.from_dict(d["review"])
            s._rebuild_keys()
        return s

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> "ReviewSession":
        return cls.from_dict(json.loads(text))
