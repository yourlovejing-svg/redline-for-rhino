"""RhinoCommon <-> core data model.

* ``snapshot_doc(doc)``                -> core.model.Snapshot of every active model object
* ``record_from_rhino_object(obj, tol)`` -> core.model.ObjectRecord
* ``decode_record(record, doc=None)``  -> (GeometryBase, ObjectAttributes) rebuilt from record.payload

Payload format (opaque to core; version 1):
    {"v": 1, "kind": "...", "id": "<guid>", "layer": "A::B",
     "geometry":   geometry.ToJSON(opts),     # RhinoCommon CommonObject.ToJSON (Rhino 7+), i.e.
     "attributes": attributes.ToJSON(opts)}   # '{"version":10000,"archive3dm":N,"opennurbs":N,"data":"<base64 3dm chunk>"}'
decoded with ``Rhino.Runtime.CommonObject.FromJSON(str)`` (Rhino 7.5+). The JSON envelope is the same
one rhino3dm's ``CommonObject.Encode()/Decode()`` uses, so payloads can also be decoded outside Rhino.
``opts`` = SerializationOptions with WriteRenderMeshes/WriteAnalysisMeshes = False (Rhino 8.4+;
ignored on older builds) so cached display meshes don't bloat payloads.

geom_hash is NOT a hash of that binary (it may embed caches/user data); it is sha1 of a canonical,
quantised *descriptor* built from public geometry members (control points, vertices, counts, planes...),
see ``geometry_descriptor``. Equal hash => same geometry up to the quantum (doc tolerance / 1000).

Python 3.9 compatible; imports RhinoCommon at module level (run inside Rhino or under fakerhino).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import time
from typing import Any, Dict, List, Optional, Tuple

import Rhino  # type: ignore
import Rhino.DocObjects as rd  # type: ignore
import Rhino.FileIO  # type: ignore # noqa: F401  (submodule import: Rhino.FileIO.SerializationOptions)
import Rhino.Geometry as rg  # type: ignore
import Rhino.Runtime  # type: ignore # noqa: F401
import System  # type: ignore
import System.Drawing  # type: ignore # noqa: F401  (System.Drawing.Color)

from core.model import ObjectRecord, Snapshot, canonical_json, compute_attr_hash

PAYLOAD_VERSION = 1
MAX_PREVIEW_VERTICES = 30000      # larger meshes get a bounding-box preview instead
MAX_HASH_POINTS = 200000          # point clouds / meshes beyond this are hashed on a uniform sample
CURVE_PREVIEW_SEGMENTS = 64

# Stats of the last snapshot_doc() call (for the command line / tests).
LAST_SNAPSHOT_STATS: Dict[str, Any] = {}


# ============================================================================== small helpers
def enum_name(value: Any) -> str:
    """'Locked' for ObjectMode.Locked under pythonnet (str() is the member name); robust to 'X.Locked'."""
    s = str(value)
    return s.rsplit(".", 1)[-1]


def guid_str(g: Any) -> str:
    return str(g).strip().strip("{}").lower()


def to_guid(s: Any) -> Any:
    return System.Guid(str(s))


def _quantum(tol: float) -> float:
    try:
        tol = float(tol)
    except (TypeError, ValueError):
        tol = 0.001
    if not (tol > 0 and math.isfinite(tol)):
        tol = 0.001
    return tol * 1e-3


def _qi(v: float, q: float) -> int:
    try:
        return int(round(float(v) / q))
    except (OverflowError, ValueError):
        return 0


def _qp(p: Any, q: float) -> List[int]:
    return [_qi(p.X, q), _qi(p.Y, q), _qi(p.Z, q)]


def _sig(v: float, digits: int = 9) -> float:
    """Round to significant digits (for areas/volumes/weights in hashes)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    if v == 0 or not math.isfinite(v):
        return 0.0 if v == 0 else v
    return float("{:.{}g}".format(v, digits))


def bbox_list(bb: Any) -> Optional[List[List[float]]]:
    if bb is None or not bb.IsValid:
        return None
    return [[float(bb.Min.X), float(bb.Min.Y), float(bb.Min.Z)], [float(bb.Max.X), float(bb.Max.Y), float(bb.Max.Z)]]


