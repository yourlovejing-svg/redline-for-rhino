from __future__ import annotations

import pytest

from ui.controller import PanelController
from ui.demo_fixture import as_core, urban_block_fixture


class Recorder(object):
    """Stands in for the Rhino command layer: applies decisions to a real core.ReviewSession."""

    def __init__(self, session, fail=False):
        self.session = session
        self.calls = []
        self.fail = fail

    def decide(self, cid, value):
        self.calls.append(("decide", cid, value))
        if self.fail:
            raise RuntimeError("executor exploded")
        self.session.decide(cid, value)

    def accept_all(self):
        self.calls.append(("accept_all",))
        for c in self.session.pending():
            self.session.decide(c.change_id, "accept")

    def reject_all(self):
        self.calls.append(("reject_all",))
        for c in self.session.pending():
            self.session.decide(c.change_id, "reject")

    def focus(self, cid):
        self.calls.append(("focus", cid))


@pytest.fixture()
def setup():
    from core import ReviewSession

    fx = as_core(urban_block_fixture())
    s = ReviewSession(baseline=fx["baseline"], steps=fx["steps"], review=fx["review"], decisions={},
                      current=fx["current"])
    rec = Recorder(s)
    ctl = PanelController(s, rec.decide, rec.accept_all, rec.reject_all, rec.focus)
    return s, rec, ctl


def test_view_reads_session(setup):
    s, rec, ctl = setup
    v = ctl.view()
    assert v.counts.total == 7 and v.counts.pending == 7
    assert v.row("c1").object_label == "Tower T1"  # names come from session.current


def test_decide_moves_focus_to_next_pending(setup):
    s, rec, ctl = setup
    ctl.set_focus("c1")
    assert ctl.decide("c1", "accept") == "accept"
    assert s.decisions == {"c1": "accept"}
    assert ctl.focus_id == "c2"
    assert rec.calls[-1] == ("focus", "c2")
    assert ctl.status == "Accepted Tower T1."
    ctl.decide("c2", "reject")
    assert ctl.focus_id == "c3" and ctl.status.startswith("Reverted")


def test_decide_toggle_clears(setup):
    s, rec, ctl = setup
    ctl.decide("c4", "accept")
    assert ctl.decide("c4", "accept") is None
    assert ("decide", "c4", None) in rec.calls
    assert "c4" not in s.decisions
    assert ctl.focus_id == "c4" and ctl.status == "Back to pending."
    ctl.decide("c4", "reject")
    assert ctl.decide("c4", "accept") == "accept"  # switching sides is not a toggle


def test_last_pending_clears_focus(setup):
    s, rec, ctl = setup
    for c in s.review.changes[:-1]:
        s.decide(c.change_id, "accept")
    ctl.set_focus("c7")
    ctl.decide("c7", "reject")
    assert ctl.focus_id is None
    assert ctl.view().all_decided


def test_callback_errors_are_reported_not_raised(setup):
    s, _, _ = setup
    rec = Recorder(s, fail=True)
    ctl = PanelController(s, rec.decide, None, None, rec.focus)
    ctl.set_focus("c1")
    assert ctl.decide("c1", "accept") is None
    assert "executor exploded" in ctl.status
    assert ctl.focus_id == "c1"  # unchanged
    assert s.decisions == {}
    # missing callbacks default to no-ops
    assert ctl.accept_all() and ctl.reject_all()


def test_accept_reject_all(setup):
    s, rec, ctl = setup
    ctl.set_focus("c3")
    assert ctl.accept_all()
    assert ctl.focus_id is None and set(s.decisions.values()) == {"accept"}
    s.decisions.clear()
    assert ctl.reject_all()
    assert ctl.status == "Reverted all pending changes."


def test_filter_and_step(setup):
    s, rec, ctl = setup
    ctl.set_filter("modified")
    assert [r.change_id for r in ctl.view().rows] == ["c4", "c5", "c6", "c7"]
    assert ctl.step(1) == "c4"
    assert ctl.step(1) == "c5"
    assert ctl.step(-1) == "c4"
    assert ctl.step(-1) == "c7"
    with pytest.raises(ValueError):
        ctl.set_filter("nope")


def test_step_when_all_decided_walks_everything(setup):
    s, rec, ctl = setup
    s.decide_all("accept")
    assert ctl.step(1) == "c1"
    assert ctl.step(1) == "c2"


def test_keyboard(setup):
    s, rec, ctl = setup
    assert ctl.handle_key("a") is True          # nothing focused: first press selects
    assert ctl.focus_id == "c1" and s.decisions == {}
    assert ctl.handle_key("a")                  # now accepts
    assert s.decisions == {"c1": "accept"} and ctl.focus_id == "c2"
    assert ctl.handle_key("r")
    assert s.decisions["c2"] == "reject" and ctl.focus_id == "c3"
    assert ctl.handle_key("k") and ctl.focus_id == "c7"   # previous pending wraps (c1, c2 decided)
    assert ctl.handle_key("j") and ctl.focus_id == "c3"
    assert ctl.handle_key("down") and ctl.focus_id == "c4"
    assert ctl.handle_key("up") and ctl.focus_id == "c3"
    ctl.set_focus("c1")
    assert ctl.handle_key("u")                  # back to pending
    assert "c1" not in s.decisions
    assert ctl.handle_key("u")                  # already pending: no-op
    assert ctl.handle_key("f") and rec.calls[-1] == ("focus", "c1")
    assert ctl.handle_key("escape") and ctl.focus_id is None
    assert ctl.handle_key("z") is False
    assert ctl.handle_key("a", modifiers=True) is False   # Ctrl/Cmd+A belongs to Rhino


def test_vanished_focus_is_dropped(setup):
    s, rec, ctl = setup
    ctl.focus_id = "c99"
    v = ctl.view()
    assert ctl.focus_id is None and not any(r.is_focus for r in v.all_rows)


def test_session_getter_wins(setup):
    s, rec, ctl = setup
    from core import ReviewSession
    other = ReviewSession()
    c2 = PanelController(s, session_getter=lambda: other)
    assert c2.view().is_empty
    c3 = PanelController(s, session_getter=lambda: None)
    assert c3.view().counts.total == 7
