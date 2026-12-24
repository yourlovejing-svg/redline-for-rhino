"""Independent adapter: rhino3dm File3dm -> core Snapshot.

Written *without* looking at rhino/adapter.py, on purpose: the diff engine must not depend on
one particular adapter's encoding. If core.compute_review gives the same answers on snapshots produced
by this adapter and by the RhinoCommon adapter (via fakerhino), the engine's matching logic is really
working on the contract fields, not on adapter quirks.

Encoding choices (all derived from the rhino3dm object, never from scenarios/spec.py):
* key points: extrusion -> bottom + top profile control points; curve -> NURBS control points (+weights);
  mesh -> vertices (+ faces in topology); brep -> vertex locations; text -> plane origin/axes + text.
* geom_hash = sha1(kind, topology, key points rounded to the model tolerance).
* shape_sig = {"kind", "counts", "dims": sorted bbox extents rounded to tol} (translation-invariant).
* preview = {"v": key points flattened, "f": []} (point order is stable across transforms, which lets the
  engine detect rigid motions such as rotations).
"""
from __future__ import annotations

import hashlib
import json
import math

import rhino3dm as r3

from core.model import ObjectRecord, Snapshot, Step, compute_attr_hash
from scenarios.build3dm import r3_bbox, r3_object_id


def _q(x, tol):
    # quantize to the tolerance grid; +0.0 normalizes -0.0
    return int(math.floor(x / tol + 0.5)) + 0


def _pts_of_nurbs(c):
    pts = c.Points
    return [(pts[i].Location.X, pts[i].Location.Y, pts[i].Location.Z, pts[i].Weight) for i in range(len(pts))]


def _keypoints(g):
    """(kind, topology dict, [(x,y,z), ...], extra hashable list)."""
    t = type(g).__name__
    if t == "Extrusion":
        bottom = _pts_of_nurbs(g.Profile3d(0, 0.0).ToNurbsCurve())
        top = _pts_of_nurbs(g.Profile3d(0, 1.0).ToNurbsCurve())
        pts = [p[:3] for p in bottom + top]
        extra = [round(p[3], 9) for p in bottom] + [g.IsCappedAtBottom, g.IsCappedAtTop, g.ProfileCount]
        return "extrusion", {"profile_cvs": len(bottom), "profiles": g.ProfileCount}, pts, extra
    if t in ("PolylineCurve", "LineCurve", "NurbsCurve", "ArcCurve", "PolyCurve"):
        nc = g.ToNurbsCurve()
        cvs = _pts_of_nurbs(nc)
        return "curve", {"cvs": len(cvs), "degree": nc.Degree}, [p[:3] for p in cvs], \
            [round(p[3], 9) for p in cvs] + [g.IsClosed]
    if t == "Mesh":
        n = len(g.Vertices)
        pts = [(g.Vertices[i].X, g.Vertices[i].Y, g.Vertices[i].Z) for i in range(n)]
        faces = [tuple(g.Faces[i]) for i in range(len(g.Faces))]
        return "mesh", {"verts": n, "faces": len(faces)}, pts, faces
    if t == "Brep":
        pts = [(v.Location.X, v.Location.Y, v.Location.Z) for v in g.Vertices]
        return "brep", {"verts": len(pts), "faces": len(g.Faces), "edges": len(g.Edges)}, pts, []
    if t == "Point":
        p = g.Location
        return "point", {}, [(p.X, p.Y, p.Z)], []
    if t == "TextEntity":
        p = g.Plane
        pts = [(p.Origin.X, p.Origin.Y, p.Origin.Z),
               (p.Origin.X + p.XAxis.X, p.Origin.Y + p.XAxis.Y, p.Origin.Z + p.XAxis.Z)]
        return "text", {"chars": len(g.PlainText)}, pts, [g.PlainText, round(g.TextHeight, 9)]
    return "other", {}, [], [t]


def _preview(kind, pts, extra):
    """Light preview mesh {"v": flat xyz, "f": flat triangle indices}. Vertex order = key-point order, so
    the engine's vertex-correspondence checks (translation / plan rotation) work on it."""
    v = [c for p in pts for c in p]
    f = []
    if kind == "extrusion" and len(pts) >= 6:
        n = len(pts) // 2          # bottom ring then top ring (closed: last cv == first cv)
        ring = n - 1 if pts[0] == pts[n - 1] or _same(pts[0], pts[n - 1]) else n
        for i in range(ring):
            j = (i + 1) % ring
            f += [i, j, n + j, i, n + j, n + i]
        for i in range(1, ring - 1):  # caps: triangle fans (footprints here are convex)
            f += [0, i + 1, i, n, n + i, n + i + 1]
    elif kind == "mesh":
        for fc in extra:
            a, b, c, d = fc[0], fc[1], fc[2], fc[3]
            f += [a, b, c] + ([a, c, d] if d != c else [])
    elif kind == "brep" and len(pts) == 8:
        xs = sorted(set(round(p[0], 9) for p in pts)); ys = sorted(set(round(p[1], 9) for p in pts))
        zs = sorted(set(round(p[2], 9) for p in pts))
        if len(xs) == 2 and len(ys) == 2 and len(zs) == 2:  # axis-aligned box: rebuild a clean box mesh
            v = [c for z in zs for y in ys for x in xs for c in (x, y, z)]
            quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
            for a, b, c, d in quads:
                f += [a, b, c, a, c, d]
    return {"v": v, "f": f}


