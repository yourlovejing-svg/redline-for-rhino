"""apply_ops: one undo record, original ids, layer/attribute restore, failures reported, recorder suspended."""
from __future__ import annotations

import fakerhino

from .conftest import add_box, add_extrusion, move


def _snap(doc):
    from rhino import adapter
    return adapter.snapshot_doc(doc)


def _apply(doc, ops, recorder=None):
    from rhino import executor
    return executor.apply_ops(doc, ops, recorder)


def test_restore_keeps_original_id(doc):
    a = add_box(doc, name="T1", layer="Massing::Towers")
    base = _snap(doc)
    doc.Objects.Delete(a, True)
    res = _apply(doc, [{"op": "restore", "record": base.objects[a].to_dict(), "change_id": "c1"}])
    assert res["ok"] and res["results"][0]["id_preserved"] is True
    obj = doc.Objects.FindId(a)
    assert obj is not None and obj.Attributes.Name == "T1"
    assert doc.Layers[obj.Attributes.LayerIndex].FullPath == "Massing::Towers"
    assert _snap(doc).objects[a].geom_hash == base.objects[a].geom_hash


def test_restore_when_id_taken_reports_new_id(doc):
    a = add_box(doc)
    base = _snap(doc)
    res = _apply(doc, [{"op": "restore", "record": base.objects[a].to_dict(), "change_id": "c1"}])
    r = res["results"][0]
    assert res["ok"] and r["id_preserved"] is False and r["new_id"] != a
    assert "in use" in r["detail"]


def test_delete_ignores_locks(doc):
    import Rhino.DocObjects as D
    a = add_box(doc, attrs_fn=lambda at: setattr(at, "Mode", D.ObjectMode.Locked))
    res = _apply(doc, [{"op": "delete", "id": a, "change_id": "c1"}])
    assert res["ok"] and doc.Objects.FindId(a) is None


def test_delete_missing_is_ok(doc):
    res = _apply(doc, [{"op": "delete", "id": "aaaaaaaa-0000-0000-0000-000000000000", "change_id": "c1"}])
    assert res["ok"] and res["results"][0]["detail"] == "already gone"


def test_replace_restores_geometry_and_attributes_including_deleted_layer(doc):
    import Rhino.DocObjects as D
    import System
    a = add_box(doc, name="Old", layer="Massing::Towers")
    base = _snap(doc)
    move(doc, a, dx=7)
    obj = doc.Objects.FindId(a)
    at = obj.Attributes.Duplicate()
    at.Name = "New"
    at.LayerIndex = doc.Layers.AddPath("Retail")
    at.ColorSource = D.ObjectColorSource.ColorFromObject
    at.ObjectColor = System.Drawing.Color.FromArgb(255, 255, 140, 0)
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    # the agent also deleted the original layer
    assert doc.Layers.Delete(doc.Layers.FindByFullPath("Massing::Towers", -1), True)
    res = _apply(doc, [{"op": "replace", "id": a, "record": base.objects[a].to_dict(), "change_id": "c1"}])
    assert res["ok"], res
    assert res["results"][0]["detail"] == "restored geometry + attributes"
    now = _snap(doc).objects[a]
    assert now.geom_hash == base.objects[a].geom_hash
    assert now.attr_hash == base.objects[a].attr_hash
    assert now.layer == "Massing::Towers" and now.name == "Old"


def test_replace_locked_object(doc):
    import Rhino.DocObjects as D
    a = add_box(doc)
    base = _snap(doc)
    move(doc, a, dx=2)
    obj = doc.Objects.FindId(a)
    at = obj.Attributes.Duplicate()
    at.Mode = D.ObjectMode.Locked
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    res = _apply(doc, [{"op": "replace", "id": a, "record": base.objects[a].to_dict(), "change_id": "c1"}])
    assert res["ok"], res
    assert _snap(doc).objects[a].attrs["locked"] is False


def test_single_undo_record_and_undo_reverts_batch(doc):
    a = add_box(doc)
    b = add_box(doc, x0=20)
    base = _snap(doc)
    move(doc, a, dx=5)
    doc.Objects.Delete(b, True)
    c = add_box(doc, x0=40)
    agent = _snap(doc)
    ops = [{"op": "delete", "id": c, "change_id": "c3"},
           {"op": "replace", "id": a, "record": base.objects[a].to_dict(), "change_id": "c1"},
           {"op": "restore", "record": base.objects[b].to_dict(), "change_id": "c2"}]
    n_before = len(doc.undo_records)
    res = _apply(doc, ops)
    assert res["ok"] and res["applied"] == 3 and res["undo_serial"] > 0
    assert len(doc.undo_records) == n_before + 1
    assert [e[0] for e in doc.undo_log] == ["begin", "end"]
    assert {k: v.geom_hash for k, v in _snap(doc).objects.items()} == \
        {k: v.geom_hash for k, v in base.objects.items()}
    assert doc.Undo()   # one Ctrl+Z brings the agent's version back
    assert {k: v.geom_hash for k, v in _snap(doc).objects.items()} == \
        {k: v.geom_hash for k, v in agent.objects.items()}


