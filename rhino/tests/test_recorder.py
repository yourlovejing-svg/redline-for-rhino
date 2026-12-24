"""Recorder: step grouping by command, script bursts by idle gap, suspension, unsubscription."""
from __future__ import annotations

import fakerhino

from .conftest import add_box, move


def _rec(doc, clock, gap=1.5):
    from rhino.recorder import Recorder
    r = Recorder(doc, idle_gap=gap, clock=clock)
    r.start()
    return r


def _handler_counts(Rhino):
    D, C = Rhino.RhinoDoc, Rhino.Commands.Command
    return [D.AddRhinoObject.handler_count, D.DeleteRhinoObject.handler_count, D.ReplaceRhinoObject.handler_count,
            D.UndeleteRhinoObject.handler_count, D.ModifyObjectAttributes.handler_count,
            C.BeginCommand.handler_count, C.EndCommand.handler_count]


def test_command_steps(doc, clock):
    a = add_box(doc)
    b = add_box(doc, x0=20)
    r = _rec(doc, clock)
    fakerhino.run_command(doc, "Move", lambda: move(doc, a, dx=3))
    clock.advance(10)
    fakerhino.run_command(doc, "Delete", lambda: doc.Objects.Delete(b, True))
    steps = r.steps()
    assert [(s.step_id, s.label, s.touched, s.source) for s in steps] == [
        ("s1", "Move", [a], "command"), ("s2", "Delete", [b], "command")]
    assert r.errors == [] and fakerhino.HANDLER_ERRORS == []


def test_replace_counts_once(doc, clock):
    a = add_box(doc)
    r = _rec(doc, clock)
    fakerhino.run_command(doc, "Move", lambda: move(doc, a, dx=3))
    assert r.steps()[0].touched == [a]


def test_nested_commands_stay_in_outer_step(doc, clock):
    a = add_box(doc)
    r = _rec(doc, clock)

    def script():
        fakerhino.run_command(doc, "Move", lambda: move(doc, a, dx=1))
        fakerhino.run_command(doc, "Rotate", lambda: move(doc, a, dy=1))
        add_box(doc, x0=99)
    fakerhino.run_command(doc, "RunPythonScript", script)
    steps = r.steps()
    assert len(steps) == 1
    assert steps[0].label == "RunPythonScript (Move, Rotate)"
    assert len(steps[0].touched) == 2


def test_script_bursts_split_by_idle_gap(doc, clock):
    r = _rec(doc, clock, gap=1.5)
    a = add_box(doc)
    clock.advance(1.0)
    b = add_box(doc, x0=20)        # same burst (1.0 s <= 1.5 s)
    clock.advance(1.4)
    c = add_box(doc, x0=40)        # still same burst: gap measured from the last event
    clock.advance(5.0)
    d = add_box(doc, x0=60)        # new burst
    steps = r.steps()
    assert [s.touched for s in steps] == [[a, b, c], [d]]
    assert all(s.label == "Agent/script activity" and s.source == "event" for s in steps)


def test_command_closes_open_script_burst(doc, clock):
    r = _rec(doc, clock)
    a = add_box(doc)
    clock.advance(0.2)
    fakerhino.run_command(doc, "Move", lambda: move(doc, a, dx=1))
    clock.advance(0.2)
    b = add_box(doc, x0=30)
    steps = r.steps()
    assert [(s.label, s.touched) for s in steps] == [("Agent/script activity", [a]), ("Move", [a]),
                                                       ("Agent/script activity", [b])]


def test_suspended_ignores_events(doc, clock):
    r = _rec(doc, clock)
    with r.suspended():
        add_box(doc)
        assert r.is_suspended
    assert not r.is_suspended
    assert r.steps() == []
    assert r.ignored_while_suspended == 1


def test_attribute_and_undelete_events(doc, clock):
    a = add_box(doc, name="x")
    r = _rec(doc, clock)
    obj = doc.Objects.FindId(a)
    at = obj.Attributes.Duplicate()
    at.Name = "y"
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    clock.advance(5)
    sn = doc.BeginUndoRecord("del")
    doc.Objects.Delete(a, True)
    doc.EndUndoRecord(sn)
    clock.advance(5)
    fakerhino.run_command(doc, "Undo", doc.Undo)
    labels = [(s.label, s.touched) for s in r.steps()]
    assert labels == [("Agent/script activity", [a]), ("Agent/script activity", [a]), ("Undo", [a])]


def test_other_documents_ignored(doc, clock):
    import Rhino.Geometry as G
    r = _rec(doc, clock)
    other = fakerhino.new_doc("other.3dm")
    other.Objects.Add(G.Point(G.Point3d(0, 0, 0)), None)
    fakerhino.run_command(other, "Line", lambda: other.Objects.Add(G.Point(G.Point3d(1, 0, 0)), None))
    assert r.steps() == []


def test_empty_command_steps_dropped_and_cancel_labelled(doc, clock):
    import Rhino
    a = add_box(doc)
    r = _rec(doc, clock)
    fakerhino.run_command(doc, "Zoom")
    fakerhino.run_command(doc, "Move", lambda: move(doc, a, dx=1), result=Rhino.Commands.Result.Cancel)
    steps = r.steps()
    assert [s.label for s in steps] == ["Move [cancel]"]


def test_stop_unsubscribes_everything_and_is_idempotent(doc, clock):
    import Rhino
    base = _handler_counts(Rhino)
    r = _rec(doc, clock)
    r.start()   # idempotent: no double subscription
    assert _handler_counts(Rhino) == [n + 1 for n in base]
    assert r.stop() == []
    assert _handler_counts(Rhino) == base
    assert r.stop() == []
    add_box(doc)
    assert r.steps() == []


def test_steps_are_core_steps_and_serialisable(doc, clock):
    from core.model import Step
    r = _rec(doc, clock)
    add_box(doc)
    s = r.steps()[0]
    assert isinstance(s, Step)
    assert Step.from_dict(s.to_dict()).touched == s.touched
    assert s.started_at and s.ended_at


def test_clear_forgets_steps(doc, clock):
    r = _rec(doc, clock)
    add_box(doc)
    r.clear()
    assert r.steps() == []


def test_grip_objects_ignored(doc, clock):
    import Rhino
    import Rhino.Geometry as G
    from fakerhino.docobjects import ObjectAttributes, RhinoObject, RhinoObjectEventArgs
    r = _rec(doc, clock)
    g = G.Point(G.Point3d(0, 0, 0))
    g._object_type = Rhino.DocObjects.ObjectType.Grip   # what Rhino adds when control points are turned on
    grip = RhinoObject(doc, g, ObjectAttributes())
    Rhino.RhinoDoc.AddRhinoObject.fire(doc, RhinoObjectEventArgs(grip))
    assert r.steps() == []
