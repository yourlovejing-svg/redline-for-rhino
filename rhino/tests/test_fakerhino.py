"""The fake must behave like RhinoCommon where rhino/ depends on it (event order, ids, undo, args lifetime)."""
from __future__ import annotations

import sys

import pytest

import fakerhino

from .conftest import add_box, move


def _log_events(Rhino):
    log = []
    Rhino.RhinoDoc.AddRhinoObject += lambda s, e: log.append(("add", str(e.ObjectId)))
    Rhino.RhinoDoc.DeleteRhinoObject += lambda s, e: log.append(("delete", str(e.ObjectId)))
    Rhino.RhinoDoc.ReplaceRhinoObject += lambda s, e: log.append(("replace", str(e.ObjectId)))
    Rhino.RhinoDoc.UndeleteRhinoObject += lambda s, e: log.append(("undelete", str(e.ObjectId)))
    Rhino.RhinoDoc.ModifyObjectAttributes += lambda s, e: log.append(("attrs", str(e.RhinoObject.Id)))
    return log


def test_install_uninstall_restores_sys_modules():
    before = sys.modules.get("Rhino")
    mods = fakerhino.install()
    assert sys.modules["Rhino"] is mods["Rhino"]
    assert sys.modules["scriptcontext"] is mods["scriptcontext"]
    again = fakerhino.install()
    assert again["Rhino"] is mods["Rhino"]
    fakerhino.uninstall()
    assert sys.modules.get("Rhino") is before
    mods2 = fakerhino.install()
    assert mods2["Rhino"] is mods["Rhino"], "module objects must be stable across install cycles"
    fakerhino.uninstall()


def test_replace_fires_replace_delete_add_with_same_id(doc):
    import Rhino
    oid = add_box(doc)
    log = _log_events(Rhino)
    move(doc, oid, dx=5)
    assert log == [("replace", oid), ("delete", oid), ("add", oid)]
    assert doc.Objects.FindId(oid) is not None


def test_undo_of_replace_fires_replace_delete_undelete(doc):
    import Rhino
    oid = add_box(doc)
    sn = doc.BeginUndoRecord("move")
    move(doc, oid, dx=5)
    doc.EndUndoRecord(sn)
    log = _log_events(Rhino)
    assert doc.Undo()
    assert log == [("replace", oid), ("delete", oid), ("undelete", oid)]
    bb = doc.Objects.FindId(oid).Geometry.GetBoundingBox(True)
    assert bb.Min.X == 0.0


def test_object_id_reused_when_free_new_when_taken(doc):
    import Rhino.DocObjects as D
    import Rhino.Geometry as G
    import System
    want = "11111111-2222-3333-4444-555555555555"
    a = D.ObjectAttributes()
    a.ObjectId = System.Guid(want)
    got1 = doc.Objects.Add(G.Point(G.Point3d(0, 0, 0)), a)
    got2 = doc.Objects.Add(G.Point(G.Point3d(1, 0, 0)), a)
    assert str(got1) == want
    assert str(got2) != want  # silently re-id'd, like Rhino
    # a deleted object does not block its id
    doc.Objects.Delete(got1, True)
    got3 = doc.Objects.Add(G.Point(G.Point3d(0, 0, 0)), a)
    assert str(got3) == want


def test_begin_undo_record_returns_zero_inside_command(doc):
    seen = []
    fakerhino.run_command(doc, "RunPythonScript", lambda: seen.append(doc.BeginUndoRecord("x")))
    assert seen == [0]
    sn = doc.BeginUndoRecord("y")
    assert sn > 0
    assert doc.EndUndoRecord(sn)


def test_command_event_args_invalid_after_handler(doc):
    import Rhino
    kept = []
    Rhino.Commands.Command.BeginCommand += lambda s, e: kept.append(e)
    fakerhino.run_command(doc, "Move")
    with pytest.raises(RuntimeError):
        _ = kept[0].CommandEnglishName


def test_unknown_handler_removal_raises_value_error(fake):
    import Rhino

    def h(s, e):
        pass
    with pytest.raises(ValueError):
        Rhino.RhinoDoc.AddRhinoObject -= h


def test_handler_exceptions_are_swallowed_and_recorded(doc):
    import Rhino

    def boom(s, e):
        raise RuntimeError("x")
    Rhino.RhinoDoc.AddRhinoObject += boom
    add_box(doc)
    assert fakerhino.HANDLER_ERRORS and "RuntimeError" in fakerhino.HANDLER_ERRORS[0][1]


@pytest.mark.parametrize("maker", ["brep", "extrusion", "curve", "nurbs", "mesh", "point", "cloud", "text", "dot",
                                   "hatch", "subd"])
def test_json_round_trip(fake, maker):
    import Rhino
    import Rhino.Geometry as G
    P = G.Point3d
    if maker == "brep":
        g = G.Brep.CreateFromBox(G.BoundingBox(P(0, 0, 0), P(1, 2, 3)))
    elif maker == "extrusion":
        g = G.Extrusion.Create(G.PolylineCurve([P(0, 0, 0), P(2, 0, 0), P(2, 2, 0), P(0, 0, 0)]), 4, True)
    elif maker == "curve":
        g = G.PolylineCurve([P(0, 0, 0), P(1, 1, 0), P(2, 0, 0)])
    elif maker == "nurbs":
        g = G.NurbsCurve.Create(False, 3, [P(0, 0, 0), P(1, 2, 0), P(3, 2, 0), P(4, 0, 0)])
    elif maker == "mesh":
        g = G.Mesh.CreateFromBox(G.BoundingBox(P(0, 0, 0), P(1, 1, 1)), 1, 1, 1)
    elif maker == "point":
        g = G.Point(P(1, 2, 3))
    elif maker == "cloud":
        g = G.PointCloud([P(0, 0, 0), P(1, 1, 1)])
    elif maker == "text":
        g = G.TextEntity.Create("Hello", G.Plane.WorldXY, None, False, 0.0, 0.0)
    elif maker == "dot":
        g = G.TextDot("A", P(1, 1, 1))
    elif maker == "hatch":
        g = G.Hatch.Create(G.PolylineCurve([P(0, 0, 0), P(1, 0, 0), P(1, 1, 0), P(0, 0, 0)]), 1, 0.5, 2.0, 0.001)[0]
    else:
        g = G.SubD.CreateFromMesh(G.Mesh.CreateFromBox(G.BoundingBox(P(0, 0, 0), P(1, 1, 1)), 1, 1, 1))
    js = g.ToJSON(Rhino.FileIO.SerializationOptions())
    assert '"archive3dm"' in js and '"opennurbs"' in js and '"data"' in js
    back = Rhino.Runtime.CommonObject.FromJSON(js)
    assert type(back) is type(g)
    assert back.ToJSON(None) == g.ToJSON(None)


def test_layer_table_full_paths(doc):
    idx = doc.Layers.AddPath("Massing::Towers::North")
    assert doc.Layers[idx].FullPath == "Massing::Towers::North"
    assert doc.Layers.FindByFullPath("Massing::Towers", -1) >= 0
    assert doc.Layers.FindByFullPath("Nope", -1) == -1


def test_locked_object_needs_ignore_modes(doc):
    import Rhino.DocObjects as D
    oid = add_box(doc, attrs_fn=lambda a: setattr(a, "Mode", D.ObjectMode.Locked))
    obj = doc.Objects.FindId(oid)
    assert not doc.Objects.Delete(obj, True, False)
    assert doc.Objects.Delete(obj, True, True)
