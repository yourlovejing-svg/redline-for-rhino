"""Pure-Python behaviour of the review panel (no Eto): filter, focus, decisions, keyboard.

The Eto panel (ui/panel.py) owns one PanelController, renders ``controller.view()`` and forwards clicks and
key presses to it. Everything that *happens* on a click or key lives here so it is unit-tested.

Callbacks (from show_review_panel, provided by the Rhino command layer):
    on_decide(change_id, "accept" | "reject" | None)   apply/undo one decision (executor runs immediately)
    on_accept_all()  /  on_reject_all()
    on_focus(change_id | None)                          highlight + zoom in the viewport
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional

from . import viewmodel as vm


def _noop(*_a: Any, **_k: Any) -> None:
    return None


class PanelController(object):
    def __init__(self, session: Any, on_decide: Optional[Callable[..., Any]] = None,
                 on_accept_all: Optional[Callable[..., Any]] = None,
                 on_reject_all: Optional[Callable[..., Any]] = None,
                 on_focus: Optional[Callable[..., Any]] = None,
                 session_getter: Optional[Callable[[], Any]] = None,
                 on_feedback: Optional[Callable[[], Any]] = None) -> None:
        self._session = session
        self.on_feedback = on_feedback
        self._session_getter = session_getter
        self.on_decide = on_decide or _noop
        self.on_accept_all = on_accept_all or _noop
        self.on_reject_all = on_reject_all or _noop
        self.on_focus = on_focus or _noop
        self.filter = "all"
        self.focus_id = None  # type: Optional[str]
        self.status = ""      # last message for the panel footer (errors / confirmations)
        self.log = []         # type: List[str]

    # ------------------------------------------------------------------ state
    @property
    def session(self) -> Any:
        if self._session_getter is not None:
            try:
                s = self._session_getter()
                if s is not None:
                    return s
            except Exception:
                pass
        return self._session

    def view(self) -> vm.ReviewView:
        v = vm.build_view_for_session(self.session, self.filter, self.focus_id)
        if self.focus_id and v.row(self.focus_id) is None:
            # focused change vanished (e.g. reverted + refreshed): drop focus silently
            self.focus_id = None
            v = vm.build_view_for_session(self.session, self.filter, None)
        return v

    def decision(self, change_id: str) -> Optional[str]:
        return (vm._get(self.session, "decisions") or {}).get(change_id)

    # ------------------------------------------------------------------ actions
    def _call(self, what: str, fn: Callable[..., Any], *args: Any) -> bool:
        try:
            fn(*args)
            return True
        except Exception as ex:  # surfaced in the panel, never crashes the UI
            self.status = "%s failed: %s" % (what, ex)
            self.log.append(self.status)
            return False

    def set_filter(self, name: str) -> None:
        if name not in vm.FILTERS:
            raise ValueError(name)
        self.filter = name

    def set_focus(self, change_id: Optional[str], notify: bool = True) -> None:
        self.focus_id = change_id or None
        if notify:
            self._call("Focus", self.on_focus, self.focus_id)

    def toggle_focus(self, change_id: str) -> None:
        self.set_focus(None if self.focus_id == change_id else change_id)

    def decide(self, change_id: str, requested: str) -> Optional[str]:
        """Accept/Reject button or key. Buttons toggle (pressing the active one clears the decision).
        After a new decision focus moves to the next pending change. Returns the value sent."""
        before = self.view()
        value = vm.toggle_decision(self.decision(change_id), requested)
        self.status = ""
        if not self._call("Accept" if requested == "accept" else "Reject", self.on_decide, change_id, value):
            return None
        if value is not None:
            nxt = vm.next_after_decision(before, change_id)
            self.set_focus(nxt)
            self.status = "%s %s." % ("Accepted" if value == "accept" else "Reverted",
                                      (before.row(change_id).object_label if before.row(change_id) else change_id))
        else:
            self.set_focus(change_id)
            self.status = "Back to pending."
        return value

    def intent(self) -> Any:
        return vm._get(self.session, "intent")

    def blocking_pending(self) -> List[str]:
        """Pending changes that break an error-level design rule (Accept all leaves them for review)."""
        v = self.view()
        return [r.change_id for r in v.all_rows if r.state == vm.STATE_PENDING and r.severity == "error"]

    def feedback(self) -> bool:
        """Copy the agent feedback (rejected changes, failing rules, elements to regenerate)."""
        if self.on_feedback is None:
            return False
        result = {}  # type: Any
        try:
            result = self.on_feedback()
        except Exception as ex:
            self.status = "Feedback failed: %s" % ex
            self.log.append(self.status)
            return False
        where = (result or {}).get("path") if isinstance(result, dict) else None
        self.status = "Feedback for the agent copied to the clipboard" + (" and saved next to the model." if where
                                                                           else ".")
        return True

    def accept_all(self) -> bool:
        blocked = self.blocking_pending()
        ok = self._call("Accept all", self.on_accept_all)
        if ok:
            if blocked:
                self.set_focus(blocked[0])
                self.status = ("Accepted the safe changes. %d change%s that break%s a design rule %s left for you "
                               "to review." % (len(blocked), "s" if len(blocked) != 1 else "",
                                               "" if len(blocked) != 1 else "s",
                                               "are" if len(blocked) != 1 else "is"))
            else:
                self.set_focus(None)
                self.status = "Accepted all pending changes."
        return ok

    def reject_all(self) -> bool:
        ok = self._call("Reject all", self.on_reject_all)
        if ok:
            self.set_focus(None)
            self.status = "Reverted all pending changes."
        return ok

    def step(self, direction: int) -> Optional[str]:
        v = self.view()
        nxt = vm.step_to(v, self.focus_id, direction, pending_only=True)
        if nxt is None:  # nothing pending: still let J/K walk the list
            nxt = vm.step_to(v, self.focus_id, direction, pending_only=False)
        if nxt is not None:
            self.set_focus(nxt)
        return nxt

    def handle_key(self, key: str, modifiers: bool = False) -> bool:
        """key: lowercase name ('a', 'r', 'j', 'k', 'up', 'down', 'escape', ...). Returns True if handled.
        Keys with Ctrl/Cmd/Alt are left to Rhino (Ctrl+Z etc.)."""
        if modifiers:
            return False
        action = vm.key_action(key)
        if action is None:
            return False
        if action in ("next", "prev"):
            self.step(1 if action == "next" else -1)
            return True
        if action == "clear_focus":
            self.set_focus(None)
            return True
        if action == "focus":
            if self.focus_id:
                self.set_focus(self.focus_id)
            return True
        if action in ("accept", "reject", "undecide"):
            if not self.focus_id:
                self.step(1)  # first press selects; the next press decides
                return True
            if action == "undecide":
                if self.decision(self.focus_id) is not None:
                    self.decide(self.focus_id, self.decision(self.focus_id) or "accept")
                return True
            self.decide(self.focus_id, action)
            return True
        return False
