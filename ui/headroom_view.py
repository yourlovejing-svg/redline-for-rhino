"""What the headroom panel and its viewport preview show (pure Python: no Eto, no Rhino)."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from urban import geom2d as g
from urban import units as U
from urban.headroom import INF, Headroom, Limits, Result


class SliderSpec(object):
    """One movable limit. The slider holds integers; ``value * unit`` is the limit in metres / m² / factor."""

    def __init__(self, key: str, label: str, lo: int, hi: int, step: int, unit: float, start: float,
                 suffix: str) -> None:
        self.key, self.label, self.step, self.unit, self.suffix = key, label, step, unit, suffix
        self.start = int(round(start / unit))
        self.lo, self.hi = min(lo, self.start), max(hi, self.start)

    def snap(self, v: int) -> int:
        """Nearest step, but the preset's own value stays reachable."""
        if abs(v - self.start) * 2 <= self.step:
            return self.start
        return max(self.lo, min(self.hi, int(round(v / float(self.step))) * self.step))

    def limit(self, v: int) -> float:
        return v * self.unit

    def text(self, v: int) -> str:
        def one(n: int) -> str:
            if self.suffix == "%":
                return "{}%".format(n)
            if self.suffix == "FAR":
                return "{:.2f}".format(n / 100.0)
            if self.suffix.startswith("M"):
                return "{:.2f}M {}".format(n / 100.0, self.suffix[2:])
            return "{:,} {}".format(n, self.suffix)
        return one(v) if v == self.start else "{}  (was {})".format(one(v), one(self.start))


def slider_specs(h: Headroom) -> List[SliderSpec]:
    lim, us = h.limits, U.is_us()
    unit, sfx = (U.FT, "ft") if us else (1.0, "m")
    step = 5 if us else 1
    out = []
    if lim.height < INF:
        top = int(math.ceil(lim.height / unit * 1.8 / step)) * step
        out.append(SliderSpec("height", "Tallest building", int(40 if us else 12), top, step, unit, lim.height, sfx))
    if h.bands and lim.edge_height < INF:
        out.append(SliderSpec("edge_height", "Height at " + h.edge_name, int(20 if us else 6),
                              int(math.ceil(lim.edge_height / unit * 4 / step)) * step, step, unit, lim.edge_height, sfx))
        out.append(SliderSpec("edge_depth", "Depth of that edge", 0,
                              int(math.ceil(lim.edge_depth / unit * 3 / step)) * step, step, unit, lim.edge_depth, sfx))
    if h.has_phases:
        out.append(SliderSpec("phase", "Phase caps", 80, 150, 1, 0.01, 1.0, "%"))
    if lim.gfa < INF:
        a_unit, a_sfx = (10000 * U.SF, "M sf") if us else (10000.0, "M m\u00b2")
        v = lim.gfa / a_unit
        out.append(SliderSpec("gfa", "Total floor area", int(v * 0.9), int(v * 1.4), 1, a_unit, lim.gfa, a_sfx))
    if lim.far < INF:
        out.append(SliderSpec("far", "FAR", int(lim.far * 90), int(lim.far * 140), 1, 0.01, lim.far, "FAR"))
    return out


def limits_from(h: Headroom, specs: List[SliderSpec], values: Dict[str, int]) -> Limits:
    # an untouched slider gives the preset's exact limit, not the rounded one
    return h.limits.replace(**{s.key: s.limit(values[s.key]) for s in specs if values[s.key] != s.start})


class HeadroomView(object):
    def __init__(self, h: Headroom, res: Result, what_if: List[Tuple[str, Result]],
                 kept: Optional[Result] = None) -> None:
        n = int(math.floor(res.homes + 0.5))
        self.headline = "+{:,} homes".format(n) if n else "No room for more homes"
        gfa = h.gfa0 + res.added_m2
        far = "  \u00b7  FAR {:.2f}".format(gfa / h.site_area) if h.site_area else ""
        self.sub = "+{:.1f}% housing  \u00b7  {} buildings taller{}".format(res.pct, len(res.floors), far)
        self.warnings = []           # type: List[str]
        if res.over:
            self.warnings.append("{} existing building{} already above these heights".format(
                len(res.over), " is" if len(res.over) == 1 else "s are"))
        if res.over_caps:
            self.warnings.append("The existing plan is already over: " + ", ".join(res.over_caps))
        lim = res.limits
        if h.cap_change_note and (lim.phase > 1.0 + 1e-9 or lim.gfa > h.limits.gfa * (1 + 1e-9)
                                  or lim.far > h.limits.far * (1 + 1e-9)):
            self.warnings.append(h.cap_change_note)
        self.steps, self.crosses = step_lines(h, res, kept)
        self.bars = [("These limits", res.homes, True)] + [(lab, r.homes, False) for lab, r in what_if]
        self.reasons = []            # type: List[str]
        named = [p for p in res.phases if p["phase"]]
        for reason, phs in res.stopped_by.items():
            names = [p for p in phs if p]
            if names and len(names) < len(named):
                self.reasons.append("{} {}: stopped by {}".format(
                    "Phase" if len(names) == 1 else "Phases", _join(names), reason))
            else:
                self.reasons.append(("All phases: " if named else "") + "stopped by " + reason)


def step_lines(h: Headroom, res: Result, kept: Optional[Result]) -> Tuple[List[str], bool]:
    """What the added storeys do at the building-code heights, and whether any building newly crosses one."""
    lines = []                       # type: List[str]
    for q in res.crossed:
        n = len(q["new"])
        if n:
            lines.append("{} building{} newly over {} ({})".format(n, "" if n == 1 else "s", U.length(q["m"]), q["name"]))
    if lines and kept is not None:
        lines.append("Without that: +{:,.0f} homes on {} buildings".format(math.floor(kept.homes + 0.5), len(kept.floors)))
    if not lines and res.crossed:
        lines.append("No building newly crosses " + " or ".join(U.length(q["m"]) for q in res.crossed))
    return lines, any(q["new"] for q in res.crossed)


