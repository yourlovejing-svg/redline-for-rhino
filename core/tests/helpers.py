"""Synthetic snapshot builders (no Rhino). A 'box' record mimics what rhino/adapter.py produces."""
from __future__ import annotations

import hashlib
import json
import math
import uuid

from core.model import ObjectRecord, Snapshot, Step, compute_attr_hash

TOL = 1e-3

_FACES = [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]


def gid(n):
    """Deterministic lower-case GUID for integer n."""
    return str(uuid.UUID(int=n + 1))


def default_attrs(**over):
    a = {"color": None, "color_source": "ColorFromLayer", "material_index": -1, "visible": True,
         "locked": False, "user_strings": {}}
    a.update(over)
    return a


def box_verts(origin=(0.0, 0.0, 0.0), size=(1.0, 1.0, 1.0), rot_deg=0.0, mirror=False, scale=1.0):
    ox, oy, oz = origin
    sx, sy, sz = (size[0] * scale, size[1] * scale, size[2] * scale)
    pts = [(0, 0, 0), (sx, 0, 0), (sx, sy, 0), (0, sy, 0), (0, 0, sz), (sx, 0, sz), (sx, sy, sz), (0, sy, sz)]
    cx, cy = sx / 2.0, sy / 2.0
    th = math.radians(rot_deg)
    c, s = math.cos(th), math.sin(th)
    out = []
    for x, y, z in pts:
        x, y = x - cx, y - cy
        if mirror:
            x = -x
        x, y = c * x - s * y, s * x + c * y
        out.append((x + cx + ox, y + cy + oy, z + oz))
    return out


def record_from_verts(oid, verts, kind="extrusion", layer="Massing", name="", attrs=None, preview=True,
                      tol=TOL, sig=None, counts=None, extra_sig=None, faces=None):
    attrs = default_attrs() if attrs is None else attrs
    xs, ys, zs = zip(*verts)
    bbox = [[min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]]
    ext = [bbox[1][i] - bbox[0][i] for i in range(3)]
    geom_hash = hashlib.sha1(json.dumps([kind] + [[round(c, 12) for c in v] for v in verts]).encode()).hexdigest()
    if sig is None:
        # edge lengths of the box from the first vertices (rotation invariant) for volume/area
        e1 = math.dist(verts[0], verts[1])
        e2 = math.dist(verts[1], verts[2])
        e3 = math.dist(verts[0], verts[4])
        sig = {
            "counts": counts or {"faces": 6, "edges": 12, "verts": 8},
            "dims": sorted(round(e / tol) * tol for e in ext),
            "volume": e1 * e2 * e3,
            "area": 2 * (e1 * e2 + e2 * e3 + e1 * e3),
        }
        if extra_sig:
            sig.update(extra_sig)
    flat = [c for v in verts for c in v]
    return ObjectRecord(
        id=oid, kind=kind, layer=layer, name=name, attrs=attrs, bbox=bbox, geom_hash=geom_hash,
        attr_hash=compute_attr_hash(layer, name, attrs), shape_sig=sig,
        payload=json.dumps({"geometry": "fake", "id": oid}),
        preview={"v": flat, "f": list(faces or _FACES)} if preview else None,
    )


def box(oid, origin=(0.0, 0.0, 0.0), size=(1.0, 1.0, 1.0), rot_deg=0.0, mirror=False, scale=1.0, noise=0.0,
        **kw):
    verts = box_verts(origin, size, rot_deg, mirror, scale)
    if noise:
        verts = [(x + noise, y - noise, z + noise) for x, y, z in verts]
    return record_from_verts(oid, verts, **kw)


def restyle(rec, **changes):
    """Copy of rec with different layer/name/attrs (attr_hash recomputed), same geometry and id unless given."""
    d = rec.to_dict()
    for k in ("layer", "name"):
        if k in changes:
            d[k] = changes.pop(k)
    attrs = dict(d["attrs"])
    if "id" in changes:
        d["id"] = changes.pop("id")
    attrs.update(changes)
    d["attrs"] = attrs
    d["attr_hash"] = compute_attr_hash(d["layer"], d["name"], attrs)
    return ObjectRecord.from_dict(d)


def with_id(rec, oid):
    d = rec.to_dict()
    d["id"] = oid
    return ObjectRecord.from_dict(d)


def snap(records, units="Meters", tol=TOL, name="test.3dm", taken_at="2026-12-20T13:00:00"):
    return Snapshot(taken_at=taken_at, doc_name=name, units=units, tolerance=tol,
                    objects={r.id: r for r in records})


def step(sid, touched, label="RunPythonScript"):
    return Step(step_id=sid, label=label, started_at="t0", ended_at="t1", touched=list(touched), source="command")
