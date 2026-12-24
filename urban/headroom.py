"""Headroom: the most housing the rules leave room for, and which limit is in the way. Std-lib only, no AI.

One integer per residential building = storeys added on its own footprint; nothing is removed or moved.
Limits come from the preset the review uses (max_height with its bands, phase_cap, max_metric gfa_m2 / gross_far),
and each can be moved with a ``Limits`` value, so a panel can answer "what if the edge were 60 ft?" while a slider is
being dragged.

Method: storeys are spread evenly first (lowest buildings first), then the room that is left is filled by an exact
subset-sum over the remaining storeys, using Python big integers as bitsets (GRID m² resolution, areas rounded up, so a
result never exceeds a cap). ``Result.bound_m2`` is an upper bound no solution can pass; ``Result.gap_m2`` is the
distance to it.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import units as U
from .elements import Element, UrbanModel

GRID = 0.1            # m² per bit of the subset-sum
FILL_TOL = 100        # bits: 10 m² left over is full
MAX_ADD = 60          # storeys a building may gain when no height limit applies
INF = float("inf")


class Limits(object):
    """The movable limits. Heights and depth in metres, phase as a factor, gfa in m², far as a ratio."""

    __slots__ = ("height", "edge_height", "edge_depth", "phase", "gfa", "far", "steps")

    def __init__(self, height: float = INF, edge_height: float = INF, edge_depth: float = 0.0, phase: float = 1.0,
                 gfa: float = INF, far: float = INF, steps: bool = False) -> None:
        self.height, self.edge_height, self.edge_depth = height, edge_height, edge_depth
        self.phase, self.gfa, self.far = phase, gfa, far
        self.steps = steps           # True: no building may cross a building-code height step it is under today

    def replace(self, **kw: float) -> "Limits":
        new = copy.copy(self)
        for k, v in kw.items():
            setattr(new, k, v)
        return new

    def as_dict(self) -> Dict[str, float]:
        return {k: getattr(self, k) for k in self.__slots__}


class Result(object):
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.floors = {}             # type: Dict[str, int]    # building uid -> storeys added
        self.added_m2 = 0.0
        self.bound_m2 = 0.0
        self.homes = 0.0
        self.pct = 0.0
        self.phases = []             # type: List[Dict[str, Any]]
        self.stopped_by = {}         # type: Dict[str, List[str]]   # reason -> phases
        self.over = []               # type: List[str]         # existing buildings already above the height limits
        self.over_caps = []          # type: List[str]         # caps the existing plan already exceeds
        self.crossed = []            # type: List[Dict[str, Any]]  # code steps: buildings that newly go above each

    @property
    def gap_m2(self) -> float:
        return max(0.0, self.bound_m2 - self.added_m2)


class _Group(object):
    """Buildings that share a phase cap (or all buildings, when the preset has no phase rule)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.idx = []                # type: List[int]
        self.res0 = 0.0
        self.tot0 = 0.0
        self.res_cap = INF
        self.tot_cap = INF


def _reach(items: Sequence[Tuple[int, int]], cap: int) -> Tuple[int, List[Tuple[int, int, int]]]:
    """Largest reachable sum <= cap with item i used 0..n_i times. Returns (sum, [(item, times, size)] chosen)."""
    if cap <= 0:
        return 0, []
    mask = (1 << (cap + 1)) - 1
    bits = 1
    trail = []                       # type: List[Tuple[int, int, int, int]]
    for i, (size, n) in enumerate(items):
        k = 1
        while n > 0 and size > 0:
            t = min(k, n)
            w = size * t
            if w <= cap:
                trail.append((i, t, w, bits))
                bits |= (bits << w) & mask
            n -= t
            k *= 2
    best = bits.bit_length() - 1
    s = best
    chosen = []
    for i, t, w, before in reversed(trail):
        if (before >> s) & 1:
            continue                 # reachable without this bundle
        chosen.append((i, t, w))
        s -= w
    return best, chosen


