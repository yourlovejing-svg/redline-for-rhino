"""Design-intent rules: executable checks over an :class:`UrbanModel`.

A rule is data (from a preset or a firm profile) + a kind implemented here:

    {"id": "R01", "kind": "min_width", "stage": "S5_open_space", "severity": "error",
     "title": "Green fingers keep their width", "params": {"roles": ["green_finger"], "min_m": 25},
     "rationale": "...", "source": "Stance: green fingers"}

Every check returns a :class:`RuleResult` with the offending element ids and a plan point to show in the viewport,
so a failure can be pinned on the change that caused it. Kinds:

    min_width        strip-like open spaces keep a minimum crossing width (pinch detection)
    connects         each element touches every listed group (e.g. riverfront AND the employment edge)
    no_overlap       subjects (parcels, buildings, optionally filtered by land use) stay out of protected areas
    frontage         every parcel touches a public street
    separation       two land uses keep a minimum distance
    access_spacing   public ways reach the river at least every N metres
    walk_distance    share of homes within N metres (network) of public open space
    min_metric /     a district metric stays above / below / inside a range
    max_metric / metric_range
    gradient         building height falls with distance from the centre (Spearman ρ)
    inside_parcel    buildings stand inside their parcel
    height_near      buildings close to a feature stay under a height cap
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import geom2d as g
from .elements import Element, UrbanModel
from . import units as U
from .metrics import METRIC_LABELS, compute_metrics, fmt_metric

Pt = Tuple[float, float]


@dataclass
class Offence:
    uids: List[str]
    message: str
    hint: Optional[Pt] = None
    value: Optional[float] = None
    region: Optional[List[Pt]] = None          # area the offence is about (a phase, a zone) for attribution
    region_roles: Tuple[str, ...] = ()         # roles of the elements whose change in ``region`` can cause it

    def to_dict(self) -> Dict[str, Any]:
        return {"uids": list(self.uids), "message": self.message,
                "hint": [round(self.hint[0], 2), round(self.hint[1], 2)] if self.hint else None,
                "value": self.value}


@dataclass
class RuleResult:
    rule_id: str
    title: str
    stage: str
    severity: str                  # error | warning
    status: str                    # pass | fail | n/a
    value: Optional[float] = None
    value_text: str = ""
    threshold_text: str = ""
    offences: List[Offence] = field(default_factory=list)
    rationale: str = ""
    source: str = ""

    @property
    def failed(self) -> bool:
        return self.status == "fail"

    def offender_uids(self) -> List[str]:
        out: List[str] = []
        for o in self.offences:
            for u in o.uids:
                if u not in out:
                    out.append(u)
        return out

    def summary(self) -> str:
        if self.status == "n/a":
            return "{}: not applicable yet".format(self.title)
        if not self.failed:
            return "{} ✓ {}".format(self.title, self.value_text).strip()
        n = len(self.offences)
        if n == 1:
            return self.offences[0].message
        if n == 0:
            return "{}: {} (target {})".format(self.title, self.value_text, self.threshold_text)
        return "{}: {} problems — {}".format(self.title, n, self.offences[0].message)

    def to_dict(self) -> Dict[str, Any]:
        return {"rule_id": self.rule_id, "title": self.title, "stage": self.stage, "severity": self.severity,
                "status": self.status, "value": self.value, "value_text": self.value_text,
                "threshold_text": self.threshold_text, "offences": [o.to_dict() for o in self.offences],
                "rationale": self.rationale, "source": self.source, "summary": self.summary()}


class Context(object):
    """Shared per-model cache (metrics, open-space walk distances) so rules don't recompute."""

    def __init__(self, model: UrbanModel, assumptions: Optional[Dict[str, Any]] = None):
        self.model = model
        self.assumptions = assumptions or {}
        self._metrics: Optional[Dict[str, float]] = None

    @property
    def metrics(self) -> Dict[str, float]:
        if self._metrics is None:
            self._metrics = compute_metrics(self.model, self.assumptions)
        return self._metrics


# ------------------------------------------------------------------------------------------------ helpers
def _sel(model: UrbanModel, params: Dict[str, Any], prefix: str = "") -> List[Element]:
    roles = params.get(prefix + "roles") or []
    uses = params.get(prefix + "landuse") or []
    ids = params.get(prefix + "ids") or []
    out = []
    pool = [e for e in (model.get(u) for u in ids) if e is not None] if ids else model.of(*roles)
    for e in pool:
        if uses:
            if model.landuse_of(e) not in uses:
                continue
        out.append(e)
    return out


