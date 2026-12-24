"""snapshot_doc / record_from_rhino_object / decode_record against the fake RhinoCommon."""
from __future__ import annotations

import json

from .conftest import add_box, add_extrusion, move


def _adapter():
    from rhino import adapter
    return adapter


def test_snapshot_basic_fields(doc):
    import Rhino.DocObjects as D
    import System
    A = _adapter()

    def red(a):
        a.ColorSource = D.ObjectColorSource.ColorFromObject
        a.ObjectColor = System.Drawing.Color.FromArgb(255, 220, 68, 68)
        a.SetUserString("program", "retail")

    oid = add_box(doc, name="Tower A", layer="Massing::Towers", attrs_fn=red)
    snap = A.snapshot_doc(doc)
    assert snap.doc_name == "block7.3dm"          # doc.Name, never doc.Path
    assert snap.units == "Meters"
    assert snap.tolerance == 0.001
    rec = snap.objects[oid]
    assert rec.id == oid == oid.lower()
    assert rec.kind == "brep"
    assert rec.layer == "Massing::Towers"
    assert rec.name == "Tower A"
    assert rec.attrs["color"] == [220, 68, 68, 255]
    assert rec.attrs["color_source"] == "ColorFromObject"
    assert rec.attrs["user_strings"] == {"program": "retail"}
    assert rec.attrs["locked"] is False and rec.attrs["visible"] is True
    assert rec.bbox == [[0.0, 0.0, 0.0], [10.0, 10.0, 30.0]]
    assert rec.shape_sig["dims"] == [10.0, 10.0, 30.0]
    assert rec.shape_sig["counts"] == {"faces": 6, "edges": 12, "verts": 8}
    assert abs(rec.shape_sig["volume"] - 3000.0) < 1e-6
    assert rec.preview and len(rec.preview["v"]) == 8 * 3 and len(rec.preview["f"]) == 12 * 3
    p = json.loads(rec.payload)
    assert p["v"] == 1 and p["id"] == oid and p["layer"] == "Massing::Towers"
    assert json.loads(p["geometry"])["archive3dm"]


def test_color_is_none_when_by_layer(doc):
    A = _adapter()
    oid = add_box(doc)
    rec = A.snapshot_doc(doc).objects[oid]
    assert rec.attrs["color"] is None and rec.attrs["color_source"] == "ColorFromLayer"


def test_hidden_and_locked_objects_are_included(doc):
    import Rhino.DocObjects as D
    A = _adapter()
    h = add_box(doc, attrs_fn=lambda a: setattr(a, "Mode", D.ObjectMode.Hidden))
    lk = add_box(doc, x0=50, attrs_fn=lambda a: setattr(a, "Mode", D.ObjectMode.Locked))
    snap = A.snapshot_doc(doc)
    assert snap.objects[h].attrs["visible"] is False
    assert snap.objects[lk].attrs["locked"] is True


def test_deleted_objects_excluded(doc):
    A = _adapter()
    a = add_box(doc)
    b = add_box(doc, x0=20)
    doc.Objects.Delete(b, True)
    snap = A.snapshot_doc(doc)
    assert set(snap.objects) == {a}


def test_geom_hash_stable_and_sensitive(doc):
    A = _adapter()
    oid = add_box(doc)
    h1 = A.snapshot_doc(doc).objects[oid].geom_hash
    h2 = A.snapshot_doc(doc).objects[oid].geom_hash
    assert h1 == h2
    move(doc, oid, dx=1e-7)            # far below tolerance/1000 quantum -> same hash
    assert A.snapshot_doc(doc).objects[oid].geom_hash == h1
    move(doc, oid, dx=0.5)
    rec = A.snapshot_doc(doc).objects[oid]
    assert rec.geom_hash != h1
    assert rec.shape_sig["dims"] == [10.0, 10.0, 30.0]   # translation-invariant


def test_geom_hash_survives_payload_round_trip(doc):
    A = _adapter()
    oid = add_extrusion(doc, [(0, 0, 0), (12, 0, 0), (12, 8, 0), (0, 8, 0)], 24, name="E")
    rec = A.snapshot_doc(doc).objects[oid]
    geom, attrs = A.decode_record(rec)
    assert A.geom_hash_of(geom, rec.kind, 0.001) == rec.geom_hash
    assert str(attrs.ObjectId) == oid
    assert attrs.Name == "E"


