"""Semantic diff: what a geometric change *means* in the design.

Redline's core diff says "Moved 6.0 m north". This layer adds, per change:
    "P-B4-2 land use residential → industrial"
    "Green finger GF-2 area 2.10 ha → 1.74 ha (−17%), narrowest 35.0 m → 18.0 m"
    "Street ST-C2 (collector) moved 12 m; length 610 m → 598 m"
and across changes:
    parcel splits / merges (matched by area overlap), street-network and open-space structure deltas.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import geom2d as g
from . import units as U
from .elements import Element, UrbanModel

ROLE_LABELS = {
    "green_finger": "Green finger", "riverfront_park": "Riverfront park", "open_space": "Open space",
    "street": "Street", "parcel": "Parcel", "block": "Block", "building": "Building", "zone": "Zone",
    "site": "Site boundary", "river": "River", "flood_zone": "Flood zone", "highway": "Highway",
    "interchange": "Interchange", "finding": "Finding", "district_center": "District centre",
}


def compass(dx: float, dy: float) -> str:
    import math
    ang = (math.degrees(math.atan2(dy, dx)) + 360.0) % 360.0
    names = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]
    return names[int((ang + 22.5) // 45) % 8]


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, role.replace("_", " ").capitalize())


def describe(e: Element) -> str:
    base = role_label(e.role)
    extra = []
    if e.cls:
        extra.append(e.cls.replace("_", " "))
    if e.role == "parcel" and e.landuse:
        extra.append(e.landuse.replace("_", " "))
    if e.role == "building" and e.typology:
        extra.append("{}, {} fl".format(e.typology.replace("_", " "), e.storeys))
    name = e.uid if e.uid != e.obj_id else ""
    s = "{} {}".format(base, name).strip()
    return s + (" ({})".format(", ".join(extra)) if extra else "")


def _ha(a: float) -> str:
    return U.area(a)


def _pct(a: float, b: float) -> str:
    return " ({:+.0f}%)".format(100.0 * (b - a) / a) if a > 1e-9 else ""


def element_sentences(before: Optional[Element], after: Optional[Element]) -> List[str]:
    """Plain-language deltas of one element (attributes first, then geometry)."""
    out: List[str] = []
    if before is None and after is not None:
        out.append("New " + describe(after)[0].lower() + describe(after)[1:])
        if after.shape == "polygon" and after.role not in ("building",):
            out.append("Area " + _ha(after.area))
        if after.role == "building":
            out.append("{} GFA".format(U.floor_area(after.gfa)))
        return out
    if after is None and before is not None:
        out.append("Removed " + describe(before)[0].lower() + describe(before)[1:])
        return out
    assert before is not None and after is not None
    for attr, label in (("landuse", "land use"), ("typology", "typology"), ("cls", "class"), ("role", "role")):
        a, b = getattr(before, attr), getattr(after, attr)
        if a != b:
            out.append("{} {} {} → {}".format(after.uid, label, (a or "none").replace("_", " "),
                                              (b or "none").replace("_", " ")))
    if before.role == "building" and before.storeys != after.storeys:
        out.append("{} floors {} → {}".format(after.uid, before.storeys, after.storeys))
    if before.role == "building" and abs(before.z0 - after.z0) > 0.05:
        out.append("{} ground floor {} → {}".format(after.uid, U.elevation(before.z0), U.elevation(after.z0)))
    if before.role == "building" and abs(before.z1 - after.z1) > 0.3 and before.storeys == after.storeys:
        out.append("{} roof {} → {}".format(after.uid, U.elevation(before.z1), U.elevation(after.z1)))
    if before.width != after.width and after.width is not None:
        out.append("{} right-of-way {} → {}".format(after.uid, U.length(before.width or 0),
                                                    U.length(after.width)))
    if before.shape == "polygon" and after.shape == "polygon":
        a0, a1 = before.area, after.area
        if abs(a1 - a0) > max(1.0, 0.005 * a0):
            out.append("{} area {} → {}{}".format(after.uid, _ha(a0), _ha(a1), _pct(a0, a1)))
        if after.role in ("green_finger", "riverfront_park", "open_space"):
            w0, _ = g.min_width(before.pts)
            w1, _ = g.min_width(after.pts)
            if abs(w1 - w0) > 0.5:
                out.append("{} narrowest width {} → {}".format(after.uid, U.length(w0, 1), U.length(w1, 1)))
        if after.role == "building" and abs(after.gfa - before.gfa) > 1.0:
            out.append("{} GFA {} → {}{}".format(after.uid, U.floor_area(before.gfa), U.floor_area(after.gfa),
                                                _pct(before.gfa, after.gfa)))
    if before.shape == "polyline" and after.shape == "polyline":
        l0, l1 = before.length, after.length
        if abs(l1 - l0) > 0.5:
            out.append("{} length {} → {}".format(after.uid, U.length(l0), U.length(l1)))
    c0, c1 = before.centroid, after.centroid
    shift = g.dist(c0, c1)
    if shift > 0.5 and not any("area" in s for s in out):
        out.append("{} moved {} {}".format(after.uid, U.length(shift, 1), compass(c1[0] - c0[0], c1[1] - c0[1])))
    return out


def split_merge(before: UrbanModel, after: UrbanModel, removed: List[str], added: List[str],
                role: str = "parcel", min_cover: float = 0.6) -> List[Dict[str, Any]]:
    """Detect 1→n splits and n→1 merges among removed/added elements of one role (area overlap)."""
    old = [before.get(u) for u in removed]
    new = [after.get(u) for u in added]
    old_e = [e for e in old if e is not None and e.role == role and e.shape == "polygon"]
    new_e = [e for e in new if e is not None and e.role == role and e.shape == "polygon"]
    events: List[Dict[str, Any]] = []
    used_new = set()
    for o in old_e:
        parts = []
        for n in new_e:
            if not g.bounds_overlap(o.bounds(), n.bounds()):
                continue
            inter = g.clip_area(n.pts, o.pts)
            if n.area > 0 and inter / n.area >= min_cover:
                parts.append((n, inter))
        if len(parts) >= 2 and sum(i for _, i in parts) / max(o.area, 1e-9) >= min_cover:
            events.append({"type": "split", "from": [o.uid], "to": [n.uid for n, _ in parts],
                           "text": "{} split into {} ({})".format(o.uid, len(parts), ", ".join(n.uid for n, _ in parts))})
            used_new.update(n.uid for n, _ in parts)
    for n in new_e:
        if n.uid in used_new:
            continue
        parts = []
        for o in old_e:
            if not g.bounds_overlap(o.bounds(), n.bounds()):
                continue
            inter = g.clip_area(o.pts, n.pts)
            if o.area > 0 and inter / o.area >= min_cover:
                parts.append(o)
        if len(parts) >= 2:
            events.append({"type": "merge", "from": [o.uid for o in parts], "to": [n.uid],
                           "text": "{} merged into {}".format(", ".join(o.uid for o in parts), n.uid)})
    return events


def structure_deltas(before_metrics: Dict[str, float], after_metrics: Dict[str, float]) -> List[str]:
    out = []
    pairs = (("intersections", "Street intersections"), ("dead_ends", "Dead-end streets"),
             ("open_space_components", "Separate open-space pieces"))
    for key, label in pairs:
        a, b = before_metrics.get(key), after_metrics.get(key)
        if a is not None and b is not None and int(round(a)) != int(round(b)):
            out.append("{} {} → {}".format(label, int(round(a)), int(round(b))))
    return out
