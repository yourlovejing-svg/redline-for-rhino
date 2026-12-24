"""Downstream impact: which later-stage elements an accepted change leaves stale or broken.

Edges come from two places:
- explicit lineage written by generators / agents: ``ud.derived_from`` (parcel ← block ← streets) and ``ud.parcel``
  (building ← parcel);
- stage order from the preset (S5 open space → S6 streets → S7 parcels → S8 land use → S9 buildings).

For every element downstream of a changed one we test cheap validity predicates on the *current* model:
    parcel   a street now runs through it · it now cuts into open space · it lost its frontage
    building its parcel is gone · it spills outside the parcel · its typology no longer fits the parcel's land use
Broken predicates → ``invalid`` (must be regenerated or the upstream change rejected); otherwise ``recheck``
(still geometrically fine, but derived from something that changed).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import geom2d as g
from .elements import Element, UrbanModel
from .preset import Preset


@dataclass
class Impact:
    uid: str
    role: str
    stage: str
    status: str                      # invalid | recheck
    reason: str
    upstream: List[str] = field(default_factory=list)       # changed uids it depends on
    change_ids: List[str] = field(default_factory=list)     # changes that caused it
    hint: Optional[Tuple[float, float]] = None
    pts: List[Tuple[float, float]] = field(default_factory=list)   # plan outline (for viewport / report)
    z: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {"uid": self.uid, "role": self.role, "stage": self.stage, "status": self.status,
                "reason": self.reason, "upstream": list(self.upstream), "change_ids": list(self.change_ids),
                "hint": [round(self.hint[0], 2), round(self.hint[1], 2)] if self.hint else None,
                "pts": [[round(p[0], 2), round(p[1], 2)] for p in self.pts], "z": self.z}


def children_index(model: UrbanModel) -> Dict[str, List[str]]:
    """parent uid -> child uids (explicit lineage only)."""
    kids: Dict[str, List[str]] = {}
    for e in model.elements.values():
        parents = list(e.derived_from)
        if e.parcel and e.parcel not in parents:
            parents.append(e.parcel)
        for p in parents:
            kids.setdefault(p, []).append(e.uid)
    return kids


def descendants(kids: Dict[str, List[str]], roots: Sequence[str]) -> Dict[str, Set[str]]:
    """child uid -> set of root uids it (transitively) depends on."""
    out: Dict[str, Set[str]] = {}
    for r in roots:
        stack = list(kids.get(r, []))
        seen: Set[str] = set()
        while stack:
            c = stack.pop()
            if c in seen:
                continue
            seen.add(c)
            out.setdefault(c, set()).add(r)
            stack.extend(kids.get(c, []))
    return out


def _street_through(parcel: Element, model: UrbanModel, tol: float) -> Optional[Element]:
    pb = parcel.bounds()
    for s in model.streets():
        if s.shape != "polyline" or s.cls == "highway":
            continue
        half = (s.width or 0.0) / 2.0
        if not g.bounds_overlap(pb, s.bounds(), half):
            continue
        # does the street corridor (centreline ± half width - tol) enter the parcel?
        inner = half - tol
        if inner <= 0:
            continue
        d = g.polygon_polyline_distance(parcel.pts, s.pts)
        if d < inner - 1e-6:
            return s
    return None


def _open_space_cut(parcel: Element, model: UrbanModel, min_area: float = 5.0) -> Optional[Element]:
    for o in model.open_spaces():
        if g.bounds_overlap(parcel.bounds(), o.bounds()) and g.clip_area(parcel.pts, o.pts) >= min_area:
            return o
    return None


def _has_frontage(parcel: Element, model: UrbanModel, tol: float) -> bool:
    for s in model.streets():
        half = (s.width or 0.0) / 2.0
        if not g.bounds_overlap(parcel.bounds(), s.bounds(), half + tol):
            continue
        if s.shape == "polyline" and g.polygon_polyline_distance(parcel.pts, s.pts) - half <= tol:
            return True
        if s.shape == "polygon" and g.polygon_distance(parcel.pts, s.pts) <= tol:
            return True
    return False


def check_element(e: Element, model: UrbanModel, preset: Preset, tol: float = 1.0
                  ) -> Tuple[Optional[str], List[str]]:
    """(reason the element is now invalid or None, uids that cause it — empty = 'any changed parent')."""
    if e.role == "parcel" and e.shape == "polygon":
        s = _street_through(e, model, tol)
        if s is not None:
            return "street {} now runs through it".format(s.uid), [s.uid]
        o = _open_space_cut(e, model)
        if o is not None:
            return "it now cuts into {}".format(o.uid), [o.uid]
        if not _has_frontage(e, model, 2.0):
            streets = []
            for u in e.derived_from:
                par = model.get(u)
                if par is not None and par.role == "street":
                    streets.append(u)
            return "it lost its street frontage", streets
    if e.role == "building" and e.shape == "polygon":
        par = model.get(e.parcel) if e.parcel else None
        if e.parcel and par is None:
            return "its parcel {} no longer exists".format(e.parcel), [e.parcel]
        if par is not None:
            if not g.contains(par.pts, e.pts, 0.5):
                return "it no longer fits inside parcel {}".format(par.uid), [par.uid]
            if not preset.typology_allowed(e.typology, par.landuse):
                return "a {} does not fit {} land use".format(e.typology.replace("_", " "),
                                                               par.landuse.replace("_", " ")), [par.uid]
    return None, []


def compute_impacts(before: UrbanModel, after: UrbanModel, preset: Preset,
                    changed: Dict[str, List[str]], updated: Set[str]) -> List[Impact]:
    """changed: upstream uid -> change ids that touched it. updated: uids the agent itself changed (not stale)."""
    kids = children_index(after)
    kids_before = children_index(before)
    for p, cs in kids_before.items():     # removed parents keep their old children
        for c in cs:
            if c not in kids.setdefault(p, []):
                kids[p].append(c)
    deps = descendants(kids, list(changed.keys()))
    out: List[Impact] = []
    for uid, roots in sorted(deps.items(), key=lambda kv: (preset.order(preset.stage_of(after.get(kv[0]) or
                                                                                         before.get(kv[0]) or
                                                                                         Element(kv[0], "", "?"))),
                                                           kv[0])):
        if uid in updated:
            continue
        e = after.get(uid)
        if e is None:
            continue
        reason, culprits = check_element(e, after, preset)
        ups = sorted(roots)
        if reason and culprits:
            hit = [r for r in ups if r in culprits]
            if hit:
                ups = hit
            elif not any(c in changed for c in culprits):
                # broken by something that did not change in this review: not this review's doing
                reason = None
        cause_ids: List[str] = []
        for r in ups:
            for c in changed.get(r, []):
                if c not in cause_ids:
                    cause_ids.append(c)
        if reason:
            out.append(Impact(uid, e.role, preset.stage_of(e), "invalid", reason, ups, cause_ids, e.centroid,
                              list(e.pts), e.z0))
        else:
            out.append(Impact(uid, e.role, preset.stage_of(e), "recheck",
                              "derived from {} which changed".format(", ".join(ups[:3]) +
                                                                     ("…" if len(ups) > 3 else "")),
                              ups, cause_ids, e.centroid, list(e.pts), e.z0))
    return out


def summarize(impacts: Sequence[Impact], preset: Preset) -> List[str]:
    """'Street ST-C2 changed → 6 parcels invalid, 14 buildings to re-check' style lines, grouped by cause."""
    by_cause: Dict[Tuple[str, ...], List[Impact]] = {}
    for i in impacts:
        by_cause.setdefault(tuple(i.upstream[:2]), []).append(i)
    lines = []
    for ups, items in sorted(by_cause.items(), key=lambda kv: -len(kv[1])):
        parts = []
        for status in ("invalid", "recheck"):
            for role in ("block", "parcel", "building"):
                n = sum(1 for i in items if i.status == status and i.role == role)
                if n:
                    noun = role + ("s" if n != 1 else "")
                    parts.append("{} {} {}".format(n, noun, "broken" if status == "invalid" else "to re-check"))
        if parts:
            lines.append("{} changed → {}".format(" + ".join(ups), ", ".join(parts)))
    return lines