def test_attr_hash_changes_on_rename_only(doc):
    A = _adapter()
    oid = add_box(doc, name="A")
    r1 = A.snapshot_doc(doc).objects[oid]
    obj = doc.Objects.FindId(oid)
    at = obj.Attributes.Duplicate()
    at.Name = "B"
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    r2 = A.snapshot_doc(doc).objects[oid]
    assert r1.geom_hash == r2.geom_hash and r1.attr_hash != r2.attr_hash


def test_kinds_and_previews(doc):
    import Rhino.Geometry as G
    A = _adapter()
    P = G.Point3d
    ids = {
        "curve": doc.Objects.Add(G.PolylineCurve([P(0, 0, 0), P(5, 0, 0), P(5, 5, 0)]), None),
        "mesh": doc.Objects.Add(G.Mesh.CreateFromBox(G.BoundingBox(P(0, 0, 0), P(1, 1, 1)), 1, 1, 1), None),
        "point": doc.Objects.Add(G.Point(P(1, 2, 3)), None),
        "pointcloud": doc.Objects.Add(G.PointCloud([P(0, 0, 0), P(1, 1, 1)]), None),
        "text": doc.Objects.Add(G.TextEntity.Create("Plaza", G.Plane.WorldXY, None, False, 0, 0), None),
        "hatch": doc.Objects.Add(G.Hatch.Create(G.PolylineCurve([P(0, 0, 0), P(4, 0, 0), P(4, 4, 0), P(0, 0, 0)]),
                                                1, 0.0, 1.0, 0.001)[0], None),
        "subd": doc.Objects.Add(G.SubD.CreateFromMesh(G.Mesh.CreateFromBox(G.BoundingBox(P(0, 0, 0), P(2, 2, 2)),
                                                                            1, 1, 1)), None),
        "extrusion": doc.Objects.Add(G.Extrusion.Create(G.PolylineCurve([P(0, 0, 0), P(3, 0, 0), P(3, 3, 0),
                                                                          P(0, 0, 0)]), 9, True), None),
    }
    snap = A.snapshot_doc(doc)
    for kind, oid in ids.items():
        rec = snap.objects[str(oid)]
        assert rec.kind == kind, kind
        assert rec.geom_hash and rec.attr_hash and rec.payload, kind
        assert rec.preview is not None and rec.preview["v"], kind
    assert snap.objects[str(ids["curve"])].preview["l"] == [[0, 1, 2]]
    assert snap.objects[str(ids["curve"])].shape_sig["length"] == 10.0
    assert snap.objects[str(ids["extrusion"])].shape_sig["length"] == 9.0
    assert A.LAST_SNAPSHOT_STATS["errors"] == []


def test_instance_reference_record_and_decode(doc):
    import Rhino.Geometry as G
    A = _adapter()
    idx = doc.InstanceDefinitions.Add("tree", "", G.Point3d(0, 0, 0),
                                      [G.Brep.CreateFromBox(G.BoundingBox(G.Point3d(-1, -1, 0), G.Point3d(1, 1, 6)))])
    oid = str(doc.Objects.AddInstanceObject(idx, G.Transform.Translation(10, 0, 0), None))
    rec = A.snapshot_doc(doc).objects[oid]
    assert rec.kind == "instance"
    assert rec.bbox == [[9.0, -1.0, 0.0], [11.0, 1.0, 6.0]]
    geom, _ = A.decode_record(rec)
    assert str(geom.ParentIdefId) == str(doc.InstanceDefinitions[idx].Id)


def test_reuse_skips_reserialisation(doc):
    A = _adapter()
    a = add_box(doc)
    b = add_box(doc, x0=30)
    s1 = A.snapshot_doc(doc)
    move(doc, b, dx=1)
    s2 = A.snapshot_doc(doc, reuse=s1)
    assert s2.objects[a].payload is s1.objects[a].payload     # unchanged: recycled
    assert s2.objects[b].payload != s1.objects[b].payload     # changed: rebuilt
    assert A.LAST_SNAPSHOT_STATS["reused"] == 1


