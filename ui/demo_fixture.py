"""Realistic demo data: an urban block edited by an AI agent.

Produces contract-shaped *dicts* (ObjectRecord / Snapshot / Step / Change / Review, see core/README.md)
with preview meshes, so the HTML report, the panel view-model and screenshots can be exercised
without Rhino. ``as_core()`` converts to core.model dataclasses when core/ is importable.

Scene: a 5x5-ish grid of mid-rise blocks (boxes, L-shaped and stepped extrusions) on layers
Massing::Residential / Commercial / Civic, plus context (ground plate and street curbs are omitted
for size). Agent session (5 steps):
  s1 RunPythonScript  - adds 2 towers on Massing::Towers
  s2 _Delete          - removes 1 building
  s3 _Move            - moves 2 buildings (rigid translation)
  s4 _Scale1D         - heightens 1 building
  s5 _ChangeLayer     - moves 1 building Residential -> Commercial

Python 3.9 compatible, standard library only.
"""
from __future__ import annotations

import hashlib
import json
import random
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

Pt = Tuple[float, float]


def _guid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _sha1(obj: Any) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode("utf-8")).hexdigest()


def _ear_clip(poly: Sequence[Pt]) -> List[Tuple[int, int, int]]:
    """Triangulate a simple CCW polygon (small n)."""
    idx = list(range(len(poly)))
    tris: List[Tuple[int, int, int]] = []

    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def inside(p: Pt, a: Pt, b: Pt, c: Pt) -> bool:
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

    guard = 0
    while len(idx) > 3 and guard < 1000:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if cross(a, b, c) <= 1e-9:
                continue
            if any(inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def extrude_mesh(poly: Sequence[Pt], z0: float, z1: float) -> Dict[str, Any]:
    """Closed prism mesh (flat-shaded: vertices duplicated per side face)."""
    v: List[Any] = []
    f: List[Any] = []
    n = len(poly)
    # bottom + top caps
    tris = _ear_clip(poly)
    base = 0
    for (x, y) in poly:
        v += [x, y, z0]
    for a, b, c in tris:
        f += [base + a, base + c, base + b]
    base = len(v) // 3
    for (x, y) in poly:
        v += [x, y, z1]
    for a, b, c in tris:
        f += [base + a, base + b, base + c]
    # sides
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        b0 = len(v) // 3
        v += [x0, y0, z0, x1, y1, z0, x1, y1, z1, x0, y0, z1]
        f += [b0, b0 + 1, b0 + 2, b0, b0 + 2, b0 + 3]
    return {"v": [round(c, 4) for c in v], "f": f}


def merge_meshes(*meshes: Dict[str, Any]) -> Dict[str, Any]:
    v: List[Any] = []
    f: List[Any] = []
    for m in meshes:
        off = len(v) // 3
        v += m["v"]
        f += [i + off for i in m["f"]]
    return {"v": v, "f": f}


def translate_mesh(m: Dict[str, List[float]], d: Sequence[float]) -> Dict[str, List[float]]:
    v = list(m["v"])
    for i in range(0, len(v), 3):
        v[i] = round(v[i] + d[0], 4)
        v[i + 1] = round(v[i + 1] + d[1], 4)
        v[i + 2] = round(v[i + 2] + d[2], 4)
    return {"v": v, "f": list(m["f"])}


def mesh_bbox(m: Dict[str, List[float]]) -> List[List[float]]:
    v = m["v"]
    xs, ys, zs = v[0::3], v[1::3], v[2::3]
    return [[min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]]


def rect(x: float, y: float, w: float, d: float) -> List[Pt]:
    return [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]


def l_shape(x: float, y: float, w: float, d: float, tw: float, td: float) -> List[Pt]:
    """L footprint: full width along the bottom, arm up the left side."""
    return [(x, y), (x + w, y), (x + w, y + td), (x + tw, y + td), (x + tw, y + d), (x, y + d)]


def _record(rng: random.Random, name: str, layer: str, mesh: Dict[str, List[float]], kind: str = "extrusion",
            color: Optional[List[int]] = None, oid: Optional[str] = None) -> Dict[str, Any]:
    bb = mesh_bbox(mesh)
    dims = sorted(round(bb[1][i] - bb[0][i], 3) for i in range(3))
    attrs = {"color": color, "color_source": "layer" if color is None else "object", "material_index": -1,
             "visible": True, "locked": False, "user_strings": {}}
    rel = translate_mesh(mesh, [-bb[0][0], -bb[0][1], -bb[0][2]])
    return {
        "id": oid or _guid(rng), "kind": kind, "layer": layer, "name": name, "attrs": attrs, "bbox": bb,
        "geom_hash": _sha1(mesh["v"] + mesh["f"]),
        "attr_hash": _sha1([attrs, layer, name]),
        "shape_sig": {"kind": kind, "dims": dims, "counts": {"verts": len(mesh["v"]) // 3},
                      "volume_hint": _sha1(rel["v"])[:8]},
        "payload": "",
        "preview": mesh,
    }


def _snapshot(objs: List[Dict[str, Any]], taken_at: str, doc_name: str) -> Dict[str, Any]:
    return {"taken_at": taken_at, "doc_name": doc_name, "units": "Meters", "tolerance": 0.001,
            "objects": {o["id"]: o for o in objs}}


def urban_block_fixture(seed: int = 7, doc_name: str = "Harlem_Block_v3.3dm") -> Dict[str, Any]:
    """Return {"baseline", "current", "review", "decisions", "steps"} as contract-shaped dicts."""
    rng = random.Random(seed)
    objs: List[Dict[str, Any]] = []
    # 5 x 5 blocks, 34 m pitch (26 m lots + 8 m streets... urban-ish)
    pitch, lot = 36.0, 26.0
    layers = ["Massing::Residential", "Massing::Residential", "Massing::Commercial",
              "Massing::Residential", "Massing::Civic"]
    k = 0
    for gy in range(5):
        for gx in range(5):
            x0, y0 = gx * pitch, gy * pitch
            floors = rng.choice([4, 5, 6, 6, 7, 8, 10])
            h = floors * 3.2
            style = rng.random()
            layer = layers[(gx * 3 + gy * 2 + rng.randint(0, 4)) % len(layers)]
            if (gx, gy) in ((2, 2),):
                # civic plaza building, low and wide
                mesh = extrude_mesh(rect(x0 + 2, y0 + 4, lot - 4, lot - 8), 0, 9.6)
                layer = "Massing::Civic"
            elif style < 0.35:
                mesh = extrude_mesh(l_shape(x0, y0, lot, lot, 11.0, 10.0), 0, h)
            elif style < 0.6:
                podium = extrude_mesh(rect(x0, y0, lot, lot), 0, 9.6)
                upper = extrude_mesh(rect(x0 + 4, y0 + 4, lot - 8, lot - 10), 9.6, max(h, 16.0) + 6.4)
                mesh = merge_meshes(podium, upper)
            else:
                mesh = extrude_mesh(rect(x0 + 1, y0 + 1, lot - 2, rng.choice([14.0, 18.0, 24.0])), 0, h)
            k += 1
            objs.append(_record(rng, "Block %s%d" % ("ABCDE"[gy], gx + 1), layer, mesh,
                                kind="brep" if style >= 0.35 and style < 0.6 else "extrusion"))
    baseline = _snapshot(objs, "2026-12-20T14:01:12", doc_name)

    cur: Dict[str, Dict[str, Any]] = {o["id"]: json.loads(json.dumps(o)) for o in objs}
    by_name = {o["name"]: o["id"] for o in objs}
    steps: List[Dict[str, Any]] = []
    changes: List[Dict[str, Any]] = []

    def step(sid: str, label: str, t0: str, t1: str, touched: List[str]) -> None:
        steps.append({"step_id": sid, "label": label, "started_at": t0, "ended_at": t1, "touched": touched,
                      "source": "command"})

    # s1: two towers on a new layer (on the two lots by the river edge, x = 5th column, replacing nothing)
    t1 = extrude_mesh(rect(4 * pitch + 30.0, 1 * pitch + 2.0, 18.0, 18.0), 0, 112.0)
    t1 = merge_meshes(extrude_mesh(rect(4 * pitch + 28.0, 1 * pitch, 22.0, 22.0), 0, 12.8), t1)
    t2 = merge_meshes(extrude_mesh(rect(4 * pitch + 28.0, 3 * pitch, 22.0, 22.0), 0, 12.8),
                      extrude_mesh(rect(4 * pitch + 31.0, 3 * pitch + 3.0, 16.0, 16.0), 0, 86.4))
    tw1 = _record(rng, "Tower T1", "Massing::Towers", t1, kind="brep")
    tw2 = _record(rng, "Tower T2", "Massing::Towers", t2, kind="brep")
    cur[tw1["id"]] = tw1
    cur[tw2["id"]] = tw2
    step("s1", "RunPythonScript", "2026-12-20T14:02:03", "2026-12-20T14:02:05", [tw1["id"], tw2["id"]])
    changes.append({"change_id": "c1", "type": "added", "aspects": [], "before_id": None, "after_id": tw1["id"],
                    "rematched": False, "step_id": "s1", "summary": "New tower on Towers \u00b7 112.0 m tall",
                    "translation": None, "bbox_before": None, "bbox_after": tw1["bbox"]})
    changes.append({"change_id": "c2", "type": "added", "aspects": [], "before_id": None, "after_id": tw2["id"],
                    "rematched": False, "step_id": "s1", "summary": "New tower on Towers \u00b7 86.4 m tall",
                    "translation": None, "bbox_before": None, "bbox_after": tw2["bbox"]})

    # s2: delete one building
    rid = by_name["Block C4"]
    removed = cur.pop(rid)
    step("s2", "_Delete", "2026-12-20T14:02:41", "2026-12-20T14:02:41", [rid])
    changes.append({"change_id": "c3", "type": "removed", "aspects": [], "before_id": rid, "after_id": None,
                    "rematched": False, "step_id": "s2",
                    "summary": "Deleted %s from %s" % (removed["kind"], removed["layer"].split("::")[-1]),
                    "translation": None, "bbox_before": removed["bbox"], "bbox_after": None})

    # s3: move two buildings (one east, one north)
    moves = [("Block B2", (6.5, 0.0, 0.0), "Moved 6.50 m east (+x)"),
             ("Block D1", (0.0, 4.0, 0.0), "Moved 4.00 m north (+y)")]
    touched = []
    for i, (nm, d, summ) in enumerate(moves):
        oid = by_name[nm]
        o = cur[oid]
        before_bb = o["bbox"]
        o["preview"] = translate_mesh(o["preview"], d)
        o["bbox"] = mesh_bbox(o["preview"])
        o["geom_hash"] = _sha1(o["preview"]["v"] + o["preview"]["f"])
        touched.append(oid)
        changes.append({"change_id": "c%d" % (4 + i), "type": "modified", "aspects": ["transform"],
                        "before_id": oid, "after_id": oid, "rematched": False, "step_id": "s3", "summary": summ,
                        "translation": list(d), "bbox_before": before_bb, "bbox_after": o["bbox"]})
    step("s3", "_Move", "2026-12-20T14:03:10", "2026-12-20T14:03:14", touched)

    # s4: heighten one building (top verts raised)
    hid = by_name["Block A3"]
    o = cur[hid]
    before_bb = o["bbox"]
    old_top = before_bb[1][2]
    new_top = round(old_top + 12.8, 4)
    v = list(o["preview"]["v"])
    for i in range(2, len(v), 3):
        if abs(v[i] - old_top) < 1e-6:
            v[i] = new_top
    o["preview"] = {"v": v, "f": o["preview"]["f"]}
    o["bbox"] = mesh_bbox(o["preview"])
    o["geom_hash"] = _sha1(v + o["preview"]["f"])
    step("s4", "_Scale1D", "2026-12-20T14:03:52", "2026-12-20T14:03:58", [hid])
    changes.append({"change_id": "c6", "type": "modified", "aspects": ["geometry"], "before_id": hid,
                    "after_id": hid, "rematched": False, "step_id": "s4",
                    "summary": "Height %.1f \u2192 %.1f m (+4 floors)" % (old_top, new_top),
                    "translation": None, "bbox_before": before_bb, "bbox_after": o["bbox"]})

    # s5: layer change
    lid = by_name["Block E2"]
    o = cur[lid]
    old_layer = o["layer"]
    new_layer = "Massing::Commercial" if old_layer != "Massing::Commercial" else "Massing::Residential"
    o["layer"] = new_layer
    o["attr_hash"] = _sha1([o["attrs"], new_layer, o["name"]])
    step("s5", "_ChangeLayer", "2026-12-20T14:04:20", "2026-12-20T14:04:20", [lid])
    changes.append({"change_id": "c7", "type": "modified", "aspects": ["layer"], "before_id": lid,
                    "after_id": lid, "rematched": False, "step_id": "s5",
                    "summary": "Layer %s \u2192 %s" % (old_layer.split("::")[-1], new_layer.split("::")[-1]),
                    "translation": None, "bbox_before": o["bbox"], "bbox_after": o["bbox"]})

    current = _snapshot(list(cur.values()), "2026-12-20T14:04:31", doc_name)
    review = {"changes": changes, "steps": steps,
              "counts": {"added": 2, "removed": 1, "modified": 4},
              "unchanged": len(objs) - 1 - 3 - 1 + 0, "id_remaps": []}
    review["unchanged"] = sum(1 for i in baseline["objects"] if i in current["objects"]) - 4
    decisions = {"c1": "accept", "c4": "accept", "c3": "reject"}
    return {"baseline": baseline, "current": current, "review": review, "decisions": decisions, "steps": steps}


def as_core(fx: Dict[str, Any]) -> Dict[str, Any]:
    """Convert fixture dicts to core.model dataclasses (requires core/)."""
    from core import model as m  # type: ignore

    return {
        "baseline": m.Snapshot.from_dict(fx["baseline"]),
        "current": m.Snapshot.from_dict(fx["current"]),
        "review": m.Review.from_dict(fx["review"]),
        "decisions": dict(fx["decisions"]),
        "steps": [m.Step.from_dict(s) for s in fx["steps"]],
    }


if __name__ == "__main__":  # pragma: no cover
    fx = urban_block_fixture()
    print(len(fx["baseline"]["objects"]), "baseline objects;", len(fx["review"]["changes"]), "changes")
