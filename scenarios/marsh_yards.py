"""Scenario s6: Marsh Yards, a fictional 84-acre rail-yard redevelopment used as the plug-in's public test case.

Everything here is invented: the site, the street names, the program and the limits. What is realistic is the *kind* of
approval it imitates, a phased master plan in a US city: floor area capped phase by phase, one total, one FAR, heights
that step down to the houses across the street, first floors above a flood elevation, and a common that has to stay whole.

The plan is a fan. Streets run along arcs and radii around a point far to the south, so ``at(col, row)`` turns grid
coordinates into metres and every block, park and building follows from it:

    row 0      Alder Street (existing, houses on the far side) with townhouses facing it, a midrise bar behind
    rows 1-3   blocks of L-shaped and bar buildings around courtyards, towers at the corners of the Common
    row 4      Creek Walk, a park along Mill Creek
    columns    eight, two per phase; the Common takes the middle of phases 2 and 3

Coordinates: metres, y north. Elevations in feet above a made-up city datum; grade is 10 ft. Python 3.9, std-lib only.
"""
from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List, Optional, Tuple

from scenarios import district as D

NAMESPACE = uuid.UUID("6f1c2b8e-3d0a-4c55-9b7e-a9e1c0de0006")
SCENARIO = "s6_marsh_yards"
DOC_NAME = "marsh_yards.3dm"
PRESET = "us_phased_master_plan"

FT = 0.3048
SF = FT * FT
GRADE = 10.0 * FT
FFE_RES, FFE_NON = 13.0 * FT, 12.0 * FT      # first floors
GROUND, FLOOR, TOWNHOUSE = 4.0, 3.2, 3.35    # storey heights
OFFICE = 4.1

Pt = Tuple[float, float]

RADIUS, SPREAD = 1350.0, 0.56                # the fan
COLS = 8
ROWS = (0.0, 62.0, 150.0, 238.0, 326.0, 392.0)      # distance from Alder Street to each row line
NS_W, EW_W, EDGE_W = 18.0, 20.0, 18.0
ROW_STREETS = ((62.0, "ST-CARDER", "Carder Street"), (150.0, "ST-FOUNDRY", "Foundry Street"),
               (238.0, "ST-SIGNAL", "Signal Street"), (326.0, "ST-CREEK", "Creek Drive"))
COL_NAMES = ("West Lane", "Loom Street", "Tannery Way", "Carriage Street", "Common Way", "Switch Street", "Tidewater Way",
             "Dock Street", "East Lane")
COMMON = (3, 5, 62.0, 238.0)                 # columns 3-4, between Carder and Signal

LAYERS = [
    ("UD", [0, 0, 0]), ("UD::00_Base", [120, 120, 120]), ("UD::00_Base::Site", [60, 60, 60]),
    ("UD::00_Base::Water", [70, 130, 200]), ("UD::00_Base::Transit", [30, 80, 200]),
    ("UD::00_Base::Existing streets", [110, 110, 110]), ("UD::00_Base::Context", [185, 185, 180]),
    ("UD::04_Phases", [200, 200, 200]), ("UD::05_OpenSpace", [70, 150, 80]), ("UD::06_Streets", [40, 40, 40]),
    ("UD::07_Parcels", [150, 150, 150]), ("UD::09_Buildings", [230, 230, 225]),
]
COLOR = {"residential": (246, 212, 120), "office": (180, 150, 215), "retail": (226, 110, 90)}


# ------------------------------------------------------------------------------------------------ geometry
def at(col: float, d: float) -> Pt:
    """Column line (0-8) and distance from Alder Street -> metres."""
    a = (col / COLS - 0.5) * SPREAD
    r = RADIUS + d
    return (r * math.sin(a), r * math.cos(a) - RADIUS)


def _arc(c0: float, c1: float, d: float, step: float = 0.25) -> List[Pt]:
    n = max(1, int(math.ceil(abs(c1 - c0) / step)))
    return [at(c0 + (c1 - c0) * i / n, d) for i in range(n + 1)]


def _sector(c0: float, c1: float, d0: float, d1: float) -> List[Pt]:
    return _ccw(_arc(c0, c1, d0) + _arc(c1, c0, d1))


