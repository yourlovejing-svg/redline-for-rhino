"""Load a scenario .3dm (via rhino3dm) into a RhinoCommon-style document — used with fakerhino in e2e.

Written against the RhinoCommon API (Rhino.Geometry / Rhino.DocObjects / System), so the same function works on
the fake document. GUIDs, layer full paths, names, object colors, units and tolerance are preserved.
Geometry is converted to the equivalent RhinoCommon constructs the scenarios use:
  rhino3dm Extrusion (polygon profile)  -> Extrusion.Create(PolylineCurve, height, cap=True)
  rhino3dm Extrusion (circle profile)   -> Extrusion.CreateCylinderExtrusion(Cylinder(Circle(c, r), h), True, True)
  Brep (box)                            -> Brep.CreateFromBox(BoundingBox)
  PolylineCurve                          -> PolylineCurve(Polyline)
  Mesh                                   -> Mesh (vertices + faces)
  TextEntity                             -> TextEntity.Create(text, plane, None, False, 0, 0) + TextHeight
"""
from __future__ import annotations

import rhino3dm as r3

from scenarios.build3dm import r3_bbox, r3_object_id


def _pt(G, p):
    return G.Point3d(p.X, p.Y, p.Z)


def convert_geometry(G, g):
    t = type(g).__name__
    if t == "Extrusion":
        prof = g.Profile3d(0, 0.0).ToNurbsCurve()
        height = g.PathEnd.Z - g.PathStart.Z
        if prof.Degree == 1:
            pl = G.Polyline()
            for i in range(len(prof.Points)):
                pl.Add(_pt(G, prof.Points[i].Location))
            ext = G.Extrusion.Create(G.PolylineCurve(pl), height, True)
        else:  # circle profile (bollards, trees)
            bb = r3_bbox(prof)
            c = G.Point3d((bb.Min.X + bb.Max.X) / 2, (bb.Min.Y + bb.Max.Y) / 2, bb.Min.Z)
            r = (bb.Max.X - bb.Min.X) / 2
            ext = G.Extrusion.CreateCylinderExtrusion(G.Cylinder(G.Circle(c, r), height), True, True)
        if ext is None:
            raise RuntimeError("extrusion conversion failed")
        return ext
    if t == "Brep":
        bb = r3_bbox(g)
        return G.Brep.CreateFromBox(G.BoundingBox(_pt(G, bb.Min), _pt(G, bb.Max)))
    if t == "PolylineCurve":
        pl = G.Polyline()
        for i in range(g.PointCount):
            pl.Add(_pt(G, g.Point(i)))
        return G.PolylineCurve(pl)
    if t == "Mesh":
        m = G.Mesh()
        for i in range(len(g.Vertices)):
            v = g.Vertices[i]
            m.Vertices.Add(v.X, v.Y, v.Z)
        for i in range(len(g.Faces)):
            f = tuple(g.Faces[i])
            m.Faces.AddFace(f[0], f[1], f[2], f[3])
        return m
    if t == "Point":
        return G.Point(_pt(G, g.Location))
    if t == "TextEntity":
        p = g.Plane
        plane = G.Plane(_pt(G, p.Origin), G.Vector3d(p.XAxis.X, p.XAxis.Y, p.XAxis.Z),
                        G.Vector3d(p.YAxis.X, p.YAxis.Y, p.YAxis.Z))
        te = G.TextEntity.Create(g.PlainText, plane, None, False, 0.0, 0.0)
        te.TextHeight = g.TextHeight
        return te
    raise ValueError("unsupported geometry in scenario: " + t)


def load_3dm(path, Rhino, System, doc):
    """Populate an (empty) RhinoDoc-like `doc` from `path`. Returns {guid_str: layer_path}."""
    G = Rhino.Geometry
    D = Rhino.DocObjects
    f = r3.File3dm.Read(path)
    if f is None:
        raise IOError(path)
    doc.ModelAbsoluteTolerance = f.Settings.ModelAbsoluteTolerance
    unit_name = str(f.Settings.ModelUnitSystem).split(".")[-1]
    doc.ModelUnitSystem = getattr(Rhino.UnitSystem, unit_name)
    paths = {}
    for i in range(len(f.Layers)):
        lay = f.Layers[i]
        paths[i] = lay.FullPath
        parts = lay.FullPath.split("::")
        parent = Rhino.DocObjects.Layer()
        parent_id = None
        for depth in range(1, len(parts) + 1):
            sub = "::".join(parts[:depth])
            idx = doc.Layers.FindByFullPath(sub, -1)
            if idx < 0:
                nl = D.Layer()
                nl.Name = parts[depth - 1]
                if parent_id is not None:
                    nl.ParentLayerId = parent_id
                if depth == len(parts):
                    c = lay.Color
                    nl.Color = System.Drawing.Color.FromArgb(c[3], c[0], c[1], c[2])
                idx = doc.Layers.Add(nl)
            parent_id = doc.Layers[idx].Id
        del parent
    out = {}
    for o in f.Objects:
        a = o.Attributes
        attrs = D.ObjectAttributes()
        attrs.LayerIndex = doc.Layers.FindByFullPath(paths[a.LayerIndex], -1)
        attrs.Name = a.Name or ""
        attrs.ObjectId = System.Guid(str(r3_object_id(a)))
        if str(a.ColorSource).endswith("ColorFromObject"):
            c = a.ObjectColor
            attrs.ObjectColor = System.Drawing.Color.FromArgb(c[3], c[0], c[1], c[2])
            attrs.ColorSource = D.ObjectColorSource.ColorFromObject
        from e2e.snapshot3dm import _user_strings
        for k, v in _user_strings(a).items():
            attrs.SetUserString(k, v)
        gid = doc.Objects.Add(convert_geometry(G, o.Geometry), attrs)
        if str(gid).lower() != str(r3_object_id(a)).lower():
            raise RuntimeError("GUID not preserved for %s: %s" % (a.Name, gid))
        out[str(gid).lower()] = paths[a.LayerIndex]
    return out