def _join(names: List[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def added_volumes(raised: List[Dict[str, Any]]) -> Tuple[List[Any], List[Any], List[Any]]:
    """Mesh (vertices, triangles) and outline segments of the storeys being added, one prism per building."""
    v = []                           # type: List[Any]
    f = []                           # type: List[Any]
    lines = []                       # type: List[Any]
    for r in raised:
        pts = [tuple(p[:2]) for p in r["pts"]]
        if len(pts) > 2 and pts[0] == pts[-1]:
            pts = pts[:-1]
        z0, z1, n, base = r["z1"], r["new_z1"], len(pts), len(v)
        v += [(x, y, z0) for x, y in pts] + [(x, y, z1) for x, y in pts]
        for i in range(n):
            j = (i + 1) % n
            f += [(base + i, base + j, base + n + j), (base + i, base + n + j, base + n + i)]
            lines += [((pts[i][0], pts[i][1], z1), (pts[j][0], pts[j][1], z1)),
                      ((pts[i][0], pts[i][1], z0), (pts[i][0], pts[i][1], z1))]
        for tri in g.triangulate(pts):
            f.append(tuple(base + n + _index(pts, p) for p in tri))
    return v, f, lines


def _index(pts: List[Any], p: Any) -> int:
    return min(range(len(pts)), key=lambda i: (pts[i][0] - p[0]) ** 2 + (pts[i][1] - p[1]) ** 2)


def edge_plane(h: Headroom, lim: Limits) -> Tuple[List[Any], List[Any], List[Any]]:
    """The tightest height limit as a sheet over the site side of its street: (vertices, triangles, outline)."""
    if not h.edge_features or lim.edge_height == INF or lim.edge_depth <= 0:
        return [], [], []
    site = h.model.site()
    z = h.grade + lim.edge_height
    v = []                           # type: List[Any]
    f = []                           # type: List[Any]
    lines = []                       # type: List[Any]
    for e in h.edge_features:
        if e.shape != "polyline" or len(e.pts) < 2:
            continue
        pts = _smooth([tuple(p[:2]) for p in e.pts], max(lim.edge_depth, 15.0))
        ref = site.centroid if site is not None else pts[0]
        normals = []
        for i in range(len(pts)):
            a, b = pts[max(0, i - 1)], pts[min(len(pts) - 1, i + 1)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(dx, dy) or 1.0
            normals.append((-dy / ln, dx / ln))
        mid = len(pts) // 2
        side = 1.0 if (ref[0] - pts[mid][0]) * normals[mid][0] + (ref[1] - pts[mid][1]) * normals[mid][1] > 0 else -1.0
        w = (e.width or 0.0) / 2.0
        near = [(p[0] + side * n[0] * w, p[1] + side * n[1] * w, z) for p, n in zip(pts, normals)]
        far = [(p[0] + side * n[0] * (w + lim.edge_depth), p[1] + side * n[1] * (w + lim.edge_depth), z)
               for p, n in zip(pts, normals)]
        base, k = len(v), len(pts)
        v += near + far
        for i in range(k - 1):
            f += [(base + i, base + i + 1, base + k + i + 1), (base + i, base + k + i + 1, base + k + i)]
            lines += [(near[i], near[i + 1]), (far[i], far[i + 1])]
        lines += [(near[0], far[0]), (near[-1], far[-1])]
    return v, f, lines


def _smooth(pts: List[Any], gap: float) -> List[Any]:
    """Drop vertices closer together than the sheet is deep: short kinks would fold the offset into spikes."""
    out = [pts[0]]
    for p in pts[1:-1]:
        if math.dist(p, out[-1]) >= gap and math.dist(p, pts[-1]) >= gap:
            out.append(p)
    return out + [pts[-1]]


class HeadroomController(object):
    """State behind the panel: slider values -> limits -> result -> view. ``on_change(result)`` updates the preview."""

    def __init__(self, h: Headroom, on_change: Any = None) -> None:
        self.h = h
        self.on_change = on_change
        self.specs = slider_specs(h)
        self.values = {s.key: s.start for s in self.specs}
        self.keep_steps = False
        self.result = None           # type: Any
        self.recompute()

    def recompute(self) -> None:
        self.limits = limits_from(self.h, self.specs, self.values).replace(steps=self.keep_steps)
        self.result = self.h.solve(self.limits, self.result.floors if self.result is not None else None)
        kept = None if self.keep_steps or not self.h.steps else self.h.solve(self.limits.replace(steps=True))
        self.view = HeadroomView(self.h, self.result, self.h.what_if(self.limits), kept)
        if self.on_change is not None:
            self.on_change(self)

    def set(self, key: str, raw: int) -> bool:
        spec = next(s for s in self.specs if s.key == key)
        v = spec.snap(int(raw))
        if v == self.values[key]:
            return False
        self.values[key] = v
        self.recompute()
        return True

    def set_keep_steps(self, on: bool) -> bool:
        if bool(on) == self.keep_steps:
            return False
        self.keep_steps = bool(on)
        self.result = None           # a different question: solve it fresh rather than from the earlier storeys
        self.recompute()
        return True

    def reset(self) -> None:
        self.keep_steps = False
        self.values = {s.key: s.start for s in self.specs}
        self.result = None
        self.recompute()

    def changed_limits(self) -> List[str]:
        return ["{}: {}".format(s.label, s.text(self.values[s.key])) for s in self.specs
                if self.values[s.key] != s.start]
