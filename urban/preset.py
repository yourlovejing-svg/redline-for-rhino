"""Project-type presets: stages (a dependency graph), rules, assumptions — plus firm-profile overrides.

A preset is plain JSON (see ``presets/``). A firm profile is a smaller JSON that overrides rule params/severity
and assumptions, e.g. ``{"rules": {"R01": {"params": {"min_m": 30}}}, "assumptions": {"unit_gfa_m2": 90}}``.
"""
from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict, List, Optional

from .elements import Element
from . import units as U

PRESET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets")
DEFAULT_PRESET = "greenfield_mixed_use"


class Preset(object):
    def __init__(self, data: Dict[str, Any]):
        self.data = data
        self.id: str = data.get("id", "preset")
        self.title: str = data.get("title", self.id)
        self.stages: List[Dict[str, Any]] = list(data.get("stages") or [])
        self.units: str = data.get("units", "metric")
        self.rules: List[Dict[str, Any]] = []
        for r in data.get("rules") or []:
            r = dict(r)
            metric_rule = r.get("kind") in ("min_metric", "max_metric", "metric_range")
            r["params"] = U.normalize_params(dict(r.get("params") or {}), metric_rule)
            self.rules.append(r)
        self.assumptions: Dict[str, Any] = U.normalize_params(dict(data.get("assumptions") or {}))
        self.assumptions["units"] = self.units
        self.typology_landuse: Dict[str, List[str]] = dict(data.get("typology_landuse") or {})
        self._by_id = {s["id"]: s for s in self.stages}
        self._order = {s["id"]: i for i, s in enumerate(self.stages)}
        self._role_stage: Dict[str, str] = {}
        for s in self.stages:
            for r in s.get("roles") or []:
                self._role_stage.setdefault(r, s["id"])

    # -- loading ------------------------------------------------------------------------------------------
    @classmethod
    def load(cls, name_or_path: Optional[str] = None, profile: Optional[Dict[str, Any]] = None) -> "Preset":
        name = name_or_path or DEFAULT_PRESET
        path = name if os.path.isfile(name) else os.path.join(PRESET_DIR, name + ".json")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if profile:
            data = apply_profile(data, profile)
        return cls(data)

    def to_dict(self) -> Dict[str, Any]:
        return copy.deepcopy(self.data)

    # -- stages -------------------------------------------------------------------------------------------
    def stage(self, stage_id: str) -> Optional[Dict[str, Any]]:
        return self._by_id.get(stage_id)

    def stage_name(self, stage_id: str) -> str:
        s = self._by_id.get(stage_id)
        return s["name"] if s else (stage_id or "Unstaged")

    def order(self, stage_id: str) -> int:
        return self._order.get(stage_id, 99)

    def stage_of(self, e: Element, attribute: Optional[str] = None) -> str:
        """Stage an element (or an attribute change on it) belongs to."""
        if attribute:
            for s in self.stages:
                if s.get("attribute") == attribute:
                    return s["id"]
        if e.stage and e.stage in self._by_id:
            return e.stage
        if e.role in self._role_stage:
            return self._role_stage[e.role]
        return e.stage or ""

    def downstream_stages(self, stage_id: str) -> List[str]:
        out: List[str] = []
        frontier = [stage_id]
        while frontier:
            cur = frontier.pop(0)
            for s in self.stages:
                if cur in (s.get("depends_on") or []) and s["id"] not in out:
                    out.append(s["id"])
                    frontier.append(s["id"])
        return sorted(out, key=self.order)

    def rules_for_stage(self, stage_id: str) -> List[Dict[str, Any]]:
        return [r for r in self.rules if r.get("stage") == stage_id]

    def typology_allowed(self, typology: str, landuse: str) -> bool:
        if not typology or not landuse or typology not in self.typology_landuse:
            return True
        return landuse in self.typology_landuse[typology]


def apply_profile(data: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(data)
    over = profile.get("rules") or {}
    for r in out.get("rules") or []:
        o = over.get(r.get("id"))
        if not o:
            continue
        if "params" in o:
            r.setdefault("params", {}).update(o["params"])
        for k in ("severity", "enabled", "title", "source", "rationale"):
            if k in o:
                r[k] = o[k]
        r["source"] = (r.get("source") or "") + ("" if "source" in o else " · firm profile")
    for extra in profile.get("add_rules") or []:
        out.setdefault("rules", []).append(extra)
    out.setdefault("assumptions", {}).update(profile.get("assumptions") or {})
    if profile.get("name"):
        out["firm_profile"] = profile["name"]
    return out
