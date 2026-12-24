"""ReviewController: glue between the Rhino document, the Recorder, core.ReviewSession, the executor and
the (optional) UI. One controller per document lives in scriptcontext.sticky (rhino/state.py).

Decision model (what the panel's Accept/Reject buttons do):
* ``decide(cid, "reject")`` reverts that change in the model *immediately* (one undo record);
* ``decide(cid, "accept")`` keeps it (no model edit);
* ``decide(cid, None)`` returns it to pending — if it had been rejected, the agent's version is put back.
Decided changes stay visible (as Accepted / Reverted) until ``commit()``, which moves them out of the
review: accepted -> baseline, rejected -> stay reverted. ``refresh()`` commits pending decisions first,
then diffs the current model against the baseline (so re-running Redline shows what is still open
plus anything the agent did since).
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import ReviewSession, plan_ops
from core.model import Change, Review

from . import adapter, executor, state
from .recorder import Recorder


def _now() -> float:
    return time.time()


class ReviewController:
    def __init__(self, doc: Any, session: Optional[ReviewSession] = None, recorder: Optional[Recorder] = None,
                 log: Optional[Callable[[str], None]] = None):
        self.doc = doc
        self.session = session if session is not None else ReviewSession()
        self.recorder = recorder
        self.log = log or (lambda msg: None)
        self.conduit: Any = None
        self.panel: Any = None
        # change_id -> (ops applied to revert it, their results) for decisions currently applied in the model
        self.applied: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
        self.last_result: Optional[Dict[str, Any]] = None
        self.errors: List[str] = []
        self.geom_cache = adapter.GeometryCache()
        # design-intent layer (urban/): computed on refresh when the model carries ud.* data
        self.intent: Any = None
        self.preset: Any = None
        self.ledger: Any = None
        self.intent_seconds = 0.0
        self.archived: Optional[Dict[str, Any]] = None   # last committed review (for exports)

    # ------------------------------------------------------------------ lifecycle
    @property
    def active(self) -> bool:
        return self.session is not None and self.session.baseline is not None

    def start(self, preview: bool = True, idle_gap: float = 1.5) -> Dict[str, Any]:
        """Checkpoint the model and start recording."""
        if self.recorder is not None:
            self.recorder.stop()
        self.geom_cache = adapter.GeometryCache()
        snap = adapter.snapshot_doc(self.doc, preview=preview, cache=self.geom_cache)
        self.session.checkpoint(snap)
        self.applied = {}
        self.archived = None
        self.recorder = Recorder(self.doc, idle_gap=idle_gap)
        self.recorder.start()
        stats = dict(adapter.LAST_SNAPSHOT_STATS)
        return stats

    def stop(self) -> List[str]:
        problems: List[str] = []
        if self.recorder is not None:
            problems = self.recorder.stop()
        self.close_ui()
        return problems

    # ------------------------------------------------------------------ review
    def steps(self) -> Optional[List[Any]]:
        return self.recorder.steps() if self.recorder is not None else None

    def snapshot(self) -> Any:
        return adapter.snapshot_doc(self.doc, preview=True, reuse=self.session.current or self.session.baseline,
                                    cache=self.geom_cache)

    def refresh(self) -> Review:
        """Commit decided changes, then diff the model against the baseline."""
        if not self.active:
            raise RuntimeError("No active review. Run RedlineStart first.")
        if self.session.decisions:
            self.commit()
        review = self.session.refresh(self.snapshot(), self.steps())
        self.applied = {}
        self.update_intent()
        self._invalidate_ui()
        return review

    # ------------------------------------------------------------------ design intent (urban/)
    def _doc_string(self, key: str) -> str:
        try:
            v = self.doc.Strings.GetValue(key)
            return str(v) if v else ""
        except Exception:
            return ""

    def load_preset(self) -> Any:
        """Preset from document text 'ud.preset' (name or path) + optional firm profile 'ud.firm_profile' (JSON
        path). Defaults to the greenfield mixed-use preset."""
        if self.preset is not None:
            return self.preset
        import json
        import os
        from urban import Preset  # type: ignore
        profile = None
        prof_path = self._doc_string("ud.firm_profile")
        if prof_path and os.path.isfile(prof_path):
            with open(prof_path, "r", encoding="utf-8") as f:
                profile = json.load(f)
        self.preset = Preset.load(self._doc_string("ud.preset") or None, profile)
        return self.preset

    def ledger_path(self) -> Optional[str]:
        try:
            from urban import ledger_path_for  # type: ignore
            return ledger_path_for(str(self.doc.Path or ""))
        except Exception:
            return None

    def get_ledger(self) -> Any:
        if self.ledger is None:
            from urban import Ledger  # type: ignore
            self.ledger = Ledger.open(self.ledger_path())
        return self.ledger

    def update_intent(self) -> Any:
        """Recompute the design-intent review; None (and no UI) when the model has no ud.* data."""
        self.intent = None
        setattr(self.session, "intent", None)
        if self.session.review is None or self.session.baseline is None or self.session.current is None:
            return None
        t0 = _now()
        try:
            from urban import compute_intent_review  # type: ignore
            intent = compute_intent_review(self.session.review, self.session.baseline, self.session.current,
                                           self.load_preset())
        except Exception as ex:
            self.errors.append("design intent: {}: {}".format(type(ex).__name__, ex))
            self.log("Redline: design-intent checks skipped ({}: {}).".format(type(ex).__name__, ex))
            return None
        self.intent_seconds = _now() - t0
        if not (intent.elements_before or intent.elements_after):
            return None
        self.intent = intent
        setattr(self.session, "intent", intent)
        try:
            led = self.get_ledger()
            led.record_review(intent, "Redline")
            led.save()
        except Exception as ex:
            self.errors.append("ledger: {}".format(ex))
        return intent

    def blocking(self) -> List[str]:
        return list(self.intent.blocking_change_ids()) if self.intent is not None else []

    def feedback(self) -> Dict[str, Any]:
        """Agent feedback text -> clipboard + '<model>.agent_feedback.md'. Returns {"text", "path"}."""
        from urban import agent_feedback, feedback_text  # type: ignore
        if self.session.decisions:
            # the feedback must describe the model as it is NOW: commit the designer's decisions (rejects are
            # already reverted in the document) so the ledger holds them and the rules are re-checked
            self.refresh()
        if self.intent is None:
            raise RuntimeError("No design-intent review yet (run Redline on a model with ud.* data).")
        text = feedback_text(agent_feedback(self.intent, self.get_ledger()))
        path = None
        lp = self.ledger_path()
        if lp:
            path = lp.replace(".udx.json", ".agent_feedback.md")
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            except Exception as ex:
                self.errors.append("feedback file: {}".format(ex))
                path = None
        _copy_to_clipboard(text)
        return {"text": text, "path": path}

    def approve_stage(self, stage_id: str, note: str = "") -> Dict[str, Any]:
        led = self.get_ledger()
        rec = led.approve_stage(stage_id, self.intent, note=note)
        led.save()
        return rec

    def commit(self) -> Any:
        """Move decided changes out of the review (accepted -> baseline; rejected stay reverted)."""
        if not self.active or self.session.review is None:
            return None
        new_current = self.snapshot()
        decided = dict(self.session.decisions)
        if self.session.review is not None and self.session.review.changes and decided:
            # keep the reviewed agent session for RedlineExport: after a commit the review is empty, but the
            # report / process book should still show what the agent did and what the designer decided
            self.archived = {"review": self.session.review, "baseline": self.session.baseline,
                             "current": self.session.current, "intent": self.intent, "decisions": decided}
        if self.intent is not None and decided:
            try:
                led = self.get_ledger()
                led.record_decisions(self.session.review, self.intent, decided)
                led.save()
            except Exception as ex:
                self.errors.append("ledger: {}".format(ex))
        base = self.session.commit(new_current, self.steps())
        self.applied = {}
        if self.intent is not None:
            self.update_intent()
        if self.recorder is not None and not self.session.pending():
            self.recorder.clear()
        self._invalidate_ui()
        return base

    def changes(self) -> List[Change]:
        """Changes in display order (grouped by step, like Review.by_step())."""
        rv = self.session.review
        if rv is None:
            return []
        out: List[Change] = []
        for _step, chs in rv.by_step():
            out.extend(chs)
        return out

    # ------------------------------------------------------------------ decisions
    def decide(self, change_id: str, value: Optional[str]) -> Dict[str, Any]:
        """Record a decision and update the model right away. Returns the executor result (may be empty)."""
        ch = self.session.change(change_id)  # KeyError for unknown ids
        prev = self.session.decision(change_id)
        result: Dict[str, Any] = {"ok": True, "applied": 0, "failed": 0, "undo_serial": 0, "results": []}
        if prev == value:
            return result
        if prev == "reject" and change_id in self.applied:
            result = self._reapply(ch)
            if not result["ok"]:
                self.last_result = result
                return result
            self.applied.pop(change_id, None)
        if value == "reject":
            review, baseline = self._review_and_baseline()
            ops = plan_ops(review, {change_id: "reject"}, baseline, self.session.current)
            result = executor.apply_ops(self.doc, ops, self.recorder,
                                        undo_label="Redline: reject {}".format(change_id))
            if result["ok"]:
                self.applied[change_id] = (ops, result["results"])
            else:
                self.errors.extend(r["error"] for r in result["results"] if r.get("error"))
                self.last_result = result
                # keep the change pending so the user sees it is still there
                self._invalidate_ui()
                return result
        self.session.decide(change_id, value)
        self.last_result = result
        self._invalidate_ui()
        return result

    def decide_many(self, change_ids: List[str], value: Optional[str]) -> Dict[str, Any]:
        merged: Dict[str, Any] = {"ok": True, "applied": 0, "failed": 0, "undo_serial": 0, "results": []}
        for cid in change_ids:
            r = self.decide(cid, value)
            merged["ok"] = merged["ok"] and r["ok"]
            merged["applied"] += r["applied"]
            merged["failed"] += r["failed"]
            merged["results"].extend(r["results"])
        self.last_result = merged
        return merged

    def decide_all(self, value: str, step_id: Optional[str] = None, include_blocking: bool = False) -> Dict[str, Any]:
        """Accept / reject every PENDING change (optionally of one step) — one undo record for the rejects.

        Accept skips changes that break an error-level design rule unless ``include_blocking`` is set: those
        are left pending for a one-by-one look."""
        pending = [c.change_id for c in self.session.pending() if step_id is None or c.step_id == step_id]
        if value == "accept" and not include_blocking:
            block = set(self.blocking())
            pending = [c for c in pending if c not in block]
        if value != "reject":
            for cid in pending:
                self.session.decide(cid, value)
            self._invalidate_ui()
            return {"ok": True, "applied": 0, "failed": 0, "undo_serial": 0, "results": []}
        decisions = {cid: "reject" for cid in pending}
        review, baseline = self._review_and_baseline()
        ops = plan_ops(review, decisions, baseline, self.session.current)
        result = executor.apply_ops(self.doc, ops, self.recorder,
                                    undo_label="Redline: reject {} change(s)".format(len(pending)))
        by_cid: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
        for op, res in zip(ops, result["results"]):
            entry = by_cid.setdefault(op["change_id"], ([], []))
            entry[0].append(op)
            entry[1].append(res)
        for cid in pending:
            ops_c, res_c = by_cid.get(cid, ([], []))
            if all(r["ok"] for r in res_c):
                self.applied[cid] = (ops_c, res_c)
                self.session.decide(cid, "reject")
            else:
                self.errors.extend(r["error"] for r in res_c if r.get("error"))
        self.last_result = result
        self._invalidate_ui()
        return result

    def _review_and_baseline(self) -> Tuple[Review, Any]:
        if self.session.review is None or self.session.baseline is None:
            raise RuntimeError("No review computed yet. Run Redline first.")
        return self.session.review, self.session.baseline

    def _reapply(self, ch: Change) -> Dict[str, Any]:
        """Undo our revert of ``ch``: put the agent's version back."""
        ops_done, results = self.applied.get(ch.change_id, ([], []))
        cur = self.session.current
        after = cur.get(ch.after_id) if (cur is not None and ch.after_id) else None
        ops: List[Dict[str, Any]] = []
        for op, res in zip(ops_done, results):
            if op["op"] == "restore" and res.get("new_id"):
                ops.append({"op": "delete", "id": res["new_id"], "change_id": ch.change_id})
        if after is not None:
            if any(o["op"] == "replace" for o in ops_done):
                ops.append({"op": "replace", "id": ch.after_id, "record": after.to_dict(), "change_id": ch.change_id})
            elif any(o["op"] == "delete" for o in ops_done):
                ops.append({"op": "restore", "record": after.to_dict(), "change_id": ch.change_id})
        return executor.apply_ops(self.doc, ops, self.recorder,
                                  undo_label="Redline: restore agent version of {}".format(ch.change_id))

    # ------------------------------------------------------------------ viewport helpers
    def change_bbox(self, change_id: str) -> Optional[List[List[float]]]:
        ch = self.session.change(change_id)
        boxes = [b for b in (ch.bbox_before, ch.bbox_after) if b]
        if not boxes:
            return None
        lo = [min(b[0][i] for b in boxes) for i in range(3)]
        hi = [max(b[1][i] for b in boxes) for i in range(3)]
        return [lo, hi]

    def zoom_to(self, change_id: Optional[str]) -> bool:
        if not change_id:
            return False
        import Rhino.Geometry as rg  # type: ignore
        bb = self.change_bbox(change_id)
        if bb is None:
            return False
        pad = max(max(bb[1][i] - bb[0][i] for i in range(3)) * 0.3, float(self.doc.ModelAbsoluteTolerance) * 100)
        box = rg.BoundingBox(rg.Point3d(bb[0][0] - pad, bb[0][1] - pad, bb[0][2] - pad),
                             rg.Point3d(bb[1][0] + pad, bb[1][1] + pad, bb[1][2] + pad))
        try:
            view = self.doc.Views.ActiveView
            if view is None:
                return False
            view.ActiveViewport.ZoomBoundingBox(box)
            view.Redraw()
            return True
        except Exception as ex:
            self.errors.append("zoom: {}".format(ex))
            return False

    def focus(self, change_id: Optional[str]) -> None:
        if self.conduit is not None:
            try:
                self.conduit.set_focus(change_id)
            except Exception as ex:
                self.errors.append("conduit.set_focus: {}".format(ex))
        if change_id:
            self.zoom_to(change_id)
        else:
            self._redraw()

    # ------------------------------------------------------------------ UI (optional, from ui/)
    def show_ui(self) -> bool:
        """Show conduit + panel from ui/ if available. Returns False (and logs why) if not."""
        try:
            from ui.conduit import ReviewConduit  # type: ignore
            from ui.panel import show_review_panel  # type: ignore
        except Exception as ex:
            self.log("Redline UI not available ({}: {}); using the command line.".format(type(ex).__name__, ex))
            return False
        try:
            if self.conduit is None:
                self.conduit = ReviewConduit(lambda: self.session, adapter.decode_record)
            self.conduit.enable()
            self.panel = show_review_panel(
                self.session,
                on_decide=lambda cid, value: self._ui_call(self.decide, cid, value),
                on_accept_all=lambda *a: self._ui_call(self.decide_all, "accept"),
                on_reject_all=lambda *a: self._ui_call(self.decide_all, "reject"),
                on_focus=lambda cid: self.focus(cid),
                doc=self.doc,
                session_getter=lambda: self.session,
                on_feedback=self.feedback,
            )
            self._redraw()
            return True
        except Exception as ex:
            self.log("Could not open the Redline panel ({}: {}); using the command line.".format(
                type(ex).__name__, ex))
            self.close_ui()
            return False

    def _ui_call(self, fn: Callable[..., Dict[str, Any]], *args: Any) -> Dict[str, Any]:
        result = fn(*args)
        if not result.get("ok", True):
            errs = [r.get("error") for r in result.get("results", []) if r.get("error")]
            raise RuntimeError("; ".join(e for e in errs if e) or "could not apply")
        return result

    def close_ui(self) -> None:
        if self.conduit is not None:
            try:
                self.conduit.disable()
            except Exception:
                pass
        if self.panel is not None:
            try:
                self.panel.close()
            except Exception:
                pass
        self.panel = None
        self._redraw()

    def _invalidate_ui(self) -> None:
        if self.conduit is not None:
            try:
                self.conduit.invalidate()
            except Exception:
                pass
        if self.panel is not None:
            try:
                self.panel.refresh()
            except Exception:
                pass
        self._redraw()

    def _redraw(self) -> None:
        try:
            self.doc.Views.Redraw()
        except Exception:
            pass


def _copy_to_clipboard(text: str) -> bool:
    """Eto clipboard (works on Windows and Mac inside Rhino)."""
    try:
        import Eto.Forms as ef  # type: ignore
        cb = ef.Clipboard()
        cb.Text = text
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------- sticky helpers
def get_controller(doc: Any) -> Optional[ReviewController]:
    st = state.get_state(doc)
    if st is None:
        return None
    return st.extra.get("controller")


def new_controller(doc: Any, log: Optional[Callable[[str], None]] = None) -> ReviewController:
    old = get_controller(doc)
    if old is not None:
        try:
            old.stop()
        except Exception:
            pass
    ctl = ReviewController(doc, log=log)
    st = state.AgentReviewState(doc, ctl.session, None)
    st.extra["controller"] = ctl
    state.put_state(st)
    return ctl


def sync_state(ctl: ReviewController) -> None:
    st = state.get_state(ctl.doc)
    if st is not None:
        st.session = ctl.session
        st.recorder = ctl.recorder
        st.conduit = ctl.conduit
        st.panel = ctl.panel
