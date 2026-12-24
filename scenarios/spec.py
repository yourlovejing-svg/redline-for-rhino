"""Backend-neutral scenario definitions for Redline for Rhino.

Everything here is plain Python data (no rhino3dm / RhinoCommon import), so the same
scenario can be realized by three independent backends:

* ``scenarios/build3dm.py``      -> rhino3dm  -> before.3dm / after.3dm (open them in Rhino)
* ``e2e/replay_fake.py``         -> fakerhino -> drives the real plug-in code (recorder, commands, executor)
* ``simulate_agent_in_rhino.py`` -> RhinoCommon, live inside Rhino (generated per scenario by make_all.py)

A *baseline* is a list of object specs. Each spec has a stable ``key`` (never shown in Rhino;
used by expected.json to refer to objects independent of their GUIDs), a ``layer`` full path,
a ``name``, an optional object ``color`` and a ``geom`` dict:

    {"type": "extrusion", "footprint": [[x, y], ...] (CCW, open), "z0": z, "height": h}
    {"type": "box_brep",  "min": [x, y, z], "max": [x, y, z]}
    {"type": "cylinder",  "center": [x, y, z], "radius": r, "height": h}
    {"type": "polyline",  "points": [[x, y, z], ...]}           (closed if first == last)
    {"type": "mesh",      "vertices": [[x, y, z], ...], "faces": [[i, j, k, l], ...]}
    {"type": "text",      "text": str, "origin": [x, y, z], "height": h}

A *session* is a list of steps ``{"label": "_Move", "ops": [...]}``. Ops:

    {"op": "add",       "spec": {...}}                       new object (gets a new id)
    {"op": "delete",    "key": k}
    {"op": "translate", "key": k, "vector": [dx, dy, dz]}
    {"op": "rotate",    "key": k, "degrees": a, "center": [x, y, z]}   (about +Z)
    {"op": "set_height","key": k, "height": h}               extrusion re-built taller/shorter (Replace)
    {"op": "set_layer", "key": k, "layer": "A::B"}
    {"op": "set_color", "key": k, "color": [r, g, b]}        object color, ColorSource = FromObject
    {"op": "rename",    "key": k, "name": str}
    {"op": "touch_attrs","key": k}                           re-commit identical attributes (noise)
    {"op": "rebake",    "key": k, "new_key": k2}             delete + add identical copy under a new id

Deterministic GUIDs for baseline objects are ``uuid5(NAMESPACE, scenario/key)``.
Python 3.9 compatible, standard library only.
"""
from __future__ import annotations

import copy
import math
import uuid

NAMESPACE = uuid.UUID("6f1c2b8e-3d0a-4c55-9b7e-a9e1c0de0001")

UNITS = "Meters"
TOLERANCE = 0.001

LAYERS = [
    # full path, rgb
    ("Context", [150, 150, 150]),
    ("Massing", [0, 0, 0]),
    ("Massing::Base", [235, 235, 230]),
    ("Massing::Towers", [90, 140, 220]),
    ("Streets", [80, 80, 80]),
    ("Open Space", [80, 170, 90]),
]


def rect(x0, y0, x1, y1):
    """CCW rectangle footprint (open polygon)."""
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _ext(key, layer, name, fp, h, z0=0.0, color=None):
    return {"key": key, "layer": layer, "name": name, "color": color,
            "geom": {"type": "extrusion", "footprint": fp, "z0": z0, "height": h}}


def _pl(key, layer, name, pts):
    return {"key": key, "layer": layer, "name": name, "color": None,
            "geom": {"type": "polyline", "points": pts}}


def _closed_rect_pts(x0, y0, x1, y1, z=0.0):
    return [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z], [x0, y0, z]]


def _cyl(key, layer, name, c, r, h):
    return {"key": key, "layer": layer, "name": name, "color": None,
            "geom": {"type": "cylinder", "center": c, "radius": r, "height": h}}


TREE_POS = [[36.0, 34.0], [46.0, 40.0], [56.0, 34.0], [66.0, 44.0], [42.0, 50.0]]
BOLLARD_Y = 27.0
BOLLARD_X0 = 31.0
BOLLARD_DX = 2.0