def test_decode_record_recreates_deleted_layer(doc):
    A = _adapter()
    oid = add_box(doc, layer="Context::Trees")
    rec = A.snapshot_doc(doc).objects[oid]
    doc.Objects.Delete(oid, True)
    assert doc.Layers.Delete(doc.Layers.FindByFullPath("Context::Trees", -1), True)
    assert doc.Layers.FindByFullPath("Context::Trees", -1) == -1
    geom, attrs = A.decode_record(rec, doc)
    assert doc.Layers[attrs.LayerIndex].FullPath == "Context::Trees"


def test_decode_falls_back_to_normalized_attrs(doc):
    import Rhino.DocObjects as D
    import System
    A = _adapter()

    def style(a):
        a.ColorSource = D.ObjectColorSource.ColorFromObject
        a.ObjectColor = System.Drawing.Color.FromArgb(255, 1, 2, 3)
        a.Mode = D.ObjectMode.Locked
        a.SetUserString("k", "v")
    oid = add_box(doc, name="N", attrs_fn=style)
    rec = A.snapshot_doc(doc).objects[oid].to_dict()
    p = json.loads(rec["payload"])
    p["attributes"] = "{not json"     # e.g. a Rhino build whose FromJSON can't read attributes
    rec["payload"] = json.dumps(p)
    geom, attrs = A.decode_record(rec, doc)
    assert attrs.Name == "N"
    assert str(attrs.ColorSource) == "ColorFromObject" and attrs.ObjectColor.B == 3
    assert str(attrs.Mode) == "Locked"
    assert attrs.GetUserString("k") == "v"
    assert str(attrs.ObjectId) == oid
    assert doc.Layers[attrs.LayerIndex].FullPath == "Massing::Towers"


def test_one_bad_object_does_not_kill_snapshot(doc, monkeypatch):
    A = _adapter()
    a = add_box(doc)
    b = add_box(doc, x0=40)
    real = A.geom_hash_of

    def flaky(geom, kind, tol):
        if geom.GetBoundingBox(True).Min.X == 40:
            raise RuntimeError("corrupt brep")
        return real(geom, kind, tol)
    monkeypatch.setattr(A, "geom_hash_of", flaky)
    snap = A.snapshot_doc(doc)
    assert set(snap.objects) == {a}
    assert A.LAST_SNAPSHOT_STATS["errors"][0][0] == b


def test_serialization_options_disable_meshes(fake):
    A = _adapter()
    opts = A._serialization_options()
    assert opts.WriteRenderMeshes is False and opts.WriteAnalysisMeshes is False


def test_geometry_cache_by_runtime_serial(doc):
    A = _adapter()
    a = add_box(doc, name="A")
    b = add_box(doc, x0=30)
    cache = A.GeometryCache()
    s1 = A.snapshot_doc(doc, cache=cache)
    assert (cache.hits, cache.misses) == (0, 2)
    # attribute edit keeps the RhinoObject (same serial): geometry reused, attributes re-read
    obj = doc.Objects.FindId(a)
    at = obj.Attributes.Duplicate()
    at.Name = "A2"
    doc.Objects.ModifyAttributes(obj.Id, at, True)
    move(doc, b, dx=1)          # Replace -> new RhinoObject -> cache miss
    s2 = A.snapshot_doc(doc, cache=cache)
    assert (cache.hits, cache.misses) == (1, 3)
    assert s2.objects[a].geom_hash == s1.objects[a].geom_hash and s2.objects[a].name == "A2"
    geom, attrs = A.decode_record(s2.objects[a])
    assert attrs.Name == "A2"                     # payload carries the new attributes
    assert s2.objects[b].geom_hash != s1.objects[b].geom_hash
    assert len(cache.by_serial) == 2              # pruned to live objects
    # cached and uncached snapshots agree exactly
    s3 = A.snapshot_doc(doc)
    for oid in s3.objects:
        r2, r3 = s2.objects[oid], s3.objects[oid]
        assert (r2.geom_hash, r2.attr_hash, r2.bbox, r2.shape_sig, r2.preview) == \
            (r3.geom_hash, r3.attr_hash, r3.bbox, r3.shape_sig, r3.preview)