def _col_m(d: float) -> float:
    """Metres per column at distance ``d``."""
    return (RADIUS + d) * SPREAD / COLS


def _area(pts: List[Pt]) -> float:
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
               for i in range(len(pts))) / 2.0


def _ccw(pts: List[Pt]) -> List[Pt]:
    return pts if _area(pts) > 0 else pts[::-1]


def _creek(col: float) -> Pt:
    return at(col, ROWS[-1] + 17.0 + 5.0 * math.sin(col * 1.7) + 2.0 * math.sin(col * 4.1))


def oid(key: str) -> str:
    return str(uuid.uuid5(NAMESPACE, SCENARIO + "/" + key))


def _spec(key: str, layer: str, name: str, geom: Dict[str, Any], user: Dict[str, Any],
          color: Optional[Tuple[int, int, int]] = None) -> Dict[str, Any]:
    return {"key": key, "id": oid(key), "layer": layer, "name": name, "color": list(color) if color else None,
            "geom": geom, "user": {k: str(v) for k, v in user.items()}}


def _curve(key: str, layer: str, name: str, pts: List[Pt], user: Dict[str, Any], closed: bool = True,
           color: Any = None, z: float = 0.0) -> Dict[str, Any]:
    p = [[x, y, z] for x, y in pts]
    return _spec(key, layer, name, {"type": "polyline", "points": p + [list(p[0])] if closed else p}, user, color)


def _ext(key: str, name: str, fp: List[Pt], z0: float, height: float, user: Dict[str, Any], color: Any = None,
         layer: str = "UD::09_Buildings") -> Dict[str, Any]:
    return _spec(key, layer, name, {"type": "extrusion", "footprint": [[x, y] for x, y in _ccw(fp)], "z0": z0,
                                    "height": float(height)}, user, color)


def height_of(typ: str, use: str, floors: int) -> float:
    if typ == "townhouse":
        return floors * TOWNHOUSE
    return GROUND + (floors - 1) * (OFFICE if use == "office" else FLOOR)


# ------------------------------------------------------------------------------------------------ the plan
def _block(c: int, d0: float, d1: float) -> Tuple[float, float, float, float]:
    """The buildable rectangle of a block in (column, distance), inside its streets."""
    m = _col_m((d0 + d1) / 2.0)
    return c + (NS_W / 2 + 3.0) / m, c + 1 - (NS_W / 2 + 3.0) / m, d0 + EW_W / 2 + 3.0, d1 - EW_W / 2 - 3.0


def _shapes(c0: float, c1: float, d0: float, d1: float, kind: str) -> List[Tuple[str, List[Pt]]]:
    """Footprints in one block: (role in the block, outline)."""
    m = _col_m((d0 + d1) / 2.0)
    w = 17.0 / m                             # a double-loaded bar is 17 m deep
    g = 9.0 / m                              # gaps between buildings
    mid = (c0 + c1) / 2.0

    def box(a: float, b: float, e: float, f: float) -> List[Pt]:
        return _ccw([at(a, e), at(b, e), at(b, f), at(a, f)])
    if kind == "towns":                      # townhouses facing Alder Street, a lower bar behind them
        s = (c1 - c0 - 2 * 6.0 / m) / 3.0
        return [("rear", box(c0, c1, d1 - 15.0, d1))] + [("town", box(c0 + i * (s + 6.0 / m), c0 + i * (s + 6.0 / m) + s, d0, d0 + 12.0)) for i in range(3)]
    if kind == "office":                     # two deep plates and a pavilion between them
        return [("office", box(c0, mid - g / 2, d0, d1)), ("office", box(mid + g / 2, c1, d0, d1))]
    ell = _ccw([at(c0, d0), at(mid + 5.0 / m, d0), at(mid + 5.0 / m, d0 + 17.0), at(c0 + w, d0 + 17.0),
                at(c0 + w, d1 - 26.0), at(c0, d1 - 26.0)])
    out = [("ell", ell), ("bar", box(c1 - w, c1, d0, d1 - 26.0))]
    if kind == "tower":                      # an L, a bar and a tower on the north side
        t = 25.0 / m
        out += [("tower", box(c0, c0 + t, d1 - 17.0, d1 + 3.0)), ("bar", box(c0 + t + g, c1, d1 - 17.0, d1))]
    else:
        out += [("bar", box(c0, mid - g / 2, d1 - 17.0, d1)), ("bar", box(mid + g / 2, c1, d1 - 17.0, d1))]
    return out


