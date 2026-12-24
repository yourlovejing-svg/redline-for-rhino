"""RedlineHeadroom on fakerhino: open the panel, drag a limit, apply, and let Redline check the result."""
from __future__ import annotations

import os

import pytest

from e2e.test_e2e_district import _labels, _r3dm9, fr  # noqa: F401  (fixture re-export)

SCEN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scenarios", "s6_marsh_yards")
pytestmark = pytest.mark.skipif(not _r3dm9(), reason="needs rhino3dm >= 9 to read the scenario .3dm")


@pytest.fixture()
def opened(fr, tmp_path, monkeypatch):  # noqa: F811
    import Rhino
    import System
    from e2e.load3dm import load_3dm
    from urban import Preset
    doc = fr.new_doc(str(tmp_path / "my.3dm"))
    doc.Path = str(tmp_path / "my.3dm")
    load_3dm(os.path.join(SCEN, "before.3dm"), Rhino, System, doc)
    real = Preset.load                       # the fake document has no Strings to name the preset
    monkeypatch.setattr(Preset, "load", staticmethod(lambda n=None, p=None: real(n or "us_phased_master_plan", p)))
    from rhino import headroom_impl as hi
    res = fr.run_command(doc, "ScriptEditor", hi.agent_headroom)
    assert str(res).endswith("Success"), Rhino.RhinoApp.OUTPUT[-12:]
    return fr, doc, hi.scriptcontext.sticky[hi.STICKY]


def test_panel_preview_and_sliders(opened):
    fr_, doc, s = opened
    texts = _labels(s.panel.form.Content)
    assert "+85 homes" in texts
    assert any("stopped by phase caps" in t for t in texts)
    assert s.conduit.Enabled and s.conduit.volumes is not None and s.conduit.plane is not None
    fr_.display.redraw(doc)
    assert s.conduit.error == "" and s.conduit.Enabled

    sl = s.panel.sliders["phase"]            # drag the phase caps from 100% to 103%
    sl.Value = 103
    sl.ValueChanged.fire(sl, None)
    assert s.controller.values["phase"] == 103
    assert s.controller.result.homes > 85
    assert "103%  (was 100%)" in _labels(s.panel.form.Content)
    assert s.conduit.crossing is not None    # storeys over a code step are drawn apart
    s.panel.steps_box.Checked = True
    s.panel._steps(None, None)
    assert s.conduit.crossing is None and s.conduit.volumes is not None
    fr_.display.redraw(doc)
    assert s.conduit.error == ""
    s.panel._reset(None, None)
    assert not s.controller.keep_steps and s.panel.steps_box.Checked is False
    assert "+85 homes" in _labels(s.panel.form.Content)
    s.close()
    assert not s.conduit.Enabled


def test_apply_goes_through_agent_review_and_undoes_in_one_step(opened):
    import Rhino
    from rhino.controller import get_controller
    fr_, doc, s = opened
    n = len(s.controller.result.floors)
    before = len(doc.undo_records)
    s.panel._apply(None, None)
    ctl = get_controller(doc)
    assert ctl is not None and ctl.session.review.counts == {"added": 0, "removed": 0, "modified": n}, \
        Rhino.RhinoApp.OUTPUT[-12:]
    assert ctl.intent.headline() == "All 13 design rules pass"
    assert len(doc.undo_records) == before + 1
    doc.Undo()
    ctl.refresh()
    assert not ctl.session.review.changes
