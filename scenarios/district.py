"""Scenario s4: a Manila-region live-work district, drawn stage by stage with ud.* metadata.

A 65 ha greenfield site between an elevated tollway (south, with an interchange to the east) and a river (north)
that nobody can reach today. The scheme follows a designer's sequence:

    S0 base       site, river, 100-year flood zone, tollway, interchange ramps
    S3 big idea   "open the river to the district" — findings + district centre
    S4 zones      employment band along the tollway, living toward the river
    S5 open space riverfront park + four green fingers perpendicular to the river (35 m)
    S6 streets    frontage road, employment boulevard, central avenue, collectors, locals, riverfront drive
    S7 parcels    blocks (derived from their four streets) split into parcels
    S8 land use   industrial / light industrial / office / mixed use / residential by position
    S9 buildings  towers at the centre → mid-rise → townhouses → single-family at the edges, low along the river

Then a "yield-maximising" agent session that a designer should NOT accept blindly:
    1. narrows green finger GF-3 from 35 m to 18 m to widen the neighbouring blocks
    2. adds two 24-storey riverside towers inside the riverfront park (and the flood zone)
    3. moves collector ST-C2 12 m north "to enlarge the southern blocks"
    4. rezones three light-industrial parcels next to homes to heavy industrial

Everything is plain data (backend-neutral), like scenarios/spec.py. Python 3.9, std-lib only.
"""
from __future__ import annotations

import copy
import math
import uuid
from typing import Any, Dict, List, Optional, Tuple

NAMESPACE = uuid.UUID("6f1c2b8e-3d0a-4c55-9b7e-a9e1c0de0004")
SCENARIO = "s4_district"

SITE_W, SITE_H = 900.0, 720.0
RIVER_PARK_Y = 660.0          # riverfront park from here to the site's north edge
FINGER_W = 35.0
FINGER_X = (135.0, 345.0, 555.0, 765.0)
CENTER = (450.0, 232.0)

# N–S streets: x, uid, class, width, name
NS_STREETS = [
    (30.0, "ST-W", "local", 14.0, "West Lane"),
    (240.0, "ST-C1", "collector", 20.0, "Collector 1"),
    (450.0, "ST-A", "avenue", 26.0, "Central Avenue"),
    (660.0, "ST-C3", "collector", 20.0, "Collector 3"),
    (870.0, "ST-E", "local", 14.0, "East Lane"),
]
# E–W streets: y, uid, class, width, name
EW_STREETS = [
    (8.0, "ST-F", "local", 16.0, "Frontage Road"),
    (90.0, "ST-L1", "local", 16.0, "Works Lane"),
    (200.0, "ST-B", "boulevard", 22.0, "Employment Boulevard"),
    (310.0, "ST-L2", "local", 14.0, "Lane 2"),
    (420.0, "ST-C2", "collector", 20.0, "Collector 2"),
    (530.0, "ST-L3", "local", 14.0, "Lane 3"),
    (653.0, "ST-R", "local", 14.0, "Riverfront Drive"),
]
EXTRA_NS = [  # employment-zone service lanes (y from frontage road to the boulevard)
    (135.0, "ST-S1", "local", 14.0, "Service Lane 1"),
    (765.0, "ST-S2", "local", 14.0, "Service Lane 2"),
]

LAYERS = [
    ("UD", [0, 0, 0]),
    ("UD::00_Base", [120, 120, 120]),
    ("UD::00_Base::Site", [60, 60, 60]),
    ("UD::00_Base::Water", [70, 130, 200]),
    ("UD::00_Base::Flood", [120, 170, 230]),
    ("UD::00_Base::Tollway", [90, 90, 90]),
    ("UD::03_BigIdea", [200, 60, 60]),
    ("UD::04_Zones", [200, 200, 200]),
    ("UD::05_OpenSpace", [70, 150, 80]),
    ("UD::06_Streets", [40, 40, 40]),
    ("UD::07_Parcels", [150, 150, 150]),
    ("UD::07_Parcels::Blocks", [110, 110, 110]),
    ("UD::09_Buildings", [230, 230, 225]),
]

LANDUSE_COLORS = {
    "residential": (246, 212, 120), "mixed_use": (226, 140, 80), "office": (170, 120, 200),
    "light_industrial": (190, 160, 210), "industrial": (150, 110, 170), "commercial": (220, 90, 90),
    "civic": (90, 140, 210),
}
TYPOLOGY = {  # typology: (floors, inset m, footprint mode)
    "tower": (22, 8.0, "point"), "midrise": (8, 5.0, "bar"), "townhouse": (3, 3.0, "bar"),
    "single_family": (2, 4.0, "houses"), "shed": (2, 10.0, "bar"), "office": (6, 8.0, "bar"),
}