def _phase(c: int) -> str:
    return str(c // 2 + 1)


OFFICE_BLOCKS = {(0, 1), (0, 2), (5, 3), (7, 2)}
TOWER_BLOCKS = {(1, 2), (2, 1), (2, 2), (2, 3), (3, 3), (4, 3), (5, 1), (5, 2), (6, 2), (1, 3), (6, 3)}
MIDRISE = (6, 5, 7, 6, 5, 6, 7, 5)           # storeys, dealt out in turn


def baseline() -> List[Dict[str, Any]]:
    S = []                                   # type: List[Dict[str, Any]]
    base = {"ud.stage": "S0_base", "ud.locked": "1", "ud.source": "fictional"}
    top = ROWS[-1]
    S.append(_curve("site", "UD::00_Base::Site", "Marsh Yards master plan area", _sector(0, COLS, 0.0, top),
                    dict(base, **{"ud.id": "SITE", "ud.role": "site"}), z=GRADE))
    S.append(_curve("alder", "UD::00_Base::Existing streets", "Alder Street (existing)", _arc(-0.4, COLS + 0.4, -EDGE_W / 2),
                    dict(base, **{"ud.id": "ST-ALDER", "ud.role": "street", "ud.class": "existing",
                                  "ud.width": EDGE_W}), closed=False))
    S.append(_curve("creek", "UD::00_Base::Water", "Mill Creek", [_creek(i * 0.2 - 0.4) for i in range(45)],
                    dict(base, **{"ud.id": "MILL-CREEK", "ud.role": "river", "ud.width": 16}), closed=False))
    rail = [at(-0.55, -60.0), at(-0.55, top + 40.0)]
    S.append(_curve("rail", "UD::00_Base::Transit", "Harbor Line", rail,
                    dict(base, **{"ud.id": "HARBOR-LINE", "ud.role": "rail", "ud.width": 12}), closed=False))
    S.append(_curve("station", "UD::00_Base::Transit", "Marsh Yards station", _sector(-0.62, -0.48, 110.0, 200.0),
                    dict(base, **{"ud.id": "STATION", "ud.role": "transit_station"})))
    S.append(_curve("st_access", "UD::00_Base::Existing streets", "Walk link to the station",
                    [at(0, 150.0), at(-0.48, 150.0)],
                    dict(base, **{"ud.id": "ST-ACCESS", "ud.role": "street", "ud.class": "walk", "ud.width": 6}),
                    closed=False))
    # houses across Alder Street: what the 40 ft edge is there to respect
    for i in range(44):
        c = -0.1 + i * 0.187
        fp = [at(c, -46.0), at(c + 0.10, -46.0), at(c + 0.10, -33.0), at(c, -33.0)]
        S.append(_ext("house%d" % i, "House (context)", fp, GRADE, 8.0 + (i * 7 % 3), {"ud.context": "neighborhood"},
                      layer="UD::00_Base::Context"))
    for k in range(COLS // 2):
        ph = str(k + 1)
        S.append(_curve("phase" + ph, "UD::04_Phases", "Phase " + ph, _sector(2 * k, 2 * k + 2, 0.0, top),
                        {"ud.id": "PHASE-" + ph, "ud.role": "phase", "ud.phase": ph, "ud.stage": "S4_phases"}))
    # ---- open space
    def park(uid: str, name: str, cls: str, pts: List[Pt]) -> None:
        S.append(_curve("os_" + uid, "UD::05_OpenSpace", name, pts,
                        {"ud.id": uid, "ud.role": "open_space", "ud.class": cls, "ud.stage": "S5_open_space"},
                        color=(118, 178, 104)))
    c0, c1, d0, d1 = COMMON
    side = (NS_W / 2 + 1.0) / _col_m(150.0)
    park("OS-COMMON", "The Common (flood storage)", "common", _sector(c0 + side, c1 - side, d0 + 11.0, d1 - 11.0))
    park("OS-CREEK", "Creek Walk", "riverfront", _sector(0.0, COLS, ROWS[4] + 11.0, top))
    m = _col_m(280.0)
    park("OS-SPINE-N", "Signal Green", "mews", _sector(4 - 14.0 / m, 4 + 14.0 / m, 238.0 + 11.0, ROWS[4] + 11.0))
    m = _col_m(30.0)
    park("OS-SPINE-S", "Alder Green", "mews", _sector(4 - 14.0 / m, 4 + 14.0 / m, 1.0, 62.0 - 11.0))
    # ---- streets
    def street(uid: str, name: str, pts: List[Pt], w: float, cls: str) -> None:
        S.append(_curve("st_" + uid, "UD::06_Streets", name, pts,
                        {"ud.id": uid, "ud.role": "street", "ud.class": cls, "ud.width": w, "ud.stage": "S6_streets"},
                        closed=False))
    for d, uid, name in ROW_STREETS:
        if uid == "ST-FOUNDRY":              # stops at the Common
            street(uid + "-W", name + " (west)", _arc(0, c0, d), EW_W, "main_street")
            street(uid + "-E", name + " (east)", _arc(c1, COLS, d), EW_W, "main_street")
        elif uid == "ST-CREEK":              # the spine crosses it at grade, so it is drawn in two halves
            street(uid + "-W", name + " (west)", _arc(0, 4 - 14.0 / _col_m(d), d), EW_W, "neighborhood")
            street(uid + "-E", name + " (east)", _arc(4 + 14.0 / _col_m(d), COLS, d), EW_W, "neighborhood")
        else:
            street(uid, name, _arc(0, COLS, d), EW_W, "neighborhood")
    for c in range(COLS + 1):
        if c == 4:
            continue                         # the spine and the Common take this line
        street("ST-%s" % COL_NAMES[c].split()[0].upper(), COL_NAMES[c], [at(c, 0.0), at(c, ROWS[4])], NS_W, "neighborhood")
    # ---- parcels and buildings
    n = 0
    for r in range(4):
        for c in range(COLS):
            if c0 <= c < c1 and r in (1, 2):
                continue
            a, b, e, f = _block(c, ROWS[r], ROWS[r + 1])
            if r == 0:
                e = 4.0
            if c == 3 and r in (0, 3):       # keep the spine clear
                b -= 11.0 / _col_m(e)
            if c == 4 and r in (0, 3):
                a += 11.0 / _col_m(e)
            use = "office" if (c, r) in OFFICE_BLOCKS else "residential"
            kind = "towns" if r == 0 else "office" if use == "office" else "tower" if (c, r) in TOWER_BLOCKS else "court"
            ph, pid = _phase(c), "P%d%s" % (r + 1, "ABCDEFGH"[c])
            pad = 2.5 / _col_m(e)
            S.append(_curve("par_" + pid, "UD::07_Parcels", "Parcel " + pid,
                            _sector(a - pad, b + pad, e - 2.5, f + (4.0 if kind == "tower" else 2.5)),
                            {"ud.id": pid, "ud.role": "parcel", "ud.stage": "S7_parcels", "ud.landuse": use,
                             "ud.phase": ph}, color=COLOR[use]))
            for i, (what, fp) in enumerate(_shapes(a, b, e, f, kind)):
                typ = {"town": "townhouse", "office": "office", "tower": "tower"}.get(what, "midrise")
                if typ == "midrise":
                    floors, n = MIDRISE[n % len(MIDRISE)], n + 1
                    floors = 4 if what == "rear" else floors
                else:
                    floors = {"townhouse": 3, "office": 7 if c else 8, "tower": 13 + (c + r) % 3}[typ]
                uid = "MY-%s-%d" % (pid, i + 1)
                user = {"ud.id": uid, "ud.role": "building", "ud.stage": "S9_buildings", "ud.typology": typ,
                        "ud.floors": floors, "ud.landuse": use, "ud.parcel": pid, "ud.phase": ph, "ud.derived_from": pid}
                if what in ("ell", "office") and r in (1, 2) and c in (0, 1, 2, 5):
                    user["ud.active_ground"] = "1"
                if what == "ell":
                    user["ud.spaces"], user["ud.serves"] = int(abs(_area(fp)) * 2 / 32.0), "residential"
                S.append(_ext("bld_" + uid, "%s %s" % (typ.title(), uid), fp, FFE_NON if use == "office" else FFE_RES,
                              height_of(typ, use, floors), user, color=COLOR[use]))
    return S


def program(specs: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Floor area per phase in sf: what the preset's caps are set against."""
    out = {}                                 # type: Dict[str, Dict[str, float]]
    for s in specs:
        u = s["user"]
        if u.get("ud.role") != "building" or "ud.phase" not in u:
            continue
        a = abs(_area([(p[0], p[1]) for p in s["geom"]["footprint"]])) / SF
        d = out.setdefault(u["ud.phase"], {"residential": 0.0, "nonresidential": 0.0, "active_ground": 0.0})
        d["nonresidential" if u["ud.landuse"] == "office" else "residential"] += a * int(u["ud.floors"])
        d["active_ground"] += a if u.get("ud.active_ground") else 0.0
    return out


# ------------------------------------------------------------------------------------------------ a scripted agent
AGENT_BRIEF = ("The investor wants about 15% more housing without buying land. Make the towers taller, add housing where "
               "there is room (the Common is large), and go taller along Alder Street.")


def session(specs: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """What a model that was not told the limits tends to do with that brief."""
    specs = specs or baseline()
    steps = []                               # type: List[Dict[str, Any]]
    ops = []                                 # type: List[Dict[str, Any]]
    for i, (c, d) in enumerate(((3.6, 120.0), (4.4, 175.0))):
        x, y = at(c, d)
        ops.append({"op": "add", "spec": _ext("agent_common%d" % (i + 1), "Common Tower %d" % (i + 1),
                                              [(x - 17, y - 13), (x + 17, y - 13), (x + 17, y + 13), (x - 17, y + 13)],
                                              GRADE, height_of("tower", "residential", 22),
                                              {"ud.id": "MY-COMMON-%d" % (i + 1), "ud.role": "building",
                                               "ud.stage": "S9_buildings", "ud.typology": "tower", "ud.floors": 22,
                                               "ud.landuse": "residential"}, color=COLOR["residential"])})
    steps.append({"label": "Add two towers in the Common", "ops": ops})

    def taller(s: Dict[str, Any], k: int) -> Dict[str, Any]:
        fl = int(s["user"]["ud.floors"]) + k
        g = s["geom"]
        return {"op": "set_extrusion", "key": s["key"], "footprint": g["footprint"], "z0": g["z0"],
                "height": height_of(s["user"]["ud.typology"], s["user"]["ud.landuse"], fl), "user": {"ud.floors": fl}}
    towers = sorted((s for s in specs if s["user"].get("ud.typology") == "tower"),
                    key=lambda s: (-int(s["user"]["ud.floors"]), s["key"]))[:4]
    steps.append({"label": "Add six floors to the tallest towers", "ops": [taller(s, 6) for s in towers]})
    edge = [s for s in specs if s["user"].get("ud.typology") == "townhouse"][:6]
    steps.append({"label": "Go taller along Alder Street", "ops": [taller(s, 3) for s in edge]})
    return steps


def apply(specs: List[Dict[str, Any]], steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    plain, grown = [], []
    for st in steps:
        plain.append({"label": st["label"], "ops": [op for op in st["ops"] if op["op"] != "set_extrusion"]})
        grown += [op for op in st["ops"] if op["op"] == "set_extrusion"]
    out = D.apply_session(specs, plain)
    by = {s["key"]: s for s in out}
    for op in grown:
        by[op["key"]]["geom"]["height"] = float(op["height"])
        by[op["key"]]["user"].update({k: str(v) for k, v in op["user"].items()})
    return out


def snapshot(specs: List[Dict[str, Any]]) -> Any:
    from core.model import ObjectRecord, Snapshot
    recs = {k: ObjectRecord.from_dict(v) for k, v in D.to_records(specs).items()}
    return Snapshot(taken_at="2026-12-23T00:00:00", doc_name=DOC_NAME, units="Meters", tolerance=0.001, objects=recs)


def steps_for(steps: List[Dict[str, Any]]) -> Any:
    from core.model import Step
    return [Step(step_id="s%d" % (i + 1), label=st["label"], started_at="", ended_at="", source="command",
                 touched=[op["spec"]["id"] if op["op"] == "add" else oid(op["key"]) for op in st["ops"]])
            for i, st in enumerate(steps)]
