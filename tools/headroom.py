"""How much housing do the rules leave room for? A second, independent solver to check the plug-in's.

Exact integer program (scipy / HiGHS): one integer per residential building = storeys added on its own footprint.
Constraints are read from the same preset the review uses (height caps and bands, phase caps, total GFA, FAR), and
every solution is applied to the model and re-checked by the rules engine, so solver and checker cannot disagree
silently. Research tool: needs scipy, is not part of the Rhino plug-in.

    python3 -m tools.headroom [scenario module]      prints a table, writes scenarios/<scenario>/headroom.json
"""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
from typing import Any, Dict, List

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from urban import Preset, units as U
from urban.elements import UrbanModel
from urban.rules import _touch_distance, evaluate

SF = U.SF


class Problem(object):
    def __init__(self, scenario: Any) -> None:
        self.S = scenario
        self.P = Preset.load(scenario.PRESET)
        a = self.P.assumptions
        self.unit = a["unit_gfa_m2"]
        self.uses = set(a["residential_uses"])
        self.specs = scenario.baseline()
        self.model = UrbanModel.from_snapshot(scenario.snapshot(self.specs))
        self.key = {s["user"].get("ud.id"): s for s in self.specs}
        self.res = [b for b in self.model.buildings() if self.model.landuse_of(b) in self.uses]
        fh = a["floor_height_m"]
        self.fh = [fh.get(b.typology, fh["default"]) for b in self.res]
        self.counted = [b for b in self.model.buildings() if self.model.landuse_of(b) != "parking"]
        self.gfa0 = sum(b.gfa for b in self.counted)
        self.res0 = sum(b.gfa for b in self.res)

    def rules(self, kind: str, metric: str = "") -> List[Dict[str, Any]]:
        return [r["params"] for r in self.P.rules if r["kind"] == kind and (not metric or r["params"]["metric"] == metric)]

    def solve(self, phase: float = 1.0, gfa: float = 1.0, far: float = 1.0, height: float = 1.0) -> Dict[str, Any]:
        """Multipliers scale each rule's limit (math.inf = rule lifted). Maximises residential floor area."""
        hp = self.rules("max_height")[0]
        grade = self.P.assumptions["grade_m"]
        ub = []
        for b, fh in zip(self.res, self.fh):
            cap = hp["max_m"]
            for bd in hp["bands"]:
                near = [e for e in self.model.elements.values() if e.uid in bd["near_ids"]]
                if min(_touch_distance(b, e) for e in near) <= bd["within_m"]:
                    cap = min(cap, bd["max_m"])
            ub.append(60 if math.isinf(height) else max(0, int(math.floor((cap * height + 0.05 - (b.z1 - grade)) / fh))))
        a = np.array([b.area for b in self.res])
        rows = []                    # type: List[Any]
        hi = []                      # type: List[float]
        for ph, c in [(k, v) for p in self.rules("phase_cap") for k, v in p["phases"].items() if "residential_m2" in v]:
            inp = np.array([1.0 if self.model.phase_of(b) == ph else 0.0 for b in self.res])
            if not math.isinf(phase):
                rows += [a * inp, a * inp]
                hi += [c["residential_m2"] * phase - float((inp * [b.gfa for b in self.res]).sum()),
                       c["total_m2"] * phase - sum(b.gfa for b in self.counted if self.model.phase_of(b) == ph)]
        if not math.isinf(gfa):
            rows.append(a)
            hi.append(self.rules("max_metric", "gfa_m2")[0]["max"] * gfa - self.gfa0)
        if not math.isinf(far):
            rows.append(a)
            hi.append(self.rules("max_metric", "gross_far")[0]["max"] * far * self.model.site_area() - self.gfa0)
        cons = [LinearConstraint(np.array(rows), -np.inf, np.array(hi))] if rows else []
        r = milp(-a, constraints=cons, integrality=np.ones(len(a)), bounds=Bounds(0, np.array(ub)),
                 options={"mip_rel_gap": 1e-4, "time_limit": 25})
        x = np.round(r.x).astype(int)
        add = float(a @ x)
        return {"add_sf": add / SF, "pct": 100 * add / self.res0, "homes": add / self.unit,
                "buildings": int((x > 0).sum()), "x": x, "gap": float(getattr(r, "mip_gap", 0) or 0)}

    def check(self, x: Any) -> List[str]:
        """Apply the storeys to the model and return the ids of the rules the engine says fail."""
        ops = []
        for b, k, fh in zip(self.res, x, self.fh):
            if k:
                s = self.key[b.uid]
                ops.append({"op": "set_extrusion", "key": s["key"], "height": s["geom"]["height"] + int(k) * fh,
                            "footprint": s["geom"]["footprint"], "z0": s["geom"]["z0"],
                            "user": {"ud.floors": int(b.storeys + k)}})
        after = self.S.snapshot(self.S.apply(self.specs, [{"label": "headroom", "ops": ops}]))
        res = evaluate(UrbanModel.from_snapshot(after), self.P.rules, self.P.assumptions)
        return [r.rule_id for r in res if r.failed]


def main() -> None:
    inf = math.inf
    S = importlib.import_module("scenarios." + (sys.argv[1] if len(sys.argv) > 1 else "marsh_yards"))
    q = Problem(S)
    out = {"baseline_residential_sf": q.res0 / SF, "baseline_gfa_sf": q.gfa0 / SF, "cases": []}  # type: Dict[str, Any]
    cases = [
        ("rules as approved", {}),
        ("phase caps lifted", dict(phase=inf)),
        ("total lifted", dict(gfa=inf)),
        ("FAR lifted", dict(far=inf)),
        ("height caps lifted", dict(height=inf)),
        ("phase caps, total, FAR lifted; heights kept", dict(phase=inf, gfa=inf, far=inf)),
    ]
    print("baseline residential {:,.0f} sf, total {:,.0f} sf".format(q.res0 / SF, q.gfa0 / SF))
    for name, kw in cases:
        r = q.solve(**kw)
        failed = q.check(r["x"])
        print("{:<46s} +{:>9,.0f} sf  {:+5.1f}%  {:>5.0f} homes  {:>3d} bldgs  gap {:.1e}  engine fails: {}".format(
            name, r["add_sf"], r["pct"], r["homes"], r["buildings"], r["gap"], ",".join(failed) or "none"))
        out["cases"].append({"case": name, "add_sf": r["add_sf"], "pct": r["pct"], "homes": r["homes"],
                             "engine_fails": failed})
    with open(os.path.join(os.path.dirname(os.path.abspath(S.__file__)), S.SCENARIO, "headroom.json"), "w") as f:
        json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
