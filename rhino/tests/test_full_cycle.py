"""End to end on the fake: RedlineStart -> agent edits -> Redline -> decide -> commit, with core."""
from __future__ import annotations

import os
import runpy

import pytest

import fakerhino

from .conftest import ROOT, add_box, add_extrusion, move


def _scene(doc):
    ids = {
        "A": add_box(doc, 0, name="Tower A"),
        "B": add_box(doc, 20, name="Tower B"),
        "C": add_box(doc, 40, name="Tower C"),
        "P": add_extrusion(doc, [(0, -30, 0), (60, -30, 0), (60, -20, 0), (0, -20, 0)], 6, name="Podium"),
    }
    return ids


def _agent(doc, ids):
    """What an agent typically does: a command-driven move, then a scripted burst."""
    import Rhino.DocObjects as D
    import System
    fakerhino.run_command(doc, "Move", lambda: move(doc, ids["A"], dx=3.2))
    doc.Objects.Delete(ids["B"], True)
    new = add_box(doc, 80, dz=120, name="Tower N", layer="Massing::Proposed")
    obj = doc.Objects.FindId(ids["C"])
    at = obj.Attributes.Duplicate()
    at.ColorSource = D.ObjectColorSource.ColorFromObject
    at.ObjectColor = System.Drawing.Color.FromArgb(255, 255, 140, 0)
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    return new


def _start(doc):
    from rhino.controller import new_controller
    ctl = new_controller(doc)
    ctl.start()
    return ctl


def _by_type(rv):
    return sorted((c.type, c.summary) for c in rv.changes)


def test_review_reports_agent_changes_by_step(doc):
    ids = _scene(doc)
    ctl = _start(doc)
    new = _agent(doc, ids)
    rv = ctl.refresh()
    assert rv.counts == {"added": 1, "removed": 1, "modified": 2}
    assert rv.unchanged == 1
    by = {(c.after_id or c.before_id): c for c in rv.changes}
    assert by[ids["A"]].aspects == ["transform"] and by[ids["A"]].translation == [3.2, 0.0, 0.0]
    assert by[ids["C"]].aspects == ["color"]
    steps = {s.step_id: s.label for s in rv.steps}
    assert steps[by[ids["A"]].step_id] == "Move"
    assert steps[by[new].step_id] == "Agent/script activity"
    assert steps[by[ids["B"]].step_id] == "Agent/script activity"


def test_reject_each_then_back_to_pending_restores_agent_version(doc):
    from rhino import adapter
    ids = _scene(doc)
    ctl = _start(doc)
    base = {k: v.geom_hash for k, v in ctl.session.baseline.objects.items()}
    new = _agent(doc, ids)
    agent_state = {k: (v.geom_hash, v.attr_hash) for k, v in adapter.snapshot_doc(doc).objects.items()}
    rv = ctl.refresh()
    for ch in list(rv.changes):
        r = ctl.decide(ch.change_id, "reject")
        assert r["ok"], r
    now = adapter.snapshot_doc(doc).objects
    assert {k: v.geom_hash for k, v in now.items()} == base       # model == checkpoint
    assert new not in now and ids["B"] in now
    assert all(ctl.session.decision(c.change_id) == "reject" for c in rv.changes)   # still listed
    for ch in list(rv.changes):
        r = ctl.decide(ch.change_id, None)
        assert r["ok"], r
    now = adapter.snapshot_doc(doc).objects
    assert {k: (v.geom_hash, v.attr_hash) for k, v in now.items()} == agent_state  # agent's version is back
    assert ctl.recorder.steps()[-1].label != "Agent/script activity" or \
        set(ctl.recorder.steps()[-1].touched) <= set(agent_state) | {ids["B"]}


