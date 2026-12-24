"""View logic for the design-intent layer (urban/): the panel's "Design intent" box and viewport markers.

Pure Python like ui/viewmodel.py, so it is unit-tested without Rhino. Accepts an ``urban.IntentReview`` or its
``to_dict()``; returns plain objects the Eto panel / display conduit / HTML report render.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .viewmodel import SEVERITY_COLORS, STAGE_NAMES, _get

GLYPH = {"error": "\u2715", "warning": "!", "fixed": "\u2713", "recheck": "\u2193"}
MAX_RULE_LINES = 6
MAX_MARKERS = 40


class IntentLine(object):
    __slots__ = ("glyph", "text", "severity", "color", "change_ids", "rule_id")

    def __init__(self, glyph: str, text: str, severity: str, change_ids: List[str], rule_id: str = "") -> None:
        self.glyph = glyph
        self.text = text
        self.severity = severity
        self.color = SEVERITY_COLORS.get(severity, SEVERITY_COLORS["ok"])
        self.change_ids = change_ids
        self.rule_id = rule_id

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}


class IntentBox(object):
    __slots__ = ("headline", "severity", "color", "lines", "more", "impacts", "stages", "preset")

    def __init__(self, **kw: Any) -> None:
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def to_dict(self) -> Dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__slots__}
        d["lines"] = [x.to_dict() for x in self.lines]
        return d


def _deltas(intent: Any) -> List[Any]:
    return list(_get(intent, "rule_deltas") or [])


def intent_box(intent: Any, decisions: Optional[Dict[str, str]] = None) -> Optional[IntentBox]:
    """None when the model has no design-intent data (classic review)."""
    if intent is None:
        return None
    if not (_get(intent, "elements_before") or _get(intent, "elements_after")):
        return None
    decisions = decisions or {}
    lines: List[IntentLine] = []
    for d in _deltas(intent):
        kind = _get(d, "kind")
        if kind not in ("newly_failing", "worse", "fixed", "better"):
            continue
        cids = list(_get(d, "change_ids") or [])
        text = d.text() if hasattr(d, "text") else _get(d, "text", "")
        if kind in ("newly_failing", "worse"):
            # once every change that caused it is rejected, the line is resolved
            resolved = bool(cids) and all(decisions.get(c) == "reject" for c in cids)
            sev = _get(d, "severity") or "warning"
            if resolved:
                lines.append(IntentLine(GLYPH["fixed"], "Resolved by your rejects: " + _get(d, "title", ""), "ok",
                                        cids, _get(d, "rule_id", "")))
            else:
                lines.append(IntentLine(GLYPH.get(sev, "!"), text, sev, cids, _get(d, "rule_id", "")))
        else:
            lines.append(IntentLine(GLYPH["fixed"], text, "ok", cids, _get(d, "rule_id", "")))
    for d in _deltas(intent):
        if _get(d, "kind") == "still_failing":
            text = d.text() if hasattr(d, "text") else _get(d, "text", "")
            sev = _get(d, "severity") or "warning"
            lines.append(IntentLine(GLYPH.get(sev, "!"), "Still open: " + text, sev, [], _get(d, "rule_id", "")))
    order = {"error": 0, "warning": 1, "ok": 2}
    lines.sort(key=lambda x: order.get(x.severity, 3))
    more = max(0, len(lines) - MAX_RULE_LINES)
    headline = intent.headline() if hasattr(intent, "headline") else _get(intent, "headline", "")
    if decisions:
        open_err = sum(1 for x in lines if x.severity == "error" and not x.text.startswith("Still open"))
        open_warn = sum(1 for x in lines if x.severity == "warning" and not x.text.startswith("Still open"))
        resolved = sum(1 for x in lines if x.text.startswith("Resolved by your rejects"))
        bits = []
        if open_err:
            bits.append("%d rule%s still broken" % (open_err, "s" if open_err != 1 else ""))
        if open_warn:
            bits.append("%d warning%s" % (open_warn, "s" if open_warn != 1 else ""))
        if resolved:
            bits.append("%d resolved by your rejects" % resolved)
        headline = "After your decisions: " + (", ".join(bits) if bits else "no design rule broken")
    sev = "ok"
    if any(x.severity == "error" for x in lines):
        sev = "error"
    elif any(x.severity == "warning" for x in lines):
        sev = "warning"
    impacts = _impact_lines(intent, decisions)[:4]
    stages = []
    for row in _get(intent, "stages") or []:
        if row.get("status") in ("needs attention", "to re-check", "changed"):
            stages.append((STAGE_NAMES.get(row["id"], row.get("name", row["id"])), row["status"]))
    return IntentBox(headline=headline, severity=sev, color=SEVERITY_COLORS.get(sev, SEVERITY_COLORS["ok"]),
                     lines=lines[:MAX_RULE_LINES], more=more, impacts=impacts, stages=stages,
                     preset=_get(intent, "preset_id", ""))


def _impact_lines(intent: Any, decisions: Dict[str, str]) -> List[str]:
    """'ST-C2 changed → 24 parcels broken, …' for changes that are not rejected."""
    items = [i for i in (_get(intent, "impacts") or [])
             if not (list(_get(i, "change_ids") or []) and
                     all(decisions.get(c) == "reject" for c in (_get(i, "change_ids") or [])))]
    if len(items) == len(_get(intent, "impacts") or []):
        return list(_get(intent, "impact_lines") or [])
    try:
        from urban.impact import summarize
        return summarize(items, None)  # type: ignore[arg-type]
    except Exception:
        return []


class Marker(object):
    """Something to draw in the viewport: a labelled point and/or a plan outline."""
    __slots__ = ("kind", "point", "text", "severity", "color", "outline", "z")

    def __init__(self, **kw: Any) -> None:
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}


def markers(intent: Any, focus_id: Optional[str] = None,
            decisions: Optional[Dict[str, str]] = None) -> List[Marker]:
    """Rule breaks (dots with the rule id) + broken / to-re-check downstream outlines.

    Focused change: its own breaks and its downstream elements. No focus: every error break and every broken
    downstream element of changes that are not rejected (capped at MAX_MARKERS)."""
    if intent is None:
        return []
    decisions = decisions or {}
    notes = _get(intent, "notes") or {}
    out: List[Marker] = []
    cids = [focus_id] if focus_id else [c for c in notes.keys() if decisions.get(c) != "reject"]
    seen = set()
    for cid in cids:
        n = notes.get(cid)
        if n is None:
            continue
        for b in (_get(n, "breaks") or []):
            if not focus_id and b.get("severity") != "error":
                continue
            h = b.get("hint")
            if not h:
                continue
            key = (b.get("rule_id"), round(h[0], 1), round(h[1], 1))
            if key in seen:
                continue
            seen.add(key)
            sev = b.get("severity") or "warning"
            out.append(Marker(kind="break", point=(h[0], h[1], 0.0), text="%s %s" % (GLYPH.get(sev, "!"),
                                                                                   b.get("rule_id", "")),
                              severity=sev, color=SEVERITY_COLORS.get(sev), outline=None, z=0.0))
    impacts = list(_get(intent, "impacts") or [])
    for imp in impacts:
        icids = list(_get(imp, "change_ids") or [])
        status = _get(imp, "status")
        if focus_id:
            if focus_id not in icids:
                continue
        else:
            if status != "invalid" or all(decisions.get(c) == "reject" for c in icids):
                continue
        pts = list(_get(imp, "pts") or [])
        if len(pts) < 2:
            continue
        sev = "error" if status == "invalid" else "recheck"
        out.append(Marker(kind="impact", point=None, text="", severity=sev, color=SEVERITY_COLORS[sev],
                          outline=[(p[0], p[1]) for p in pts], z=float(_get(imp, "z") or 0.0)))
    breaks = [m for m in out if m.kind == "break"][:MAX_MARKERS]
    outs = [m for m in out if m.kind == "impact"][:MAX_MARKERS * 4]
    return breaks + outs


def row_badge_color(severity: str) -> Tuple[int, int, int]:
    return SEVERITY_COLORS.get(severity or "recheck", SEVERITY_COLORS["recheck"])
