"""End-to-end: Marsh Yards (fictional US master plan) through the real plug-in on fakerhino.

  before.3dm -> fake RhinoDoc -> RedlineStart -> the scripted yield agent (towers on the Common,
  +6 floors on the tallest towers, taller townhouses on Alder Street) -> Redline with the UI (US units) -> every
  rule-breaking change rejected -> all rules pass again -> feedback + process book in feet / square feet / acres.
"""
from __future__ import annotations

import importlib.util
import os

import pytest

from e2e.test_e2e_district import Clock, _labels, _r3dm9, fr  # noqa: F401  (fixture re-export)

SCEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scenarios", "s6_marsh_yards")

pytestmark = pytest.mark.skipif(not _r3dm9(), reason="needs rhino3dm >= 9 to read the scenario .3dm")


def test_marsh_yards_review_end_to_end(fr, tmp_path):  # noqa: F811
    import Rhino
    import System
    from e2e.load3dm import load_3dm
    from rhino import commands_impl as ci, controller
    from urban import Preset, units
    doc = fr.new_doc(str(tmp_path / "marsh_yards.3dm"))
    doc.Path = str(tmp_path / "marsh_yards.3dm")
    load_3dm(os.path.join(SCEN, "before.3dm"), Rhino, System, doc)
    clock = Clock()

    res = fr.run_command(doc, "ScriptEditor", ci.agent_review_start)
    assert str(res).endswith("Success")
    ctl = controller.get_controller(doc)
    ctl.recorder.clock = clock
    ctl.preset = Preset.load("us_phased_master_plan")     # the real doc carries ud.preset; the fake has no Strings

    spec = importlib.util.spec_from_file_location("s6_agent", os.path.join(SCEN, "agent_yield_scripted.py"))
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
    assert rv.counts == {"added": 2, "removed": 0, "modified": 10}
    assert len(ctl.session.steps) == 3
    assert units.system() == "us"

    intent = ctl.intent
    head = intent.headline()
    assert head.startswith("7 design rules broken"), head
    by_uid = {n.uid: n for n in intent.notes.values()}
    first = [b["rule_id"] for b in by_uid["MY-COMMON-1"].breaks]
    assert first[:4] == ["M04", "M05", "M08", "M12"], first
    assert "ground floor at 10.0 ft city datum (minimum 13.0 ft city datum" in by_uid["MY-COMMON-1"].breaks[1]["message"]
    assert "within 60 ft of Alder Street" in by_uid["MY-P1A-2"].breaks[0]["message"]

    texts = _labels(ctl.panel.form.Content)
    assert any(t.startswith("7 design rules broken") for t in texts)
    assert any("ft" in t for t in texts)

    # every change here breaks an error-level rule: "Accept safe" accepts nothing
    blocking = set(intent.blocking_change_ids())
    assert blocking == {c.change_id for c in rv.changes}
    for cid in sorted(blocking):
        assert ctl.decide(cid, "reject")["ok"]
    fb = ctl.feedback()["text"]
    assert "Status: All 13 design rules pass." in fb
    assert "do not repeat them" in fb and "MY-COMMON-1" in fb and "234 ft tall" in fb
    fr.run_command(doc, "ScriptEditor", lambda: ci.agent_review(use_ui=False))
    ctl = controller.get_controller(doc)
    assert ctl.session.review.changes == []
    common = doc.Objects.FindId(System.Guid(sim.IDS["os_OS-COMMON"]))
    assert common is not None

    res = fr.run_command(doc, "ScriptEditor", lambda: ci.agent_review_export(str(tmp_path / "rep.html"),
                                                                              open_browser=False))
    assert str(res).endswith("Success")
    html = (tmp_path / "rep-process-book.html").read_text(encoding="utf-8")
    assert html.count("verdict rejected") == 12
    assert "fictional approval" in html and " sf" in html and " ft" in html and "acres" in html
    assert str(tmp_path) not in html