def oid(key: str) -> str:
    return str(uuid.uuid5(NAMESPACE, SCENARIO + "/" + key))


def _closed(pts: List[Tuple[float, float]], z: float = 0.0) -> List[List[float]]:
    out = [[float(x), float(y), z] for x, y in pts]
    out.append(list(out[0]))
    return out


def _rect(x0: float, y0: float, x1: float, y1: float) -> List[Tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _spec(key: str, layer: str, name: str, geom: Dict[str, Any], user: Dict[str, Any],
          color: Optional[Tuple[int, int, int]] = None) -> Dict[str, Any]:
    return {"key": key, "id": oid(key), "layer": layer, "name": name, "color": list(color) if color else None,
            "geom": geom, "user": {k: str(v) for k, v in user.items()}}


def _curve(key, layer, name, pts2d, user, closed=True, color=None, z=0.0):
    pts = _closed(pts2d, z) if closed else [[float(x), float(y), z] for x, y in pts2d]
    return _spec(key, layer, name, {"type": "polyline", "points": pts}, user, color)


def _ext(key, layer, name, fp, height, user, color=None):
    return _spec(key, layer, name, {"type": "extrusion", "footprint": [[x, y] for x, y in fp], "z0": 0.0,
                                     "height": float(height)}, user, color)


def _flood_edge(x: float) -> float:
    return 654.0 + 4.0 * math.sin(x / 95.0) + 2.0 * math.sin(x / 31.0)


def _river_y(x: float) -> float:
    return 765.0 + 14.0 * math.sin(x / 130.0)


# ------------------------------------------------------------------------------------------------ baseline
def baseline() -> List[Dict[str, Any]]:
    S: List[Dict[str, Any]] = []
    # S0 base ---------------------------------------------------------------------------------------
    S.append(_curve("site", "UD::00_Base::Site", "Site boundary (64.8 ha)", _rect(0, 0, SITE_W, SITE_H),
                    {"ud.id": "SITE", "ud.role": "site", "ud.stage": "S0_base", "ud.locked": "1"}))
    river = [(x, _river_y(x)) for x in range(-60, 961, 30)]
    S.append(_curve("river", "UD::00_Base::Water", "Pasig tributary (centreline, ~60 m wide)", river,
                    {"ud.id": "RIVER", "ud.role": "river", "ud.stage": "S0_base", "ud.width": 60,
                     "ud.locked": "1"}, closed=False))
    flood = [(x, _flood_edge(x)) for x in range(0, 901, 25)] + [(900, 820), (0, 820)]
    S.append(_curve("flood", "UD::00_Base::Flood", "100-year flood extent (UP NOAH, to verify)", flood,
                    {"ud.id": "FLOOD-100", "ud.role": "flood_zone", "ud.stage": "S0_base",
                     "ud.source": "UP NOAH 100-yr (illustrative)", "ud.locked": "1"}))
    S.append(_curve("tollway", "UD::00_Base::Tollway", "Tollway (elevated)", [(-80, -30), (980, -30)],
                    {"ud.id": "TOLLWAY", "ud.role": "highway", "ud.class": "highway", "ud.stage": "S0_base",
                     "ud.width": 30, "ud.locked": "1"}, closed=False))
    ramp = [(620, -30), (700, -26), (760, -12), (790, 0), (800, 8)]
    S.append(_curve("ramp", "UD::00_Base::Tollway", "Interchange ramp (motorway_link)", ramp,
                    {"ud.id": "RAMP-E", "ud.role": "interchange", "ud.class": "highway", "ud.stage": "S0_base",
                     "ud.width": 10, "ud.locked": "1"}, closed=False))
    # S3 big idea ------------------------------------------------------------------------------------
    S.append(_spec("center", "UD::03_BigIdea", "District centre", {"type": "point", "location": [CENTER[0],
                                                                                              CENTER[1], 0]},
                   {"ud.id": "CENTRE", "ud.role": "district_center", "ud.stage": "S3_big_idea"}))
    for i, (x, y, text) in enumerate([(450, 700, "River is cut off: no public bank for 2 km"),
                                      (800, 30, "Interchange 350 m east: trucks + jobs"),
                                      (120, 380, "E–W grain: fingers run N–S for breeze + shade")]):
        S.append(_spec("finding%d" % (i + 1), "UD::03_BigIdea", "Finding %d" % (i + 1),
                       {"type": "point", "location": [x, y, 0]},
                       {"ud.id": "F%d" % (i + 1), "ud.role": "finding", "ud.stage": "S3_big_idea",
                        "ud.text": text}))
    # S4 zones ---------------------------------------------------------------------------------------
    S.append(_curve("zone_emp", "UD::04_Zones", "Employment band", _rect(0, 0, SITE_W, 200),
                    {"ud.id": "Z-EMP", "ud.role": "zone", "ud.class": "employment", "ud.stage": "S4_zones",
                     "ud.derived_from": "F2"}))
    S.append(_curve("zone_live", "UD::04_Zones", "Living quarter", _rect(0, 200, SITE_W, RIVER_PARK_Y),
                    {"ud.id": "Z-LIVE", "ud.role": "zone", "ud.class": "living", "ud.stage": "S4_zones",
                     "ud.derived_from": "F1"}))
    # S5 open space ----------------------------------------------------------------------------------
    S.append(_curve("park", "UD::05_OpenSpace", "Riverfront park", _rect(0, RIVER_PARK_Y, SITE_W, SITE_H),
                    {"ud.id": "RP", "ud.role": "riverfront_park", "ud.stage": "S5_open_space",
                     "ud.derived_from": "F1;RIVER"}, color=(80, 170, 90)))
    for i, cx in enumerate(FINGER_X):
        S.append(_curve("gf%d" % (i + 1), "UD::05_OpenSpace", "Green finger GF-%d" % (i + 1),
                        _rect(cx - FINGER_W / 2, 200, cx + FINGER_W / 2, RIVER_PARK_Y),
                        {"ud.id": "GF-%d" % (i + 1), "ud.role": "green_finger", "ud.stage": "S5_open_space",
                         "ud.derived_from": "RP;Z-LIVE"}, color=(80, 170, 90)))
    # S6 streets ------------------------------------------------------------------------------------
    for x, uid, cls, w, name in NS_STREETS:
        S.append(_curve("st_" + uid, "UD::06_Streets", name, [(x, 0), (x, 653)],
                        {"ud.id": uid, "ud.role": "street", "ud.class": cls, "ud.width": w,
                         "ud.stage": "S6_streets"}, closed=False))
    for x, uid, cls, w, name in EXTRA_NS:
        S.append(_curve("st_" + uid, "UD::06_Streets", name, [(x, 8), (x, 200)],
                        {"ud.id": uid, "ud.role": "street", "ud.class": cls, "ud.width": w,
                         "ud.stage": "S6_streets"}, closed=False))
    for y, uid, cls, w, name in EW_STREETS:
        S.append(_curve("st_" + uid, "UD::06_Streets", name, [(0, y), (SITE_W, y)],
                        {"ud.id": uid, "ud.role": "street", "ud.class": cls, "ud.width": w,
                         "ud.stage": "S6_streets"}, closed=False))
    # S7–S9 blocks, parcels, buildings -----------------------------------------------------------------
    S.extend(_blocks_parcels_buildings())
    return S


def _edge(streets, pos, side):
    """Inner edge of the street at coordinate pos (side +1: edge above/right, -1: below/left)."""
    for p, uid, _, w, _ in streets:
        if abs(p - pos) < 1e-6:
            return p + side * w / 2.0, uid
    raise KeyError(pos)


def _typology_for(use: str, d: float, near_river: bool) -> str:
    if use == "industrial" or use == "light_industrial":
        return "shed"
    if use == "office":
        return "office"
    if d < 190:
        t = "tower"
    elif d < 330:
        t = "midrise"
    elif d < 520:
        t = "townhouse"
    else:
        t = "single_family"
    if near_river and t in ("tower", "midrise"):
        t = "midrise"
    return t


def _blocks_parcels_buildings() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    ns = NS_STREETS
    ew = EW_STREETS
    xs = [s[0] for s in ns]
    # employment band: rows between frontage road / works lane / boulevard; columns between N–S streets,
    # split again by the service lanes in the outer columns.
    emp_rows = [(8.0, 90.0), (90.0, 200.0)]
    live_rows = [(200.0, 310.0), (310.0, 420.0), (420.0, 530.0), (530.0, 653.0)]
    all_ns = sorted(ns + [(e[0], e[1], e[2], e[3], e[4]) for e in EXTRA_NS], key=lambda s: s[0])
    bi = 0
    for ri, (ya, yb) in enumerate(emp_rows):
        y0, s_lo = _edge(ew, ya, +1)
        y1, s_hi = _edge(ew, yb, -1)
        for ci in range(len(all_ns) - 1):
            xa, xb = all_ns[ci][0], all_ns[ci + 1][0]
            x0, s_l = _edge(all_ns, xa, +1)
            x1, s_r = _edge(all_ns, xb, -1)
            bi += 1
            bid = "B-E%d-%d" % (ri + 1, ci + 1)
            out.append(_curve("blk_" + bid, "UD::07_Parcels::Blocks", "Block " + bid, _rect(x0, y0, x1, y1),
                              {"ud.id": bid, "ud.role": "block", "ud.stage": "S7_parcels",
                               "ud.derived_from": ";".join([s_lo, s_hi, s_l, s_r])}))
            # parcels: two across the width
            mid = (x0 + x1) / 2.0
            for pj, (px0, px1) in enumerate(((x0, mid), (mid, x1))):
                pid = "P-%s-%d" % (bid[2:], pj + 1)
                cx = (px0 + px1) / 2.0
                if ri == 0:
                    use = "industrial"
                else:
                    use = "office" if abs(cx - CENTER[0]) < 150 else "light_industrial"
                out.extend(_parcel_and_buildings(pid, bid, _rect(px0, y0, px1, y1), use))
    for ri, (ya, yb) in enumerate(live_rows):
        y0, s_lo = _edge(ew, ya, +1)
        y1, s_hi = _edge(ew, yb, -1)
        for ci in range(len(ns) - 1):
            xa, xb = xs[ci], xs[ci + 1]
            x0, s_l = _edge(ns, xa, +1)
            x1, s_r = _edge(ns, xb, -1)
            fx = FINGER_X[ci]
            halves = [(x0, fx - FINGER_W / 2, s_l, "GF-%d" % (ci + 1)), (fx + FINGER_W / 2, x1, "GF-%d" % (ci + 1), s_r)]
            for hj, (bx0, bx1, side_a, side_b) in enumerate(halves):
                bid = "B%d-%d%s" % (ri + 1, ci + 1, "ab"[hj])
                out.append(_curve("blk_" + bid, "UD::07_Parcels::Blocks", "Block " + bid,
                                  _rect(bx0, y0, bx1, y1),
                                  {"ud.id": bid, "ud.role": "block", "ud.stage": "S7_parcels",
                                   "ud.derived_from": ";".join([s_lo, s_hi, side_a, side_b])}))
                ymid = (y0 + y1) / 2.0
                xmid = (bx0 + bx1) / 2.0
                for pj, (px0, py0, px1, py1, street) in enumerate((
                        (bx0, y0, xmid, ymid, s_lo), (xmid, y0, bx1, ymid, s_lo),
                        (bx0, ymid, xmid, y1, s_hi), (xmid, ymid, bx1, y1, s_hi))):
                    pid = "P-%s-%d" % (bid[1:], pj + 1)
                    cx, cy = (px0 + px1) / 2.0, (py0 + py1) / 2.0
                    d = math.hypot(cx - CENTER[0], cy - CENTER[1])
                    use = "mixed_use" if d < 190 else "residential"
                    out.extend(_parcel_and_buildings(pid, bid, _rect(px0, py0, px1, py1), use, street,
                                                     near_river=(py1 > 600)))
    return out


def _inset(fp, d):
    xs = [p[0] for p in fp]
    ys = [p[1] for p in fp]
    return _rect(min(xs) + d, min(ys) + d, max(xs) - d, max(ys) - d)


def _parcel_and_buildings(pid: str, bid: str, fp, use: str, street: str = "", near_river: bool = False):
    out = []
    cx = sum(p[0] for p in fp) / 4.0
    cy = sum(p[1] for p in fp) / 4.0
    d = math.hypot(cx - CENTER[0], cy - CENTER[1])
    derived = bid + (";" + street if street else "")
    out.append(_curve("par_" + pid, "UD::07_Parcels", "Parcel " + pid, fp,
                      {"ud.id": pid, "ud.role": "parcel", "ud.stage": "S7_parcels", "ud.landuse": use,
                       "ud.derived_from": derived}, color=LANDUSE_COLORS.get(use)))
    typ = _typology_for(use, d, near_river)
    floors, inset, mode = TYPOLOGY[typ]
    if near_river:
        floors = min(floors, 5)
    if typ == "tower":
        floors = int(round(26 - d / 12.0))
    base = _inset(fp, inset)
    xs = [p[0] for p in base]
    ys = [p[1] for p in base]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    shapes = []
    if mode == "point":
        s = min(30.0, w, h)
        mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        shapes.append(_rect(mx - s / 2, my - s / 2, mx + s / 2, my + s / 2))
    elif mode == "houses":
        hw = min(13.0, (w - 4) / 2)
        hd = min(15.0, h)
        my = (min(ys) + max(ys)) / 2
        shapes.append(_rect(min(xs), my - hd / 2, min(xs) + hw, my + hd / 2))
        shapes.append(_rect(max(xs) - hw, my - hd / 2, max(xs), my + hd / 2))
    else:
        if typ in ("townhouse", "midrise") and h > 18:
            depth = 14.0 if typ == "townhouse" else 18.0
            shapes.append(_rect(min(xs), min(ys), max(xs), min(ys) + depth))
        else:
            shapes.append(base)
    for k, shp in enumerate(shapes):
        bid2 = "BLD-%s%s" % (pid[2:], "" if len(shapes) == 1 else "abc"[k])
        out.append(_ext("bld_" + bid2, "UD::09_Buildings", "%s %s" % (typ.replace("_", " ").title(), bid2),
                        shp, floors * 3.5,
                        {"ud.id": bid2, "ud.role": "building", "ud.stage": "S9_buildings", "ud.typology": typ,
                         "ud.floors": floors, "ud.parcel": pid, "ud.derived_from": pid}))
    return out


# ------------------------------------------------------------------------------------------------ agent session
AGENT_BRIEF = ("Increase sellable floor area by about 15% without changing the site boundary. Use the riverfront, "
               "make blocks bigger where you can, and let heavier industry use the land next to the boulevard.")


def session() -> List[Dict[str, Any]]:
    """The yield-maximising agent's steps (ops keyed by spec key)."""
    cx = FINGER_X[2]
    narrow = _rect(cx - 9.0, 200, cx + 9.0, RIVER_PARK_Y)
    towers = []
    for i, x in enumerate((700.0, 790.0)):
        towers.append({"op": "add", "spec": _ext("agent_tower%d" % (i + 1), "UD::09_Buildings",
                                                 "Riverside Tower %d" % (i + 1),
                                                 _rect(x, 668, x + 34, 702), 24 * 3.5,
                                                 {"ud.id": "BLD-RIVER-%d" % (i + 1), "ud.role": "building",
                                                  "ud.stage": "S9_buildings", "ud.typology": "tower",
                                                  "ud.floors": 24, "ud.landuse": "residential",
                                                  "ud.derived_from": "RP"})})
    rezone = ["par_P-E2-%d-%d" % (c, h) for c, h in ((2, 1), (2, 2), (3, 2))]
    return [
        {"label": "Widen blocks along GF-3", "ops": [{"op": "set_points", "key": "gf3", "points": narrow}]},
        {"label": "Add riverside towers", "ops": towers},
        {"label": "Realign Collector 2", "ops": [{"op": "translate", "key": "st_ST-C2", "vector": [0, 12, 0]}]},
        {"label": "Rezone for heavier industry",
         "ops": [{"op": "set_user", "key": k, "values": {"ud.landuse": "industrial"},
                  "color": list(LANDUSE_COLORS["industrial"])} for k in rezone]},
    ]


def apply_session(specs: List[Dict[str, Any]], steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by = {s["key"]: copy.deepcopy(s) for s in specs}
    order = [s["key"] for s in specs]
    for st in steps:
        for op in st["ops"]:
            if op["op"] == "add":
                by[op["spec"]["key"]] = copy.deepcopy(op["spec"])
                order.append(op["spec"]["key"])
            elif op["op"] == "set_points":
                g = by[op["key"]]["geom"]
                g["points"] = _closed(op["points"], g["points"][0][2])
            elif op["op"] == "translate":
                dx, dy, dz = op["vector"]
                g = by[op["key"]]["geom"]
                if g["type"] == "polyline":
                    g["points"] = [[p[0] + dx, p[1] + dy, p[2] + dz] for p in g["points"]]
                elif g["type"] == "extrusion":
                    g["footprint"] = [[p[0] + dx, p[1] + dy] for p in g["footprint"]]
                    g["z0"] += dz
            elif op["op"] == "set_user":
                by[op["key"]]["user"].update({k: str(v) for k, v in op["values"].items()})
                if op.get("color"):
                    by[op["key"]]["color"] = op["color"]
            elif op["op"] == "delete":
                by.pop(op["key"], None)
            else:
                raise ValueError(op["op"])
    return [by[k] for k in order if k in by]


# ------------------------------------------------------------------------------------------------ records
def _bbox_of(geom):
    if geom["type"] == "polyline":
        pts = geom["points"]
        return [[min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]]
    if geom["type"] == "extrusion":
        xs = [p[0] for p in geom["footprint"]]
        ys = [p[1] for p in geom["footprint"]]
        return [[min(xs), min(ys), geom["z0"]], [max(xs), max(ys), geom["z0"] + geom["height"]]]
    if geom["type"] == "point":
        p = geom["location"]
        return [list(p), list(p)]
    raise ValueError(geom["type"])


def _ear_clip(poly):
    """Triangulate a simple polygon (index triples into poly)."""
    n = len(poly)
    area = sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n))
    idx = list(range(n)) if area > 0 else list(range(n))[::-1]
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    def inside(p, a, b, c):
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0
    out = []
    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        m = len(idx)
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if cross(a, b, c) <= 1e-12:
                continue
            if any(inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            out.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            # no ear: drop a (near-)collinear vertex and go on
            m = len(idx)
            k = min(range(m), key=lambda k: abs(cross(poly[idx[k - 1]], poly[idx[k]], poly[idx[(k + 1) % m]])))
            idx.pop(k)
    if len(idx) == 3:
        out.append(tuple(idx))
    return out


def _preview(geom):
    if geom["type"] == "polyline":
        v = [c for p in geom["points"] for c in p]
        return {"v": v, "f": [], "l": [list(range(len(geom["points"])))]}
    if geom["type"] == "extrusion":
        fp = geom["footprint"]
        z0, z1 = geom["z0"], geom["z0"] + geom["height"]
        v = [c for p in fp for c in (p[0], p[1], z0)] + [c for p in fp for c in (p[0], p[1], z1)]
        n = len(fp)
        f: List[int] = []
        for i in range(n):
            j = (i + 1) % n
            f += [i, j, n + j, i, n + j, n + i]
        for a, b, c in _ear_clip([(p[0], p[1]) for p in fp]):
            f += [a, c, b, n + a, n + b, n + c]
        return {"v": v, "f": f}
    if geom["type"] == "point":
        return {"v": list(geom["location"]), "f": []}
    return None


def to_records(specs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Specs -> {id: ObjectRecord-like dict} with previews in the adapter's format (for tests / reports)."""
    import hashlib
    import json
    out = {}
    for s in specs:
        g = s["geom"]
        kind = {"polyline": "curve", "extrusion": "extrusion", "point": "point"}[g["type"]]
        attrs = {"color": (list(s["color"]) + [255]) if s.get("color") else None,
                 "color_source": "object" if s.get("color") else "layer",
                 "user_strings": dict(s.get("user") or {})}
        gh = hashlib.sha1(json.dumps(g, sort_keys=True).encode()).hexdigest()
        bb = _bbox_of(g)
        dims = sorted(round(bb[1][i] - bb[0][i], 3) for i in range(3))
        out[s["id"]] = {"id": s["id"], "kind": kind, "layer": s["layer"], "name": s["name"], "attrs": attrs,
                        "bbox": bb, "geom_hash": gh, "attr_hash": "",
                        "shape_sig": {"kind": kind, "dims": dims}, "payload": "", "preview": _preview(g)}
    return out


def snapshot(specs: List[Dict[str, Any]]):
    from core.model import ObjectRecord, Snapshot
    recs = {k: ObjectRecord.from_dict(v) for k, v in to_records(specs).items()}
    return Snapshot(taken_at="2026-12-20T00:00:00", doc_name="s4_district.3dm", units="Meters", tolerance=0.001,
                    objects=recs)


def steps_for(specs_before: List[Dict[str, Any]], steps: List[Dict[str, Any]]):
    from core.model import Step
    out = []
    for i, st in enumerate(steps):
        touched = []
        for op in st["ops"]:
            if op["op"] == "add":
                touched.append(op["spec"]["id"])
            elif "key" in op:
                touched.append(oid(op["key"]))
        out.append(Step(step_id="s%d" % (i + 1), label=st["label"], started_at="", ended_at="", touched=touched,
                        source="command"))
    return out
