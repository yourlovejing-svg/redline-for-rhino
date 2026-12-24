"""End-to-end: scenario s4 (Manila-region district with ud.* data) through the real plug-in on fakerhino.

  before.3dm -> fake RhinoDoc -> RedlineStart -> the generated live agent script (4 steps, real
  RhinoCommon Replace / Add / ModifyAttributes calls) -> Redline with the UI -> design-intent review
  -> panel shows the intent box and per-row consequences -> "Accept safe" leaves rule-breaking changes
  -> reject the bad ones -> rules pass again -> feedback for the agent, stage approval, process book export.
"""
from __future__ import annotations

import importlib.util
import json
import os

import pytest

SCEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scenarios", "s4_district")


def _r3dm9():
    try:
        import rhino3dm
        return int(rhino3dm.__version__.split(".")[0]) >= 9
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _r3dm9(), reason="needs rhino3dm >= 9 to read the scenario .3dm")


@pytest.fixture()
def fr():
    fakerhino = pytest.importorskip("fakerhino")
    was = fakerhino.is_installed()
    fakerhino.install()
    fakerhino.reset()
    try:
        from ui.tests.test_fakerhino_integration import _patch_missing
        _patch_missing(fakerhino)
    except ImportError:
        pass
    yield fakerhino
    fakerhino.reset()
    if not was:
        fakerhino.uninstall()


class Clock(object):
    def __init__(self):
        self.t = 2_000_000.0

    def __call__(self):
        return self.t

    def tick(self, s=10.0):
        self.t += s


def _labels(w, out=None, depth=0):
    """All Label texts in a fakerhino Eto tree (properties live in ``_props``)."""
    out = [] if out is None else out
    if w is None or depth > 60:
        return out
    props = getattr(w, "_props", None)
    if not isinstance(props, dict):
        return out
    args = getattr(w, "args", ()) or ()
    if type(w).__name__ == "Label" or props.get("Text") is not None and "Wrap" in props:
        if isinstance(props.get("Text"), str):
            out.append(props["Text"])
    for v in list(props.values()) + list(args):
        if isinstance(v, list):
            for x in v:
                _labels(x, out, depth + 1)
        else:
            _labels(v, out, depth + 1)
    return out


def test_district_intent_review_end_to_end(fr, tmp_path):
    import Rhino
    import System
    from e2e.load3dm import load_3dm
    from rhino import commands_impl as ci, controller
    doc = fr.new_doc(str(tmp_path / "s4_district.3dm"))
    doc.Path = str(tmp_path / "s4_district.3dm")
    load_3dm(os.path.join(SCEN, "before.3dm"), Rhino, System, doc)
    clock = Clock()

    res = fr.run_command(doc, "ScriptEditor", ci.agent_review_start)
    assert str(res).endswith("Success")
    ctl = controller.get_controller(doc)
    ctl.recorder.clock = clock

    spec = importlib.util.spec_from_file_location("s4_agent", os.path.join(SCEN, "agent_yield_maximiser.py"))
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    agent = sim.Agent(doc)
    agent.check_baseline()
    for i, step in enumerate(sim.SESSION):
        clock.tick(10.0)
        fr.run_command(doc, "ScriptEditor", lambda i=i, step=step: agent.run_step(i, step))
    clock.tick(10.0)

    res = fr.run_command(doc, "ScriptEditor", lambda: ci.agent_review(use_ui=True))
    assert str(res).endswith("Success"), Rhino.RhinoApp.OUTPUT[-10:]
    ctl = controller.get_controller(doc)
    rv = ctl.session.review
    assert rv.counts == {"added": 2, "removed": 0, "modified": 5}
    assert len(ctl.session.steps) == 4

    # ---- design intent computed from the live snapshots (adapter previews, not the spec)
    intent = ctl.intent
    assert intent is not None and ctl.session.intent is intent
    assert intent.headline().startswith("5 design rules broken, 4 warnings, 25 downstream elements broken")
    by_uid = {n.uid: n for n in intent.notes.values()}
    assert [b["rule_id"] for b in by_uid["GF-3"].breaks] == ["R01", "R10"]
    assert by_uid["ST-C2"].downstream_text.startswith("24 parcels broken")

    # ---- the panel shows the intent box and the consequences on each row
    panel = ctl.panel
    texts = _labels(panel.form.Content)
    assert any(t.startswith("5 design rules broken") for t in texts)
    assert any("Green finger GF-3 narrows to 18.0 m" in t for t in texts)
    assert panel.accept_all_btn.Text == "Accept safe"

    # ---- Accept safe keeps only the changes that break no error-level rule
    blocking = set(intent.blocking_change_ids())
    panel._accept_all(None, None)
    dec = dict(ctl.session.decisions)
    assert set(dec) == {c.change_id for c in rv.changes} - blocking
    assert all(v == "accept" for v in dec.values())
    assert "left for you to review" in panel.controller.status

    # ---- reject the four rule-breaking changes (one undo record each), then refresh
    for cid in sorted(blocking):
        assert ctl.decide(cid, "reject")["ok"]
    fr.run_command(doc, "ScriptEditor", lambda: ci.agent_review(use_ui=False))
    ctl = controller.get_controller(doc)
    assert ctl.session.review.changes == []          # everything decided and committed
    gf3 = doc.Objects.FindId(System.Guid(sim.IDS["gf3"]))
    bb = gf3.Geometry.GetBoundingBox(True)
    assert abs((bb.Max.X - bb.Min.X) - 35.0) < 1e-6  # finger back to 35 m, same GUID

    # ---- decision log + feedback + stage approval + process book
    ledger_path = str(tmp_path / "s4_district.udx.json")
    data = json.load(open(ledger_path, encoding="utf-8"))
    rejected = [d for d in data["decisions"] if d["decision"] == "reject"]
    assert {d["uid"] for d in rejected} == {"GF-3", "BLD-RIVER-1", "BLD-RIVER-2", "ST-C2"}
    out = ctl.approve_stage("S5_open_space", note="fingers kept at 35 m")
    assert out["stage"] == "S5_open_space"
    res = fr.run_command(doc, "ScriptEditor", lambda: ci.agent_review_export(str(tmp_path / "rep.html"),
                                                                              open_browser=False))
    assert str(res).endswith("Success")
    book = tmp_path / "rep-process-book.html"
    assert book.exists()
    html = book.read_text(encoding="utf-8")
    assert "Feedback sent back to the agent" in html and "Decision log" in html
    assert html.count('<article class="change') == 7 and html.count("verdict rejected") == 4
    assert str(tmp_path) not in html
