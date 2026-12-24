"""rhino3dm backend: realize scenario specs as .3dm files (Rhino 8 format).

before.3dm = baseline; after.3dm = baseline with the scenario's agent session applied at spec level.
Object GUIDs are deterministic (see spec.baseline_id / spec.new_object_id) so before/after share ids
exactly like a live Rhino document would (Move/Rotate/Replace keep ids; Delete+Add creates new ones).

Requires: pip install rhino3dm  (tested with 9.2.0). Not imported by the plug-in itself.
"""
from __future__ import annotations

import uuid

import rhino3dm as r3

try:  # package or script use
    from . import spec as S
except ImportError:  # pragma: no cover
    import spec as S  # type: ignore


def r3_bbox(g):
    """GetBoundingBox across rhino3dm versions (9.x: accurate flag; 8.x: no argument)."""
    try:
        return g.GetBoundingBox(True)
    except TypeError:
        return g.GetBoundingBox()


def r3_object_id(attrs):
    """ObjectAttributes id across rhino3dm versions (9.x: ObjectId; 8.x: Id)."""
    return getattr(attrs, "ObjectId", None) or attrs.Id


def r3_set_object_id(attrs, value):
    if hasattr(attrs, "ObjectId"):
        attrs.ObjectId = value
    else:
        attrs.Id = value


def _layer_table(f):
    """Create the scenario layers; return {full_path: index}."""
    idx = {}
    ids = {}
    for path, rgb in S.LAYERS:
        parts = path.split("::")
        lay = r3.Layer()
        lay.Name = parts[-1]
        lay.Color = (rgb[0], rgb[1], rgb[2], 255)
        if len(parts) > 1:
            lay.ParentLayerId = ids["::".join(parts[:-1])]
        f.Layers.Add(lay)
        i = len(f.Layers) - 1
        ids[path] = f.Layers[i].Id
        idx[path] = i
    return idx


def make_geometry(geom):
    t = geom["type"]
    if t == "extrusion":
        z = geom["z0"]
        pts = [r3.Point3d(p[0], p[1], z) for p in geom["footprint"]]
        pts.append(pts[0])
        crv = r3.PolylineCurve(pts)
        ext = r3.Extrusion.Create(crv, geom["height"], True)
        if ext is None:
            raise RuntimeError("Extrusion.Create failed")
        return ext
    if t == "box_brep":
        bb = r3.BoundingBox(r3.Point3d(*geom["min"]), r3.Point3d(*geom["max"]))
        return r3.Brep.CreateFromBox(bb)
    if t == "cylinder":
        c = geom["center"]
        circle = r3.Circle(r3.Point3d(c[0], c[1], c[2]), geom["radius"])
        cyl = r3.Cylinder(circle, geom["height"])
        return r3.Extrusion.CreateCylinderExtrusion(cyl, True, True)
    if t == "polyline":
        return r3.PolylineCurve([r3.Point3d(*p) for p in geom["points"]])
    if t == "mesh":
        m = r3.Mesh()
        for v in geom["vertices"]:
            m.Vertices.Add(v[0], v[1], v[2])
        for fc in geom["faces"]:
            m.Faces.AddFace(*fc)
        m.Normals.ComputeNormals()
        return m
    raise ValueError(t)


def _attrs(o, layer_idx):
    a = r3.ObjectAttributes()
    a.LayerIndex = layer_idx[o["layer"]]
    a.Name = o["name"]
    r3_set_object_id(a, uuid.UUID(o["id"]))
    if o.get("color"):
        c = o["color"]
        a.ObjectColor = (c[0], c[1], c[2], 255)
        a.ColorSource = r3.ObjectColorSource.ColorFromObject
    return a


def write_file(objs, path, notes=None):
    f = r3.File3dm()
    f.Settings.ModelUnitSystem = r3.UnitSystem.Meters
    f.Settings.ModelAbsoluteTolerance = S.TOLERANCE
    f.Settings.ModelAngleToleranceDegrees = 1.0
    if notes:
        f.Notes.Notes = notes
        f.Notes.IsVisible = True
    layer_idx = _layer_table(f)
    for o in objs:
        g = o["geom"]
        a = _attrs(o, layer_idx)
        if g["type"] == "text":
            plane = r3.Plane(r3.Point3d(*g["origin"]), r3.Vector3d(0, 0, 1))
            oid = f.Objects.AddText(g["text"], plane, g["height"], "Arial", False, False,
                                    r3.TextJustification.BottomLeft, a)
        else:
            oid = f.Objects.Add(make_geometry(g), a)
        if str(oid).lower() != o["id"]:
            raise RuntimeError("id not preserved for %s: %s != %s" % (o["key"], oid, o["id"]))
    if not f.Write(path, 8):
        raise IOError("could not write " + path)
    return path


def read_objects(path):
    """Read a .3dm into a list of (File3dmObject, layer_full_path) - helper for tests."""
    f = r3.File3dm.Read(path)
    if f is None:
        raise IOError(path)
    layers = {i: f.Layers[i].FullPath for i in range(len(f.Layers))}
    return f, [(o, layers.get(o.Attributes.LayerIndex, "")) for o in f.Objects]
