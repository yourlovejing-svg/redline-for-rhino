"""Headroom solver on Marsh Yards: against scipy's exact optimum (s6_marsh_yards/headroom.json) and the rules engine."""
import json
import os
import random

import pytest

from scenarios import marsh_yards as M
from urban import Preset
from urban.elements import UrbanModel
from urban.headroom import INF, Headroom, _reach
from urban.rules import evaluate


@pytest.fixture(scope="module")
def H():
    P = Preset.load(M.PRESET)
    h = Headroom(UrbanModel.from_snapshot(M.snapshot(M.baseline())), P.rules, P.assumptions)
    h.preset = P
    return h


CASES = {
    "rules as approved": {},
    "phase caps lifted": dict(phase=INF),
    "total lifted": dict(gfa=INF),
    "FAR lifted": dict(far=INF),
    "height caps lifted": dict(height=INF, edge_height=INF),
    "phase caps, total, FAR lifted; heights kept": dict(phase=INF, gfa=INF, far=INF),
}


def _loose(H, **kw):
    """Every floor-area limit raised together: phases to 110%, total and FAR by 13%."""
    return H.limits.replace(phase=1.10, gfa=H.limits.gfa * 1.13, far=H.limits.far * 1.13, **kw)


@pytest.mark.parametrize("name", sorted(CASES))
def test_matches_the_scipy_optimum(H, name):
    with open(os.path.join(os.path.dirname(os.path.abspath(M.__file__)), M.SCENARIO, "headroom.json")) as f:
        ref = next(c for c in json.load(f)["cases"] if c["case"] == name)
    assert abs(H.solve(H.limits.replace(**CASES[name])).homes - ref["homes"]) < 1.0


def test_solution_passes_every_rule(H):
    specs = M.baseline()
    by = {s["user"].get("ud.id"): s for s in specs}
    for steps in (False, True):
        ops = []
        for q in H.raised(H.solve(H.limits.replace(steps=steps))):
            g = by[q["uid"]]["geom"]
            ops.append({"op": "set_extrusion", "key": by[q["uid"]]["key"], "height": q["new_z1"] - q["z0"],
                        "footprint": g["footprint"], "z0": g["z0"], "user": {"ud.floors": q["floors"]}})
        after = UrbanModel.from_snapshot(M.snapshot(M.apply(specs, [{"label": "x", "ops": ops}])))
        assert ops and not [r.rule_id for r in evaluate(after, H.preset.rules, H.preset.assumptions) if r.failed]


def test_moving_a_limit_the_wrong_way_never_adds_housing(H):
    L = H.limits
    last = INF
    for k in (1.2, 1.1, 1.0, 0.99):
        now = H.solve(L.replace(phase=k, gfa=INF, far=INF)).added_m2
        assert now <= last + 1e-6
        last = now


def test_caps_already_exceeded_are_reported(H):
    res = H.solve(H.limits.replace(phase=0.8))
    assert res.over_caps and res.homes == 0


def test_reach_is_exact():
    rnd = random.Random(5)
    for _ in range(40):
        items = [(rnd.randint(3, 60), rnd.randint(0, 3)) for _ in range(rnd.randint(1, 6))]
        cap = rnd.randint(1, 200)
        sums = {0}
        for w, n in items:
            sums = {s + w * k for s in sums for k in range(n + 1) if s + w * k <= cap}
        best, chosen = _reach(items, cap)
        assert best == max(sums)
        assert sum(w for _, _, w in chosen) == best


def test_dragging_a_slider_stays_optimal_and_spread_out(H):
    from ui.headroom_view import HeadroomController
    c = HeadroomController(H)
    gfa, far = c.values["gfa"], c.values["far"]
    for key, v in [("gfa", gfa + i) for i in range(1, 76, 3)] + [("far", far + i) for i in range(1, 21)] + \
            [("phase", v) for v in range(101, 111)]:
        c.set(key, v)
        assert abs(c.result.added_m2 - H.solve(c.limits).added_m2) < 60      # m2
    assert c.result.homes > 400 and max(c.result.floors.values()) <= 4


def test_code_steps_are_counted(H):
    res = H.solve(_loose(H))
    tops = {b["uid"]: (b["z1"] - H.grade, b["new_z1"] - H.grade) for b in H.raised(res)}
    assert [round(q["m"] / 0.3048) for q in res.crossed] == [75, 85]
    for q in res.crossed:
        assert q["new"]
        assert sorted(q["new"]) == sorted(u for u, (a, b) in tops.items() if a <= q["m"] + 0.05 < b)


def test_keeping_under_the_code_steps_has_a_price(H):
    free, kept = H.solve(_loose(H)), H.solve(_loose(H, steps=True))
    assert not any(q["new"] for q in kept.crossed)
    assert 0 < kept.homes < free.homes and len(kept.floors) < len(free.floors)
    assert "the building-code steps" in kept.stopped_by


def test_view_says_who_crosses_and_when_a_cap_needs_an_amendment(H):
    from ui.headroom_view import HeadroomController
    c = HeadroomController(H)
    assert not any("amendment" in w for w in c.view.warnings)
    c.set("phase", 110)
    assert any("amendment" in w for w in c.view.warnings)
    c.set("gfa", c.values["gfa"] + 75), c.set("far", c.values["far"] + 21)
    assert c.view.crosses and any("newly over 85 ft" in t for t in c.view.steps)
    assert c.set_keep_steps(True) and not c.view.crosses
    assert c.view.steps == ["No building newly crosses 75 ft or 85 ft"]
    c.reset()
    assert not c.keep_steps


def test_no_code_steps_in_the_preset_means_no_step_lines(H):
    from ui.headroom_view import HeadroomController
    a = {k: v for k, v in H.preset.assumptions.items() if k != "code_steps"}
    c = HeadroomController(Headroom(H.model, H.preset.rules, a))
    assert c.h.steps == [] and c.view.steps == [] and not c.view.crosses
