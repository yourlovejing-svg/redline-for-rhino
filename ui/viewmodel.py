"""Pure-Python view logic for the Redline UI.

Everything the panel (Eto), the viewport conduit and the HTML report need to *decide*
(row models, grouping by step, filtering, labels, ordering, navigation, keyboard map,
colours and draw styles) lives here so it can be unit-tested without Rhino.

The Rhino-facing modules (ui/panel.py, ui/conduit.py) only translate these plain
objects into Eto controls / DisplayPipeline calls.

Accepts core dataclasses (core.model.Change/Step/Review/Snapshot/ObjectRecord) *or*
plain dicts with the same keys (e.g. loaded from JSON), via ``_get``.

Python 3.9 compatible, standard library only.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------------------
# Palette — single source of truth for panel, conduit and HTML report.
# Restrained, slightly desaturated so it reads well on Rhino's grey viewport and on paper.
# --------------------------------------------------------------------------------------
PALETTE = {
    "added": (34, 160, 96),       # green  #22A060
    "removed": (220, 68, 68),     # red    #DC4444
    "modified": (232, 140, 28),   # orange #E88C1C
    "ink": (28, 30, 33),          # primary text
    "muted": (107, 112, 120),     # secondary text
    "faint": (160, 165, 172),     # tertiary / decided
    "hairline": (226, 228, 231),  # separators
    "paper": (250, 250, 248),     # light surfaces
    "accent": (40, 98, 214),      # focus / selection (blue, neutral to diff colours)
    "accepted": (34, 160, 96),
    "rejected": (107, 112, 120),
}

CHANGE_TYPES = ("added", "removed", "modified")
TYPE_LABELS = {"added": "Added", "removed": "Removed", "modified": "Modified"}
TYPE_GLYPHS = {"added": "+", "removed": "\u2212", "modified": "\u2219"}  # + − ∙

STATE_PENDING = "pending"
STATE_ACCEPTED = "accepted"
STATE_REJECTED = "rejected"
STATE_LABELS = {STATE_PENDING: "Pending", STATE_ACCEPTED: "Accepted", STATE_REJECTED: "Reverted"}

FILTERS = ("all", "pending", "issues", "added", "removed", "modified")
FILTER_LABELS = {
    "all": "All",
    "pending": "Pending",
    "issues": "Issues",
    "added": "Added",
    "removed": "Removed",
    "modified": "Modified",
}

STAGE_NAMES = {
    "S0_base": "Base", "S2_analysis": "Analysis", "S3_big_idea": "Big idea", "S4_zones": "Zones",
    "S5_open_space": "Open space", "S6_streets": "Streets", "S7_parcels": "Parcels", "S8_landuse": "Land use",
    "S9_buildings": "Buildings",
}
SEVERITY_COLORS = {"error": (204, 44, 44), "warning": (214, 128, 0), "recheck": (176, 140, 40), "ok": (34, 140, 86)}

ASPECT_LABELS = {
    "geometry": "geometry",
    "transform": "moved",
    "attributes": "attributes",
    "layer": "layer",
    "name": "name",
    "color": "colour",
    "user_strings": "user text",
}

NO_STEP_ID = "__nostep__"
NO_STEP_LABEL = "Other edits"

# keyboard shortcut -> action name (panel maps Eto keys to these letters)
KEYMAP = {
    "a": "accept",
    "r": "reject",
    "u": "undecide",
    "j": "next",
    "k": "prev",
    "down": "next",
    "up": "prev",
    "f": "focus",
    "escape": "clear_focus",
}


def hex_color(rgb: Sequence[int]) -> str:
    return "#%02X%02X%02X" % (int(rgb[0]), int(rgb[1]), int(rgb[2]))


def type_color(change_type: str) -> Tuple[int, int, int]:
    return PALETTE.get(change_type, PALETTE["muted"])  # type: ignore[return-value]


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------

def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribute-or-key access so dataclasses and plain dicts both work."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _num_key(ident: Any) -> Tuple[str, int, str]:
    """Natural sort key for ids like 'c12' / 's3'."""
    s = str(ident or "")
    m = re.match(r"^([A-Za-z_]*)(\d+)$", s)
    if m:
        return (m.group(1), int(m.group(2)), s)
    return (s, 0, s)


def _objects(snapshot: Any) -> Dict[str, Any]:
    objs = _get(snapshot, "objects", None)
    return objs if isinstance(objs, dict) else {}


def decision_state(decisions: Optional[Dict[str, Any]], change_id: str) -> str:
    v = (decisions or {}).get(change_id)
    if v == "accept":
        return STATE_ACCEPTED
    if v == "reject":
        return STATE_REJECTED
    return STATE_PENDING


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

# Known Rhino command names -> friendlier labels
_COMMAND_LABELS = {
    "runpythonscript": "Python script",
    "scripteditor": "Script editor",
    "runscript": "Script",
    "rhinoscriptsyntax": "Script",
    "grasshopperbake": "Grasshopper bake",
    "bake": "Grasshopper bake",
    "booleanunion": "Boolean union",
    "booleandifference": "Boolean difference",
    "extrudecrv": "Extrude curve",
    "extrudesrf": "Extrude surface",
    "changelayer": "Change layer",
    "setobjectname": "Rename",
    "properties": "Properties",
    "move": "Move",
    "copy": "Copy",
    "delete": "Delete",
    "scale1d": "Scale 1-D",
    "scale": "Scale",
    "rotate": "Rotate",
    "box": "Box",
    "rhinoai": "RhinoAI",
    "mcp": "MCP tool call",
}


def pretty_step_label(label: Optional[str]) -> str:
    """'_Move' -> 'Move', 'RunPythonScript' -> 'Python script', 'mcp:create_box' -> 'MCP · create box'."""
    raw = (label or "").strip()
    if not raw:
        return "Agent step"
    # "Paste (Move, Delete)" when commands were pasted into the command line, "ScriptEditor (Move)" when a
    # script ran commands: the wrapper says nothing, the commands inside are the step.
    m = re.match(r"^[_\-!']*(Paste|ScriptEditor|RunPythonScript|RunScript|ReadCommandFile)\s*\((.+)\)\s*(\[[^\]]*\])?$",
                 raw)
    if m:
        inner = [pretty_step_label(x.strip()) for x in m.group(2).split(",") if x.strip()]
        if inner:
            return ", ".join(inner) + ((" " + m.group(3)) if m.group(3) else "")
    s = raw.lstrip("_-!'")
    if ":" in s:  # "mcp:create_box" style
        head, tail = s.split(":", 1)
        head_l = head.upper() if len(head) <= 4 else _COMMAND_LABELS.get(head.lower(), head)
        tail = tail.replace("_", " ").strip()
        return "%s \u00b7 %s" % (head_l, tail) if tail else head_l
    known = _COMMAND_LABELS.get(s.lower())
    if known:
        return known
    words = _CAMEL.sub(" ", s).replace("_", " ").split()
    if not words:
        return raw
    out = [words[0][:1].upper() + words[0][1:]]
    for w in words[1:]:
        out.append(w if (len(w) > 1 and w.isupper()) else w.lower())
    return " ".join(out)


def parse_time(iso: Optional[str]) -> Optional[_dt.datetime]:
    if not iso:
        return None
    s = str(iso).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return _dt.datetime.fromisoformat(s)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return _dt.datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    return None


def format_clock(iso: Optional[str]) -> str:
    t = parse_time(iso)
    return t.strftime("%H:%M:%S") if t else ""


def format_date(iso: Optional[str]) -> str:
    t = parse_time(iso)
    if not t:
        return ""
    return "%s %d, %d" % (t.strftime("%b"), t.day, t.year)


def format_duration(start_iso: Optional[str], end_iso: Optional[str]) -> str:
    a, b = parse_time(start_iso), parse_time(end_iso)
    if not a or not b:
        return ""
    try:
        secs = (b - a).total_seconds()
    except TypeError:  # naive vs aware
        return ""
    if secs < 0:
        return ""
    if secs < 1:
        return "<1 s"
    if secs < 60:
        return "%d s" % round(secs)
    return "%d min %02d s" % (secs // 60, secs % 60)


def pluralize(n: int, word: str, plural: Optional[str] = None) -> str:
    return "%d %s" % (n, word if n == 1 else (plural or word + "s"))


def short_id(guid: Optional[str]) -> str:
    return (guid or "")[:8]


def bbox_union(*boxes: Any) -> Optional[List[List[float]]]:
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    ok = False
    for b in boxes:
        if not b or len(b) != 2:
            continue
        try:
            for i in range(3):
                lo[i] = min(lo[i], float(b[0][i]))
                hi[i] = max(hi[i], float(b[1][i]))
            ok = True
        except (TypeError, IndexError, ValueError):
            continue
    return [lo, hi] if ok else None


def bbox_pad(b: Optional[List[List[float]]], frac: float = 0.15, minimum: float = 0.0) -> Optional[List[List[float]]]:
    if not b:
        return None
    pad = max(max(b[1][i] - b[0][i] for i in range(3)) * frac, minimum)
    return [[b[0][i] - pad for i in range(3)], [b[1][i] + pad for i in range(3)]]


def bbox_center(b: Optional[List[List[float]]]) -> Optional[List[float]]:
    if not b:
        return None
    return [(b[0][i] + b[1][i]) * 0.5 for i in range(3)]


# --------------------------------------------------------------------------------------
# Row / group models
# --------------------------------------------------------------------------------------

class ChangeRow(object):
    """One change as the panel/report shows it."""

    __slots__ = (
        "change_id", "type", "type_label", "glyph", "color", "title", "subtitle", "aspects",
        "step_id", "state", "state_label", "is_focus", "bbox", "before_id", "after_id",
        "object_label", "layer", "index", "translation",
        # design-intent layer (urban/): empty when the model carries no ud.* data
        "meaning", "badge", "severity", "stage", "stage_name", "downstream",
    )

    def __init__(self, **kw: Any) -> None:
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def is_pending(self) -> bool:
        return self.state == STATE_PENDING

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "ChangeRow(%s %s %r %s)" % (self.change_id, self.type, self.title, self.state)


class StepGroup(object):
    __slots__ = ("step_id", "label", "raw_label", "time", "duration", "rows", "total", "pending", "index")

    def __init__(self, **kw: Any) -> None:
        for k in self.__slots__:
            setattr(self, k, kw.get(k))
        if self.rows is None:
            self.rows = []

    @property
    def header(self) -> str:
        """'Step 2 · Move'"""
        if self.step_id == NO_STEP_ID:
            return self.label
        return "Step %d \u00b7 %s" % (self.index, self.label)

    @property
    def meta(self) -> str:
        """'13:42:05 · 3 changes · 1 pending'"""
        parts = []
        if self.time:
            parts.append(self.time)
        parts.append(pluralize(self.total, "change"))
        if self.pending and self.pending != self.total:
            parts.append("%d pending" % self.pending)
        elif self.total and not self.pending:
            parts.append("reviewed")
        return " \u00b7 ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__slots__ if k != "rows"}
        d["rows"] = [r.to_dict() for r in self.rows]
        d["header"] = self.header
        d["meta"] = self.meta
        return d


class Counts(object):
    __slots__ = ("total", "added", "removed", "modified", "pending", "accepted", "rejected")

    def __init__(self) -> None:
        for k in self.__slots__:
            setattr(self, k, 0)

    def to_dict(self) -> Dict[str, int]:
        return {k: getattr(self, k) for k in self.__slots__}


class ReviewView(object):
    """Everything the panel needs to render one frame."""

    def __init__(self, groups: List[StepGroup], counts: Counts, filter_name: str,
                 focus_id: Optional[str], all_rows: List[ChangeRow]) -> None:
        self.groups = groups
        self.counts = counts
        self.filter = filter_name
        self.focus_id = focus_id
        self.all_rows = all_rows  # unfiltered, in display order

    @property
    def rows(self) -> List[ChangeRow]:
        """Visible rows in display order (after filtering)."""
        out: List[ChangeRow] = []
        for g in self.groups:
            out.extend(g.rows)
        return out

    def row(self, change_id: Optional[str]) -> Optional[ChangeRow]:
        for r in self.all_rows:
            if r.change_id == change_id:
                return r
        return None

    @property
    def is_empty(self) -> bool:
        return self.counts.total == 0

    @property
    def all_decided(self) -> bool:
        return self.counts.total > 0 and self.counts.pending == 0

    @property
    def title(self) -> str:
        return header_title(self.counts)

    @property
    def subtitle(self) -> str:
        return header_subtitle(self.counts)

    @property
    def empty_message(self) -> str:
        if self.counts.total == 0:
            return "No changes since the checkpoint."
        if not self.rows:
            return "Nothing matches \u201c%s\u201d." % FILTER_LABELS.get(self.filter, self.filter)
        return ""

    def filter_counts(self) -> Dict[str, int]:
        c = self.counts
        return {"all": c.total, "pending": c.pending, "added": c.added,
                "removed": c.removed, "modified": c.modified,
                "issues": sum(1 for r in self.all_rows if passes_filter(r, "issues"))}


def header_title(c: Counts) -> str:
    if c.total == 0:
        return "No changes"
    return pluralize(c.total, "change")


def header_subtitle(c: Counts) -> str:
    """'2 added · 1 removed · 4 modified'"""
    parts = []
    for t in CHANGE_TYPES:
        n = getattr(c, t)
        if n:
            parts.append("%d %s" % (n, t))
    return " \u00b7 ".join(parts)


def progress_text(c: Counts) -> str:
    """'5 pending · 4 accepted · 3 reverted' / 'All 12 reviewed'"""
    if c.total == 0:
        return ""
    if c.pending == 0:
        return "All %d reviewed" % c.total
    parts = ["%d pending" % c.pending]
    if c.accepted:
        parts.append("%d accepted" % c.accepted)
    if c.rejected:
        parts.append("%d reverted" % c.rejected)
    return " \u00b7 ".join(parts)


def legend_title(c: Counts) -> str:
    """Viewport legend headline: 'Redline · 12 changes · 5 pending'."""
    if c.total == 0:
        return "Redline \u00b7 no changes"
    if c.pending == 0:
        return "Redline \u00b7 %s \u00b7 all reviewed" % pluralize(c.total, "change")
    return "Redline \u00b7 %s \u00b7 %d pending" % (pluralize(c.total, "change"), c.pending)


def legend_items(c: Counts) -> List[Tuple[str, Tuple[int, int, int], int]]:
    """[(label, rgb, count)] for the colour key — only types present."""
    out = []
    for t in CHANGE_TYPES:
        n = getattr(c, t)
        if n:
            out.append((TYPE_LABELS[t], type_color(t), n))
    return out


def _record_for(change: Any, baseline: Any, current: Any) -> Tuple[Any, Any]:
    before = _objects(baseline).get(_get(change, "before_id")) if _get(change, "before_id") else None
    after = _objects(current).get(_get(change, "after_id")) if _get(change, "after_id") else None
    return before, after


def object_label(record: Any, fallback_id: Optional[str] = None) -> str:
    """'Tower A' / 'Brep 3f2a9c1e'"""
    if record is None:
        return ("Object %s" % short_id(fallback_id)) if fallback_id else "Object"
    name = (_get(record, "name") or "").strip()
    if name:
        return name
    kind = (_get(record, "kind") or "object").strip()
    kind_label = {"brep": "Brep", "extrusion": "Extrusion", "curve": "Curve", "mesh": "Mesh",
                  "point": "Point", "pointcloud": "Point cloud", "subd": "SubD", "text": "Text",
                  "annotation": "Annotation", "hatch": "Hatch", "instance": "Block"}.get(kind, kind.capitalize())
    return "%s %s" % (kind_label, short_id(_get(record, "id") or fallback_id))


def layer_leaf(path: Optional[str]) -> str:
    return (path or "").split("::")[-1]


def _default_title(change: Any, before: Any, after: Any) -> str:
    t = _get(change, "type")
    rec = after if after is not None else before
    lyr = layer_leaf(_get(rec, "layer"))
    kind = _get(rec, "kind") or "object"
    if t == "added":
        return "New %s%s" % (kind, (" on " + lyr) if lyr else "")
    if t == "removed":
        return "Deleted %s%s" % (kind, (" from " + lyr) if lyr else "")
    return "Changed %s" % kind


def make_row(change: Any, decisions: Optional[Dict[str, Any]] = None, baseline: Any = None,
             current: Any = None, focus_id: Optional[str] = None, index: int = 0,
             intent: Any = None) -> ChangeRow:
    cid = str(_get(change, "change_id"))
    ctype = _get(change, "type") or "modified"
    before, after = _record_for(change, baseline, current)
    rec = after if after is not None else before
    rec_id = _get(change, "after_id") or _get(change, "before_id")
    label = object_label(rec, rec_id)
    layer_path = _get(rec, "layer") or ""
    aspects = list(_get(change, "aspects") or [])
    summary = (_get(change, "summary") or "").strip() or _default_title(change, before, after)
    sub_parts = [label]
    if layer_path:
        sub_parts.append(layer_path.replace("::", " \u203a "))
    if ctype == "modified" and aspects:
        sub_parts.append(", ".join(ASPECT_LABELS.get(str(a), str(a)) for a in aspects))
    state = decision_state(decisions, cid)
    note = None
    if intent is not None:
        notes = _get(intent, "notes") or {}
        note = notes.get(cid)
    meaning, badge, severity, stage, stage_name, downstream = "", "", "", "", "", ""
    if note is not None:
        sentences = list(_get(note, "sentences") or [])
        meaning = "; ".join(sentences[:2])
        badge = note.badge() if hasattr(note, "badge") else (_get(note, "badge") or "")
        severity = note.severity if hasattr(note, "severity") else (_get(note, "severity") or "")
        stage = _get(note, "stage") or ""
        stage_name = STAGE_NAMES.get(stage, stage.split("_", 1)[-1].replace("_", " ").capitalize() if stage else "")
        downstream = _get(note, "downstream_text") or ""
        if meaning:
            sub_parts.insert(0, summary)
            summary = meaning
        if stage_name:
            sub_parts.insert(0, stage_name)
    return ChangeRow(
        change_id=cid, type=ctype, type_label=TYPE_LABELS.get(ctype, ctype.capitalize()),
        glyph=TYPE_GLYPHS.get(ctype, "\u2219"), color=type_color(ctype), title=summary,
        subtitle=" \u00b7 ".join(sub_parts), aspects=aspects, step_id=_get(change, "step_id"),
        state=state, state_label=STATE_LABELS[state], is_focus=(cid == focus_id),
        bbox=bbox_union(_get(change, "bbox_before"), _get(change, "bbox_after")),
        before_id=_get(change, "before_id"), after_id=_get(change, "after_id"),
        object_label=label, layer=layer_path, index=index,
        translation=_get(change, "translation"),
        meaning=meaning, badge=badge, severity=severity, stage=stage, stage_name=stage_name, downstream=downstream,
    )


def passes_filter(row: ChangeRow, filter_name: str) -> bool:
    if filter_name in (None, "", "all"):
        return True
    if filter_name == "pending":
        return row.state == STATE_PENDING
    if filter_name in CHANGE_TYPES:
        return row.type == filter_name
    if filter_name == "issues":
        return bool(row.severity) or bool(row.downstream and "broken" in row.downstream)
    if filter_name == "decided":
        return row.state != STATE_PENDING
    raise ValueError("unknown filter %r" % filter_name)


def build_view(review: Any, decisions: Optional[Dict[str, Any]] = None, filter_name: str = "all",
               focus_id: Optional[str] = None, baseline: Any = None, current: Any = None,
               intent: Any = None) -> ReviewView:
    """Build grouped, ordered, filtered row models.

    Order: steps chronologically (by started_at, then step id); changes without a known step go
    last under "Other edits"; within a step, changes by natural change_id order (c2 < c10).
    Steps without any change are omitted. Groups with no rows after filtering are omitted.
    """
    if filter_name not in FILTERS and filter_name != "decided":
        raise ValueError("unknown filter %r" % filter_name)
    changes = list(_get(review, "changes") or [])
    steps = list(_get(review, "steps") or [])
    step_by_id: Dict[str, Any] = {}
    for s in steps:
        sid = _get(s, "step_id")
        if sid is not None:
            step_by_id[str(sid)] = s

    def step_sort_key(s: Any) -> Tuple[str, Tuple[str, int, str]]:
        return (str(_get(s, "started_at") or ""), _num_key(_get(s, "step_id")))

    ordered_steps = sorted(step_by_id.values(), key=step_sort_key)
    step_index = {str(_get(s, "step_id")): i + 1 for i, s in enumerate(ordered_steps)}

    buckets: Dict[str, List[Any]] = {}
    for ch in changes:
        sid = _get(ch, "step_id")
        key = str(sid) if sid is not None and str(sid) in step_by_id else NO_STEP_ID
        buckets.setdefault(key, []).append(ch)

    counts = Counts()
    groups: List[StepGroup] = []
    all_rows: List[ChangeRow] = []
    order = [str(_get(s, "step_id")) for s in ordered_steps] + [NO_STEP_ID]
    n = 0
    for key in order:
        chs = buckets.get(key)
        if not chs:
            continue
        chs = sorted(chs, key=lambda c: _num_key(_get(c, "change_id")))
        rows = []
        for ch in chs:
            row = make_row(ch, decisions, baseline, current, focus_id, index=n, intent=intent)
            n += 1
            all_rows.append(row)
            counts.total += 1
            if row.type in CHANGE_TYPES:
                setattr(counts, row.type, getattr(counts, row.type) + 1)
            setattr(counts, row.state, getattr(counts, row.state) + 1)
            rows.append(row)
        if key == NO_STEP_ID:
            g = StepGroup(step_id=NO_STEP_ID, label=NO_STEP_LABEL, raw_label="", time="",
                          duration="", index=len(groups) + 1)
        else:
            s = step_by_id[key]
            g = StepGroup(step_id=key, label=pretty_step_label(_get(s, "label")),
                          raw_label=_get(s, "label") or "", time=format_clock(_get(s, "started_at")),
                          duration=format_duration(_get(s, "started_at"), _get(s, "ended_at")),
                          index=step_index[key])
        g.total = len(rows)
        g.pending = sum(1 for r in rows if r.state == STATE_PENDING)
        g.rows = [r for r in rows if passes_filter(r, filter_name)]
        if g.rows:
            groups.append(g)
    return ReviewView(groups, counts, filter_name, focus_id, all_rows)


def build_view_for_session(session: Any, filter_name: str = "all", focus_id: Optional[str] = None,
                           current: Any = None) -> ReviewView:
    """Convenience for core.ReviewSession (fields: baseline, review, decisions[, current])."""
    review = _get(session, "review")
    if review is None:
        return ReviewView([], Counts(), filter_name, focus_id, [])
    return build_view(review, _get(session, "decisions") or {}, filter_name, focus_id,
                      baseline=_get(session, "baseline"),
                      current=current if current is not None else _get(session, "current"),
                      intent=_get(session, "intent"))


# --------------------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------------------

def step_to(view: ReviewView, current_id: Optional[str], direction: int = 1,
            pending_only: bool = True) -> Optional[str]:
    """Next/previous change id in visible display order, wrapping around.

    With pending_only, skip decided rows (falls back to None if nothing pending is visible).
    If current_id is not visible, start from the beginning (direction>0) or end (direction<0).
    """
    rows = view.rows
    if pending_only:
        candidates = [r for r in rows if r.is_pending]
    else:
        candidates = list(rows)
    if not candidates:
        return None
    ids = [r.change_id for r in rows]
    if current_id not in ids:
        return candidates[0].change_id if direction >= 0 else candidates[-1].change_id
    pos = ids.index(current_id)
    n = len(rows)
    for k in range(1, n + 1):
        r = rows[(pos + direction * k) % n]
        if (not pending_only) or r.is_pending:
            if r.change_id == current_id and k != n:
                continue
            return r.change_id
    return None


def next_after_decision(view_before: ReviewView, decided_id: str) -> Optional[str]:
    """After deciding a row, where should focus go? The next pending row after it (wrapping)."""
    nxt = step_to(view_before, decided_id, +1, pending_only=True)
    if nxt == decided_id:
        return None
    return nxt


def key_action(key: str) -> Optional[str]:
    return KEYMAP.get((key or "").lower())


def toggle_decision(current: Optional[str], requested: str) -> Optional[str]:
    """Accept/Reject buttons are toggles: pressing the active state again clears it."""
    if requested not in ("accept", "reject"):
        raise ValueError(requested)
    return None if current == requested else requested


# --------------------------------------------------------------------------------------
# Draw styles for the viewport conduit (pure data; conduit maps to System.Drawing.Color)
# --------------------------------------------------------------------------------------

class DrawStyle(object):
    """How to draw one change in the viewport. Alphas in 0..255, thickness in px.

    new_*   = the object as it is now (added / modified-new); drawn over the real object.
    ghost_* = the object as it was (removed / modified-old); drawn from cached geometry.
    """

    __slots__ = ("visible", "new_wire", "new_fill", "new_thickness", "ghost_wire", "ghost_fill",
                 "ghost_thickness", "show_arrow", "show_callout", "show_box")

    def __init__(self, **kw: Any) -> None:
        self.visible = True
        self.new_wire = None  # type: Optional[Tuple[int, int, int, int]]
        self.new_fill = None  # type: Optional[Tuple[int, int, int, int]]
        self.new_thickness = 1
        self.ghost_wire = None  # type: Optional[Tuple[int, int, int, int]]
        self.ghost_fill = None  # type: Optional[Tuple[int, int, int, int]]
        self.ghost_thickness = 1
        self.show_arrow = False
        self.show_callout = False
        self.show_box = False
        for k, v in kw.items():
            setattr(self, k, v)

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__slots__}


def _rgba(rgb: Sequence[int], a: float) -> Tuple[int, int, int, int]:
    return (int(rgb[0]), int(rgb[1]), int(rgb[2]), max(0, min(255, int(round(a)))))


def draw_style(change_type: str, state: str = STATE_PENDING, focus: str = "none",
               has_translation: bool = False) -> DrawStyle:
    """focus: 'none' (no change focused), 'focused' (this one), 'other' (another one is)."""
    col = type_color(change_type)
    red = type_color("removed")
    if state == STATE_REJECTED:
        # The executor already reverted it in the model: nothing left to highlight.
        return DrawStyle(visible=False)
    if state == STATE_ACCEPTED:
        # Accepted = part of the model now; fade to a whisper so pending work stands out.
        if focus == "focused":
            return DrawStyle(new_wire=_rgba(col, 150), new_thickness=2, show_box=True)
        if change_type == "removed":
            return DrawStyle(visible=False)
        return DrawStyle(new_wire=_rgba(col, 45), new_thickness=1)
    # pending
    k = {"none": 1.0, "focused": 1.0, "other": 0.3}.get(focus, 1.0)
    thick = 3 if focus == "focused" else (1 if focus == "other" else 2)
    fill_a = {"none": 70, "focused": 105, "other": 28}.get(focus, 70)
    st = DrawStyle(show_callout=(focus == "focused"), show_box=(focus == "focused"))
    if change_type == "added":
        st.new_wire = _rgba(col, 255 * k)
        st.new_fill = _rgba(col, fill_a)
        st.new_thickness = thick
    elif change_type == "removed":
        st.ghost_wire = _rgba(col, 230 * k)
        st.ghost_fill = _rgba(col, fill_a * 0.9)
        st.ghost_thickness = thick
    else:
        st.new_wire = _rgba(col, 255 * k)
        st.new_fill = _rgba(col, fill_a * 0.85)
        st.new_thickness = thick
        st.ghost_wire = _rgba(red, (140 if focus == "focused" else 95) * k)
        st.ghost_fill = _rgba(red, 30) if focus == "focused" else None
        st.ghost_thickness = 1
        st.show_arrow = bool(has_translation) and focus != "other"
    return st


def focus_relation(change_id: str, focus_id: Optional[str]) -> str:
    if not focus_id:
        return "none"
    return "focused" if change_id == focus_id else "other"


# --------------------------------------------------------------------------------------
# Mesh helpers (shared by conduit outlines and tests). Preview = {"v":[...], "f":[...]}.
# --------------------------------------------------------------------------------------

def preview_arrays(preview: Any) -> Tuple[List[float], List[int]]:
    if not preview:
        return [], []
    v = list(_get(preview, "v") or [])
    f = list(_get(preview, "f") or [])
    if len(v) % 3:
        v = v[: len(v) - len(v) % 3]
    nv = len(v) // 3
    if len(f) % 3:
        f = f[: len(f) - len(f) % 3]
    # drop faces with out-of-range indices
    ok: List[int] = []
    for i in range(0, len(f), 3):
        a, b, c = int(f[i]), int(f[i + 1]), int(f[i + 2])
        if 0 <= a < nv and 0 <= b < nv and 0 <= c < nv:
            ok.extend((a, b, c))
    return [float(x) for x in v], ok


def _sub(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a: Sequence[float]) -> Tuple[float, float, float]:
    ln = (a[0] * a[0] + a[1] * a[1] + a[2] * a[2]) ** 0.5
    if ln <= 1e-12:
        return (0.0, 0.0, 0.0)
    return (a[0] / ln, a[1] / ln, a[2] / ln)


def feature_edges(preview: Any, angle_deg: float = 20.0,
                  weld_tol: float = 1e-6) -> List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]]:
    """Outline edges of a triangle mesh: boundary edges + edges whose dihedral angle > angle_deg.

    Removes the diagonal of flat quads so a triangulated box draws as 12 clean edges.
    Vertices are welded by position (meshes often duplicate verts per face for flat shading).
    """
    import math

    v, f = preview_arrays(preview)
    if not f:
        return []
    inv = 1.0 / weld_tol if weld_tol > 0 else 1e6
    key_to_idx: Dict[Tuple[int, int, int], int] = {}
    pts: List[Tuple[float, float, float]] = []
    remap: List[int] = []
    for i in range(0, len(v), 3):
        p = (v[i], v[i + 1], v[i + 2])
        k = (int(round(p[0] * inv)), int(round(p[1] * inv)), int(round(p[2] * inv)))
        j = key_to_idx.get(k)
        if j is None:
            j = len(pts)
            key_to_idx[k] = j
            pts.append(p)
        remap.append(j)
    edge_faces: Dict[Tuple[int, int], List[int]] = {}
    normals: List[Tuple[float, float, float]] = []
    fi = 0
    for i in range(0, len(f), 3):
        a, b, c = remap[f[i]], remap[f[i + 1]], remap[f[i + 2]]
        if a == b or b == c or a == c:
            continue
        n = _norm(_cross(_sub(pts[b], pts[a]), _sub(pts[c], pts[a])))
        normals.append(n)
        for e in ((a, b), (b, c), (c, a)):
            edge_faces.setdefault((min(e), max(e)), []).append(fi)
        fi += 1
    cos_lim = math.cos(math.radians(angle_deg))
    out = []
    for (a, b), fs in sorted(edge_faces.items()):
        if len(fs) != 2:
            out.append((pts[a], pts[b]))
            continue
        n1, n2 = normals[fs[0]], normals[fs[1]]
        d = n1[0] * n2[0] + n1[1] * n2[1] + n1[2] * n2[2]
        if d < cos_lim:
            out.append((pts[a], pts[b]))
    return out


def offset_preview(preview: Any, distance: float) -> Dict[str, List[Any]]:
    """Push every vertex out along its (area-weighted, per-index) normal by ``distance``.

    For flat-shaded meshes (vertices duplicated per face) faces move along their own normals; for shared-vertex
    meshes vertices move along the averaged normal. Used to draw a tinted skin over a real object without
    z-fighting. Returns a new preview dict.
    """
    v, f = preview_arrays(preview)
    nv = len(v) // 3
    acc = [[0.0, 0.0, 0.0] for _ in range(nv)]
    for i in range(0, len(f), 3):
        a, b, c = f[i], f[i + 1], f[i + 2]
        pa, pb, pc = v[3 * a:3 * a + 3], v[3 * b:3 * b + 3], v[3 * c:3 * c + 3]
        n = _cross(_sub(pb, pa), _sub(pc, pa))  # area-weighted
        for k in (a, b, c):
            acc[k][0] += n[0]
            acc[k][1] += n[1]
            acc[k][2] += n[2]
    out = list(v)
    for k in range(nv):
        n = _norm(acc[k])
        out[3 * k] += n[0] * distance
        out[3 * k + 1] += n[1] * distance
        out[3 * k + 2] += n[2] * distance
    return {"v": out, "f": list(f)}


def preview_bbox(preview: Any) -> Optional[List[List[float]]]:
    v, _ = preview_arrays(preview)
    if not v:
        return None
    xs, ys, zs = v[0::3], v[1::3], v[2::3]
    return [[min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]]


def iter_rows_for_conduit(view: ReviewView) -> Iterable[ChangeRow]:
    """Draw order: decided first, then pending, focused last (on top)."""
    rows = list(view.all_rows)
    rank = {STATE_ACCEPTED: 0, STATE_REJECTED: 0, STATE_PENDING: 1}
    rows.sort(key=lambda r: (1 if r.is_focus else 0, rank.get(r.state, 1), r.index))
    return rows