def _bbox(geom: Any) -> Any:
    try:
        return geom.GetBoundingBox(True)
    except Exception:
        return None


def _serialization_options() -> Any:
    opts = Rhino.FileIO.SerializationOptions()
    for name in ("WriteRenderMeshes", "WriteAnalysisMeshes"):  # Rhino 8.4+; harmless if missing
        try:
            setattr(opts, name, False)
        except Exception:
            pass
    return opts


def _decimals_for(tol: float) -> int:
    try:
        d = int(math.ceil(-math.log10(float(tol)))) + 1
    except (ValueError, OverflowError):
        d = 4
    return max(2, min(8, d))


# ============================================================================== kinds
def geometry_kind(geom: Any) -> str:
    """Map RhinoCommon geometry to the contract's kind strings (order matters: Extrusion before Brep)."""
    if geom is None:
        return "other"
    checks = (("Extrusion", "extrusion"), ("Brep", "brep"), ("SubD", "subd"), ("Mesh", "mesh"),
              ("Curve", "curve"), ("Point", "point"), ("PointCloud", "pointcloud"), ("TextEntity", "text"),
              ("TextDot", "text"), ("Hatch", "hatch"), ("InstanceReferenceGeometry", "instance"),
              ("AnnotationBase", "annotation"), ("Surface", "brep"))
    for cls_name, kind in checks:
        cls = getattr(rg, cls_name, None)
        if cls is not None and isinstance(geom, cls):
            return kind
    return "other"


# ============================================================================== descriptors (geom_hash)
def _curve_desc(crv: Any, q: float) -> Dict[str, Any]:
    nc = None
    try:
        nc = crv.ToNurbsCurve()
    except Exception:
        nc = None
    if nc is None:
        return {"t": "curve?", "bb": _bb_q(crv, q), "len": _sig(_safe(crv.GetLength, 0.0))}
    cps = []
    for cp in nc.Points:
        loc = cp.Location
        cps.append(_qp(loc, q) + [_sig(cp.Weight)])
    knots = [_qi(k, q) for k in nc.Knots]
    return {"t": "nurbs", "deg": int(nc.Degree), "cp": cps, "kn": knots}


def _bb_q(geom: Any, q: float) -> Optional[List[List[int]]]:
    bb = _bbox(geom)
    if bb is None or not bb.IsValid:
        return None
    return [_qp(bb.Min, q), _qp(bb.Max, q)]