def baseline():
    """The urban-block baseline: 50 objects on 5 layers (all coordinates are multiples of 0.25 m)."""
    objs = []
    # --- Context -------------------------------------------------------------------------
    xs = [-30.0, 20.0, 70.0, 120.0, 170.0]
    ys = [-50.0, -2.5, 45.0, 92.5, 140.0]
    zs = [[-0.5, -0.5, -0.25, -0.25, 0.0],
          [-0.5, -0.25, -0.25, 0.0, 0.0],
          [-0.25, -0.25, -0.25, 0.0, 0.25],
          [-0.25, 0.0, 0.0, 0.25, 0.25],
          [0.0, 0.0, 0.25, 0.25, 0.5]]
    verts = []
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            verts.append([x, y, zs[j][i] - 1.0])  # terrain sits 0.5..1.5 m below the block datum
    faces = []
    for j in range(4):
        for i in range(4):
            a = j * 5 + i
            faces.append([a, a + 1, a + 6, a + 5])
    objs.append({"key": "terrain", "layer": "Context", "name": "Terrain", "color": None,
                 "geom": {"type": "mesh", "vertices": verts, "faces": faces}})
    objs.append({"key": "label", "layer": "Context", "name": "Site label", "color": None,
                 "geom": {"type": "text", "text": "BLOCK 7 - AGENT REVIEW TEST SITE",
                          "origin": [0.0, -7.0, 0.0], "height": 3.0}})
    objs.append(_ext("ctx_n1", "Context", "Context N1", rect(0, 110, 30, 130), 20.0))
    objs.append(_ext("ctx_n2", "Context", "Context N2", rect(40, 110, 80, 130), 35.0))
    objs.append(_ext("ctx_e1", "Context", "Context E1", rect(140, 10, 160, 40), 25.0))
    objs.append(_ext("ctx_s1", "Context", "Context S1", rect(20, -40, 60, -20), 16.0))
    # --- Massing::Base (9 buildings A..I) ------------------------------------------------
    B = "Massing::Base"
    objs.append(_ext("bldg_a", B, "Building A", rect(5, 5, 25, 20), 15.0))
    objs.append(_ext("bldg_b", B, "Building B", rect(30, 5, 50, 20), 18.0))
    objs.append(_ext("bldg_c", B, "Building C", rect(55, 5, 75, 20), 12.0))
    objs.append(_ext("bldg_d", B, "Building D", rect(80, 5, 100, 22), 21.0))
    objs.append(_ext("bldg_e", B, "Building E", rect(5, 30, 22, 50), 24.0))
    objs.append(_ext("bldg_f", B, "Building F", rect(80, 30, 100, 50), 18.0))
    objs.append(_ext("bldg_g", B, "Building G", rect(5, 60, 25, 80), 27.0))
    objs.append(_ext("bldg_h", B, "Building H", rect(30, 62, 50, 82), 15.0))
    objs.append(_ext("bldg_i", B, "Building I", rect(80, 60, 98, 78), 30.0))
    # --- Massing::Towers (one existing tower, a Brep box) --------------------------------
    objs.append({"key": "tower_existing", "layer": "Massing::Towers", "name": "Tower 1", "color": None,
                 "geom": {"type": "box_brep", "min": [55.0, 62.0, 0.0], "max": [70.0, 80.0, 60.0]}})
    # --- Streets (4 centerlines, 4 curbs, 20 bollards) -----------------------------------
    S = "Streets"
    objs.append(_pl("st_south", S, "Street S", [[-30, -10, 0], [170, -10, 0]]))
    objs.append(_pl("st_north", S, "Street N", [[-30, 102, 0], [170, 102, 0]]))
    objs.append(_pl("st_west", S, "Street W", [[-10, -50, 0], [-10, 140, 0]]))
    objs.append(_pl("st_east", S, "Street E", [[120, -50, 0], [120, 140, 0]]))
    objs.append(_pl("curb_block", S, "Curb block 7", _closed_rect_pts(0, 0, 110, 95)))
    objs.append(_pl("curb_n", S, "Curb north", _closed_rect_pts(-5, 107, 85, 135)))
    objs.append(_pl("curb_e", S, "Curb east", _closed_rect_pts(135, 5, 165, 45)))
    objs.append(_pl("curb_s", S, "Curb south", _closed_rect_pts(15, -45, 65, -15)))
    for i in range(20):
        x = BOLLARD_X0 + BOLLARD_DX * i
        objs.append(_cyl("bollard_%02d" % (i + 1), S, "Bollard", [x, BOLLARD_Y, 0.0], 0.125, 1.0))
    # --- Open Space (park boundary + 5 trees) --------------------------------------------
    O = "Open Space"
    objs.append(_pl("park", O, "Pocket park", _closed_rect_pts(30, 28.5, 72, 55)))
    for i, (x, y) in enumerate(TREE_POS):
        objs.append(_cyl("tree_%d" % (i + 1), O, "Tree", [x, y, 0.0], 2.5, 7.0))
    return objs


