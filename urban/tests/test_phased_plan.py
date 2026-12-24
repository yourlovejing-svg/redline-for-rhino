"""US phased-master-plan preset on the fictional Marsh Yards scheme: units, entitlement rules, attribution."""
from __future__ import annotations

import pytest

from scenarios import marsh_yards as M
from urban import Preset, compute_intent_review, geom2d as g, units
from urban.elements import UrbanModel
from urban.metrics import compute_metrics, fmt_metric
from urban.rules import _touch_distance, evaluate


@pytest.fixture(scope="module")
def base():
    specs = M.baseline()
    return specs, M.snapshot(specs)


@pytest.fixture(scope="module")
def preset():
    return Preset.load(M.PRESET)


@pytest.fixture(autouse=True)
def _metric_after():
    yield
    units.set_system("metric")


def _rule(preset, rid):
    return next(r for r in preset.rules if r["id"] == rid)["params"]


def test_units_normalize_and_format(preset):
    heights = _rule(preset, "M04")
    assert abs(heights["max_m"] - 180 * 0.3048) < 1e-9
    assert abs(heights["bands"][0]["within_m"] - 60 * 0.3048) < 1e-9
    assert abs(_rule(preset, "M01")["phases"]["1"]["residential_m2"] - 1045000 * units.SF) < 1e-6
    assert "max" in _rule(preset, "M02") and "max_m2" not in _rule(preset, "M02")
    assert abs(preset.assumptions["grade_m"] - 10 * 0.3048) < 1e-9
    units.set_system("us")
    assert units.length(67.056) == "220 ft"
    assert units.area(48562.0) == "12.0 acres"
    assert units.floor_area(977345.0) == "10,520,000 sf"
    assert units.elevation(6.5532, "BCB") == "21.5 ft BCB"
    units.set_system("metric")
    assert units.length(67.056) == "67 m"


def test_baseline_meets_the_approval(base, preset):
    specs, snap = base
    m = UrbanModel.from_snapshot(snap)
    res = {r.rule_id: r for r in evaluate(m, preset.rules, preset.assumptions)}
    assert len(res) == 13 and [k for k, r in res.items() if r.status != "pass"] == []
    met = compute_metrics(m, preset.assumptions)
    assert 83 < met["site_area_ha"] * 1e4 / units.ACRE < 85
    assert met["open_space_share"] >= 0.25
    for ph, d in M.program(specs).items():
        cap = _rule(preset, "M01")["phases"][ph]["residential_m2"] / units.SF
        assert 0.97 * cap <= d["residential"] <= cap
    units.set_system("us")
    assert fmt_metric("gfa_m2", met["gfa_m2"]).endswith(" sf")


def test_l_shaped_footprints_are_true_outlines(base):
    """No convex hulls: an L keeps its courtyard."""
    specs, snap = base
    m = UrbanModel.from_snapshot(snap)
    for s in specs:
        if s["user"].get("ud.role") == "building":
            area = abs(M._area([(p[0], p[1]) for p in s["geom"]["footprint"]]))
            assert abs(m.get(s["user"]["ud.id"]).area - area) / area < 1e-6


def test_scripted_yield_agent_is_caught(base, preset):
    from core import compute_review
    specs, snap = base
    steps = M.session(specs)
    after = M.snapshot(M.apply(specs, steps))
    rv = compute_review(snap, after, M.steps_for(steps))
    ir = compute_intent_review(rv, snap, after, preset)
    assert rv.counts == {"added": 2, "removed": 0, "modified": 10}
    assert ir.headline() == "7 design rules broken"
    assert sorted(d.rule_id for d in ir.newly_failing()) == ["M01", "M02", "M03", "M04", "M05", "M08", "M12"]
    by = {n.uid: [b["message"] for b in n.breaks] for n in ir.notes.values()}
    assert by["MY-COMMON-1"][0] == "Common Tower 1 is 234 ft tall (cap 180 ft)"
    assert any("into The Common (flood storage)" in t for t in by["MY-COMMON-1"])
    assert by["MY-P1A-2"][0] == "Townhouse MY-P1A-2 is 69 ft tall within 60 ft of Alder Street (cap 40 ft)"
    assert set(ir.blocking_change_ids()) == {c.change_id for c in rv.changes}


def test_agent_buildings_without_ud_data_still_get_phase_and_use(base, preset):
    """A box an AI drops on the buildings layer without any ud.* text: phase from the phase zone, use from the parcel
    under it, and the approval's rules still apply."""
    specs, _ = base
    x, y = M.at(6.5, 282.0)
    raw = M._ext("raw", "Box", [(x - 6, y - 6), (x + 6, y - 6), (x + 6, y + 6), (x - 6, y + 6)], 0.0, 90.0, {})
    m = UrbanModel.from_snapshot(M.snapshot(specs + [raw]))
    e = m.by_obj[raw["id"]]
    assert e.role == "building" and m.phase_of(e) == "4" and m.landuse_of(e) == "residential"
    res = {r.rule_id: r for r in evaluate(m, preset.rules, preset.assumptions)}
    assert res["M04"].status == "fail" and res["M05"].status == "fail"


def test_clip_area_exact_for_non_convex():
    L = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]
    U = [(2, 2), (12, 2), (12, 12), (2, 12)]
    assert abs(g.clip_area(L, U) - 28.0) < 1e-9


def test_height_band_counts_from_street_edge_not_centreline(base, preset):
    """Every building the band covers is found, including those only within reach of the street's edge."""
    specs, _ = base
    ops = [{"op": "set_extrusion", "key": s["key"], "height": 16.0, "footprint": s["geom"]["footprint"],
            "z0": s["geom"]["z0"], "user": {"ud.floors": 5}} for s in specs if s["user"].get("ud.role") == "building"]
    m = UrbanModel.from_snapshot(M.snapshot(M.apply(specs, [{"label": "x", "ops": ops}])))
    alder = m.get("ST-ALDER")
    near = {b.uid for b in m.buildings() if _touch_distance(b, alder) <= 60 * 0.3048}
    res = next(r for r in evaluate(m, preset.rules, preset.assumptions) if r.rule_id == "M04")
    assert len(near) == 24
    assert near <= set(res.offender_uids())