def _safe(fn: Any, default: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except Exception:
        return default


def _float_array_digest(arr: Any, q: float) -> Tuple[int, str]:
    """sha1 of a .NET float[]/double[] (or Python list). Uses the buffer protocol when available."""
    try:
        raw = bytes(memoryview(arr))  # pythonnet: primitive .NET arrays support the buffer protocol
        return len(raw), hashlib.sha1(raw).hexdigest()
    except Exception:
        pass
    vals = list(arr)
    n = len(vals)
    step = max(1, n // MAX_HASH_POINTS) if n > MAX_HASH_POINTS * 3 else 1
    h = hashlib.sha1()
    h.update(json.dumps([_qi(v, q) for v in vals[::step]]).encode("ascii"))
    return n, h.hexdigest()


def _int_array_digest(arr: Any) -> Tuple[int, str]:
    try:
        raw = bytes(memoryview(arr))
        return len(raw), hashlib.sha1(raw).hexdigest()
    except Exception:
        vals = [int(v) for v in arr]
        return len(vals), hashlib.sha1(json.dumps(vals).encode("ascii")).hexdigest()


def _mesh_desc(mesh: Any, q: float) -> Dict[str, Any]:
    nv, vh = _float_array_digest(mesh.Vertices.ToFloatArray(), q)
    nf, fh = _int_array_digest(mesh.Faces.ToIntArray(False))
    return {"t": "mesh", "nv": int(mesh.Vertices.Count), "nf": int(mesh.Faces.Count), "v": vh, "f": fh,
            "vlen": nv, "flen": nf}


def geometry_descriptor(geom: Any, kind: str, tol: float) -> Dict[str, Any]:
    """Canonical, quantised, JSON-able description of the geometry (input of geom_hash)."""
    q = _quantum(tol)
    d: Dict[str, Any] = {"k": kind, "bb": _bb_q(geom, q)}
    if kind == "point":
        d["p"] = _qp(geom.Location, q)
    elif kind == "pointcloud":
        pts = list(geom.GetPoints())
        step = max(1, len(pts) // MAX_HASH_POINTS)
        d["n"] = len(pts)
        d["p"] = hashlib.sha1(json.dumps([_qp(p, q) for p in pts[::step]]).encode("ascii")).hexdigest()
    elif kind == "curve":
        d["c"] = _curve_desc(geom, q)
    elif kind == "brep":
        brep = geom if isinstance(geom, rg.Brep) else _safe(geom.ToBrep, None)
        if brep is not None:
            d["nv"] = int(brep.Vertices.Count)
            d["nf"] = int(brep.Faces.Count)
            d["ne"] = int(brep.Edges.Count)
            d["v"] = [_qp(v.Location, q) for v in brep.Vertices]
            d["el"] = [_qi(e.GetLength(), q) for e in brep.Edges]
            d["area"] = _sig(_safe(brep.GetArea, 0.0))
            d["solid"] = bool(brep.IsSolid)
    elif kind == "extrusion":
        d["s"] = _qp(geom.PathStart, q)
        d["e"] = _qp(geom.PathEnd, q)
        d["prof"] = [_curve_desc(geom.Profile3d(i, 0.0), q) for i in range(int(geom.ProfileCount))]
        d["cap"] = [bool(_safe(lambda: geom.IsCappedAtBottom, False)), bool(_safe(lambda: geom.IsCappedAtTop, False))]
    elif kind == "mesh":
        d["m"] = _mesh_desc(geom, q)
    elif kind == "subd":
        net = rg.Mesh.CreateFromSubDControlNet(geom)
        d["m"] = _mesh_desc(net, q) if net is not None else None
    elif kind in ("text", "annotation"):
        if isinstance(geom, getattr(rg, "TextDot", ())):
            d["txt"] = str(geom.Text)
            d["p"] = _qp(geom.Point, q)
            d["fh"] = int(_safe(lambda: geom.FontHeight, 0))
        else:
            d["txt"] = str(_safe(lambda: geom.PlainText, ""))
            pl = _safe(lambda: geom.Plane, None)
            if pl is not None:
                d["pl"] = [_qp(pl.Origin, q), _qp(pl.XAxis, 1e-9), _qp(pl.YAxis, 1e-9)]
            d["h"] = _sig(_safe(lambda: geom.TextHeight, 0.0))
    elif kind == "hatch":
        d["pat"] = int(geom.PatternIndex)
        d["rot"] = _sig(geom.PatternRotation)
        d["sc"] = _sig(geom.PatternScale)
        d["outer"] = [_curve_desc(c, q) for c in (geom.Get3dCurves(True) or [])]
        d["inner"] = [_curve_desc(c, q) for c in (geom.Get3dCurves(False) or [])]
    elif kind == "instance":
        x = geom.Xform
        d["idef"] = guid_str(geom.ParentIdefId)
        rot = []
        trans = []
        for i in range(4):
            for j in range(4):
                v = getattr(x, "M{}{}".format(i, j))
                if j == 3 and i < 3:
                    trans.append(_qi(v, q))
                else:
                    rot.append(_qi(v, 1e-9))
        d["xr"], d["xt"] = rot, trans
    else:
        # unknown geometry: fall back to its serialized bytes (may include caches -> may over-report)
        try:
            d["json"] = hashlib.sha1(geom.ToJSON(_serialization_options()).encode("utf-8")).hexdigest()
        except Exception:
            d["json"] = None
    return d


def geom_hash_of(geom: Any, kind: str, tol: float) -> str:
    return hashlib.sha1(canonical_json(geometry_descriptor(geom, kind, tol)).encode("utf-8")).hexdigest()


# ============================================================================== shape signature
def shape_signature(geom: Any, kind: str, tol: float, bb: Any = None) -> Dict[str, Any]:
    """Translation-invariant signature (counts, dims, area, volume, length)."""
    bb = bb if bb is not None else _bbox(geom)
    sig: Dict[str, Any] = {"kind": kind}
    if bb is not None and bb.IsValid:
        ext = sorted([bb.Max.X - bb.Min.X, bb.Max.Y - bb.Min.Y, bb.Max.Z - bb.Min.Z])
        sig["dims"] = [round(float(v), 6) for v in ext]
    try:
        if kind == "brep":
            brep = geom if isinstance(geom, rg.Brep) else geom.ToBrep()
            sig["counts"] = {"faces": int(brep.Faces.Count), "edges": int(brep.Edges.Count),
                             "verts": int(brep.Vertices.Count)}
            sig["area"] = round(float(brep.GetArea()), 6)
            if brep.IsSolid:
                sig["volume"] = round(float(brep.GetVolume()), 6)
        elif kind == "extrusion":
            sig["counts"] = {"profiles": int(geom.ProfileCount)}
            sig["length"] = round(float(geom.PathStart.DistanceTo(geom.PathEnd)), 6)
        elif kind in ("mesh", "subd"):
            m = geom if kind == "mesh" else rg.Mesh.CreateFromSubDControlNet(geom)
            sig["counts"] = {"verts": int(m.Vertices.Count), "faces": int(m.Faces.Count)}
        elif kind == "curve":
            sig["length"] = round(float(geom.GetLength()), 6)
            sig["counts"] = {"degree": int(geom.Degree)}
        elif kind == "pointcloud":
            sig["counts"] = {"points": int(geom.Count)}
        elif kind == "hatch":
            sig["counts"] = {"pattern": int(geom.PatternIndex)}
    except Exception:
        pass
    return sig


# ============================================================================== preview meshes
def _mesh_to_preview(mesh: Any, decimals: int) -> Dict[str, Any]:
    v = [round(float(c), decimals) for c in mesh.Vertices.ToFloatArray()]
    f = [int(i) for i in mesh.Faces.ToIntArray(True)]
    return {"v": v, "f": f}


def _box_preview(bb: Any, decimals: int) -> Optional[Dict[str, Any]]:
    if bb is None or not bb.IsValid:
        return None
    c = bb.GetCorners()
    v = [round(float(x), decimals) for p in c for x in (p.X, p.Y, p.Z)]
    f = [0, 1, 2, 0, 2, 3, 4, 6, 5, 4, 7, 6, 0, 5, 1, 0, 4, 5, 1, 6, 2, 1, 5, 6, 2, 7, 3, 2, 6, 7, 3, 4, 0, 3, 7, 4]
    return {"v": v, "f": f, "bbox_only": True}


def _join(meshes: Any) -> Any:
    meshes = [m for m in (meshes or []) if m is not None]
    if not meshes:
        return None
    if len(meshes) == 1:
        return meshes[0]
    out = rg.Mesh()
    for m in meshes:
        out.Append(m)
    return out


def _curve_points(crv: Any) -> List[Any]:
    """Polyline approximation: exact corners for degree-1 curves, else uniform division."""
    try:
        if int(crv.Degree) == 1:
            pts = [crv.PointAt(crv.SpanDomain(i).T0) for i in range(int(crv.SpanCount))]
            pts.append(crv.PointAtEnd)
            return pts
    except Exception:
        pass
    ts = crv.DivideByCount(CURVE_PREVIEW_SEGMENTS, True)
    if ts is None:
        return [crv.PointAtStart, crv.PointAtEnd]
    return [crv.PointAt(t) for t in ts]


def _polyline_preview(curves: List[Any], decimals: int) -> Dict[str, Any]:
    v: List[float] = []
    strips: List[List[int]] = []
    for crv in curves:
        pts = _curve_points(crv)
        start = len(v) // 3
        for p in pts:
            v += [round(float(p.X), decimals), round(float(p.Y), decimals), round(float(p.Z), decimals)]
        strips.append(list(range(start, start + len(pts))))
    return {"v": v, "f": [], "l": strips}


def preview_for(geom: Any, kind: str, tol: float, obj: Any = None) -> Optional[Dict[str, Any]]:
    """Lightweight preview {"v":[x,y,z..], "f":[i,j,k..]} (+ "l": line strips for curves/hatches).

    Meshes are made with Mesh.CreateFromBrep(brep, MeshingParameters.FastRenderMesh) so the same geometry
    always yields the same tessellation (core compares preview vertices to detect rigid motions/noise).
    """
    dec = _decimals_for(tol)
    bb = _bbox(geom)
    try:
        mesh = None
        if kind == "brep":
            brep = geom if isinstance(geom, rg.Brep) else geom.ToBrep()
            mesh = _join(rg.Mesh.CreateFromBrep(brep, rg.MeshingParameters.FastRenderMesh))
        elif kind == "extrusion":
            mesh = _join(rg.Mesh.CreateFromBrep(geom.ToBrep(False), rg.MeshingParameters.FastRenderMesh))
        elif kind == "mesh":
            mesh = geom
        elif kind == "subd":
            mesh = _safe(rg.Mesh.CreateFromSubD, None, geom, 3) or rg.Mesh.CreateFromSubDControlNet(geom)
        elif kind == "curve":
            return _polyline_preview([geom], dec)
        elif kind == "hatch":
            return _polyline_preview(list(geom.Get3dCurves(True) or []) + list(geom.Get3dCurves(False) or []), dec)
        elif kind == "point":
            p = geom.Location
            return {"v": [round(float(p.X), dec), round(float(p.Y), dec), round(float(p.Z), dec)], "f": []}
        elif kind == "pointcloud":
            pts = list(geom.GetPoints())
            step = max(1, len(pts) // MAX_PREVIEW_VERTICES)
            return {"v": [round(float(c), dec) for p in pts[::step] for c in (p.X, p.Y, p.Z)], "f": []}
        if mesh is not None:
            if int(mesh.Vertices.Count) > MAX_PREVIEW_VERTICES:
                return _box_preview(bb, dec)
            return _mesh_to_preview(mesh, dec)
    except Exception:
        pass
    return _box_preview(bb, dec)


# ============================================================================== attributes
def layer_full_path(doc: Rhino.RhinoDoc, index: int) -> str:
    try:
        if 0 <= int(index) < int(doc.Layers.Count):
            return str(doc.Layers[int(index)].FullPath or "")
    except Exception:
        pass
    return ""


def normalize_attributes(attrs: rd.ObjectAttributes) -> Dict[str, Any]:
    """The normalized attrs subset stored on ObjectRecord.attrs (JSON-able)."""
    source = enum_name(attrs.ColorSource)
    color = None
    if source == "ColorFromObject":
        c = attrs.ObjectColor
        color = [int(c.R), int(c.G), int(c.B), int(c.A)]
    user_strings: Dict[str, str] = {}
    try:
        nvc = attrs.GetUserStrings()
        for key in nvc.AllKeys:
            val = nvc.Get(key)
            user_strings[str(key)] = "" if val is None else str(val)
    except Exception:
        pass
    mode = enum_name(attrs.Mode)
    groups: List[int] = []
    try:
        gl = attrs.GetGroupList()
        groups = sorted(int(g) for g in gl) if gl is not None else []
    except Exception:
        pass
    return {
        "color": color,
        "color_source": source,
        "material_index": int(attrs.MaterialIndex),
        "visible": bool(attrs.Visible) and mode != "Hidden",
        "locked": mode == "Locked",
        "user_strings": dict(sorted(user_strings.items())),
        "linetype_index": int(_safe(lambda: attrs.LinetypeIndex, -1)),
        "plot_weight": _sig(_safe(lambda: attrs.PlotWeight, 0.0), 6),
        "groups": groups,
    }


# ============================================================================== records & snapshots
class GeometryCache:
    """Per-session cache of geometry-derived data keyed by RhinoObject.RuntimeSerialNumber.

    Rhino never edits a document object's geometry in place: Move/Replace/CommitChanges create a new
    RhinoObject (new runtime serial number) with the same id, while attribute edits keep the object.
    So a serial number seen before means "same geometry": geom_hash, bbox, shape_sig, preview and the
    geometry JSON are reused, and only the (cheap) attributes are re-read. Serial numbers are only valid
    within one Rhino session — the cache lives in scriptcontext.sticky with the review.
    """

    def __init__(self) -> None:
        self.by_serial: Dict[int, Dict[str, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, serial: Optional[int]) -> Optional[Dict[str, Any]]:
        if serial is None:
            return None
        return self.by_serial.get(serial)

    def put(self, serial: Optional[int], entry: Dict[str, Any]) -> None:
        if serial is not None:
            self.by_serial[serial] = entry

    def prune(self, keep: Any) -> None:
        keep = set(keep)
        for k in [k for k in self.by_serial if k not in keep]:
            del self.by_serial[k]


def _runtime_serial(obj: Any) -> Optional[int]:
    try:
        return int(obj.RuntimeSerialNumber)
    except Exception:
        return None


def record_from_rhino_object(obj: rd.RhinoObject, tol: float, preview: bool = True, reuse: Optional[ObjectRecord] = None,
                             doc: Any = None, cache: Optional[GeometryCache] = None) -> ObjectRecord:
    """Build an ObjectRecord.

    ``cache``: GeometryCache — skip all geometry work for objects whose runtime serial number was seen.
    ``reuse``: an earlier record of the same id — if geometry and attributes hashes match, its payload and
    preview are reused instead of re-serialising / re-meshing the object.
    """
    doc = doc if doc is not None else obj.Document
    attrs = obj.Attributes
    oid = guid_str(obj.Id)
    layer = layer_full_path(doc, attrs.LayerIndex)
    name = str(attrs.Name or "")
    norm = normalize_attributes(attrs)
    ahash = compute_attr_hash(layer, name, norm)
    serial = _runtime_serial(obj)
    entry = cache.get(serial) if cache is not None else None
    if entry is not None and (entry["preview"] is not None or not preview):
        cache.hits += 1  # type: ignore[union-attr]
        if entry.get("attr_hash") == ahash and entry.get("payload"):
            payload = entry["payload"]
        else:
            payload = _payload(oid, entry["kind"], layer, entry["geometry_json"], attrs)
            entry["attr_hash"], entry["payload"] = ahash, payload
        return ObjectRecord(id=oid, kind=entry["kind"], layer=layer, name=name, attrs=norm, bbox=entry["bbox"],
                            geom_hash=entry["geom_hash"], attr_hash=ahash, shape_sig=entry["shape_sig"],
                            payload=payload, preview=entry["preview"] if preview else None)
    geom = obj.Geometry
    kind = geometry_kind(geom)
    bb = _bbox(geom)
    ghash = geom_hash_of(geom, kind, tol)
    if reuse is not None and reuse.id == oid and reuse.geom_hash == ghash and reuse.attr_hash == ahash \
            and reuse.payload and (reuse.preview is not None or not preview):
        payload = reuse.payload
        prev = reuse.preview if preview else None
        sig = reuse.shape_sig or shape_signature(geom, kind, tol, bb)
        geometry_json = None
    else:
        geometry_json = geom.ToJSON(_serialization_options())
        payload = _payload(oid, kind, layer, geometry_json, attrs)
        prev = preview_for(geom, kind, tol, obj) if preview else None
        sig = shape_signature(geom, kind, tol, bb)
    rec = ObjectRecord(id=oid, kind=kind, layer=layer, name=name, attrs=norm, bbox=bbox_list(bb),
                       geom_hash=ghash, attr_hash=ahash, shape_sig=sig, payload=payload, preview=prev)
    if cache is not None:
        cache.misses += 1
        if geometry_json is None:
            geometry_json = json.loads(payload)["geometry"]
        cache.put(serial, {"kind": kind, "bbox": rec.bbox, "geom_hash": ghash, "shape_sig": sig, "preview": prev,
                           "geometry_json": geometry_json, "attr_hash": ahash, "payload": payload})
    return rec


def _payload(oid: str, kind: str, layer: str, geometry_json: str, attrs: Any) -> str:
    return json.dumps({
        "v": PAYLOAD_VERSION, "kind": kind, "id": oid, "layer": layer,
        "geometry": geometry_json,
        "attributes": attrs.ToJSON(_serialization_options()),
    }, sort_keys=True)


def enumerator_settings() -> Any:
    """Every active, top-level model object: normal, locked and hidden; no lights, grips, deleted,
    reference (worksession) or instance-definition member objects."""
    s = rd.ObjectEnumeratorSettings()
    s.NormalObjects = True
    s.LockedObjects = True
    s.HiddenObjects = True
    s.DeletedObjects = False
    s.ActiveObjects = True
    s.ReferenceObjects = False
    s.IdefObjects = False
    s.IncludeLights = False
    s.IncludeGrips = False
    return s


_SKIP_TYPES = ("Grip", "Light", "Detail", "Phantom", "Cage", "InstanceDefinition")


def snapshot_doc(doc: Rhino.RhinoDoc, preview: bool = True, reuse: Optional[Snapshot] = None,
                 cache: Optional[GeometryCache] = None) -> Snapshot:
    """Snapshot of the model.

    ``reuse``: an earlier snapshot whose unchanged records are recycled (matched by id + hashes).
    ``cache``: a GeometryCache kept across snapshots (geometry work skipped for unchanged objects).
    """
    t0 = time.time()
    tol = float(doc.ModelAbsoluteTolerance)
    objects: Dict[str, ObjectRecord] = {}
    errors: List[Tuple[str, str]] = []
    reused = 0
    serials: List[Optional[int]] = []
    for obj in doc.Objects.GetObjectList(enumerator_settings()):
        try:
            if enum_name(obj.ObjectType) in _SKIP_TYPES:
                continue
            oid = guid_str(obj.Id)
            prev_rec = reuse.objects.get(oid) if reuse is not None else None
            rec = record_from_rhino_object(obj, tol, preview, prev_rec, doc, cache)
            serials.append(_runtime_serial(obj))
            if prev_rec is not None and rec.payload is prev_rec.payload:
                reused += 1
            objects[rec.id] = rec
        except Exception as ex:  # never let one bad object kill the snapshot
            errors.append((guid_str(getattr(obj, "Id", "?")), "{}: {}".format(type(ex).__name__, ex)))
    snap = Snapshot(
        taken_at=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        doc_name=str(doc.Name or "Untitled"),
        units=enum_name(doc.ModelUnitSystem),
        tolerance=tol,
        objects=objects,
    )
    if cache is not None:
        cache.prune(s for s in serials if s is not None)
    LAST_SNAPSHOT_STATS.clear()
    LAST_SNAPSHOT_STATS.update({"count": len(objects), "seconds": round(time.time() - t0, 3), "errors": errors,
                                "reused": reused, "cache_hits": cache.hits if cache is not None else 0})
    return snap


# ============================================================================== decoding
def _record_fields(record: Any) -> Tuple[str, str, Dict[str, Any], str, str]:
    if isinstance(record, dict):
        return (record.get("id") or "", record.get("layer") or "", record.get("attrs") or {},
                record.get("name") or "", record.get("payload") or "")
    return record.id, record.layer, record.attrs or {}, record.name, record.payload


_GEOM_CACHE: Dict[Tuple[str, str], Any] = {}
_GEOM_CACHE_MAX = 512


def decode_geometry(record: Any, cache: bool = True) -> Any:
    """Geometry only (for ghost drawing). Cached by (id, geom_hash); treat the result as read-only."""
    rid, _layer, _attrs, _name, payload = _record_fields(record)
    gh = record.get("geom_hash", "") if isinstance(record, dict) else record.geom_hash
    key = (rid, gh)
    if cache and gh and key in _GEOM_CACHE:
        return _GEOM_CACHE[key]
    p = json.loads(payload)
    geom = Rhino.Runtime.CommonObject.FromJSON(p["geometry"])
    if cache and gh:
        if len(_GEOM_CACHE) >= _GEOM_CACHE_MAX:
            _GEOM_CACHE.clear()
        _GEOM_CACHE[key] = geom
    return geom


def attributes_from_normalized(attrs: rd.ObjectAttributes, norm: Dict[str, Any], name: str) -> Any:
    """Apply the normalized subset onto an ObjectAttributes (used when the JSON attributes can't be read)."""
    attrs.Name = name or ""
    src = norm.get("color_source")
    if src and hasattr(rd.ObjectColorSource, src):
        attrs.ColorSource = getattr(rd.ObjectColorSource, src)
    col = norm.get("color")
    if col:
        a = col[3] if len(col) > 3 else 255
        attrs.ObjectColor = System.Drawing.Color.FromArgb(int(a), int(col[0]), int(col[1]), int(col[2]))
    if norm.get("material_index") is not None:
        attrs.MaterialIndex = int(norm["material_index"])
    if norm.get("locked"):
        attrs.Mode = rd.ObjectMode.Locked  # pyright: ignore[reportAttributeAccessIssue]  (stubs type enum members as int)
    elif norm.get("visible") is False:
        attrs.Mode = rd.ObjectMode.Hidden  # pyright: ignore[reportAttributeAccessIssue]  (stubs type enum members as int)
    else:
        attrs.Mode = rd.ObjectMode.Normal  # pyright: ignore[reportAttributeAccessIssue]  (stubs type enum members as int)
    for k, v in (norm.get("user_strings") or {}).items():
        attrs.SetUserString(str(k), str(v))
    return attrs


def ensure_layer(doc: Rhino.RhinoDoc, full_path: str) -> int:
    """Index of layer ``full_path`` ("A::B::C"), creating missing layers (parents first). -1 if impossible."""
    if not full_path:
        return int(doc.Layers.CurrentLayerIndex)
    idx = int(doc.Layers.FindByFullPath(full_path, -1))
    if idx >= 0:
        return idx
    parts = full_path.split("::")
    parent_id = System.Guid.Empty
    for i, part in enumerate(parts):
        sub = "::".join(parts[:i + 1])
        idx = int(doc.Layers.FindByFullPath(sub, -1))
        if idx < 0:
            layer = rd.Layer()
            layer.Name = part
            layer.ParentLayerId = parent_id
            idx = int(doc.Layers.Add(layer))
            if idx < 0:
                return -1
        parent_id = doc.Layers[idx].Id
    return idx


def decode_record(record: Any, doc: Any = None) -> Tuple[Any, Any]:
    """(GeometryBase, ObjectAttributes) from record.payload.

    attributes.ObjectId is set to the record id (so ObjectTable.Add re-uses it when free) and, when
    ``doc`` is given, attributes.LayerIndex is resolved from the record's layer full path (recreating the
    layer path if it was deleted). Raises ValueError if the payload is missing/unreadable.
    """
    rid, layer, norm, name, payload = _record_fields(record)
    if not payload:
        raise ValueError("record {} has no payload".format(rid))
    p = json.loads(payload)
    geom = Rhino.Runtime.CommonObject.FromJSON(p["geometry"])
    if geom is None:
        raise ValueError("record {}: geometry could not be deserialized".format(rid))
    attrs = None
    if p.get("attributes"):
        try:
            attrs = Rhino.Runtime.CommonObject.FromJSON(p["attributes"])
            if not isinstance(attrs, rd.ObjectAttributes):
                attrs = None
        except Exception:
            attrs = None
    if attrs is None:
        attrs = attributes_from_normalized(rd.ObjectAttributes(), norm, name)
    if rid:
        attrs.ObjectId = to_guid(rid)
    if doc is not None:
        idx = ensure_layer(doc, layer or p.get("layer") or "")
        if idx >= 0:
            attrs.LayerIndex = idx
    return geom, attrs