class Headroom(object):
    def __init__(self, model: UrbanModel, rules: Sequence[Dict[str, Any]],
                 assumptions: Optional[Dict[str, Any]] = None) -> None:
        from .rules import _touch_distance
        a = dict(assumptions or {})
        if a.get("units"):
            U.set_system(str(a["units"]))
        self.model = model
        self.grade = float(a.get("grade_m", 0.0))
        self.unit_gfa = float(a.get("unit_gfa_m2", 95.0)) or 95.0
        fh = a.get("floor_height_m") or {}
        res_uses = set(a.get("residential_uses") or ["residential"])
        excluded = set(a.get("gfa_excluded_uses") or [])
        self.site_area = model.site_area()
        self.buildings = [b for b in model.buildings() if model.landuse_of(b) in res_uses]  # type: List[Element]
        self.floor_h = [float(fh.get(b.typology or "", fh.get("default", 3.2))) for b in self.buildings]
        self.res0 = sum(b.gfa for b in self.buildings)
        counted = [b for b in model.buildings() if model.landuse_of(b) not in excluded]
        self.gfa0 = sum(b.gfa for b in counted)

        lim = Limits()
        self.edge_name = ""
        self.edge_features = []      # type: List[Element]
        self.bands = []              # type: List[Tuple[float, float]]
        self.dist = []               # type: List[List[float]]
        phases = {}                  # type: Dict[str, Any]
        for r in rules:
            if not r.get("enabled", True):
                continue
            p = r.get("params") or {}
            kind = r.get("kind")
            if kind == "max_height":
                lim.height = min(lim.height, float(p.get("max_m") or INF))
                for bd in sorted(p.get("bands") or [], key=lambda q: float(q["max_m"])):
                    ids, roles = set(bd.get("near_ids") or []), set(bd.get("near_roles") or [])
                    feats = [e for e in model.elements.values() if e.uid in ids or e.role in roles]
                    if not self.bands:
                        lim.edge_height, lim.edge_depth = float(bd["max_m"]), float(bd.get("within_m", 0.0))
                        self.edge_name = bd.get("name") or "edge"
                        self.edge_features = feats
                    self.bands.append((float(bd.get("within_m", 0.0)), float(bd["max_m"])))
                    self.dist.append([min([_touch_distance(b, f) for f in feats] or [INF]) for b in self.buildings])
            elif kind == "phase_cap":
                for ph, caps in (p.get("phases") or {}).items():     # a preset may split the caps over several rules
                    phases.setdefault(ph, {}).update(caps)
            elif kind == "max_metric" and p.get("metric") == "gfa_m2":
                lim.gfa = min(lim.gfa, float(p["max"]))
            elif kind == "max_metric" and p.get("metric") == "gross_far":
                lim.far = min(lim.far, float(p["max"]))
        self.limits = lim            # as the preset states them
        self.groups = []             # type: List[_Group]
        if any(c.get("residential_m2") or c.get("total_m2") for c in phases.values()):
            by = {}                  # type: Dict[str, _Group]
            for ph in sorted(phases, key=lambda s: (len(s), s)):
                gr = _Group(ph)
                gr.res_cap = float(phases[ph].get("residential_m2") or INF)
                gr.tot_cap = float(phases[ph].get("total_m2") or INF)
                gr.tot0 = sum(b.gfa for b in counted if model.phase_of(b) == ph)
                by[ph] = gr
                self.groups.append(gr)
            rest = _Group("")
            for i, b in enumerate(self.buildings):
                by.get(model.phase_of(b) or "", rest).idx.append(i)
            if rest.idx:
                self.groups.append(rest)
        else:
            gr = _Group("")
            gr.idx = list(range(len(self.buildings)))
            self.groups.append(gr)
        for gr in self.groups:
            gr.res0 = sum(self.buildings[i].gfa for i in gr.idx)
        # Building-code heights where construction changes (high-rise rules, end of light wood frame...). Not limits:
        # a taller building is allowed, but costs more per home, so the panel says who crosses them.
        self.steps = sorted(({"m": float(q["height_m"]), "name": str(q.get("name") or ""), "source": str(q.get("source") or "")}
                             for q in a.get("code_steps") or []), key=lambda q: q["m"])  # type: List[Dict[str, Any]]
        self.cap_change_note = str(a.get("cap_change_note") or "")
        self.has_phases = len(self.groups) > 1 or bool(self.groups and self.groups[0].name)

    # ---------------------------------------------------------------- limits per building
    def height_cap(self, i: int, lim: Limits) -> float:
        cap = lim.height
        for k, (within, mx) in enumerate(self.bands):
            if k == 0:
                within, mx = lim.edge_depth, lim.edge_height
            elif lim.edge_height == INF:
                continue             # "no height limits": the softer bands go with the edge
            if self.dist[k][i] <= within:
                cap = min(cap, mx)
        if lim.steps:
            cap = min(cap, self.next_step(i))
        return cap

    def next_step(self, i: int) -> float:
        """The first code step above building ``i`` as it stands today."""
        h = self.buildings[i].z1 - self.grade
        return min([q["m"] for q in self.steps if h <= q["m"] + 0.05] or [INF])

    def crossings(self, x: Sequence[int]) -> List[Dict[str, Any]]:
        """Per code step: how many buildings the added storeys lift over it, and how many are above it already."""
        out = []
        h0 = [b.z1 - self.grade for b in self.buildings]
        for q in self.steps:
            top = q["m"] + 0.05
            new = [b.uid for b, h, k, fh in zip(self.buildings, h0, x, self.floor_h) if h <= top < h + k * fh]
            out.append(dict(q, new=new, already=sum(h > top for h in h0)))
        return out

    # ---------------------------------------------------------------- solve
    def solve(self, lim: Optional[Limits] = None, start: Optional[Dict[str, int]] = None) -> Result:
        """``start`` (storeys per uid of an earlier result) is built upon when it still fits, so that loosening a limit
        adds storeys instead of reshuffling them; it is dropped when it would cost homes."""
        lim = lim or self.limits
        if start:
            warm = self._solve(lim, start)
            cold = self._solve(lim, None)
            assert cold is not None
            if warm is None or warm.added_m2 < cold.added_m2 - FILL_TOL * GRID * len(self.groups):
                return cold
            # building on the earlier result must not pile storeys onto a few small plates
            return warm if max(warm.floors.values() or [0]) <= max(cold.floors.values() or [0]) + 1 else cold
        res = self._solve(lim, None)
        assert res is not None
        return res

    def _solve(self, lim: Limits, start: Optional[Dict[str, int]]) -> Optional[Result]:
        res = Result(lim)
        n = len(self.buildings)
        ub = [0] * n
        size = [int(math.ceil(b.area / GRID - 1e-6)) for b in self.buildings]
        for i, b in enumerate(self.buildings):
            cap = self.height_cap(i, lim)
            h = b.z1 - self.grade
            if h > cap + 0.05:
                res.over.append(b.uid)
            elif cap == INF:
                ub[i] = MAX_ADD
            else:
                ub[i] = min(MAX_ADD, max(0, int(math.floor((cap + 0.05 - h) / self.floor_h[i]))))
        room_all = min(lim.gfa, lim.far * self.site_area if self.site_area else INF) - self.gfa0
        if room_all < 0:
            res.over_caps.append("total floor area")
        big = 1 << 62
        left_all = big if room_all == INF else max(0, int(math.floor(room_all / GRID)))
        x = [0] * n
        total = "the FAR limit" if lim.far * self.site_area < lim.gfa else "total floor area"
        rooms = []                   # type: List[int]
        why = []                     # type: List[str]
        for gr in self.groups:
            r1 = gr.res_cap * lim.phase - gr.res0
            r2 = gr.tot_cap * lim.phase - gr.tot0
            if min(r1, r2) < 0:
                res.over_caps.append("phase {}".format(gr.name))
            room = min(r1, r2)
            rooms.append(big if room == INF else max(0, int(math.floor(room / GRID))))
            why.append("phase caps")
        # 1. spread evenly: one storey at a time, lowest building first, keeping a reserve for the exact step
        order = sorted(range(n), key=lambda i: (self.buildings[i].storeys, self.buildings[i].uid))
        group_of = {}                # type: Dict[int, int]
        for g_i, gr in enumerate(self.groups):
            for i in gr.idx:
                group_of[i] = g_i
        if start:
            for i in range(n):
                k = start.get(self.buildings[i].uid, 0)
                if k > ub[i]:
                    return None
                x[i] = k
        reserve = [int(1.2 * max([size[i] for i in gr.idx if ub[i]] or [0])) for gr in self.groups]
        reserve_all = max(reserve or [0])
        left = list(rooms)
        for i in range(n):
            left[group_of[i]] -= size[i] * x[i]
            left_all -= size[i] * x[i]
        if min(left + [left_all]) < 0:
            return None              # the earlier storeys no longer fit
        # A group stops at the first storey that does not fit: with more room the same sequence simply runs further,
        # so results change little from one slider position to the next.
        going = [bool(gr.idx) for gr in self.groups]
        level = min(x) if n else 0
        while any(going):
            level += 1
            moved = False
            for i in order:
                g_i = group_of[i]
                if not going[g_i] or x[i] >= ub[i] or x[i] >= level:
                    continue
                if left[g_i] - size[i] < reserve[g_i] or left_all - size[i] < reserve_all:
                    going[g_i] = False
                    continue
                x[i] += 1
                left[g_i] -= size[i]
                left_all -= size[i]
                moved = True
            if not moved and level > max(ub or [0]):
                break
        # 2. fill what is left exactly
        possible = []
        for g_i, gr in enumerate(self.groups):
            full = [(size[i], ub[i] - x[i]) for i in gr.idx]
            cap = min(left[g_i], left_all, sum(s * k for s, k in full))
            chosen = []              # type: List[Tuple[int, int, int]]
            for most in (1, 2, 4, MAX_ADD):          # the gentlest set of extra storeys that fills the room
                best, chosen = _reach([(s, min(k, most)) for s, k in full], cap)
                if cap - best <= FILL_TOL:
                    break
            for j, t, w in chosen:
                x[gr.idx[j]] += t
                left[g_i] -= w
                left_all -= w
            possible.append(min(rooms[g_i], sum(size[i] * ub[i] for i in gr.idx)))
        res.floors = {self.buildings[i].uid: x[i] for i in range(n) if x[i]}
        res.added_m2 = sum(self.buildings[i].area * x[i] for i in range(n))
        res.bound_m2 = min(sum(possible), big if room_all == INF else max(0, int(room_all / GRID))) * GRID
        res.homes = res.added_m2 / self.unit_gfa
        res.pct = 100.0 * res.added_m2 / self.res0 if self.res0 else 0.0
        res.crossed = self.crossings(x)
        # 3. what stops each phase
        for g_i, gr in enumerate(self.groups):
            smallest = min([size[i] for i in gr.idx] or [0])
            at_height = all(x[i] >= ub[i] for i in gr.idx)
            if not gr.idx:
                reason = "no housing"
            elif at_height:
                stepped = lim.steps and any(self.next_step(i) < self.height_cap(i, lim.replace(steps=False))
                                            for i in gr.idx)
                reason = "the building-code steps" if stepped else "height limits"
            elif left[g_i] <= left_all or left[g_i] < smallest:
                reason = why[g_i] if gr.name else total
            else:
                reason = total
            add = sum(self.buildings[i].area * x[i] for i in gr.idx)
            res.phases.append({"phase": gr.name, "added_m2": add, "homes": add / self.unit_gfa, "reason": reason,
                               "unused_m2": 0.0 if left[g_i] >= big // 2 else left[g_i] * GRID})
            res.stopped_by.setdefault(reason, []).append(gr.name)
        return res

    def what_if(self, lim: Optional[Limits] = None) -> List[Tuple[str, Result]]:
        """The same problem with one limit lifted at a time."""
        lim = lim or self.limits
        out = []
        if self.bands or lim.height < INF:
            out.append(("No height limits", self.solve(lim.replace(height=INF, edge_height=INF))))
        if self.has_phases:
            out.append(("No phase caps", self.solve(lim.replace(phase=INF))))
        if lim.gfa < INF:
            out.append(("No total cap", self.solve(lim.replace(gfa=INF))))
        if lim.far < INF:
            out.append(("No FAR limit", self.solve(lim.replace(far=INF))))
        return out

    # ---------------------------------------------------------------- results for the document
    def raised(self, res: Result) -> List[Dict[str, Any]]:
        """Buildings to rebuild: uid, object id, footprint, base, old and new top, new storey count."""
        out = []
        for b, fh in zip(self.buildings, self.floor_h):
            k = res.floors.get(b.uid, 0)
            if k:
                out.append({"uid": b.uid, "obj_id": b.obj_id, "pts": list(b.pts), "z0": b.z0, "z1": b.z1,
                            "new_z1": b.z1 + k * fh, "floors": int(round(b.storeys)) + k, "added": k})
        return out