def test_accept_some_reject_rest_then_commit(doc):
    ids = _scene(doc)
    ctl = _start(doc)
    new = _agent(doc, ids)
    rv = ctl.refresh()
    by = {(c.after_id or c.before_id): c.change_id for c in rv.changes}
    ctl.decide(by[new], "accept")
    ctl.decide(by[ids["A"]], "accept")
    ctl.decide(by[ids["B"]], "reject")
    assert len(ctl.session.pending()) == 1                  # the recolor
    ctl.commit()
    rv = ctl.session.review
    assert [c.aspects for c in rv.changes] == [["color"]]   # only the undecided change remains
    assert new in ctl.session.baseline.objects              # accepted -> baseline
    assert doc.Objects.FindId(ids["B"]) is not None         # rejected -> restored with its id
    # a re-run of Redline shows the same pending change, nothing else
    rv2 = ctl.refresh()
    assert [c.aspects for c in rv2.changes] == [["color"]]


def test_reject_all_is_one_undo_and_undo_brings_changes_back(doc):
    ids = _scene(doc)
    ctl = _start(doc)
    _agent(doc, ids)
    ctl.refresh()
    n_rec = len(doc.undo_records)
    res = ctl.decide_all("reject")
    assert res["ok"] and len(doc.undo_records) == n_rec + 1
    ctl.commit()
    assert ctl.session.review.changes == []
    doc.Undo()
    rv = ctl.refresh()
    assert rv.counts == {"added": 1, "removed": 1, "modified": 2}


def test_grasshopper_rebake_is_not_a_change(doc):
    ids = _scene(doc)
    ctl = _start(doc)
    # "bake": delete and re-add identical geometry + attributes under new ids
    from rhino import adapter
    for key in ("A", "C"):
        rec = ctl.session.baseline.objects[ids[key]]
        geom, attrs = adapter.decode_record(rec, doc)
        import System
        attrs.ObjectId = System.Guid.Empty
        doc.Objects.Delete(ids[key], True)
        doc.Objects.Add(geom, attrs)
    rv = ctl.refresh()
    assert rv.changes == [] and len(rv.id_remaps) == 2


def test_cli_fallback_reject_by_number(doc):
    from rhino import cli
    ids = _scene(doc)
    ctl = _start(doc)
    new = _agent(doc, ids)
    ctl.refresh()
    lines, numbered = cli.format_review(ctl)
    assert lines[0].startswith("Redline — 4 changes (1 added, 1 removed, 2 modified), 1 unchanged")
    assert any(ln.strip().startswith("1.") for ln in lines)
    n_new = 1 + [c.after_id for c in numbered].index(new)
    n_b = 1 + [c.before_id for c in numbered].index(ids["B"])
    fakerhino.inputs.push(("number", n_new),                       # zoom to it
                          ("option", "Reject"), ("string", "{},{}".format(n_new, n_b)),
                          ("option", "List"),
                          ("option", "AcceptAll"),                   # the pending rest
                          ("nothing",))                              # Enter = done -> commit
    import Rhino
    assert cli.run_cli(ctl) == Rhino.Commands.Result.Success
    assert doc.Objects.FindId(new) is None and doc.Objects.FindId(ids["B"]) is not None
    assert doc.Views.ActiveView.ActiveViewport.zoomed, "typing a number zooms to the change"
    assert ctl.session.review.changes == []
    out = "\n".join(fakerhino.output)
    assert "reverted 2 change(s)" in out and "[REVERTED]" in out


def test_parse_numbers(fake):
    from rhino.cli import parse_numbers
    assert parse_numbers("1,3-5 7", 9) == [1, 3, 4, 5, 7]
    assert parse_numbers("all", 3) == [1, 2, 3]
    assert parse_numbers("5-3", 9) == [3, 4, 5]
    with pytest.raises(ValueError):
        parse_numbers("12", 3)


