"""Rule kinds on small synthetic models (one behaviour per test)."""
import pytest

from scenarios import district as D
from urban import Preset, UrbanModel, compute_metrics, evaluate
from urban.rules import Context, evaluate_rule

R = D._rect


def model(specs):
    return UrbanModel.from_snapshot(D.snapshot(specs))


def park(key="rp", rect=(0, 300, 400, 340)):
    return D._curve(key, "UD::05_OpenSpace", "Park", R(*rect), {"ud.id": key.upper(), "ud.role": "riverfront_park"})


def finger(key, x0, x1, y0=100, y1=300):
    return D._curve(key, "UD::05_OpenSpace", key, R(x0, y0, x1, y1), {"ud.id": key.upper(), "ud.role": "green_finger"})


def street(key, pts, w=14, cls="local"):
    return D._curve(key, "UD::06_Streets", key, pts, {"ud.id": key.upper(), "ud.role": "street", "ud.width": w,
                                                     "ud.class": cls}, closed=False)


def parcel(key, rect, use="residential", derived=""):
    return D._curve(key, "UD::07_Parcels", key, R(*rect), {"ud.id": key.upper(), "ud.role": "parcel",
                                                         "ud.landuse": use, "ud.derived_from": derived})


def bldg(key, rect, floors=3, parcel_id="", typ="townhouse", use=""):
    u = {"ud.id": key.upper(), "ud.role": "building", "ud.floors": floors, "ud.parcel": parcel_id,
         "ud.typology": typ}
    if use:
        u["ud.landuse"] = use
    return D._ext(key, "UD::09_Buildings", key, R(*rect), floors * 3.5, u)


def run(specs, rule):
    return evaluate_rule(Context(model(specs)), rule)


def test_elements_from_records_shapes_and_roles():
    m = model([park(), street("s1", [(0, 0), (100, 0)]), bldg("b1", (0, 0, 10, 10), floors=4)])
    assert m.get("RP").shape == "polygon" and m.get("RP").area == pytest.approx(400 * 40)
    assert m.get("S1").shape == "polyline" and m.get("S1").width == 14
    b = m.get("B1")
    assert b.shape == "polygon" and b.storeys == 4 and b.gfa == pytest.approx(400)


def test_min_width_rule_reports_pinch():
    r = {"id": "R", "kind": "min_width", "severity": "error", "params": {"roles": ["green_finger"], "min_m": 25}}
    assert run([finger("gf1", 0, 35)], r).status == "pass"
    res = run([finger("gf1", 0, 18)], r)
    assert res.failed and res.offences[0].uids == ["GF1"] and "18.0 m" in res.offences[0].message


def test_connects_with_class_filter():
    zone_emp = D._curve("ze", "UD::04_Zones", "emp", R(0, 0, 400, 100), {"ud.id": "ZE", "ud.role": "zone",
                                                                         "ud.class": "employment"})
    zone_live = D._curve("zl", "UD::04_Zones", "live", R(0, 100, 400, 300), {"ud.id": "ZL", "ud.role": "zone",
                                                                             "ud.class": "living"})
    r = {"id": "R", "kind": "connects", "params": {"roles": ["green_finger"],
                                                  "groups": [["riverfront_park"], ["zone:employment"]],
                                                  "group_names": ["the riverfront", "the employment edge"]}}
    ok = run([park(), zone_emp, zone_live, finger("gf1", 50, 85)], r)
    assert ok.status == "pass"
    short = run([park(), zone_emp, zone_live, finger("gf1", 50, 85, y0=150)], r)
    assert short.failed and "employment edge" in short.offences[0].message
    cut = run([park(), zone_emp, zone_live, finger("gf1", 50, 85, y1=280)], r)
    assert "riverfront" in cut.offences[0].message


def test_no_overlap_with_landuse_filter():
    flood = D._curve("fl", "UD::00_Base", "flood", R(0, 250, 400, 400), {"ud.id": "FL", "ud.role": "flood_zone"})
    r = {"id": "R", "kind": "no_overlap", "params": {"subject_roles": ["parcel"], "subject_landuse": ["residential"],
                                                    "protected_roles": ["flood_zone"]}}
    res = run([flood, parcel("p1", (0, 200, 50, 260)), parcel("p2", (60, 200, 110, 260), "industrial")], r)
    assert res.failed and len(res.offences) == 1 and res.offences[0].uids == ["P1", "FL"]
    assert res.offences[0].value == pytest.approx(500)


def test_frontage_and_separation():
    specs = [street("s1", [(0, 0), (200, 0)]), parcel("p1", (0, 7, 50, 50)), parcel("p2", (0, 60, 50, 100))]
    res = run(specs, {"id": "R", "kind": "frontage", "params": {"roles": ["parcel"]}})
    assert [o.uids for o in res.offences] == [["P2"]]
    specs = [parcel("a", (0, 0, 50, 50), "industrial"), parcel("b", (70, 0, 120, 50)),
             parcel("c", (300, 0, 350, 50))]
    res = run(specs, {"id": "R", "kind": "separation",
                      "params": {"roles": ["parcel"], "a": ["industrial"], "b": ["residential"], "min_m": 30}})
    assert res.failed and res.offences[0].uids == ["A", "B"] and res.value == pytest.approx(20)


