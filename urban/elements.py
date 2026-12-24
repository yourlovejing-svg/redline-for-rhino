"""Urban design elements: the *meaning* layer on top of Redline's object snapshots.

An Rhino object becomes an :class:`Element` when it carries ``ud.*`` user text (or sits on a ``UD::`` layer):

    ud.id            stable semantic id, survives re-bakes and GUID changes      "P-B4-2"
    ud.stage         stage id from the preset                                     "S7_parcels"
    ud.role          what it is                                                   "parcel", "green_finger", "street"
    ud.class         sub-type (street class, zone kind, ...)                      "collector"
    ud.landuse       program of a parcel / zone                                   "residential"
    ud.typology      building form family                                         "townhouse"
    ud.floors        storeys (buildings)                                          "4"
    ud.width         right-of-way width for street centrelines (m)                "22"
    ud.derived_from  ids this element was generated from, ';'-separated           "B4;ST-C2;ST-L5"
    ud.parcel        parcel a building stands on                                  "P-B4-2"

Plan geometry comes from the snapshot alone (no Rhino needed): closed curves / hatches give exact outlines from the
record's preview polylines, solids give the convex hull of their preview mesh in plan plus a height from the bbox.
That keeps the urban layer usable on any snapshot the plug-in already takes, including the ones stored in a session.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import geom2d as g

Pt = Tuple[float, float]

UD_PREFIX = "ud."
SEMANTIC_KEYS = ("ud.id", "ud.stage", "ud.role", "ud.class", "ud.landuse", "ud.typology", "ud.floors", "ud.width",
                 "ud.derived_from", "ud.parcel", "ud.locked")

# Layer-name fallbacks so a model drawn on "UD::07_Parcels" without user text still works.
LAYER_ROLES = (
    ("site", "site"), ("river", "river"), ("flood", "flood_zone"), ("highway", "highway"),
    ("interchange", "interchange"), ("riverfront", "riverfront_park"), ("finger", "green_finger"),
    ("openspace", "open_space"), ("open_space", "open_space"), ("park", "open_space"), ("street", "street"),
    ("block", "block"), ("parcel", "parcel"), ("building", "building"), ("zone", "zone"), ("finding", "finding"),
    ("center", "district_center"), ("centre", "district_center"),
)

OPEN_SPACE_ROLES = ("green_finger", "riverfront_park", "open_space")
FLOOR_HEIGHT_M = 3.5


@dataclass
class Element:
    uid: str
    obj_id: str
    role: str
    stage: str = ""
    cls: str = ""
    landuse: str = ""
    typology: str = ""
    floors: Optional[int] = None
    width: Optional[float] = None
    derived_from: List[str] = field(default_factory=list)
    parcel: str = ""
    name: str = ""
    layer: str = ""
    shape: str = "none"            # polygon | polyline | point | none
    pts: List[Pt] = field(default_factory=list)
    z0: float = 0.0
    z1: float = 0.0
    locked: bool = False
    extra: Dict[str, str] = field(default_factory=dict)
    _bb: Optional[Tuple[float, float, float, float]] = field(default=None, repr=False, compare=False)

    # -- derived quantities -------------------------------------------------------------------
    @property
    def height(self) -> float:
        return max(0.0, self.z1 - self.z0)

    @property
    def storeys(self) -> int:
        if self.floors is not None:
            return self.floors
        if self.role == "building" and self.height > 0:
            return max(1, int(round(self.height / FLOOR_HEIGHT_M)))
        return 0

    @property
    def area(self) -> float:
        return g.area(self.pts) if self.shape == "polygon" else 0.0

    @property
    def length(self) -> float:
        if self.shape == "polyline":
            return g.perimeter(self.pts, closed=False)
        if self.shape == "polygon":
            return g.perimeter(self.pts, closed=True)
        return 0.0

    @property
    def gfa(self) -> float:
        return self.area * self.storeys if self.role == "building" else 0.0

    @property
    def centroid(self) -> Pt:
        if self.shape == "polygon":
            return g.centroid(self.pts)
        if self.pts:
            return (sum(p[0] for p in self.pts) / len(self.pts), sum(p[1] for p in self.pts) / len(self.pts))
        return (0.0, 0.0)

    def bounds(self) -> Tuple[float, float, float, float]:
        if self._bb is None:
            self._bb = g.bounds(self.pts) if self.pts else (0.0, 0.0, 0.0, 0.0)
        return self._bb

    def label(self) -> str:
        return self.name or self.uid

    def to_dict(self) -> Dict[str, Any]:
        return {"uid": self.uid, "obj_id": self.obj_id, "role": self.role, "stage": self.stage, "cls": self.cls,
                "landuse": self.landuse, "typology": self.typology, "floors": self.storeys, "width": self.width,
                "derived_from": list(self.derived_from), "parcel": self.parcel, "name": self.name,
                "layer": self.layer, "shape": self.shape, "pts": [[round(p[0], 3), round(p[1], 3)] for p in self.pts],
                "z0": self.z0, "z1": self.z1}


# ------------------------------------------------------------------------------------------------ extraction
def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def user_strings(record: Any) -> Dict[str, str]:
    attrs = _get(record, "attrs") or {}
    us = attrs.get("user_strings") if isinstance(attrs, dict) else None
    return {str(k): str(v) for k, v in (us or {}).items()}


def _role_from_layer(layer: str) -> str:
    leaf = (layer or "").lower().replace(" ", "")
    if not leaf.startswith("ud::") and "::ud::" not in leaf:
        return ""
    for key, role in LAYER_ROLES:
        if key in leaf.split("::")[-1] or key in leaf:
            return role
    return ""


def _stage_from_layer(layer: str) -> str:
    parts = (layer or "").split("::")
    for p in parts:
        if len(p) > 3 and p[:2].isdigit() and p[2] == "_":
            return "S{}_{}".format(int(p[:2]), p[3:].lower())
    return ""


def _float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> Optional[int]:
    f = _float(v)
    return int(round(f)) if f is not None else None


def _footprint_from_mesh(v: Sequence[float], f: Sequence[int], tol: float = 1e-3) -> List[Pt]:
    """The outline of a solid's bottom face: boundary edges of the triangles lying at the lowest z.

    Works on the render meshes Rhino gives for extrusions and breps (L, U and courtyard footprints stay exact,
    where a convex hull would add the courtyard and the inside of the L). Returns [] if the bottom is not a
    single closed ring (then the caller falls back to the hull)."""
    n = len(v) // 3
    if n < 3 or len(f) < 3:
        return []
    zmin = min(v[3 * i + 2] for i in range(n))
    low = [abs(v[3 * i + 2] - zmin) <= tol for i in range(n)]
    # weld coincident vertices (meshes repeat corners per face)
    key: Dict[Tuple[int, int], int] = {}
    wid = [0] * n
    for i in range(n):
        k = (int(round(v[3 * i] / tol)), int(round(v[3 * i + 1] / tol)))
        wid[i] = key.setdefault(k, len(key))
    xy: Dict[int, Pt] = {wid[i]: (v[3 * i], v[3 * i + 1]) for i in range(n) if low[i]}
    count: Dict[Tuple[int, int], int] = {}
    for t in range(0, len(f) - 2, 3):
        a, b, c = f[t], f[t + 1], f[t + 2]
        if a >= n or b >= n or c >= n or not (low[a] and low[b] and low[c]):
            continue
        A, B, C = wid[a], wid[b], wid[c]
        if len({A, B, C}) < 3:
            continue
        for e in ((A, B), (B, C), (C, A)):
            k2 = (min(e), max(e))
            count[k2] = count.get(k2, 0) + 1
    edges = [e for e, c in count.items() if c == 1]
    if len(edges) < 3:
        return []
    adj: Dict[int, List[int]] = {}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    if any(len(x) != 2 for x in adj.values()):
        return []
    rings = []
    seen: set = set()
    for s0 in adj:
        if s0 in seen:
            continue
        ring = [s0]
        seen.add(s0)
        prev, cur = s0, adj[s0][0]
        while cur != s0:
            ring.append(cur)
            seen.add(cur)
            nxt = adj[cur][0] if adj[cur][0] != prev else adj[cur][1]
            prev, cur = cur, nxt
            if len(ring) > len(adj):
                return []
        rings.append([xy[i] for i in ring])
    best = max(rings, key=lambda r: abs(g.signed_area(r)))
    return g.clean_ring(best)


def plan_shape(record: Any) -> Tuple[str, List[Pt], float, float]:
    """(shape, plan points, z0, z1) from a record's preview + bbox."""
    kind = _get(record, "kind") or "other"
    bbox = _get(record, "bbox")
    z0 = float(bbox[0][2]) if bbox else 0.0
    z1 = float(bbox[1][2]) if bbox else 0.0
    prev = _get(record, "preview") or {}
    v = list(prev.get("v") or [])
    strips = prev.get("l") or []
    if kind == "curve" and v and not strips:
        strips = [list(range(len(v) // 3))]
    if kind in ("curve", "hatch") and strips and v:
        # outer ring = the longest strip
        best: List[Pt] = []
        for s in strips:
            pts = [(float(v[3 * i]), float(v[3 * i + 1])) for i in s if 3 * i + 1 < len(v)]
            if g.perimeter(pts, closed=False) > g.perimeter(best, closed=False):
                best = pts
        if len(best) >= 2:
            closed = g.dist(best[0], best[-1]) <= max(1e-6, 1e-6 * g.perimeter(best, closed=False))
            if closed or kind == "hatch":
                ring = g.clean_ring(best)
                if len(ring) >= 3:
                    return "polygon", ring, z0, z1
            return "polyline", list(best), z0, z1
    if kind == "point" and len(v) >= 3:
        return "point", [(float(v[0]), float(v[1]))], z0, z1
    if v and kind in ("brep", "extrusion", "mesh", "subd"):
        ring = _footprint_from_mesh(v, prev.get("f") or [])
        if len(ring) >= 3:
            return "polygon", ring, z0, z1
        hull = g.convex_hull([(v[i], v[i + 1]) for i in range(0, len(v) - 2, 3)])
        if len(hull) >= 3:
            return "polygon", hull, z0, z1
    if bbox:
        (x0, y0, _), (x1, y1, _) = bbox
        if kind == "point" or (abs(x1 - x0) < 1e-9 and abs(y1 - y0) < 1e-9):
            return "point", [(x0, y0)], z0, z1
        if kind == "curve":
            return "polyline", [(x0, y0), (x1, y1)], z0, z1
        return "polygon", g.rect(x0, y0, x1, y1), z0, z1
    return "none", [], z0, z1


def element_from_record(record: Any) -> Optional[Element]:
    us = user_strings(record)
    layer = _get(record, "layer") or ""
    role = us.get("ud.role") or _role_from_layer(layer)
    if not role:
        return None
    shape, pts, z0, z1 = plan_shape(record)
    obj_id = _get(record, "id") or ""
    uid = us.get("ud.id") or obj_id
    extra = {k: v for k, v in us.items() if k.startswith(UD_PREFIX) and k not in SEMANTIC_KEYS}
    return Element(
        uid=uid, obj_id=obj_id, role=role,
        stage=us.get("ud.stage") or _stage_from_layer(layer),
        cls=us.get("ud.class", ""), landuse=us.get("ud.landuse", ""), typology=us.get("ud.typology", ""),
        floors=_int(us.get("ud.floors")), width=_float(us.get("ud.width")),
        derived_from=[s.strip() for s in (us.get("ud.derived_from") or "").replace(",", ";").split(";") if s.strip()],
        parcel=us.get("ud.parcel", ""), name=_get(record, "name") or "", layer=layer,
        shape=shape, pts=pts, z0=z0, z1=z1, locked=(us.get("ud.locked", "").lower() in ("1", "true", "yes")),
        extra=extra,
    )


class UrbanModel(object):
    """All elements of one snapshot, indexed by uid / object id / role."""

    def __init__(self, elements: Sequence[Element]):
        self.elements: Dict[str, Element] = {}
        self.by_obj: Dict[str, Element] = {}
        for e in sorted(elements, key=lambda e: (e.uid, e.obj_id)):
            uid = e.uid
            if uid in self.elements:            # duplicate ud.id: keep both, disambiguate the second
                uid = "{}#{}".format(e.uid, e.obj_id[:6])
                e.uid = uid
            self.elements[uid] = e
            self.by_obj[e.obj_id] = e
        self._net: Any = None

    @classmethod
    def from_snapshot(cls, snapshot: Any) -> "UrbanModel":
        objs = _get(snapshot, "objects") or {}
        out = []
        for rec in objs.values():
            e = element_from_record(rec)
            if e is not None:
                out.append(e)
        return cls(out)

    def __len__(self) -> int:
        return len(self.elements)

    def get(self, uid: str) -> Optional[Element]:
        return self.elements.get(uid)

    def of(self, *roles: str) -> List[Element]:
        return [e for e in self.elements.values() if e.role in roles]

    def open_spaces(self) -> List[Element]:
        return [e for e in self.of(*OPEN_SPACE_ROLES) if e.shape == "polygon"]

    def streets(self, public_only: bool = True) -> List[Element]:
        return [e for e in self.of("street") if e.shape in ("polyline", "polygon")]

    def parcels(self) -> List[Element]:
        return [e for e in self.of("parcel") if e.shape == "polygon"]

    def buildings(self) -> List[Element]:
        return [e for e in self.of("building") if e.shape == "polygon"]

    def site(self) -> Optional[Element]:
        s = [e for e in self.of("site") if e.shape == "polygon"]
        return max(s, key=lambda e: e.area) if s else None

    def site_area(self) -> float:
        s = self.site()
        if s is not None:
            return s.area
        pts = [p for e in self.elements.values() for p in e.pts]
        if not pts:
            return 0.0
        x0, y0, x1, y1 = g.bounds(pts)
        return (x1 - x0) * (y1 - y0)

    def parcel_of(self, e: Element) -> Optional[Element]:
        """The parcel a building stands on: its ud.parcel, else the parcel containing its centroid."""
        if e.parcel:
            p = self.get(e.parcel)
            if p is not None:
                return p
        c = e.centroid
        for p in self.parcels():
            if g.bounds_overlap(p.bounds(), (c[0], c[1], c[0], c[1])) and g.point_in_polygon(c, p.pts):
                return p
        return None

    def landuse_of(self, e: Element) -> str:
        if e.landuse:
            return e.landuse
        if e.role == "building":
            p = self.parcel_of(e)
            return p.landuse if p is not None else ""
        return ""

    def phase_of(self, e: Element) -> str:
        """ud.phase of the element, else of its parcel, else of the phase zone that contains it."""
        ph = e.extra.get("ud.phase", "")
        if ph:
            return ph
        if e.role == "building":
            p = self.parcel_of(e)
            if p is not None and p.extra.get("ud.phase"):
                return p.extra["ud.phase"]
        c = e.centroid
        for z in self.of("phase", "zone"):
            zp = z.extra.get("ud.phase", "")
            if zp and z.shape == "polygon" and g.point_in_polygon(c, z.pts):
                return zp
        return ""

    def center(self) -> Optional[Pt]:
        c = self.of("district_center")
        if c:
            return c[0].centroid
        s = self.site()
        return s.centroid if s else None

    # -- street network ------------------------------------------------------------------------
    def network(self) -> Tuple[List[Pt], List[Tuple[int, int, float, int]], List[Element]]:
        if self._net is None:
            streets = [e for e in self.streets() if e.shape == "polyline" and e.cls != "highway"]
            lines = [e.pts for e in streets]
            nodes, edges = g.split_network(lines, snap=1.0)
            self._net = (nodes, edges, streets)
        return self._net