# ------------------------------------------------------------------------------- commands + launchers
def test_commands_end_to_end_without_ui(doc, monkeypatch):
    import Rhino
    from rhino import commands_impl
    ids = _scene(doc)
    assert commands_impl.agent_review_start() == Rhino.Commands.Result.Success
    _agent(doc, ids)
    # make the UI import fail so the command-line fallback runs
    monkeypatch.setitem(__import__("sys").modules, "ui.panel", None)
    fakerhino.inputs.push(("option", "Done"))
    assert commands_impl.agent_review() == Rhino.Commands.Result.Success
    out = "\n".join(fakerhino.output)
    assert "using the command line" in out and "4 changes" in out
    fakerhino.inputs.push(("option", "Yes"))
    assert commands_impl.agent_reject_all() == Rhino.Commands.Result.Success
    assert doc.Objects.FindId(ids["B"]) is not None
    assert commands_impl.agent_accept_all() == Rhino.Commands.Result.Nothing   # nothing left
    assert commands_impl.agent_review_stop() == Rhino.Commands.Result.Success
    assert Rhino.RhinoDoc.AddRhinoObject.handler_count == 0
    assert commands_impl.agent_review() == Rhino.Commands.Result.Nothing      # no session anymore


def test_reject_all_can_be_declined(doc):
    import Rhino
    from rhino import commands_impl
    ids = _scene(doc)
    commands_impl.agent_review_start()
    _agent(doc, ids)
    fakerhino.inputs.push(("option", "No"))
    assert commands_impl.agent_reject_all() == Rhino.Commands.Result.Cancel
    assert doc.Objects.FindId(ids["B"]) is None


def test_command_errors_are_printed_not_raised(doc, monkeypatch):
    import Rhino
    from rhino import commands_impl, controller
    monkeypatch.setattr(controller.ReviewController, "start", lambda self, **k: 1 / 0)
    assert commands_impl.agent_review_start() == Rhino.Commands.Result.Failure
    assert any("ZeroDivisionError" in ln for ln in fakerhino.output)


def test_export_uses_ui_report_when_available(doc, tmp_path):
    import Rhino
    from rhino import commands_impl
    ids = _scene(doc)
    commands_impl.agent_review_start()
    _agent(doc, ids)
    out = str(tmp_path / "r.html")
    try:
        import ui.report  # noqa: F401
    except Exception:
        pytest.skip("ui.report not available")
    assert commands_impl.agent_review_export(out, open_browser=False) == Rhino.Commands.Result.Success
    html = open(out, encoding="utf-8").read()
    assert "<html" in html.lower() and "Tower N" in html


def test_default_report_path_never_uses_full_doc_path_in_name(doc):
    from rhino import commands_impl
    doc.Name = "C:\\Users\\someone\\block 7.3dm"
    p = commands_impl.default_report_path(doc)
    assert os.path.basename(p).startswith("block_7-redline-")


def test_session_survives_in_sticky(doc):
    import scriptcontext
    from rhino import commands_impl, state
    from rhino.controller import get_controller
    commands_impl.agent_review_start()
    st = state.get_state(doc)
    assert st is not None and state.STICKY_KEY in scriptcontext.sticky
    assert get_controller(doc) is st.extra["controller"] and st.recorder is not None
    s = get_controller(doc).session
    from core import ReviewSession
    assert ReviewSession.from_json(s.to_json()).baseline.objects.keys() == s.baseline.objects.keys()


@pytest.mark.parametrize("name", ["RedlineStart", "Redline", "RedlineAcceptAll", "RedlineRejectAll",
                                  "RedlineStop", "RedlineExport"])
def test_launcher_scripts_run_under_fake(doc, name, monkeypatch):
    path = os.path.join(ROOT, "rhino", "commands", name + ".py")
    src = open(path, encoding="utf-8").read()
    assert src.startswith("#! python 3\n"), "language specifier must be the first line"
    called = []
    from rhino import commands_impl
    fn = {"RedlineStart": "agent_review_start", "Redline": "agent_review",
          "RedlineAcceptAll": "agent_accept_all", "RedlineRejectAll": "agent_reject_all",
          "RedlineStop": "agent_review_stop", "RedlineExport": "agent_review_export"}[name]
    monkeypatch.setattr(commands_impl, fn, lambda *a, **k: called.append(fn))
    runpy.run_path(path, run_name="__main__")
    assert called == [fn]