def _touch_distance(a: Element, b: Element) -> float:
    if not a.pts or not b.pts:
        return float("inf")
    if a.shape == "polygon" and b.shape == "polygon":
        return g.polygon_distance(a.pts, b.pts)
    if a.shape == "polygon" and b.shape == "polyline":
        return g.polygon_polyline_distance(a.pts, b.pts) - (b.width or 0.0) / 2.0
    if a.shape == "polyline" and b.shape == "polygon":
        return g.polygon_polyline_distance(b.pts, a.pts) - (a.width or 0.0) / 2.0
    if a.shape == "polyline" and b.shape == "polyline":
        return g.polyline_distance(a.pts, b.pts) - ((a.width or 0.0) + (b.width or 0.0)) / 2.0
    pa = a.pts[0] if a.shape == "point" else a.centroid
    if b.shape == "polygon":
        return g.point_polygon_distance(pa, b.pts)
    return g.point_polyline_distance(pa, b.pts) - (b.width or 0.0) / 2.0


def _fmt(v: float, unit: str = "m", dec: int = 0) -> str:
    if unit == "m":
        return U.length(v, dec)
    if unit == "m²":
        return U.area(v)
    return "{:,.{d}f} {}".format(v, unit, d=dec).strip()


def _overlap_hint(a: Sequence[Pt], b: Sequence[Pt]) -> Pt:
    if g.is_convex(b):
        part = g._clip_convex(a, b)
        if len(part) >= 3:
            return g.centroid(part)
    if g.is_convex(a):
        part = g._clip_convex(b, a)
        if len(part) >= 3:
            return g.centroid(part)
    return g.centroid(a)