def test_walk_distance_uses_the_street_network():
    # open space at the west end; homes 600 m east along a street, 100 m as the crow flies from nothing else
    specs = [D._curve("os", "UD::05_OpenSpace", "os", R(0, 10, 50, 60), {"ud.id": "OS", "ud.role": "open_space"}),
             street("s1", [(0, 0), (800, 0)]),
             parcel("near", (60, 7, 100, 40)), parcel("far", (600, 7, 640, 40))]
    res = run(specs, {"id": "R", "kind": "walk_distance",
                      "params": {"roles": ["parcel"], "landuse": ["residential"], "max_m": 400, "min_share": 0.9}})
    assert res.value == pytest.approx(0.5)
    assert res.failed and res.offences[0].uids == ["FAR"]


def test_access_spacing_counts_continuous_frontage():
    river = D._curve("rv", "UD::00_Base", "river", [(0, 360), (1000, 360)], {"ud.id": "RV", "ud.role": "river"},
                     closed=False)
    rp = park(rect=(0, 300, 1000, 340))
    lanes = [street("l%d" % i, [(x, 0), (x, 293)]) for i, x in enumerate((100, 500, 900))]
    r = {"id": "R", "kind": "access_spacing", "params": {"max_gap_m": 250, "reach_m": 3}}
    res = run([river, rp] + lanes, r)
    assert res.failed and res.value == pytest.approx(400, abs=1)
    drive = street("dr", [(0, 293), (1000, 293)])
    assert run([river, rp, drive] + lanes, r).status == "pass"


def test_gradient_inside_parcel_and_height_near():
    specs = [D._spec("c", "UD::03_BigIdea", "c", {"type": "point", "location": [0, 0, 0]},
                     {"ud.id": "C", "ud.role": "district_center"})]
    for i in range(6):
        specs.append(bldg("b%d" % i, (100 * i, 0, 100 * i + 10, 10), floors=20 - 3 * i))
    r = {"id": "R", "kind": "gradient", "params": {"max_rho": -0.3}}
    assert run(specs, r).status == "pass"
    specs[-1] = bldg("b5", (500, 0, 510, 10), floors=40)
    specs[-2] = bldg("b4", (400, 0, 410, 10), floors=40)
    specs[-3] = bldg("b3", (300, 0, 310, 10), floors=40)
    assert run(specs, r).failed                      # tall buildings at the edge break it
    p = parcel("p1", (0, 0, 30, 30))
    res = run([p, bldg("in", (5, 5, 20, 20), parcel_id="P1"), bldg("out", (20, 20, 40, 40), parcel_id="P1")],
              {"id": "R", "kind": "inside_parcel", "params": {}})
    assert [o.uids[0] for o in res.offences] == ["OUT"]
    res = run([park(), bldg("t", (0, 280, 20, 295), floors=12)],
              {"id": "R", "kind": "height_near", "params": {"within_m": 40, "max_floors": 6}})
    assert res.failed and "12 floors" in res.offences[0].message


def test_metric_rule_and_preset_profile_override():
    pre = Preset.load(profile={"name": "Studio X", "rules": {"R01": {"params": {"min_m": 40}}},
                               "assumptions": {"unit_gfa_m2": 100}})
    r01 = [r for r in pre.rules if r["id"] == "R01"][0]
    assert r01["params"]["min_m"] == 40 and "firm profile" in r01["source"]
    assert pre.assumptions["unit_gfa_m2"] == 100
    m = model(D.baseline())
    res = {r.rule_id: r for r in evaluate(m, pre.rules, pre.assumptions)}
    assert res["R01"].failed                          # 35 m fingers fail a 40 m firm minimum
    met = compute_metrics(m, pre.assumptions)
    met2 = compute_metrics(m, {"unit_gfa_m2": 75})
    assert met["dwellings"] < met2["dwellings"]


def test_district_baseline_passes_every_rule():
    pre = Preset.load()
    res = evaluate(model(D.baseline()), pre.rules, pre.assumptions)
    assert [r.rule_id for r in res if r.status != "pass"] == []


def test_example_firm_profile_file():
    import json, os
    path = os.path.join(os.path.dirname(__file__), "..", "profiles", "example_studio.json")
    pre = Preset.load(profile=json.load(open(path, encoding="utf-8")))
    ids = [r["id"] for r in pre.rules]
    assert "F01" in ids and [r for r in pre.rules if r["id"] == "R01"][0]["params"]["min_m"] == 30
    res = {r.rule_id: r for r in evaluate(model(D.baseline()), pre.rules, pre.assumptions)}
    assert res["F01"].status == "pass" and res["R01"].status == "pass"
