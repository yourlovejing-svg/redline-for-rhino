"""Data model for Redline for Rhino (pure Python, std-lib only, Python 3.9+).

All classes are plain dataclasses with ``to_dict()`` / ``from_dict()`` producing
JSON-serializable structures, so a whole review can be stored in
``scriptcontext.sticky`` or a file and survive script re-runs.

See core/README.md for the authoritative field list.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

KINDS = (
    "brep", "extrusion", "curve", "mesh", "point", "pointcloud", "subd",
    "text", "annotation", "hatch", "instance", "other",
)
CHANGE_TYPES = ("added", "removed", "modified")
# Canonical aspect order (also the order aspects appear in Change.aspects).
ASPECTS = ("geometry", "transform", "attributes", "layer", "name", "color", "user_strings")
DECISIONS = ("accept", "reject")


def _norm_id(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s.startswith("{") and s.endswith("}"):
        s = s[1:-1]
    return s


def _bbox(value: Any) -> Optional[List[List[float]]]:
    if value is None:
        return None
    try:
        lo, hi = value[0], value[1]
        return [[float(lo[0]), float(lo[1]), float(lo[2])], [float(hi[0]), float(hi[1]), float(hi[2])]]
    except (TypeError, IndexError, ValueError):
        return None


def _vec(value: Any) -> Optional[List[float]]:
    if value is None:
        return None
    return [float(value[0]), float(value[1]), float(value[2])]


def canonical_json(value: Any) -> str:
    """Deterministic JSON encoding (sorted keys, no whitespace) used for hashing."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def compute_attr_hash(layer: str, name: str, attrs: Optional[dict]) -> str:
    """sha1 of the canonical attributes (layer + name + attrs). Adapters may use this to fill attr_hash."""
    blob = canonical_json({"layer": layer or "", "name": name or "", "attrs": attrs or {}})
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


@dataclass
class ObjectRecord:
    id: str
    kind: str = "other"
    layer: str = ""
    name: str = ""
    attrs: Dict[str, Any] = field(default_factory=dict)
    bbox: Optional[List[List[float]]] = None
    geom_hash: str = ""
    attr_hash: str = ""
    shape_sig: Dict[str, Any] = field(default_factory=dict)
    payload: str = ""
    preview: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        self.id = _norm_id(self.id) or ""
        if self.bbox is not None:
            self.bbox = _bbox(self.bbox)
        if self.attrs is None:
            self.attrs = {}
        if self.shape_sig is None:
            self.shape_sig = {}
        if self.layer is None:
            self.layer = ""
        if self.name is None:
            self.name = ""

    def effective_attr_hash(self) -> str:
        """attr_hash if the adapter supplied one, else a hash computed from layer/name/attrs."""
        if not self.attr_hash:
            self.attr_hash = compute_attr_hash(self.layer, self.name, self.attrs)
        return self.attr_hash

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "layer": self.layer,
            "name": self.name,
            "attrs": self.attrs,
            "bbox": self.bbox,
            "geom_hash": self.geom_hash,
            "attr_hash": self.attr_hash,
            "shape_sig": self.shape_sig,
            "payload": self.payload,
            "preview": self.preview,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ObjectRecord":
        return cls(
            id=d.get("id", ""),
            kind=d.get("kind") or "other",
            layer=d.get("layer") or "",
            name=d.get("name") or "",
            attrs=dict(d.get("attrs") or {}),
            bbox=_bbox(d.get("bbox")),
            geom_hash=d.get("geom_hash") or "",
            attr_hash=d.get("attr_hash") or "",
            shape_sig=dict(d.get("shape_sig") or {}),
            payload=d.get("payload") or "",
            preview=d.get("preview"),
        )


@dataclass
class Snapshot:
    taken_at: str = ""
    doc_name: str = ""
    units: str = ""
    tolerance: float = 0.001
    objects: Dict[str, ObjectRecord] = field(default_factory=dict)

    def __post_init__(self) -> None:
        objs: Any = self.objects or {}
        if isinstance(objs, (list, tuple)):
            objs = {i: r for i, r in enumerate(objs)}  # keys are replaced by record ids below
        # normalise keys to the record's (lower-case) id
        fixed: Dict[str, ObjectRecord] = {}
        for key, rec in objs.items():
            if isinstance(rec, dict):
                rec = ObjectRecord.from_dict(rec)
            fixed[rec.id or (_norm_id(key) or "")] = rec  # type: ignore[union-attr]
        self.objects = fixed
        try:
            self.tolerance = float(self.tolerance)
        except (TypeError, ValueError):
            self.tolerance = 0.001

    def get(self, object_id: Optional[str]) -> Optional[ObjectRecord]:
        if object_id is None:
            return None
        return self.objects.get(_norm_id(object_id) or "")

    def copy(self) -> "Snapshot":
        """Shallow copy (records are shared; treat records as immutable)."""
        return Snapshot(self.taken_at, self.doc_name, self.units, self.tolerance, dict(self.objects))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "taken_at": self.taken_at,
            "doc_name": self.doc_name,
            "units": self.units,
            "tolerance": self.tolerance,
            "objects": {oid: rec.to_dict() for oid, rec in sorted(self.objects.items())},
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Snapshot":
        raw = d.get("objects") or {}
        if isinstance(raw, dict):
            recs = [ObjectRecord.from_dict(v) for v in raw.values()]
        else:
            recs = [ObjectRecord.from_dict(v) for v in raw]
        tol = d.get("tolerance")
        return cls(
            taken_at=d.get("taken_at") or "",
            doc_name=d.get("doc_name") or "",
            units=d.get("units") or "",
            tolerance=0.001 if tol is None else tol,
            objects={r.id: r for r in recs},
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, s: str) -> "Snapshot":
        return cls.from_dict(json.loads(s))