def test_inside_a_command_uses_the_command_undo_record(doc):
    a = add_box(doc)
    base = _snap(doc)
    move(doc, a, dx=5)
    out = {}
    fakerhino.run_command(doc, "ScriptEditor", lambda: out.update(
        _apply(doc, [{"op": "replace", "id": a, "record": base.objects[a].to_dict(), "change_id": "c1"}])))
    assert out["ok"] and out["undo_serial"] == 0
    assert doc.undo_records[-1].description == "Command: ScriptEditor"
    doc.Undo()
    assert doc.Objects.FindId(a).Geometry.GetBoundingBox(True).Min.X == 5.0


def test_failures_are_reported_and_do_not_stop_the_batch(doc):
    a = add_box(doc)
    b = add_box(doc, x0=20)
    base = _snap(doc)
    doc.Objects.Delete(b, True)
    bad = base.objects[a].to_dict()
    bad["payload"] = ""
    ops = [{"op": "replace", "id": a, "record": bad, "change_id": "c1"},
           {"op": "frobnicate", "change_id": "c9"},
           {"op": "restore", "record": base.objects[b].to_dict(), "change_id": "c2"}]
    res = _apply(doc, ops)
    assert not res["ok"] and res["failed"] == 2 and res["applied"] == 1
    assert "no payload" in res["results"][0]["error"]
    assert "unknown op" in res["results"][1]["error"]
    assert doc.Objects.FindId(b) is not None
    assert [e[0] for e in doc.undo_log] == ["begin", "end"]   # record closed despite failures


def test_recorder_suspended_during_apply(doc, clock):
    from rhino.recorder import Recorder
    a = add_box(doc)
    base = _snap(doc)
    r = Recorder(doc, clock=clock)
    r.start()
    move(doc, a, dx=5)
    clock.advance(10)
    _apply(doc, [{"op": "replace", "id": a, "record": base.objects[a].to_dict(), "change_id": "c1"}], r)
    steps = r.steps()
    assert len(steps) == 1 and r.ignored_while_suspended > 0
    r.stop()


def test_block_instance_moved_back_by_transform(doc):
    import Rhino.Geometry as G
    idx = doc.InstanceDefinitions.Add("tree", "", G.Point3d(0, 0, 0),
                                      [G.Brep.CreateFromBox(G.BoundingBox(G.Point3d(-1, -1, 0), G.Point3d(1, 1, 5)))])
    oid = str(doc.Objects.AddInstanceObject(idx, G.Transform.Translation(10, 0, 0), None))
    base = _snap(doc)
    move(doc, oid, dx=3, dy=4)
    res = _apply(doc, [{"op": "replace", "id": oid, "record": base.objects[oid].to_dict(), "change_id": "c1"}])
    assert res["ok"], res
    assert _snap(doc).objects[oid].bbox == base.objects[oid].bbox
    # deleted instance restored with its id
    doc.Objects.Delete(oid, True)
    res = _apply(doc, [{"op": "restore", "record": base.objects[oid].to_dict(), "change_id": "c2"}])
    assert res["ok"] and res["results"][0]["id_preserved"]


def test_extrusion_replace(doc):
    e = add_extrusion(doc, [(0, 0, 0), (12, 0, 0), (12, 8, 0), (0, 8, 0)], 24)
    base = _snap(doc)
    import Rhino.Geometry as G
    import System
    tall = G.Extrusion.Create(G.PolylineCurve([G.Point3d(0, 0, 0), G.Point3d(12, 0, 0), G.Point3d(12, 8, 0),
                                               G.Point3d(0, 8, 0), G.Point3d(0, 0, 0)]), 40, True)
    assert doc.Objects.Replace(System.Guid(e), tall, False)
    res = _apply(doc, [{"op": "replace", "id": e, "record": base.objects[e].to_dict(), "change_id": "c1"}])
    assert res["ok"]
    assert _snap(doc).objects[e].geom_hash == base.objects[e].geom_hash


def test_empty_ops_do_nothing(doc):
    res = _apply(doc, [])
    assert res == {"ok": True, "applied": 0, "failed": 0, "undo_serial": 0, "results": []}
    assert doc.undo_log == []


def test_block_instance_transform_fallback_when_replace_refuses(doc, monkeypatch):
    import Rhino.Geometry as G
    idx = doc.InstanceDefinitions.Add("tree", "", G.Point3d(0, 0, 0),
                                      [G.Brep.CreateFromBox(G.BoundingBox(G.Point3d(-1, -1, 0), G.Point3d(1, 1, 5)))])
    oid = str(doc.Objects.AddInstanceObject(idx, G.Transform.Translation(10, 0, 0), None))
    base = _snap(doc)
    move(doc, oid, dx=3, dy=4)
    real_replace = type(doc.Objects).Replace

    def no_instances(self, ref, geometry, ignoreModes=None):
        if isinstance(geometry, G.InstanceReferenceGeometry):
            return False
        return real_replace(self, ref, geometry, ignoreModes)
    monkeypatch.setattr(type(doc.Objects), "Replace", no_instances)
    res = _apply(doc, [{"op": "replace", "id": oid, "record": base.objects[oid].to_dict(), "change_id": "c1"}])
    assert res["ok"] and res["results"][0]["id_preserved"], res
    assert _snap(doc).objects[oid].bbox == base.objects[oid].bbox