# ------------------------------------------------------------------------------------------
# Scenario sessions
# ------------------------------------------------------------------------------------------

def _tower(key, name, fp, h):
    return _ext(key, "Massing::Towers", name, fp, h)


def session_tower_proposal():
    """The demo story: 'densify block 7 with towers'. Mixed good and bad edits + noise."""
    return [
        {"label": "RunPythonScript", "note": "agent script: add three towers (+ harmless noise)",
         "ops": [
             {"op": "add", "spec": _tower("tower_t1", "Tower T1", rect(56, 6, 72, 19), 75.0)},
             {"op": "add", "spec": _tower("tower_t2", "Tower T2", rect(52, 83, 68, 93), 45.0)},
             # the bad one: 140 m tall and straddling the east street centerline (x = 120)
             {"op": "add", "spec": _tower("tower_t3", "Tower T3", rect(104, 30, 126, 52), 140.0)},
             {"op": "touch_attrs", "key": "bldg_a"},
             {"op": "translate", "key": "bldg_b", "vector": [1e-9, -1e-9, 0.0]},
         ]},
        {"label": "_Delete", "note": "remove low building C (replaced by tower T1)",
         "ops": [{"op": "delete", "key": "bldg_c"}]},
        {"label": "_Move", "note": "shift building D 4 m east",
         "ops": [{"op": "translate", "key": "bldg_d", "vector": [4.0, 0.0, 0.0]}]},
        {"label": "_Move", "note": "shift building E 3.5 m south",
         "ops": [{"op": "translate", "key": "bldg_e", "vector": [0.0, -3.5, 0.0]}]},
        {"label": "RunPythonScript", "note": "agent script: raise F, reclassify G, highlight H, rename tower",
         "ops": [
             {"op": "set_height", "key": "bldg_f", "height": 33.0},
             {"op": "set_layer", "key": "bldg_g", "layer": "Massing::Towers"},
             {"op": "set_color", "key": "bldg_h", "color": [255, 140, 0]},
             {"op": "rename", "key": "tower_existing", "name": "Tower 1 (existing)"},
             # noise: a full turn in three 120 degree steps -> only floating point residue
             {"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]},
             {"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]},
             {"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]},
         ]},
        {"label": "_Rotate", "note": "align building I 15 degrees to the street grid",
         "ops": [{"op": "rotate", "key": "bldg_i", "degrees": 15.0, "center": [89.0, 69.0, 0.0]}]},
    ]


NEW_BOLLARDS = [[40.0, 56.5, 0.0], [50.0, 56.5, 0.0], [60.0, 56.5, 0.0]]


def session_grasshopper_rebake():
    """Grasshopper-style re-bake (identical objects, new ids) + 3 bollards relocated by delete/re-add."""
    rebake = [{"op": "rebake", "key": "tree_%d" % (i + 1), "new_key": "tree_%d_rebaked" % (i + 1)}
              for i in range(5)]
    moved = []
    for k in ("bollard_03", "bollard_09", "bollard_15"):
        moved.append({"op": "delete", "key": k})
    for i, c in enumerate(NEW_BOLLARDS):
        moved.append({"op": "add", "spec": _cyl("bollard_new_%d" % (i + 1), "Streets", "Bollard", c, 0.125, 1.0)})
    return [
        {"label": "GrasshopperBake", "note": "re-bake of the tree component: same trees, new GUIDs",
         "ops": rebake},
        {"label": "RunPythonScript", "note": "agent script: relocate three bollards to the park's north edge",
         "ops": moved},
    ]


def session_noise_only():
    """An agent that 'tidies up' without changing anything meaningful. Review must be empty."""
    touch = [{"op": "touch_attrs", "key": k} for k in
             ("bldg_a", "bldg_b", "bldg_c", "bldg_d", "bldg_e", "bldg_f", "bldg_g", "bldg_h", "bldg_i")]
    return [
        {"label": "RunPythonScript", "note": "re-commit identical attributes on every base building",
         "ops": touch},
        {"label": "_Move", "note": "move building B by 0.3 mm (below the 1 mm model tolerance)",
         "ops": [{"op": "translate", "key": "bldg_b", "vector": [0.0003, 0.0, 0.0]}]},
        {"label": "_Move", "note": "move building D +0.1 m three times, then -0.3 m (float residue only)",
         "ops": [{"op": "translate", "key": "bldg_d", "vector": [0.1, 0.0, 0.0]},
                 {"op": "translate", "key": "bldg_d", "vector": [0.1, 0.0, 0.0]},
                 {"op": "translate", "key": "bldg_d", "vector": [0.1, 0.0, 0.0]},
                 {"op": "translate", "key": "bldg_d", "vector": [-0.3, 0.0, 0.0]}]},
        {"label": "_Rotate", "note": "rotate the terrain mesh a full turn in three steps",
         "ops": [{"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]},
                 {"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]},
                 {"op": "rotate", "key": "terrain", "degrees": 120.0, "center": [70.0, 45.0, 0.0]}]},
        {"label": "RunPythonScript", "note": "nudge curves by 1e-9 m and back",
         "ops": [{"op": "translate", "key": "park", "vector": [1e-9, 1e-9, 0.0]},
                 {"op": "translate", "key": "st_east", "vector": [0.0, 2e-9, 0.0]},
                 {"op": "translate", "key": "park", "vector": [-1e-9, -1e-9, 0.0]}]},
    ]


SCENARIOS = {
    "s1_tower_proposal": session_tower_proposal,
    "s2_grasshopper_rebake": session_grasshopper_rebake,
    "s3_noise_only": session_noise_only,
}


def baseline_id(scenario, key):
    """Deterministic GUID string (lowercase) for a baseline object."""
    return str(uuid.uuid5(NAMESPACE, scenario + "/" + key))


def new_object_id(scenario, key):
    """Deterministic GUID for objects added by the simulated agent (used by the rhino3dm backend only;
    live Rhino and fakerhino assign their own ids)."""
    return str(uuid.uuid5(NAMESPACE, scenario + "/new/" + key))


# ------------------------------------------------------------------------------------------
# Pure-python spec-level state machine (shared by all backends that want it, and by tests that
# compute the *intended* final state after accept/reject decisions).
# ------------------------------------------------------------------------------------------

def _rot_xy(p, deg, c):
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    x, y = p[0] - c[0], p[1] - c[1]
    return [c[0] + ca * x - sa * y, c[1] + sa * x + ca * y] + list(p[2:])


def transform_geom(geom, op):
    """Return a new geom dict with a translate/rotate op applied (spec level)."""
    g = copy.deepcopy(geom)
    t = g["type"]
    if op["op"] == "translate":
        v = op["vector"]

        def f(p):
            return [p[0] + v[0], p[1] + v[1]] + ([p[2] + v[2]] if len(p) > 2 else [])
        if t == "extrusion":
            g["footprint"] = [f(p) for p in g["footprint"]]
            g["z0"] = g["z0"] + v[2]
        elif t == "box_brep":
            g["min"] = f(g["min"])
            g["max"] = f(g["max"])
        elif t in ("cylinder",):
            g["center"] = f(g["center"])
        elif t == "polyline":
            g["points"] = [f(p) for p in g["points"]]
        elif t == "mesh":
            g["vertices"] = [f(p) for p in g["vertices"]]
        elif t == "text":
            g["origin"] = f(g["origin"])
        else:
            raise ValueError(t)
        return g
    if op["op"] == "rotate":
        d, c = op["degrees"], op["center"]
        if t == "extrusion":
            g["footprint"] = [_rot_xy(p, d, c) for p in g["footprint"]]
        elif t == "polyline":
            g["points"] = [_rot_xy(p, d, c) for p in g["points"]]
        elif t == "mesh":
            g["vertices"] = [_rot_xy(p, d, c) for p in g["vertices"]]
        elif t == "cylinder":
            g["center"] = _rot_xy(g["center"], d, c)
        elif t == "text":
            g["origin"] = _rot_xy(g["origin"], d, c)
            g["rotation"] = g.get("rotation", 0.0) + d
        else:
            raise ValueError("rotate not supported for " + t)
        return g
    raise ValueError(op["op"])


def geom_bbox(geom):
    """Axis-aligned bbox [[minx,miny,minz],[maxx,maxy,maxz]] of a geom spec (text: origin only)."""
    t = geom["type"]
    if t == "extrusion":
        xs = [p[0] for p in geom["footprint"]]
        ys = [p[1] for p in geom["footprint"]]
        z0 = geom["z0"]
        return [[min(xs), min(ys), z0], [max(xs), max(ys), z0 + geom["height"]]]
    if t == "box_brep":
        return [list(geom["min"]), list(geom["max"])]
    if t == "cylinder":
        c, r = geom["center"], geom["radius"]
        return [[c[0] - r, c[1] - r, c[2]], [c[0] + r, c[1] + r, c[2] + geom["height"]]]
    if t in ("polyline", "mesh"):
        pts = geom["points"] if t == "polyline" else geom["vertices"]
        return [[min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]]
    if t == "text":
        o = geom["origin"]
        return [list(o), list(o)]
    raise ValueError(t)


class SpecState(object):
    """Spec-level model: key -> object spec dict (with 'id'). Applies session ops deterministically."""

    def __init__(self, scenario, objs=None):
        self.scenario = scenario
        self.objects = {}
        self.order = []
        for o in (objs if objs is not None else baseline()):
            o = copy.deepcopy(o)
            o["id"] = baseline_id(scenario, o["key"])
            self.objects[o["key"]] = o
            self.order.append(o["key"])

    def apply(self, op):
        k = op.get("key")
        if op["op"] == "add":
            o = copy.deepcopy(op["spec"])
            o["id"] = new_object_id(self.scenario, o["key"])
            self.objects[o["key"]] = o
            self.order.append(o["key"])
        elif op["op"] == "delete":
            del self.objects[k]
            self.order.remove(k)
        elif op["op"] in ("translate", "rotate"):
            self.objects[k]["geom"] = transform_geom(self.objects[k]["geom"], op)
        elif op["op"] == "set_height":
            self.objects[k]["geom"]["height"] = op["height"]
        elif op["op"] == "set_layer":
            self.objects[k]["layer"] = op["layer"]
        elif op["op"] == "set_color":
            self.objects[k]["color"] = list(op["color"])
        elif op["op"] == "rename":
            self.objects[k]["name"] = op["name"]
        elif op["op"] == "touch_attrs":
            pass
        elif op["op"] == "rebake":
            o = copy.deepcopy(self.objects.pop(k))
            self.order.remove(k)
            o["key"] = op["new_key"]
            o["id"] = new_object_id(self.scenario, op["new_key"])
            self.objects[o["key"]] = o
            self.order.append(o["key"])
        else:
            raise ValueError(op["op"])

    def run(self, session):
        for step in session:
            for op in step["ops"]:
                self.apply(op)
        return self

    def list(self):
        return [self.objects[k] for k in self.order]


def after_state(scenario):
    return SpecState(scenario).run(SCENARIOS[scenario]())
