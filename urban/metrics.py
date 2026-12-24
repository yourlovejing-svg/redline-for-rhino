"""District metrics computed from an :class:`UrbanModel` (all deterministic, units in metres).

The numbers a client or a reviewer actually asks about: how much open space, how much floor area by use, how many
homes and jobs, how walkable. Assumptions (unit size, household size, m² per job) come from the preset so a firm can
set its own; every derived figure is labelled "indicative" in the UI.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import geom2d as g
from . import units as U
from .elements import Element, UrbanModel

DEFAULT_ASSUMPTIONS = {
    "unit_gfa_m2": 75.0,          # average gross floor area per dwelling
    "household_size": 4.0,        # persons per household (PSA 2020 national average is about 4.1)
    "job_gfa_m2": 30.0,           # gross floor area per job (office / light industry mix)
    "residential_uses": ["residential", "mixed_use"],
    "employment_uses": ["office", "industrial", "light_industrial", "commercial", "mixed_use", "civic"],
}


def _sum(xs: List[float]) -> float:
    return float(sum(xs))


def gfa_by_use(model: UrbanModel) -> Dict[str, float]:
    """Building GFA (footprint × storeys) by the land use of the parcel it stands on (or its own landuse)."""
    out: Dict[str, float] = {}
    for b in model.buildings():
        use = model.landuse_of(b) or "unassigned"
        out[use] = out.get(use, 0.0) + b.gfa
    return out


def network_stats(model: UrbanModel) -> Dict[str, float]:
    nodes, edges, _ = model.network()
    deg = g.degrees(len(nodes), edges)
    site = model.site()
    def inside(i: int) -> bool:
        return site is None or g.point_polygon_distance(nodes[i], site.pts) <= 5.0
    inter = sum(1 for i, d in enumerate(deg) if d >= 3 and inside(i))
    dead = 0
    for i, d in enumerate(deg):
        if d == 1 and inside(i):
            # a dead end that sits on the site boundary is a connection out, not a cul-de-sac
            if site is not None and g.point_polyline_distance(nodes[i], site.pts, True) <= 5.0:
                continue
            dead += 1
    km2 = model.site_area() / 1e6
    return {"intersections": float(inter), "dead_ends": float(dead),
            "intersection_density_per_km2": inter / km2 if km2 > 0 else 0.0,
            "street_length_m": _sum([e[2] for e in edges])}


def open_space_components(model: UrbanModel, tol: float = 1.0) -> int:
    spaces = model.open_spaces()
    pairs = []
    for i in range(len(spaces)):
        for j in range(i + 1, len(spaces)):
            if g.bounds_overlap(spaces[i].bounds(), spaces[j].bounds(), tol) and \
                    g.polygon_distance(spaces[i].pts, spaces[j].pts) <= tol:
                pairs.append((i, j))
    return len(g.components(len(spaces), pairs)) if spaces else 0


def compute_metrics(model: UrbanModel, assumptions: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    a = dict(DEFAULT_ASSUMPTIONS)
    a.update(assumptions or {})
    site_area = model.site_area()
    os_area = _sum([e.area for e in model.open_spaces()])
    parcels = model.parcels()
    parcel_area = _sum([p.area for p in parcels])
    by_use = gfa_by_use(model)
    excluded = set(a.get("gfa_excluded_uses") or [])
    gfa = _sum([v for k, v in by_use.items() if k not in excluded])
    res_uses = set(a["residential_uses"])
    emp_uses = set(a["employment_uses"])
    res_gfa = _sum([v * (0.5 if k == "mixed_use" else 1.0) for k, v in by_use.items() if k in res_uses])
    emp_gfa = _sum([v * (0.5 if k == "mixed_use" else 1.0) for k, v in by_use.items() if k in emp_uses])
    units = res_gfa / float(a["unit_gfa_m2"]) if a["unit_gfa_m2"] else 0.0
    jobs = emp_gfa / float(a["job_gfa_m2"]) if a["job_gfa_m2"] else 0.0
    pop = units * float(a["household_size"])
    floors = [b.storeys for b in model.buildings()]
    grade = float(a.get("grade_m", 0.0))
    heights = [b.z1 - grade for b in model.buildings()]
    spaces = 0.0
    res_spaces = 0.0
    for b in model.buildings():
        try:
            n = float(b.extra.get("ud.spaces", "0") or 0)
        except ValueError:
            n = 0.0
        spaces += n
        if b.extra.get("ud.serves", "") == "residential":
            res_spaces += n
    out: Dict[str, float] = {
        "site_area_ha": site_area / 1e4,
        "open_space_ha": os_area / 1e4,
        "open_space_share": os_area / site_area if site_area else 0.0,
        "open_space_m2_per_resident": os_area / pop if pop else 0.0,
        "open_space_components": float(open_space_components(model)),
        "parcels": float(len(parcels)),
        "parcel_area_ha": parcel_area / 1e4,
        "gfa_m2": gfa,
        "gross_far": gfa / site_area if site_area else 0.0,
        "net_far": gfa / parcel_area if parcel_area else 0.0,
        "residential_gfa_m2": res_gfa,
        "employment_gfa_m2": emp_gfa,
        "dwellings": units,
        "population": pop,
        "jobs": jobs,
        "jobs_housing_ratio": jobs / units if units else 0.0,
        "buildings": float(len(floors)),
        "max_floors": float(max(floors) if floors else 0),
        "max_height_m": float(max(heights) if heights else 0.0),
        "parking_spaces": spaces,
        "parking_per_home": res_spaces / units if units else 0.0,
        "mean_floors": float(sum(floors) / len(floors)) if floors else 0.0,
    }
    for k, v in network_stats(model).items():
        out[k] = v
    for use, v in by_use.items():
        out["gfa_m2:" + use] = v
    return out


METRIC_LABELS: Dict[str, Tuple[str, str, int]] = {
    # key: (label, unit, decimals)
    "open_space_ha": ("Public open space", "ha", 1),
    "open_space_share": ("Open space share of site", "%", 0),
    "open_space_m2_per_resident": ("Open space per resident", "m²", 0),
    "open_space_components": ("Separate open-space pieces", "", 0),
    "gfa_m2": ("Total floor area (GFA)", "m²", -3),
    "residential_gfa_m2": ("Residential floor area", "m²", -3),
    "gross_far": ("Gross FAR", "", 2),
    "dwellings": ("Homes (indicative)", "", -1),
    "population": ("Residents (indicative)", "", -2),
    "jobs": ("Jobs (indicative)", "", -2),
    "jobs_housing_ratio": ("Jobs per home", "", 2),
    "parcels": ("Parcels", "", 0),
    "buildings": ("Buildings", "", 0),
    "max_floors": ("Tallest building", "floors", 0),
    "max_height_m": ("Tallest building height", "m", 0),
    "parking_spaces": ("Parking spaces", "", -1),
    "parking_per_home": ("Residential parking per home", "", 2),
    "intersection_density_per_km2": ("Intersections per km²", "", 0),
    "dead_ends": ("Dead-end streets", "", 0),
}


def fmt_metric(key: str, value: float, approx: bool = True) -> str:
    label, unit, dec = METRIC_LABELS.get(key, (key, "", 2))
    if unit == "%":
        return "{:.0f}%".format(100.0 * value)
    if unit == "ha":
        return U.area(value * 1e4)
    if unit == "m":
        return U.length(value, max(0, dec))
    if unit == "m²" and (key.startswith("gfa") or key.endswith("gfa_m2")):
        return ("≈ " if approx and value >= 1e4 else "") + U.floor_area(value)
    if unit == "m²":
        return U.area(value, big=False)
    if dec < 0:
        q = 10 ** (-dec)
        s = "{:,.0f}".format(round(value / q) * q)
        if q >= 10 and approx:
            s = "≈ " + s
    else:
        s = "{:,.{d}f}".format(value, d=dec)
    return s + (" " + unit if unit and unit != "%" else "")


def metric_deltas(before: Dict[str, float], after: Dict[str, float], keys: Optional[List[str]] = None,
                  rel_tol: float = 0.005) -> List[Dict[str, Any]]:
    """Changed headline metrics, in METRIC_LABELS order: [{key,label,before,after,delta,text}]."""
    out = []
    for k in keys or list(METRIC_LABELS.keys()):
        b, a = before.get(k), after.get(k)
        if b is None or a is None:
            continue
        if abs(a - b) <= max(1e-9, rel_tol * max(abs(a), abs(b))):
            continue
        label = METRIC_LABELS.get(k, (k, "", 2))[0]
        pct = ""
        if abs(b) > 1e-9 and METRIC_LABELS.get(k, ("", "", 0))[1] != "%":
            pct = " ({:+.0f}%)".format(100.0 * (a - b) / abs(b))
        out.append({"key": k, "label": label, "before": b, "after": a, "delta": a - b,
                    "text": "{}: {} → {}{}".format(label, fmt_metric(k, b), fmt_metric(k, a), pct)})
    return out