def _user_strings(a):
    """rhino3dm returns user strings as a dict in some builds and as a list of (key, value) pairs in others."""
    if not hasattr(a, "GetUserStrings"):
        return {}
    raw = a.GetUserStrings() or {}
    items = raw.items() if hasattr(raw, "items") else raw
    out = {}
    for kv in items:
        k, v = kv[0], kv[1]
        out[str(k)] = str(v)
    return out


def _same(p, q):
    return all(abs(a - b) < 1e-9 for a, b in zip(p, q))


def _color(attrs):
    c = attrs.ObjectColor  # rhino3dm returns (r, g, b, a)
    return [int(c[0]), int(c[1]), int(c[2]), int(c[3])]


def record_from_file3dm_object(obj, layer_path, tol, preview=True):
    g = obj.Geometry
    a = obj.Attributes
    kind, topo, pts, extra = _keypoints(g)
    bb = r3_bbox(g) if hasattr(g, "GetBoundingBox") else None
    bbox = [[bb.Min.X, bb.Min.Y, bb.Min.Z], [bb.Max.X, bb.Max.Y, bb.Max.Z]] if bb is not None else None
    qpts = [[_q(c, tol) for c in p] for p in pts]
    geom_blob = json.dumps({"kind": kind, "topo": topo, "pts": qpts, "extra": extra}, sort_keys=True, default=str)
    geom_hash = hashlib.sha1(geom_blob.encode("utf-8")).hexdigest()
    from_object = str(a.ColorSource).endswith("ColorFromObject")
    attrs = {
        "color": _color(a) if from_object else None,
        "color_source": "object" if from_object else "layer",
        "material_index": int(a.MaterialIndex),
        "visible": bool(a.Visible),
        "locked": str(a.Mode).endswith("Locked"),
        "user_strings": _user_strings(a),
    }
    name = a.Name or ""
    dims = sorted(_q(bbox[1][i] - bbox[0][i], tol) * tol for i in range(3)) if bbox else []
    rec = ObjectRecord(
        id=str(r3_object_id(a)).lower(),
        kind=kind,
        layer=layer_path,
        name=name,
        attrs=attrs,
        bbox=bbox,
        geom_hash=geom_hash,
        attr_hash=compute_attr_hash(layer_path, name, attrs),
        shape_sig={"kind": kind, "counts": topo, "dims": dims},
        payload="",  # not restorable: this adapter is read-only (used for diff-engine cross-checks)
        preview=_preview(kind, pts, extra) if preview else None,
    )
    return rec


def snapshot_3dm(path, preview=True):
    f = r3.File3dm.Read(path)
    if f is None:
        raise IOError(path)
    tol = f.Settings.ModelAbsoluteTolerance or 0.001
    layers = dict((i, f.Layers[i].FullPath) for i in range(len(f.Layers)))
    objs = {}
    for o in f.Objects:
        rec = record_from_file3dm_object(o, layers.get(o.Attributes.LayerIndex, ""), tol, preview)
        objs[rec.id] = rec
    units = str(f.Settings.ModelUnitSystem).split(".")[-1]
    return Snapshot(taken_at="", doc_name=path, units=units, tolerance=tol, objects=objs)


def steps_from_session(session):
    """Build core Steps from scenarios/<name>/session.json using the ids written into the .3dm files
    (baseline_ids + added_ids_in_after_3dm). Equivalent of what the recorder captures live."""
    ids = dict(session["baseline_ids"])
    ids.update(session["added_ids_in_after_3dm"])
    steps = []
    for i, st in enumerate(session["steps"]):
        touched = []
        for op in st["ops"]:
            if op["op"] == "add":
                touched.append(ids[op["spec"]["key"]])
            elif op["op"] == "rebake":
                touched.append(ids[op["key"]])
                touched.append(ids[op["new_key"]])
            else:
                touched.append(ids[op["key"]])
        steps.append(Step(step_id="s%d" % (i + 1), label=st["label"], touched=touched, source="command"))
    return steps