# ------------------------------------------------------------------------------------------------ kinds
def k_min_width(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    min_m = float(p.get("min_m", 0))
    worst: Optional[float] = None
    offs: List[Offence] = []
    for e in _sel(ctx.model, p):
        if e.shape != "polygon":
            continue
        w, at = g.min_width(e.pts, step=float(p.get("step_m", 2.0)))
        worst = w if worst is None else min(worst, w)
        if w < min_m - 0.05:
            offs.append(Offence([e.uid], "{} narrows to {} (minimum {})".format(e.label(), _fmt(w, "m", 1),
                                                                               _fmt(min_m)), at, w))
    return worst, offs, "≥ " + _fmt(min_m)


def k_connects(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    tol = float(p.get("tol_m", 1.0))
    groups = p.get("groups") or []
    names = p.get("group_names") or [", ".join(gr) for gr in groups]
    offs: List[Offence] = []
    subjects = _sel(ctx.model, p)
    site = ctx.model.site()
    for e in subjects:
        missing = []
        for gi, gr in enumerate(groups):
            ok = False
            for role in gr:
                cls = ""
                if ":" in role:
                    role, cls = role.split(":", 1)
                if role == "site_edge":
                    if site is not None and e.shape == "polygon" and \
                            g.polyline_distance(e.pts, site.pts, True, True) <= tol:
                        ok = True
                    continue
                for t in ctx.model.of(role):
                    if cls and t.cls != cls:
                        continue
                    if t.uid != e.uid and _touch_distance(e, t) <= tol:
                        ok = True
                        break
                if ok:
                    break
            if not ok:
                missing.append(names[gi] if gi < len(names) else ", ".join(gr))
        if missing:
            offs.append(Offence([e.uid], "{} no longer reaches {}".format(e.label(), " or ".join(missing)),
                                e.centroid))
    return float(len(subjects) - len(offs)), offs, "touches {}".format(" and ".join(names))


def k_no_overlap(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    min_area = float(p.get("min_overlap_m2", 1.0))
    protected = [e for e in ctx.model.of(*(p.get("protected_roles") or [])) if e.shape == "polygon"]
    what = p.get("protected_name") or ", ".join(p.get("protected_roles") or [])
    offs: List[Offence] = []
    total = 0.0
    for s in _sel(ctx.model, p, "subject_"):
        if s.shape != "polygon":
            continue
        sb = s.bounds()
        for t in protected:
            if not g.bounds_overlap(sb, t.bounds()):
                continue
            a = g.clip_area(s.pts, t.pts)
            if a >= min_area:
                total += a
                offs.append(Offence([s.uid, t.uid], "{} cuts {} into {}".format(
                    s.label(), U.area(a, big=False), t.label() if p.get("name_target", True) else what),
                    _overlap_hint(s.pts, t.pts), a))
    return total, offs, "no overlap with " + what


def k_frontage(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    tol = float(p.get("tol_m", 2.0))
    streets = ctx.model.streets()
    offs: List[Offence] = []
    subjects = _sel(ctx.model, p)
    for e in subjects:
        if e.shape != "polygon":
            continue
        eb = e.bounds()
        ok = False
        for s in streets:
            if not g.bounds_overlap(eb, s.bounds(), (s.width or 0) / 2 + tol):
                continue
            if _touch_distance(e, s) <= tol:
                ok = True
                break
        if not ok:
            offs.append(Offence([e.uid], "{} has no street frontage".format(e.label()), e.centroid))
    return float(len(subjects) - len(offs)), offs, "every parcel on a street"


def k_separation(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    min_m = float(p.get("min_m", 0))
    a_set = [e for e in ctx.model.of(*(p.get("roles") or ["parcel"])) if e.landuse in (p.get("a") or [])]
    b_set = [e for e in ctx.model.of(*(p.get("roles") or ["parcel"])) if e.landuse in (p.get("b") or [])]
    offs: List[Offence] = []
    worst: Optional[float] = None
    for a in a_set:
        for b in b_set:
            if a.uid == b.uid or not g.bounds_overlap(a.bounds(), b.bounds(), min_m):
                continue
            d = g.polygon_distance(a.pts, b.pts)
            worst = d if worst is None else min(worst, d)
            if d < min_m:
                mid = ((a.centroid[0] + b.centroid[0]) / 2, (a.centroid[1] + b.centroid[1]) / 2)
                offs.append(Offence([a.uid, b.uid], "{} ({}) is {} from {} ({}); keep {}".format(
                    a.label(), a.landuse, _fmt(d), b.label(), b.landuse, _fmt(min_m)), mid, d))
    if worst is None and a_set and b_set:
        worst = min_m            # nothing closer than the buffer
    return worst, offs, "≥ " + _fmt(min_m)


def _project_on(pts: Sequence[Pt], q: Pt) -> Tuple[float, float]:
    """(arc-length position along polyline, distance) of q's nearest point."""
    best = (float("inf"), 0.0)
    run = 0.0
    for i in range(len(pts) - 1):
        d, near = g.point_segment_distance(q, pts[i], pts[i + 1])
        if d < best[0]:
            best = (d, run + g.dist(pts[i], near))
        run += g.dist(pts[i], pts[i + 1])
    return best[1], best[0]


def k_access_spacing(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    max_gap = float(p.get("max_gap_m", 250))
    reach = float(p.get("reach_m", 10.0))
    rivers = [e for e in ctx.model.of(*(p.get("river_roles") or ["river"])) if e.shape == "polyline"]
    edge = [e for e in ctx.model.of(*(p.get("edge_roles") or ["riverfront_park"])) if e.shape == "polygon"]
    if not rivers:
        return None, [], "≤ " + _fmt(max_gap)
    river = max(rivers, key=lambda e: e.length)
    L = river.length
    positions: List[float] = []
    for a in ctx.model.of(*(p.get("access_roles") or ["street", "green_finger"])):
        if not a.pts or a.cls == "highway":
            continue
        targets = edge or [river]
        if not any(_touch_distance(a, t) <= reach for t in targets):
            continue
        # every sample of the element (every ~20 m) that is within reach of the riverfront is an access point:
        # a lane ending at the park gives one, a drive running along the park gives continuous access
        half = (a.width or 0.0) / 2.0 if a.shape == "polyline" else 0.0
        for q in _samples(a.pts, a.shape == "polygon", 20.0):
            if any((g.point_polygon_distance(q, t.pts) if t.shape == "polygon"
                    else g.point_polyline_distance(q, t.pts)) - half <= reach
                   for t in _near_targets(q, targets, reach + half)):
                positions.append(_project_on(river.pts, q)[0])
    positions = sorted(positions)
    stops = [0.0] + positions + [L]
    gaps = [(stops[i + 1] - stops[i], stops[i], stops[i + 1]) for i in range(len(stops) - 1)]
    offs: List[Offence] = []
    worst = max(gp[0] for gp in gaps) if gaps else None
    for gap, s0, s1 in gaps:
        if gap > max_gap + 0.5:
            mid = _point_at(river.pts, (s0 + s1) / 2)
            offs.append(Offence([river.uid], "{} of riverbank without public access (max {})".format(
                _fmt(gap), _fmt(max_gap)), mid, gap))
    return worst, offs, "≤ " + _fmt(max_gap)


def _samples(pts: Sequence[Pt], closed: bool, step: float) -> List[Pt]:
    out: List[Pt] = []
    n = len(pts)
    m = n if closed else n - 1
    for i in range(max(m, 0)):
        a, b = pts[i], pts[(i + 1) % n]
        L = g.dist(a, b)
        k = max(1, int(L / step))
        for j in range(k):
            t = j / float(k)
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    if pts and not closed:
        out.append(pts[-1])
    return out


def _point_at(pts: Sequence[Pt], s: float) -> Pt:
    run = 0.0
    for i in range(len(pts) - 1):
        L = g.dist(pts[i], pts[i + 1])
        if run + L >= s and L > 0:
            t = (s - run) / L
            return (pts[i][0] + t * (pts[i + 1][0] - pts[i][0]), pts[i][1] + t * (pts[i + 1][1] - pts[i][1]))
        run += L
    return pts[-1]


class _Grid(object):
    """Uniform grid over points for nearest-neighbour queries (no dependencies)."""

    def __init__(self, pts: Sequence[Pt], cell: float = 100.0) -> None:
        self.cell = cell
        self.pts = pts
        self.cells: Dict[Tuple[int, int], List[int]] = {}
        for i, p in enumerate(pts):
            self.cells.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append(i)

    def nearest(self, q: Pt, k: int = 3, max_rings: int = 30) -> List[int]:
        cx, cy = int(q[0] // self.cell), int(q[1] // self.cell)
        found: List[int] = []
        for r in range(max_rings):
            for i in range(cx - r, cx + r + 1):
                for j in range(cy - r, cy + r + 1):
                    if max(abs(i - cx), abs(j - cy)) != r:
                        continue
                    found.extend(self.cells.get((i, j), []))
            if len(found) >= k and r >= 1:
                break
        return sorted(found, key=lambda i: g.dist(q, self.pts[i]))[:k]


def _near_targets(q: Pt, targets: Sequence[Element], reach: float) -> List[Element]:
    return [t for t in targets if g.bounds_overlap((q[0], q[1], q[0], q[1]), t.bounds(), reach)]


def walk_distances(model: UrbanModel, targets: Sequence[Element], subjects: Sequence[Element],
                   access_m: float = 25.0) -> Dict[str, float]:
    """Network distance (m) from each subject's centroid to the nearest target polygon, along streets."""
    nodes, edges, _ = model.network()
    out: Dict[str, float] = {}
    if not nodes:
        for s in subjects:
            out[s.uid] = min((g.point_polygon_distance(s.centroid, t.pts) for t in targets), default=float("inf"))
        return out
    sources: Dict[int, float] = {}
    for i, n in enumerate(nodes):
        d = min((g.point_polygon_distance(n, t.pts) for t in _near_targets(n, targets, access_m)),
                default=float("inf"))
        if d <= access_m:
            sources[i] = d
    best = g.dijkstra(len(nodes), edges, sources) if sources else [float("inf")] * len(nodes)
    grid = _Grid(nodes)
    for s in subjects:
        c = s.centroid
        direct = min((g.point_polygon_distance(c, t.pts) for t in _near_targets(c, targets, access_m)),
                     default=float("inf"))
        # enter the network at the 3 nearest nodes
        via = min((g.dist(c, nodes[i]) + best[i] for i in grid.nearest(c, 3)), default=float("inf"))
        out[s.uid] = min(via, direct if direct <= access_m else float("inf"))
    return out


def k_walk_distance(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    max_m = float(p.get("max_m", 400))
    min_share = float(p.get("min_share", 0.9))
    targets = [e for e in ctx.model.of(*(p.get("target_roles") or ["green_finger", "riverfront_park", "open_space"]))
               if e.shape == "polygon"]
    subjects = [e for e in _sel(ctx.model, p) if e.shape == "polygon"]
    if not subjects or not targets:
        return None, [], "{:.0f}% within {}".format(100 * min_share, _fmt(max_m))
    dist = walk_distances(ctx.model, targets, subjects, float(p.get("access_m", 25.0)))
    far = [s for s in subjects if dist.get(s.uid, float("inf")) > max_m]
    share = 1.0 - len(far) / float(len(subjects))
    offs: List[Offence] = []
    if share < min_share:
        for s in sorted(far, key=lambda s: -dist.get(s.uid, 0))[:12]:
            d = dist.get(s.uid, float("inf"))
            offs.append(Offence([s.uid], "{} is {} walk from {} (max {})".format(
                s.label(), "over 2 km" if d == float("inf") else _fmt(d), p.get("target_name", "public open space"),
                _fmt(max_m)), s.centroid, d))
    return share, offs, "≥ {:.0f}% within {}".format(100 * min_share, _fmt(max_m))


def _metric_rule(lo: Optional[float], hi: Optional[float]) -> Callable[[Context, Dict[str, Any]],
                                                                       Tuple[Optional[float], List[Offence], str]]:
    def run(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
        key = p["metric"]
        v = ctx.metrics.get(key)
        mn = p.get("min", lo)
        mx = p.get("max", hi)
        thr = []
        if mn is not None:
            thr.append("≥ " + fmt_metric(key, float(mn), approx=False))
        if mx is not None:
            thr.append("≤ " + fmt_metric(key, float(mx), approx=False))
        if v is None:
            return None, [], " and ".join(thr)
        label = METRIC_LABELS.get(key, (key, "", 2))[0]
        offs: List[Offence] = []
        if mn is not None and v < float(mn) - 1e-9:
            offs.append(Offence([], "{} is {} (minimum {})".format(label, fmt_metric(key, v),
                                                                   fmt_metric(key, float(mn), False)), None, v))
        if mx is not None and v > float(mx) + 1e-9:
            offs.append(Offence([], "{} is {} (maximum {})".format(label, fmt_metric(key, v),
                                                                   fmt_metric(key, float(mx), False)), None, v))
        return v, offs, " and ".join(thr)
    return run


def k_gradient(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    max_rho = float(p.get("max_rho", -0.3))
    c = ctx.model.center()
    bs = ctx.model.buildings()
    if c is None or len(bs) < 5:
        return None, [], "ρ ≤ {:.1f}".format(max_rho)
    rho = g.spearman([g.dist(b.centroid, c) for b in bs], [float(b.storeys) for b in bs])
    offs: List[Offence] = []
    if rho > max_rho:
        # the buildings that break the gradient most: tall and far from the centre
        dmax = max(g.dist(b.centroid, c) for b in bs) or 1.0
        fmax = max(b.storeys for b in bs) or 1
        worst = sorted(bs, key=lambda b: -(g.dist(b.centroid, c) / dmax) * (b.storeys / float(fmax)))[:3]
        msg = "Height no longer steps down from the centre (ρ = {:+.2f}, target ≤ {:+.1f})".format(rho, max_rho)
        offs.append(Offence([b.uid for b in worst], msg, worst[0].centroid if worst else None, rho))
    return rho, offs, "ρ ≤ {:+.1f}".format(max_rho)


def k_inside_parcel(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    tol = float(p.get("tol_m", 0.5))
    offs: List[Offence] = []
    bs = ctx.model.buildings()
    for b in bs:
        par = ctx.model.get(b.parcel) if b.parcel else None
        if par is None:
            # find a parcel by containment of the centroid
            par = next((q for q in ctx.model.parcels() if g.point_in_polygon(b.centroid, q.pts)), None)
            if par is None:
                offs.append(Offence([b.uid], "{} stands on no parcel".format(b.label()), b.centroid))
                continue
        if not g.contains(par.pts, b.pts, tol):
            offs.append(Offence([b.uid, par.uid], "{} spills outside parcel {}".format(b.label(), par.label()),
                                b.centroid))
    return float(len(bs) - len(offs)), offs, "inside its parcel"


def k_height_near(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    within = float(p.get("within_m", 60))
    max_f = int(p.get("max_floors", 6))
    near_roles = p.get("near_roles") or ["riverfront_park"]
    feats = [e for e in ctx.model.of(*near_roles) if e.pts]
    offs: List[Offence] = []
    for b in ctx.model.buildings():
        if b.storeys <= max_f:
            continue
        for f in feats:
            if g.bounds_overlap(b.bounds(), f.bounds(), within + (f.width or 0.0) / 2.0) and _touch_distance(b, f) <= within:
                offs.append(Offence([b.uid], "{} is {} floors within {} of {} (cap {})".format(
                    b.label(), b.storeys, _fmt(within), f.label(), max_f), b.centroid, float(b.storeys)))
                break
    return float(len(offs)), offs, "≤ {} floors within {}".format(max_f, _fmt(within))


# ------------------------------------------------------------------------------------------------ code / entitlement kinds
def _grade(ctx: Context, p: Dict[str, Any]) -> float:
    return float(p.get("grade_m", ctx.assumptions.get("grade_m", 0.0)))


def _named(ctx: Context, p: Dict[str, Any], key: str = "near") -> List[Element]:
    """Elements picked by ``<key>_ids`` (ud.id list) or ``<key>_roles``."""
    ids = p.get(key + "_ids") or []
    roles = p.get(key + "_roles") or []
    out = [ctx.model.get(u) for u in ids]
    res = [e for e in out if e is not None and e.pts]
    if roles:
        res += [e for e in ctx.model.of(*roles) if e.pts and e not in res]
    return res


def k_max_height(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    """Building height above grade against a global cap and tighter caps near named features.

    params: max_m (global), grade_m, bands: [{near_ids|near_roles, within_m, max_m, name}]
    """
    grade = _grade(ctx, p)
    cap = p.get("max_m")
    bands = []
    for b in p.get("bands") or []:
        bands.append((float(b.get("within_m", 0)), float(b["max_m"]), _named(ctx, b), b.get("name", "")))
    bands.sort(key=lambda t: t[1])                 # tightest cap first
    offs: List[Offence] = []
    tallest = 0.0
    for b in ctx.model.buildings():
        h = b.z1 - grade
        tallest = max(tallest, h)
        hit = None
        for within, mx, feats, name in bands:
            if h <= mx + 0.05:
                continue
            for f in feats:
                if g.bounds_overlap(b.bounds(), f.bounds(), within + (f.width or 0.0) / 2.0) and _touch_distance(b, f) <= within:
                    hit = (within, mx, name or f.label())
                    break
            if hit:
                break
        if hit:
            offs.append(Offence([b.uid], "{} is {} tall within {} of {} (cap {})".format(
                b.label(), U.length(h), U.length(hit[0]), hit[2], U.length(hit[1])), b.centroid, h))
        elif cap is not None and h > float(cap) + 0.05:
            offs.append(Offence([b.uid], "{} is {} tall (cap {})".format(b.label(), U.length(h),
                                                                         U.length(float(cap))), b.centroid, h))
    thr = []
    if cap is not None:
        thr.append("≤ " + U.length(float(cap)))
    for within, mx, _, name in bands:
        thr.append("≤ {} within {} of {}".format(U.length(mx), U.length(within), name or "edge"))
    return tallest, offs, "; ".join(thr)


def k_min_elevation(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    """Lowest occupied floor (building base z) at or above a design flood elevation.

    params: min_m (all buildings), datum, stricter: [{landuse: [...], min_m, name}]
    """
    datum = p.get("datum", "")
    base_min = float(p.get("min_m", 0.0))
    stricter = [(set(s.get("landuse") or []), float(s["min_m"]), s.get("name", "")) for s in p.get("stricter") or []]
    offs: List[Offence] = []
    lowest: Optional[float] = None
    for b in ctx.model.buildings():
        if b.extra.get("ud.below_grade_ok") == "1":
            continue
        use = ctx.model.landuse_of(b)
        need, why = base_min, ""
        for uses, mn, name in stricter:
            if use in uses and mn > need:
                need, why = mn, name
        lowest = b.z0 if lowest is None else min(lowest, b.z0)
        if b.z0 < need - 0.01:
            offs.append(Offence([b.uid], "{} ground floor at {} (minimum {}{})".format(
                b.label(), U.elevation(b.z0, datum), U.elevation(need, datum),
                " for " + why if why else ""), b.centroid, b.z0))
    thr = "≥ " + U.elevation(base_min, datum)
    for _, mn, name in stricter:
        thr += "; ≥ {} for {}".format(U.elevation(mn, datum), name or "listed uses")
    return lowest, offs, thr


def _phase_buildings(ctx: Context) -> Dict[str, List[Element]]:
    out: Dict[str, List[Element]] = {}
    for b in ctx.model.buildings():
        out.setdefault(ctx.model.phase_of(b) or "?", []).append(b)
    return out


def k_phase_cap(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    """Per-phase entitlement: residential / non-residential / total GFA caps, minimum active ground floor and
    minimum open space.

    params: phases: {"1": {"residential_m2":…, "nonresidential_m2":…, "total_m2":…, "active_ground_m2":…,
                           "open_space_m2":…}, …}, tolerance (share, default 0)
    """
    a = ctx.assumptions
    res_uses = set(a.get("residential_uses") or ["residential"])
    excluded = set(a.get("gfa_excluded_uses") or [])
    tol = float(p.get("tolerance", 0.0))
    phases = p.get("phases") or {}
    by_phase = _phase_buildings(ctx)
    os_by_phase: Dict[str, float] = {}
    zones = [z for z in ctx.model.of("phase", "zone") if z.extra.get("ud.phase") and z.shape == "polygon"]
    for o in ctx.model.open_spaces():
        if zones:      # open space counts toward the phase(s) it lies in
            for z in zones:
                if g.bounds_overlap(o.bounds(), z.bounds()):
                    ph = z.extra["ud.phase"]
                    os_by_phase[ph] = os_by_phase.get(ph, 0.0) + g.clip_area(o.pts, z.pts)
        else:
            ph = ctx.model.phase_of(o)
            os_by_phase[ph] = os_by_phase.get(ph, 0.0) + o.area
    offs: List[Offence] = []
    worst = 0.0
    for ph in sorted(phases, key=lambda s: (len(s), s)):
        caps = phases[ph]
        bs = by_phase.get(ph, [])
        res = sum(b.gfa for b in bs if ctx.model.landuse_of(b) in res_uses)
        non = sum(b.gfa for b in bs if ctx.model.landuse_of(b) not in res_uses
                  and ctx.model.landuse_of(b) not in excluded)
        act = sum(b.area for b in bs if b.extra.get("ud.active_ground") == "1")
        anchor = None
        if bs:                      # the building nearest the middle of the phase (always on the site)
            mid = g.centroid([b.centroid for b in bs]) if len(bs) >= 3 else bs[0].centroid
            anchor = min((b.centroid for b in bs), key=lambda c: g.dist(c, mid))
        def _over(val: float, key: str, label: str) -> None:
            nonlocal worst
            cap = caps.get(key)
            if cap is None:
                return
            cap = float(cap)
            worst = max(worst, val / cap if cap else 0.0)
            if val > cap * (1.0 + tol) + 1.0:
                ids = [b.uid for b in sorted(bs, key=lambda b: -b.gfa)]
                zone = next((z for z in zones if z.extra["ud.phase"] == ph), None)
                offs.append(Offence(ids, "Phase {} {} is {} (cap {}, +{:.0f}%)".format(
                    ph, label, U.floor_area(val), U.floor_area(cap), 100.0 * (val - cap) / cap), anchor, val,
                    region=list(zone.pts) if zone is not None else None, region_roles=("building",)))
        _over(res, "residential_m2", "residential floor area")
        _over(non, "nonresidential_m2", "non-residential floor area")
        _over(res + non, "total_m2", "floor area")
        mn_act = caps.get("active_ground_m2")
        if mn_act is not None and act < float(mn_act) - 1.0:
            offs.append(Offence([b.uid for b in bs if b.extra.get("ud.active_ground") == "1"],
                                "Phase {} active ground floor is {} (minimum {})".format(
                                    ph, U.floor_area(act), U.floor_area(float(mn_act))), anchor, act))
        mn_os = caps.get("open_space_m2")
        if mn_os is not None:
            have = os_by_phase.get(ph, 0.0)
            if have < float(mn_os) * (1.0 - tol) - 1.0:
                zone = next((z for z in zones if z.extra["ud.phase"] == ph), None)
                spaces = [o for o in ctx.model.open_spaces()
                          if (zone is not None and g.bounds_overlap(o.bounds(), zone.bounds())
                              and g.clip_area(o.pts, zone.pts) > 1.0) or (zone is None and ctx.model.phase_of(o) == ph)]
                offs.append(Offence([o.uid for o in spaces], "Phase {} open space is {} (minimum {})".format(
                    ph, U.area(have), U.area(float(mn_os))), spaces[0].centroid if spaces else anchor, have,
                    region=list(zone.pts) if zone is not None else None,
                    region_roles=("open_space", "green_finger", "riverfront_park")))
    return worst, offs, "within each phase's approved program"


def k_min_area(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    """Named elements keep at least an area (e.g. a flood-storage common).  params: ids, min_m2"""
    mn = float(p.get("min_m2", 0.0))
    offs: List[Offence] = []
    val: Optional[float] = None
    for uid in p.get("ids") or []:
        e = ctx.model.get(uid)
        if e is None:
            offs.append(Offence([uid], "{} is missing".format(uid), None, 0.0))
            continue
        val = e.area if val is None else min(val, e.area)
        if e.area < mn - 1.0:
            offs.append(Offence([uid], "{} is {} (minimum {})".format(e.label(), U.area(e.area), U.area(mn)),
                                e.centroid, e.area))
    return val, offs, "≥ " + U.area(mn)


def k_clearance(ctx: Context, p: Dict[str, Any]) -> Tuple[Optional[float], List[Offence], str]:
    """Subjects keep a clear distance from features (wetland buffers, rail, tank farms).

    params: roles / landuse (subjects), near_ids / near_roles (features), min_m, name
    """
    mn = float(p.get("min_m", 0.0))
    feats = _named(ctx, p)
    subs = [e for e in _sel(ctx.model, p) if e.pts]
    offs: List[Offence] = []
    worst: Optional[float] = None
    for s in subs:
        for f in feats:
            if not g.bounds_overlap(s.bounds(), f.bounds(), mn + (f.width or 0.0)):
                continue
            d = max(0.0, _touch_distance(s, f))
            worst = d if worst is None else min(worst, d)
            if d < mn - 0.01:
                offs.append(Offence([s.uid], "{} is {} from {} (keep {})".format(
                    s.label(), U.length(d), p.get("name") or f.label(), U.length(mn)), s.centroid, d))
                break
    if worst is None and subs and feats:
        worst = mn
    return worst, offs, "≥ {} from {}".format(U.length(mn), p.get("name") or "listed features")


KINDS: Dict[str, Callable[[Context, Dict[str, Any]], Tuple[Optional[float], List[Offence], str]]] = {
    "min_width": k_min_width,
    "connects": k_connects,
    "no_overlap": k_no_overlap,
    "frontage": k_frontage,
    "separation": k_separation,
    "access_spacing": k_access_spacing,
    "walk_distance": k_walk_distance,
    "min_metric": _metric_rule(None, None),
    "max_metric": _metric_rule(None, None),
    "metric_range": _metric_rule(None, None),
    "gradient": k_gradient,
    "inside_parcel": k_inside_parcel,
    "height_near": k_height_near,
    "max_height": k_max_height,
    "min_elevation": k_min_elevation,
    "phase_cap": k_phase_cap,
    "min_area": k_min_area,
    "clearance": k_clearance,
}


def _value_text(kind: str, value: Optional[float], p: Dict[str, Any]) -> str:
    if value is None:
        return ""
    if kind in ("min_width", "access_spacing", "separation"):
        return _fmt(value, "m", 1 if kind == "min_width" else 0)
    if kind == "walk_distance":
        return "{:.0f}%".format(100 * value)
    if kind in ("min_metric", "max_metric", "metric_range"):
        return fmt_metric(p.get("metric", ""), value)
    if kind == "gradient":
        return "ρ = {:+.2f}".format(value)
    if kind == "no_overlap":
        return "{} overlap".format(U.area(value, big=False)) if value else ""
    return ""


def evaluate_rule(ctx: Context, rule: Dict[str, Any]) -> RuleResult:
    kind = rule.get("kind", "")
    fn = KINDS.get(kind)
    params = dict(rule.get("params") or {})
    res = RuleResult(rule_id=rule.get("id", kind), title=rule.get("title", kind), stage=rule.get("stage", ""),
                     severity=rule.get("severity", "warning"), status="n/a",
                     rationale=rule.get("rationale", ""), source=rule.get("source", ""))
    if fn is None:
        res.threshold_text = "unknown rule kind {!r}".format(kind)
        return res
    value, offs, thr = fn(ctx, params)
    res.value = value
    res.threshold_text = thr
    res.value_text = _value_text(kind, value, params)
    if kind == "max_height" and value is not None:
        res.value_text = "tallest " + U.length(value)
    if kind == "min_elevation" and value is not None:
        res.value_text = "lowest " + U.elevation(value, params.get("datum", ""))
    if kind == "min_area" and value is not None:
        res.value_text = U.area(value)
    if kind == "clearance" and value is not None:
        res.value_text = U.length(value)
    if kind == "phase_cap" and value is not None:
        res.value_text = "{:.0f}% of the tightest cap".format(100 * value)
    if kind in ("connects", "frontage", "inside_parcel", "height_near"):
        res.value_text = "none" if not offs else "{} issue{}".format(len(offs), "s" if len(offs) != 1 else "")
    res.offences = offs
    if value is None and not offs:
        res.status = "n/a"
    else:
        res.status = "fail" if offs else "pass"
    return res


def evaluate(model: UrbanModel, rules: Sequence[Dict[str, Any]],
             assumptions: Optional[Dict[str, Any]] = None) -> List[RuleResult]:
    if len(model) == 0:
        return []          # a model without ud.* data: nothing to check (and no metric rule may "fail")
    if assumptions and assumptions.get("units"):
        U.set_system(str(assumptions["units"]))
    ctx = Context(model, assumptions)
    return [evaluate_rule(ctx, r) for r in rules if r.get("enabled", True)]