def test_launcher_finds_root_without___file__(doc, monkeypatch, tmp_path):
    """Simulate a runner that does not define __file__: falls back to sticky / ~/.agentreview_root."""
    import scriptcontext
    from rhino import commands_impl
    called = []
    monkeypatch.setattr(commands_impl, "agent_review_stop", lambda: called.append(1))
    scriptcontext.sticky["agentreview.root"] = ROOT
    src = open(os.path.join(ROOT, "rhino", "commands", "RedlineStop.py"), encoding="utf-8").read()
    exec(compile(src, "<editor>", "exec"), {"__name__": "__main__"})
    assert called == [1]


def test_installer_registers_aliases(fake, tmp_path, monkeypatch):
    import Rhino
    from rhino import installer
    monkeypatch.setattr(installer, "ROOT_FILE", str(tmp_path / ".agentreview_root"))
    status = installer.install(root=ROOT)
    assert set(status) == set(installer.COMMANDS) | {"RedlineDistrictDemo"} and set(status.values()) == {"added"}
    assert Rhino.ApplicationSettings.CommandAliasList.GetMacro("RedlineDistrictDemo").count("agent_yield_maximiser.py") == 4
    macro = Rhino.ApplicationSettings.CommandAliasList.GetMacro("Redline")
    assert macro == '! _-ScriptEditor _R "{}"'.format(os.path.join(ROOT, "rhino", "commands", "Redline.py"))
    assert installer.install(root=ROOT, runner="runpythonscript")["Redline"] == "updated"
    assert "_-RunPythonScript" in Rhino.ApplicationSettings.CommandAliasList.GetMacro("Redline")
    assert (tmp_path / ".agentreview_root").read_text().strip() == ROOT
    assert all(installer.uninstall().values())
    with pytest.raises(ValueError):
        installer.macros('C:\\bad"path')


def test_ui_panel_and_conduit_wiring(doc):
    """With ui/ present: Redline opens the UI's panel + conduit, and panel clicks drive the model."""
    try:
        import ui.conduit  # noqa: F401
        import ui.panel  # noqa: F401
    except Exception as ex:  # pragma: no cover
        pytest.skip("ui not available: {}".format(ex))
    ids = _scene(doc)
    ctl = _start(doc)
    _agent(doc, ids)
    ctl.refresh()
    assert ctl.show_ui(), ctl.errors
    frames = fakerhino.display.redraw(doc)
    assert frames and frames[0][1].calls, "conduit should draw ghosts"
    pc = ctl.panel.controller
    removed = [c for c in ctl.session.review.changes if c.type == "removed"][0]
    pc.decide(removed.change_id, "reject")
    assert doc.Objects.FindId(ids["B"]) is not None and pc.status.startswith("Reverted")
    pc.decide(removed.change_id, "reject")          # toggle -> back to pending: agent's deletion re-applied
    assert doc.Objects.FindId(ids["B"]) is None and ctl.session.decision(removed.change_id) is None
    pc.set_focus(removed.change_id)
    assert doc.Views.ActiveView.ActiveViewport.zoomed
    assert pc.reject_all()
    assert len(ctl.session.pending()) == 0
    ctl.close_ui()
    assert fakerhino.display.enabled_conduits() == []


def test_installer_removes_only_its_own_old_aliases(fake, tmp_path, monkeypatch):
    import Rhino
    from rhino import installer
    monkeypatch.setattr(installer, "ROOT_FILE", str(tmp_path / ".agentreview_root"))
    aliases = Rhino.ApplicationSettings.CommandAliasList
    aliases.Add("AgentReview", '! _-ScriptEditor _R "/x/agentreview/rhino/commands/AgentReview.py"')
    aliases.Add("AgentHeadroom", "! _Line")     # the user's own alias with the same name stays
    status = installer.install(root=ROOT)
    assert status["AgentReview"] == "removed (old name)" and not aliases.IsAlias("AgentReview")
    assert "AgentHeadroom" not in status and aliases.IsAlias("AgentHeadroom")
    assert status["Redline"] == "added"
    aliases.Delete("AgentHeadroom")
    installer.uninstall()