@dataclass
class Step:
    step_id: str
    label: str = ""
    started_at: str = ""
    ended_at: str = ""
    touched: List[str] = field(default_factory=list)
    source: str = "unknown"

    def __post_init__(self) -> None:
        self.touched = [t for t in (_norm_id(x) for x in (self.touched or [])) if t]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "label": self.label,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "touched": list(self.touched),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Step":
        return cls(
            step_id=d.get("step_id") or "",
            label=d.get("label") or "",
            started_at=d.get("started_at") or "",
            ended_at=d.get("ended_at") or "",
            touched=list(d.get("touched") or []),
            source=d.get("source") or "unknown",
        )

    @classmethod
    def coerce(cls, value: Any) -> "Step":
        return value if isinstance(value, Step) else cls.from_dict(value)


@dataclass
class Change:
    change_id: str
    type: str
    aspects: List[str] = field(default_factory=list)
    before_id: Optional[str] = None
    after_id: Optional[str] = None
    rematched: bool = False
    step_id: Optional[str] = None
    summary: str = ""
    translation: Optional[List[float]] = None
    bbox_before: Optional[List[List[float]]] = None
    bbox_after: Optional[List[List[float]]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "change_id": self.change_id,
            "type": self.type,
            "aspects": list(self.aspects),
            "before_id": self.before_id,
            "after_id": self.after_id,
            "rematched": bool(self.rematched),
            "step_id": self.step_id,
            "summary": self.summary,
            "translation": self.translation,
            "bbox_before": self.bbox_before,
            "bbox_after": self.bbox_after,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Change":
        return cls(
            change_id=d.get("change_id") or "",
            type=d.get("type") or "",
            aspects=list(d.get("aspects") or []),
            before_id=_norm_id(d.get("before_id")),
            after_id=_norm_id(d.get("after_id")),
            rematched=bool(d.get("rematched", False)),
            step_id=d.get("step_id"),
            summary=d.get("summary") or "",
            translation=_vec(d.get("translation")),
            bbox_before=_bbox(d.get("bbox_before")),
            bbox_after=_bbox(d.get("bbox_after")),
        )


@dataclass
class Review:
    changes: List[Change] = field(default_factory=list)
    steps: List[Step] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=lambda: {"added": 0, "removed": 0, "modified": 0})
    unchanged: int = 0
    id_remaps: List[List[str]] = field(default_factory=list)

    def get(self, change_id: str) -> Optional[Change]:
        for c in self.changes:
            if c.change_id == change_id:
                return c
        return None

    def by_step(self) -> List[Any]:
        """[(step_or_None, [changes...]), ...] in step order; changes without a step come last."""
        groups: Dict[Optional[str], List[Change]] = {}
        for c in self.changes:
            groups.setdefault(c.step_id, []).append(c)
        out: List[Any] = []
        for s in self.steps:
            if s.step_id in groups:
                out.append((s, groups.pop(s.step_id)))
        if None in groups:
            out.append((None, groups.pop(None)))
        for sid in sorted(k for k in groups if k is not None):  # step ids unknown to self.steps
            out.append((Step(step_id=sid), groups[sid]))
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "changes": [c.to_dict() for c in self.changes],
            "steps": [s.to_dict() for s in self.steps],
            "counts": dict(self.counts),
            "unchanged": self.unchanged,
            "id_remaps": [list(p) for p in self.id_remaps],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Review":
        counts = {"added": 0, "removed": 0, "modified": 0}
        counts.update(d.get("counts") or {})
        return cls(
            changes=[Change.from_dict(c) for c in d.get("changes") or []],
            steps=[Step.from_dict(s) for s in d.get("steps") or []],
            counts=counts,
            unchanged=int(d.get("unchanged") or 0),
            id_remaps=[[_norm_id(p[0]) or "", _norm_id(p[1]) or ""] for p in d.get("id_remaps") or []],
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, s: str) -> "Review":
        return cls.from_dict(json.loads(s))
