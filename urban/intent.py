"""Intent review: Redline's geometric diff + semantic diff + rule deltas + downstream impact, per change.

    intent = compute_intent_review(review, baseline, current, preset)
    intent.notes["c3"].breaks      -> ["Green finger GF-2 narrows to 18.0 m (minimum 25 m)"]
    intent.rule_deltas             -> newly failing / fixed / still failing rules
    intent.impacts                 -> parcels and buildings left broken or to re-check
    intent.stage_rows()            -> per-stage summary for the panel and the process book

Pure Python, std-lib only, Python 3.9+. Works on core dataclasses or their dicts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from . import geom2d as g
from .elements import Element, UrbanModel
from .impact import Impact, compute_impacts, summarize
from .metrics import compute_metrics, metric_deltas
from .preset import Preset
from .rules import Offence, RuleResult, evaluate
from .semantic import describe, element_sentences, split_merge, structure_deltas

Pt = Tuple[float, float]
SEMANTIC_ASPECTS = ("geometry", "transform", "user_strings", "layer")


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass
class ChangeNote:
    change_id: str
    uid: str = ""
    role: str = ""
    stage: str = ""
    title: str = ""
    sentences: List[str] = field(default_factory=list)
    breaks: List[Dict[str, Any]] = field(default_factory=list)   # {rule_id, severity, message, hint}
    fixes: List[Dict[str, Any]] = field(default_factory=list)
    downstream: List[str] = field(default_factory=list)          # impacted uids
    downstream_text: str = ""

    @property
    def severity(self) -> str:
        sev = [b["severity"] for b in self.breaks]
        if "error" in sev:
            return "error"
        if "warning" in sev:
            return "warning"
        return ""

    def badge(self) -> str:
        """One line for the panel row: the most important consequence."""
        if self.breaks:
            first = self.breaks[0]["message"]
            more = len(self.breaks) - 1
            return ("✕ " if self.severity == "error" else "! ") + first + (" (+{} more)".format(more) if more else "")
        if self.downstream_text:
            return "↓ " + self.downstream_text
        if self.fixes:
            return "✓ fixes: " + self.fixes[0]["message"]
        return ""

    def to_dict(self) -> Dict[str, Any]:
        return {"change_id": self.change_id, "uid": self.uid, "role": self.role, "stage": self.stage,
                "title": self.title, "sentences": list(self.sentences), "breaks": list(self.breaks),
                "fixes": list(self.fixes), "downstream": list(self.downstream),
                "downstream_text": self.downstream_text, "severity": self.severity, "badge": self.badge()}


@dataclass
class RuleDelta:
    rule_id: str
    title: str
    stage: str
    severity: str
    kind: str                 # newly_failing | fixed | still_failing | worse | better | unchanged
    before: Optional[RuleResult]
    after: Optional[RuleResult]
    new_offences: List[Offence] = field(default_factory=list)
    change_ids: List[str] = field(default_factory=list)

    def text(self) -> str:
        a = self.after
        b = self.before
        if self.kind == "newly_failing" and a is not None:
            return a.summary()
        if self.kind == "fixed" and a is not None:
            return "{} — fixed ({} → {})".format(self.title, b.value_text if b else "", a.value_text).replace(" ( → )", "")
        if self.kind in ("worse", "better") and a is not None and b is not None:
            return "{}: {} → {} (target {})".format(self.title, b.value_text, a.value_text, a.threshold_text)
        if a is not None:
            return a.summary()
        return self.title

    def to_dict(self) -> Dict[str, Any]:
        return {"rule_id": self.rule_id, "title": self.title, "stage": self.stage, "severity": self.severity,
                "kind": self.kind, "text": self.text(), "change_ids": list(self.change_ids),
                "new_offences": [o.to_dict() for o in self.new_offences],
                "before": self.before.to_dict() if self.before else None,
                "after": self.after.to_dict() if self.after else None}


@dataclass
class IntentReview:
    preset_id: str
    notes: Dict[str, ChangeNote]
    rules_before: List[RuleResult]
    rules_after: List[RuleResult]
    rule_deltas: List[RuleDelta]
    metrics_before: Dict[str, float]
    metrics_after: Dict[str, float]
    metric_changes: List[Dict[str, Any]]
    structure: List[str]
    events: List[Dict[str, Any]]
    impacts: List[Impact]
    impact_lines: List[str]
    stages: List[Dict[str, Any]]
    elements_before: int = 0
    elements_after: int = 0

    # -- convenience ------------------------------------------------------------------------------------
    def note(self, change_id: str) -> Optional[ChangeNote]:
        return self.notes.get(change_id)

    def newly_failing(self) -> List[RuleDelta]:
        return [d for d in self.rule_deltas if d.kind in ("newly_failing", "worse")]

    def fixed(self) -> List[RuleDelta]:
        return [d for d in self.rule_deltas if d.kind in ("fixed", "better")]

    def blocking_change_ids(self) -> List[str]:
        """Changes that introduce an error-level rule failure: excluded from 'Accept all' without confirmation."""
        return sorted([cid for cid, n in self.notes.items() if n.severity == "error"])

    def headline(self) -> str:
        nf = [d for d in self.rule_deltas if d.kind == "newly_failing"]
        errs = [d for d in nf if d.severity == "error"]
        inv = [i for i in self.impacts if i.status == "invalid"]
        bits = []
        if errs:
            bits.append("{} design rule{} broken".format(len(errs), "s" if len(errs) != 1 else ""))
        warns = len(nf) - len(errs)
        if warns:
            bits.append("{} warning{}".format(warns, "s" if warns != 1 else ""))
        if inv:
            bits.append("{} downstream element{} broken".format(len(inv), "s" if len(inv) != 1 else ""))
        rc = len(self.impacts) - len(inv)
        if rc:
            bits.append("{} to re-check".format(rc))
        fx = len(self.fixed())
        if fx:
            bits.append("{} fixed".format(fx))
        if not bits:
            still = [d for d in self.rule_deltas if d.kind == "still_failing"]
            if still:
                return "No new problems; {} rule{} still failing".format(len(still), "s" if len(still) != 1 else "")
            ok = [r for r in self.rules_after if r.status == "pass"]
            if ok and len(ok) == len([r for r in self.rules_after if r.status != "n/a"]):
                return "All {} design rules pass".format(len(ok))
            return "No design rules affected"
        return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "headline": self.headline(),
            "notes": {k: v.to_dict() for k, v in self.notes.items()},
            "rules_before": [r.to_dict() for r in self.rules_before],
            "rules_after": [r.to_dict() for r in self.rules_after],
            "rule_deltas": [d.to_dict() for d in self.rule_deltas],
            "metrics_before": self.metrics_before, "metrics_after": self.metrics_after,
            "metric_changes": self.metric_changes, "structure": self.structure, "events": self.events,
            "impacts": [i.to_dict() for i in self.impacts], "impact_lines": self.impact_lines,
            "stages": self.stages, "elements_before": self.elements_before, "elements_after": self.elements_after,
        }


# ------------------------------------------------------------------------------------------------ helpers
def _offence_key(o: Offence) -> Tuple[str, ...]:
    return tuple(sorted(o.uids)) or (o.message.split(" is ")[0],)


def _rule_roles(rule: Dict[str, Any]) -> Set[str]:
    p = rule.get("params") or {}
    roles: Set[str] = set()
    for k in ("roles", "subject_roles", "protected_roles", "target_roles", "access_roles", "edge_roles",
              "river_roles", "near_roles"):
        roles.update(p.get(k) or [])
    for gr in p.get("groups") or []:
        roles.update(gr)
    kind = rule.get("kind")
    if kind in ("min_metric", "max_metric", "metric_range"):
        m = p.get("metric", "")
        if "open_space" in m:
            roles.update(["green_finger", "riverfront_park", "open_space"])
        elif "intersection" in m or "dead_end" in m or "street" in m:
            roles.add("street")
        elif "gfa" in m or "far" in m or "floors" in m or "dwellings" in m or "jobs" in m:
            roles.add("building")
        else:
            roles.update(["building", "parcel"])
    if kind in ("gradient", "inside_parcel", "height_near"):
        roles.add("building")
    if kind == "walk_distance":
        roles.update(["street", "parcel"])
    if kind == "frontage":
        roles.add("street")
    return roles


def _attribute(o: Offence, uid_changes: Dict[str, List[str]], impact_causes: Dict[str, List[str]],
               notes: Dict[str, "ChangeNote"], mb: UrbanModel, ma: UrbanModel, near_m: float = 25.0) -> List[str]:
    """Which changes caused this offence: (1) a changed element is named in it, (2) a named element was broken by
    a change upstream (impact graph), (3) a changed element lies within ``near_m`` of the offence point."""
    out: List[str] = []
    for u in o.uids:
        for c in uid_changes.get(u, []):
            if c not in out:
                out.append(c)
    if out:
        return out
    for u in o.uids:
        for c in impact_causes.get(u, []):
            if c not in out:
                out.append(c)
    if out:
        return out
    if o.hint is not None:
        from .rules import _touch_distance  # local import: rules imports nothing from here
        probe = Element("probe", "", "probe", shape="point", pts=[o.hint])
        for cid, n in notes.items():
            e = ma.get(n.uid) or mb.get(n.uid)
            if e is not None and e.pts and _touch_distance(probe, e) <= near_m:
                out.append(cid)
    region = o.region
    if not out and region:
        # (4) an element of the right kind changed (added, removed, edited) inside the offence's region
        for cid, n in notes.items():
            if o.region_roles and n.role not in o.region_roles:
                continue
            for e in (ma.get(n.uid), mb.get(n.uid)):
                if e is not None and e.pts and g.point_in_polygon(e.centroid, region):
                    out.append(cid)
                    break
    return out


def _better(kind: str, before: Optional[float], after: Optional[float]) -> Optional[bool]:
    if before is None or after is None or abs(before - after) < 1e-9:
        return None
    higher_is_better = kind in ("min_width", "walk_distance", "connects", "frontage", "inside_parcel", "separation",
                                "min_metric")
    lower_is_better = kind in ("access_spacing", "no_overlap", "gradient", "height_near", "max_metric")
    if higher_is_better:
        return after > before
    if lower_is_better:
        return after < before
    return None


# ------------------------------------------------------------------------------------------------ main
def compute_intent_review(review: Any, baseline: Any, current: Any, preset: Optional[Preset] = None,
                          decisions: Optional[Dict[str, str]] = None) -> IntentReview:
    preset = preset or Preset.load()
    mb = UrbanModel.from_snapshot(baseline)
    ma = UrbanModel.from_snapshot(current)
    rb = evaluate(mb, preset.rules, preset.assumptions)
    ra = evaluate(ma, preset.rules, preset.assumptions)
    met_b = compute_metrics(mb, preset.assumptions)
    met_a = compute_metrics(ma, preset.assumptions)

    changes = list(_get(review, "changes") or [])
    notes: Dict[str, ChangeNote] = {}
    uid_changes: Dict[str, List[str]] = {}       # uid -> change ids (before and after uids)
    changed_upstream: Dict[str, List[str]] = {}  # uid -> change ids, for impact propagation
    updated: Set[str] = set()
    removed_uids: List[str] = []
    added_uids: List[str] = []
    for ch in changes:
        cid = _get(ch, "change_id")
        eb = mb.by_obj.get(_get(ch, "before_id") or "")
        ea = ma.by_obj.get(_get(ch, "after_id") or "")
        if eb is None and ea is None:
            continue
        e = ea or eb
        assert e is not None
        aspects = list(_get(ch, "aspects") or [])
        attr = None
        if eb is not None and ea is not None and eb.landuse != ea.landuse and not \
                any(a in aspects for a in ("geometry", "transform")):
            attr = "ud.landuse"
        note = ChangeNote(change_id=cid, uid=e.uid, role=e.role, stage=preset.stage_of(e, attr),
                          title=describe(e), sentences=element_sentences(eb, ea))
        notes[cid] = note
        for el in (eb, ea):
            if el is not None:
                uid_changes.setdefault(el.uid, [])
                if cid not in uid_changes[el.uid]:
                    uid_changes[el.uid].append(cid)
        if _get(ch, "type") == "removed" or any(a in aspects for a in SEMANTIC_ASPECTS):
            changed_upstream.setdefault(e.uid, []).append(cid)
        if ea is not None:
            updated.add(ea.uid)
        if _get(ch, "type") == "removed" and eb is not None:
            removed_uids.append(eb.uid)
        if _get(ch, "type") == "added" and ea is not None:
            added_uids.append(ea.uid)

    impacts = compute_impacts(mb, ma, preset, changed_upstream, updated)
    impact_causes: Dict[str, List[str]] = {i.uid: list(i.change_ids) for i in impacts if i.status == "invalid"}

    # -- rule deltas, attributed to changes ---------------------------------------------------------
    by_rule_b = {r.rule_id: r for r in rb}
    rule_defs = {r.get("id"): r for r in preset.rules}
    deltas: List[RuleDelta] = []
    for a in ra:
        b = by_rule_b.get(a.rule_id)
        old_keys = {_offence_key(o) for o in (b.offences if b else [])}
        new_offs = [o for o in a.offences if _offence_key(o) not in old_keys]
        if a.failed and (b is None or not b.failed):
            kind = "newly_failing"
        elif b is not None and b.failed and not a.failed:
            kind = "fixed"
        elif a.failed:
            better = _better(rule_defs.get(a.rule_id, {}).get("kind", ""), b.value if b else None, a.value)
            kind = "worse" if (new_offs or better is False) else ("better" if better else "still_failing")
        else:
            kind = "unchanged"
        # attribution
        cids: List[str] = []
        offs_for_attr = new_offs if kind in ("newly_failing", "worse") else (b.offences if (kind == "fixed" and b)
                                                                             else [])
        for o in offs_for_attr:
            found = _attribute(o, uid_changes, impact_causes, notes, mb, ma)
            for c in found:
                if c not in cids:
                    cids.append(c)
        if not cids and kind in ("newly_failing", "worse", "fixed", "better"):
            roles = _rule_roles(rule_defs.get(a.rule_id, {}))
            for cid, n in notes.items():
                if n.role in roles and cid not in cids:
                    cids.append(cid)
        offence_causes = {id(o): _attribute(o, uid_changes, impact_causes, notes, mb, ma) for o in offs_for_attr}
        d = RuleDelta(a.rule_id, a.title, a.stage, a.severity, kind, b, a, new_offs, sorted(cids, key=_cid_key))
        deltas.append(d)
        for cid in d.change_ids:
            n = notes.get(cid)
            if n is None:
                continue
            if kind in ("newly_failing", "worse"):
                offs = [o for o in new_offs if cid in offence_causes.get(id(o), [])] or new_offs[:1]
                for o in offs[:3]:
                    n.breaks.append({"rule_id": a.rule_id, "severity": a.severity, "message": o.message,
                                     "hint": list(o.hint) if o.hint else None, "rule": a.title,
                                     "direct": n.uid in o.uids and len(o.uids) <= 3})
                if not offs:
                    n.breaks.append({"rule_id": a.rule_id, "severity": a.severity, "message": a.summary(),
                                     "hint": None, "rule": a.title})
            elif kind in ("fixed", "better"):
                n.fixes.append({"rule_id": a.rule_id, "message": a.title})
    deltas.sort(key=lambda d: ({"newly_failing": 0, "worse": 1, "still_failing": 2, "fixed": 3, "better": 4,
                                "unchanged": 5}[d.kind], 0 if d.severity == "error" else 1, d.rule_id))
    for n in notes.values():
        # the offences that name this element come first, then errors, then the aggregate ones
        n.breaks.sort(key=lambda b: (0 if b.get("direct") else 1, 0 if b["severity"] == "error" else 1,
                                     b["rule_id"]))

    # -- downstream impact (notes filled below) ------------------------------------------------------
    for imp in impacts:
        for cid in imp.change_ids:
            n = notes.get(cid)
            if n is not None and imp.uid not in n.downstream:
                n.downstream.append(imp.uid)
    for n in notes.values():
        if n.downstream:
            inv = [i for i in impacts if i.uid in n.downstream and i.status == "invalid"]
            parts = []
            for role in ("parcel", "building", "block"):
                k_inv = sum(1 for i in inv if i.role == role)
                k_all = sum(1 for i in impacts if i.uid in n.downstream and i.role == role)
                if k_inv:
                    parts.append("{} {}{} broken".format(k_inv, role, "s" if k_inv != 1 else ""))
                if k_all - k_inv:
                    parts.append("{} {}{} to re-check".format(k_all - k_inv, role, "s" if k_all - k_inv != 1 else ""))
            n.downstream_text = ", ".join(parts)

    events = split_merge(mb, ma, removed_uids, added_uids, "parcel")
    structure = structure_deltas(met_b, met_a)
    ir = IntentReview(
        preset_id=preset.id, notes=notes, rules_before=rb, rules_after=ra, rule_deltas=deltas,
        metrics_before=met_b, metrics_after=met_a, metric_changes=metric_deltas(met_b, met_a),
        structure=structure, events=events, impacts=impacts, impact_lines=summarize(impacts, preset),
        stages=[], elements_before=len(mb), elements_after=len(ma))
    ir.stages = stage_rows(ir, preset)
    return ir


def _cid_key(cid: str) -> Tuple[int, str]:
    try:
        return int(cid.lstrip("c")), cid
    except ValueError:
        return 10 ** 9, cid


def stage_rows(ir: IntentReview, preset: Preset) -> List[Dict[str, Any]]:
    rows = []
    for s in preset.stages:
        sid = s["id"]
        changed = [n for n in ir.notes.values() if n.stage == sid]
        failing = [r for r in ir.rules_after if r.stage == sid and r.failed]
        new_fail = [d for d in ir.rule_deltas if d.stage == sid and d.kind in ("newly_failing", "worse")]
        stale = [i for i in ir.impacts if i.stage == sid]
        if new_fail or any(i.status == "invalid" for i in stale):
            status = "needs attention"
        elif stale:
            status = "to re-check"
        elif changed:
            status = "changed"
        else:
            status = "unchanged"
        rows.append({"id": sid, "name": s.get("name", sid), "changed": len(changed), "failing": len(failing),
                     "new_failures": len(new_fail), "invalid": sum(1 for i in stale if i.status == "invalid"),
                     "recheck": sum(1 for i in stale if i.status == "recheck"), "status": status,
                     "gate": s.get("gate", "")})
    return rows
