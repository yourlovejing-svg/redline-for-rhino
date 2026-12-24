"""Populate a RhinoCommon-style document straight from scenarios/spec.py (no rhino3dm needed).

Same objects, GUIDs, layers, names and colors as scenarios/<s>/before.3dm. Used by the fakerhino e2e when rhino3dm >= 9
is unavailable (e.g. under CPython 3.9, the Rhino 8 runtime); e2e/test_e2e_fakerhino.py checks that both loaders
produce identical snapshots when rhino3dm is present.
"""
from __future__ import annotations

from scenarios import spec as S


def make_geometry(G, g):
    t = g["type"]
    if t == "extrusion":
        pl = G.Polyline()
        for p in g["footprint"]:
            pl.Add(G.Point3d(p[0], p[1], g["z0"]))
        pl.Add(pl[0])
        return G.Extrusion.Create(G.PolylineCurve(pl), g["height"], True)
    if t == "cylinder":
        c = g["center"]
        return G.Extrusion.CreateCylinderExtrusion(
            G.Cylinder(G.Circle(G.Point3d(c[0], c[1], c[2]), g["radius"]), g["height"]), True, True)
    if t == "box_brep":
        return G.Brep.CreateFromBox(G.BoundingBox(G.Point3d(*g["min"]), G.Point3d(*g["max"])))
    if t == "polyline":
        pl = G.Polyline()
        for p in g["points"]:
            pl.Add(G.Point3d(p[0], p[1], p[2]))
        return G.PolylineCurve(pl)
    if t == "mesh":
        m = G.Mesh()
        for v in g["vertices"]:
            m.Vertices.Add(v[0], v[1], v[2])
        for f in g["faces"]:
            m.Faces.AddFace(f[0], f[1], f[2], f[3])
        return m
    if t == "text":
        o = g["origin"]
        plane = G.Plane(G.Point3d(o[0], o[1], o[2]), G.Vector3d(1, 0, 0), G.Vector3d(0, 1, 0))
        te = G.TextEntity.Create(g["text"], plane, None, False, 0.0, 0.0)
        te.TextHeight = g["height"]
        return te
    raise ValueError(t)


def load_spec(scenario, Rhino, System, doc):
    G = Rhino.Geometry
    D = Rhino.DocObjects
    doc.ModelAbsoluteTolerance = S.TOLERANCE
    doc.ModelUnitSystem = getattr(Rhino.UnitSystem, S.UNITS)
    for path, rgb in S.LAYERS:
        parts = path.split("::")
        lay = D.Layer()
        lay.Name = parts[-1]
        lay.Color = System.Drawing.Color.FromArgb(255, rgb[0], rgb[1], rgb[2])
        if len(parts) > 1:
            lay.ParentLayerId = doc.Layers[doc.Layers.FindByFullPath("::".join(parts[:-1]), -1)].Id
        doc.Layers.Add(lay)
    st = S.SpecState(scenario)
    for o in st.list():
        a = D.ObjectAttributes()
        a.LayerIndex = doc.Layers.FindByFullPath(o["layer"], -1)
        a.Name = o["name"]
        a.ObjectId = System.Guid(o["id"])
        if o.get("color"):
            c = o["color"]
            a.ObjectColor = System.Drawing.Color.FromArgb(255, c[0], c[1], c[2])
            a.ColorSource = D.ObjectColorSource.ColorFromObject
        gid = doc.Objects.Add(make_geometry(G, o["geom"]), a)
        if str(gid).lower() != o["id"]:
            raise RuntimeError("GUID not preserved for " + o["key"])
    return st
