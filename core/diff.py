"""The diff engine: compute_review(baseline, current, steps=None, tol=None) -> Review.

Matching runs in four stages (see core/README.md for the full rationale):

1. same id                    -> unchanged / modified (geometry, transform, attribute aspects)
2. equal geom_hash            -> equal attr_hash: id remap (not a change); else modified attributes, rematched
3. same kind + shape_sig      -> moved / rotated (modified, rematched), or id remap if nothing moved
4. everything left            -> added / removed

Stages 2 and 3 pair leftovers greedily by smallest cost (bbox-centre distance), deterministic
(ties broken by ids) and never use an object twice. Stage 3 uses a uniform grid + lazy priority
queue so that thousands of identical objects pair in ~O(n log n) instead of O(n^2).

Pure Python, std-lib only, Python 3.9+.
"""
from __future__ import annotations

import gc
import heapq
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import geometry as G
from .model import ASPECTS, Change, ObjectRecord, Review, Snapshot, Step

BRUTE_FORCE_PAIRS = 4096       # below this many candidate pairs, rank all pairs exactly
MAX_FALLBACK_EDGES = 200000    # safety cap on candidate pairs in the stage-3 fallback pass
KNN = 8                        # candidate list length per removed object in the grid matcher
_TYPE_RANK = {"added": 0, "modified": 1, "removed": 2}


# ============================================================================ public API

def resolve_tol(baseline: Optional[Snapshot], current: Optional[Snapshot], tol: Any = None) -> float:
    """tol argument > current.tolerance > baseline.tolerance > 1e-3 (non-positive values ignored)."""
    for cand in (tol, getattr(current, "tolerance", None), getattr(baseline, "tolerance", None)):
        try:
            v = float(cand)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if v > 0 and math.isfinite(v):
            return v
    return G.DEFAULT_TOL


def compute_review(baseline: Snapshot, current: Snapshot, steps: Optional[Iterable[Any]] = None,
                   tol: Optional[float] = None) -> Review:
    """Diff two snapshots. ``steps`` may be Step objects or dicts. See module docstring.

    Review.unchanged counts same-id objects with no change; it EXCLUDES id_remaps (objects
    re-created identically under a new id, e.g. a Grasshopper re-bake). A UI should show e.g.
    "42 unchanged + 5 re-created (same geometry, new id)". Changes are ordered by step (changes
    without a step last), then added / modified / removed, then layer, name, id; ids are c1..cN.
    """
    # The diff allocates many short-lived tuples while large snapshots (20k records with preview
    # meshes) are alive; cyclic-GC passes over those snapshots would dominate the run time.
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        return _compute_review(baseline, current, steps, tol)
    finally:
        if was_enabled:
            gc.enable()


def _compute_review(baseline: Snapshot, current: Snapshot, steps: Optional[Iterable[Any]],
                    tol: Optional[float]) -> Review:
    t = resolve_tol(baseline, current, tol)
    unit = G.unit_abbr(current.units or baseline.units)
    step_list = [Step.coerce(s) for s in (steps or [])]
    b_objs, a_objs = baseline.objects, current.objects

    raw: List[Dict[str, Any]] = []   # change drafts (without ids / steps yet)
    remaps: List[List[str]] = []
    unchanged = 0

    # ---- stage 1: same id
    removed: List[str] = []
    for oid in sorted(b_objs):
        a = a_objs.get(oid)
        if a is None:
            removed.append(oid)
            continue
        draft = _compare(b_objs[oid], a, t, unit, rematched=False)
        if draft is None:
            unchanged += 1
        else:
            raw.append(draft)
    added = sorted(oid for oid in a_objs if oid not in b_objs)

    # ---- stage 2: identical geometry under a new id
    if removed and added:
        pairs = _match_equal_geometry(removed, added, b_objs, a_objs)
        for bid, aid in pairs:
            b, a = b_objs[bid], a_objs[aid]
            if b.effective_attr_hash() == a.effective_attr_hash():
                remaps.append([bid, aid])
            else:
                draft = _compare(b, a, t, unit, rematched=True)
                if draft is None:
                    remaps.append([bid, aid])
                else:
                    raw.append(draft)
        removed, added = _drop_paired(removed, added, pairs)

    # ---- stage 3: same shape elsewhere (moved / rotated / noisy re-creation)
    if removed and added:
        pairs = _match_same_shape(removed, added, b_objs, a_objs, t)
        for bid, aid in pairs:
            draft = _compare(b_objs[bid], a_objs[aid], t, unit, rematched=True)
            if draft is None:
                remaps.append([bid, aid])
            else:
                raw.append(draft)
        removed, added = _drop_paired(removed, added, pairs)

    # ---- stage 4: the rest
    for bid in removed:
        raw.append(_removed_draft(b_objs[bid]))
    for aid in added:
        raw.append(_added_draft(a_objs[aid]))

    return _finish(raw, step_list, unchanged, remaps, b_objs, a_objs)


# ============================================================================ comparison of one pair

def _compare(b: ObjectRecord, a: ObjectRecord, tol: float, unit: str, rematched: bool) -> Optional[Dict[str, Any]]:
    """Draft of a 'modified' change between b (before) and a (after), or None if equal within tol."""
    geo_aspect, translation, geo_parts = _compare_geometry(b, a, tol, unit)
    attr_aspects, attr_parts = _compare_attributes(b, a)
    aspects = ([geo_aspect] if geo_aspect else []) + attr_aspects
    if not aspects:
        return None
    aspects = [x for x in ASPECTS if x in aspects]
    return {
        "type": "modified", "aspects": aspects, "before_id": b.id, "after_id": a.id,
        "rematched": rematched, "summary": "; ".join(geo_parts + attr_parts),
        "translation": translation, "bbox_before": b.bbox, "bbox_after": a.bbox,
        "_sort": (a.layer, a.name, a.id),
    }


def _compare_geometry(b: ObjectRecord, a: ObjectRecord, tol: float, unit: str):
    """-> (aspect: 'geometry'|'transform'|None, translation|None, [phrases])."""
    if b.geom_hash and b.geom_hash == a.geom_hash and b.kind == a.kind:
        return None, None, []
    eb, ea = G.bbox_extents(b.bbox), G.bbox_extents(a.bbox)
    same_ext = G.extents_equal(eb, ea, tol)
    has_sig = bool(b.shape_sig) and bool(a.shape_sig)
    same_kind = b.kind == a.kind
    sig_eq = has_sig and same_kind and G.sig_equal(b.shape_sig, a.shape_sig, tol)
    d = G.rigid_shift(b.bbox, a.bbox)
    moved = any(abs(x) > tol for x in d)
    center_move = G.move_phrase(_sub(G.bbox_center(a.bbox), G.bbox_center(b.bbox)), tol, unit)

    if not same_kind:
        parts = ["Changed {} → {}".format(b.kind, a.kind)]
        if not same_ext:
            parts.append("size " + G.size_text(eb, unit) + " → " + G.size_text(ea, unit))
        return "geometry", None, parts

    if sig_eq and same_ext:
        pb, pa = G.preview_points(b), G.preview_points(a)
        verts = G.vertices_translated(pb, pa, d, tol)
        if verts is False:
            # bbox says "no move / pure move" but the vertices disagree: in-place rotation/mirror etc.
            return "transform", None, [_rotation_phrase(pb, pa, tol, center_move)]
        if not moved:
            return None, None, []   # floating-point noise only
        return "transform", _clean(d), ["Moved " + G.move_phrase(d, tol, unit)]

    if sig_eq:
        # same shape, bbox extents changed: rotation (or other rigid motion)
        pb, pa = G.preview_points(b), G.preview_points(a)
        rot = G.plan_rotation(pb, pa, tol)
        if rot is not None:
            return "transform", None, [_rotation_text(rot, center_move)]
        if (abs(eb[0] - ea[1]) <= tol and abs(eb[1] - ea[0]) <= tol and abs(eb[2] - ea[2]) <= tol):
            text = "Rotated in plan (footprint {} → {})".format(G.size_text(eb[:2], unit), G.size_text(ea[:2], unit))
        else:
            text = "Rotated / reoriented (shape unchanged)"
        if center_move:
            text += "; center moved " + center_move
        return "transform", None, [text]

    if not has_sig and same_kind and same_ext and moved:
        # no signature to prove shape equality: only claim a move if the preview vertices confirm it
        pb, pa = G.preview_points(b), G.preview_points(a)
        if G.vertices_translated(pb, pa, d, tol) is True:
            return "transform", _clean(d), ["Moved " + G.move_phrase(d, tol, unit)]
        return "geometry", None, ["Geometry changed (bounding box moved {})".format(G.move_phrase(d, tol, unit))]

    if not has_sig and same_kind and same_ext and not moved:
        if not b.geom_hash and not a.geom_hash and b.bbox and a.bbox:
            return None, None, []  # adapter gave no geometry info beyond an unchanged bbox
        pb, pa = G.preview_points(b), G.preview_points(a)
        if pb is not None and pa is not None and len(pb) == len(pa) and \
                G.vertices_translated(pb, pa, (0.0, 0.0, 0.0), tol) is True:
            return None, None, []  # vertices identical within tol: noise
        return "geometry", None, ["Geometry edited (same bounding box)"]

    # signatures differ: a rotation by an arbitrary angle changes the (axis-aligned) bbox dims in the
    # signature, so let corresponding preview vertices prove a rigid motion before calling it an edit
    pb, pa = G.preview_points(b), G.preview_points(a)
    rot = G.plan_rotation(pb, pa, tol)
    if rot is not None:
        if abs(rot[0]) < 0.05 and not rot[1]:
            if moved:
                return "transform", _clean(d), ["Moved " + G.move_phrase(d, tol, unit)]
        else:
            return "transform", None, [_rotation_text(rot, center_move)]
    return "geometry", None, _size_phrases(b, a, eb, ea, tol, unit, center_move)


def _size_phrases(b, a, eb, ea, tol, unit, center_move) -> List[str]:
    changed = [i for i in range(3) if abs(eb[i] - ea[i]) > tol]
    if not changed:
        detail = _measure_change(b.shape_sig, a.shape_sig, tol, unit)
        return ["Geometry edited" + (" ({})".format(detail) if detail else "")]
    if changed == [2]:
        return ["Height " + G.pair_text(eb[2], ea[2], unit)]
    # uniform scale?
    ratios = []
    uniform = True
    for i in range(3):
        if eb[i] > tol:
            ratios.append(ea[i] / eb[i])
        elif ea[i] > tol:
            uniform = False
    if uniform and ratios and max(ratios) - min(ratios) <= 1e-3 * max(ratios):
        r = sum(ratios) / len(ratios)
        return ["Scaled ×{}".format(_fmt_ratio(r))]
    if len(changed) == 1:
        label = ("X extent", "Y extent")[changed[0]]
        return ["{} {}".format(label, G.pair_text(eb[changed[0]], ea[changed[0]], unit))]
    return ["Size {} → {}".format(G.size_text(eb, ""), G.size_text(ea, unit))]


def _measure_change(sb: dict, sa: dict, tol: float, unit: str) -> str:
    for key, suffix, label in (("volume", "³", "volume"), ("area", "²", "area"), ("length", "", "length")):
        vb, va = sb.get(key), sa.get(key)
        if isinstance(vb, (int, float)) and isinstance(va, (int, float)) and not G.sig_equal(vb, va, tol, key):
            return "{} {}".format(label, G.pair_text(float(vb), float(va), unit, suffix))
    cb, ca = sb.get("counts"), sa.get("counts")
    if isinstance(cb, dict) and isinstance(ca, dict):
        for k in sorted(set(cb) | set(ca)):
            if cb.get(k) != ca.get(k):
                return "{} {} → {}".format(k, cb.get(k, 0), ca.get(k, 0))
    return ""


def _rotation_text(rot: Tuple[float, bool], center_move: str) -> str:
    deg, mirrored = rot
    if mirrored:
        text = "Mirrored in plan"
    elif abs(deg) < 0.05:
        text = "Moved"
    else:
        text = "Rotated {} {} in plan".format(G.fmt_angle(abs(deg)),
                                             "counter-clockwise" if deg > 0 else "clockwise")
        if abs(abs(deg) - 180.0) < 0.05:
            text = "Rotated 180° in plan"
    if center_move:
        text += ("; center moved " if text != "Moved" else " ") + center_move
    return text


def _rotation_phrase(pb, pa, tol, center_move) -> str:
    rot = G.plan_rotation(pb, pa, tol)
    if rot is not None and not (abs(rot[0]) < 0.05 and not rot[1]):
        return _rotation_text(rot, center_move)
    text = "Transformed in place (shape unchanged)" if not center_move else "Transformed (shape unchanged)"
    if center_move:
        text += "; center moved " + center_move
    return text


def _fmt_ratio(r: float) -> str:
    s = "{:.3f}".format(r).rstrip("0").rstrip(".")
    return s


def _sub(p: Sequence[float], q: Sequence[float]) -> Tuple[float, float, float]:
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _clean(d: Sequence[float]) -> List[float]:
    return [round(float(x), 9) + 0.0 for x in d]


# ---------------------------------------------------------------------------- attributes

_COLOR_KEYS = ("color", "color_source")


def _compare_attributes(b: ObjectRecord, a: ObjectRecord) -> Tuple[List[str], List[str]]:
    if b.effective_attr_hash() == a.effective_attr_hash():
        return [], []
    aspects: List[str] = []
    parts: List[str] = []
    if b.layer != a.layer:
        aspects.append("layer")
        parts.append("Layer {} → {}".format(b.layer or "(none)", a.layer or "(none)"))
    if b.name != a.name:
        aspects.append("name")
        if b.name and a.name:
            parts.append('Renamed "{}" → "{}"'.format(b.name, a.name))
        elif a.name:
            parts.append('Named "{}"'.format(a.name))
        else:
            parts.append('Name "{}" removed'.format(b.name))
    ba, aa = b.attrs or {}, a.attrs or {}
    if any(_norm_val(ba.get(k)) != _norm_val(aa.get(k)) for k in _COLOR_KEYS):
        aspects.append("color")
        db, da = _color_desc(ba), _color_desc(aa)
        if db == da:  # e.g. both 'by layer' but the stored object colour changed
            db, da = _hex(ba.get("color")) or "none", _hex(aa.get("color")) or "none"
            parts.append("Object color {} → {} (display {})".format(db, da, _color_desc(aa)))
        else:
            parts.append("Color {} → {}".format(db, da))
    ub, ua = ba.get("user_strings") or {}, aa.get("user_strings") or {}
    if _norm_val(ub) != _norm_val(ua):
        aspects.append("user_strings")
        parts.append(_user_text_phrase(ub, ua))
    other = sorted(k for k in set(ba) | set(aa) if k not in _COLOR_KEYS and k != "user_strings"
                   and _norm_val(ba.get(k)) != _norm_val(aa.get(k)))
    if other:
        aspects.append("attributes")
        parts.append(", ".join(_attr_phrase(k, ba.get(k), aa.get(k)) for k in other[:4])
                     + (" (+{} more)".format(len(other) - 4) if len(other) > 4 else ""))
    if not aspects:
        aspects.append("attributes")
        parts.append("Attributes changed")
    return aspects, parts


def _norm_val(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return tuple(_norm_val(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((str(k), _norm_val(x)) for k, x in v.items()))
    return v


def _hex(c: Any) -> str:
    try:
        return "#{:02x}{:02x}{:02x}".format(int(c[0]), int(c[1]), int(c[2]))
    except (TypeError, ValueError, IndexError):
        return ""


def _color_desc(attrs: dict) -> str:
    src = str(attrs.get("color_source") or "").lower()
    for key, text in (("layer", "by layer"), ("material", "by material"), ("parent", "by parent"),
                      ("display", "by display")):
        if key in src:
            return text
    return _hex(attrs.get("color")) or "default"


def _short(v: Any, n: int = 24) -> str:
    s = '"{}"'.format(v) if isinstance(v, str) else repr(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def _user_text_phrase(ub: dict, ua: dict) -> str:
    add = sorted(k for k in ua if k not in ub)
    rem = sorted(k for k in ub if k not in ua)
    chg = sorted(k for k in ua if k in ub and ua[k] != ub[k])
    if len(add) + len(rem) + len(chg) == 1:
        if chg:
            k = chg[0]
            return 'User text {}: {} → {}'.format(k, _short(ub[k]), _short(ua[k]))
        if add:
            return 'User text {} = {}'.format(add[0], _short(ua[add[0]]))
        return 'User text {} removed'.format(rem[0])
    items = ["+" + k for k in add] + ["-" + k for k in rem] + ["~" + k for k in chg]
    more = len(items) - 5
    return "User text: " + ", ".join(items[:5]) + (" (+{} more)".format(more) if more > 0 else "")


def _attr_phrase(k: str, vb: Any, va: Any) -> str:
    if k == "visible" and isinstance(va, bool):
        return "Shown" if va else "Hidden"
    if k == "locked" and isinstance(va, bool):
        return "Locked" if va else "Unlocked"
    if k == "material_index":
        return "Material {} → {}".format(vb, va)
    return "{} {} → {}".format(k.replace("_", " ").capitalize(), _short(vb), _short(va))


# ---------------------------------------------------------------------------- added / removed

def _added_draft(a: ObjectRecord) -> Dict[str, Any]:
    nm = ' "{}"'.format(a.name) if a.name else ""
    layer = a.layer or "(default)"
    return {"type": "added", "aspects": [], "before_id": None, "after_id": a.id, "rematched": False,
            "summary": "New {}{} on layer {}".format(a.kind, nm, layer), "translation": None,
            "bbox_before": None, "bbox_after": a.bbox, "_sort": (a.layer, a.name, a.id)}


def _removed_draft(b: ObjectRecord) -> Dict[str, Any]:
    nm = ' "{}"'.format(b.name) if b.name else ""
    layer = b.layer or "(default)"
    return {"type": "removed", "aspects": [], "before_id": b.id, "after_id": None, "rematched": False,
            "summary": "Deleted {}{} ({})".format(b.kind, nm, layer), "translation": None,
            "bbox_before": b.bbox, "bbox_after": None, "_sort": (b.layer, b.name, b.id)}


# ============================================================================ matching stages

def _drop_paired(removed: List[str], added: List[str], pairs: List[Tuple[str, str]]):
    pb = {p[0] for p in pairs}
    pa = {p[1] for p in pairs}
    return [x for x in removed if x not in pb], [x for x in added if x not in pa]


def _match_equal_geometry(removed: List[str], added: List[str], b_objs, a_objs) -> List[Tuple[str, str]]:
    """Stage 2: pair objects with identical geom_hash (+kind). Exact attr matches first, then by attr similarity."""
    by_hash: Dict[Tuple[str, str], List[str]] = {}
    for aid in added:
        a = a_objs[aid]
        if a.geom_hash:
            by_hash.setdefault((a.kind, a.geom_hash), []).append(aid)
    groups: Dict[Tuple[str, str], List[str]] = {}
    for bid in removed:
        b = b_objs[bid]
        key = (b.kind, b.geom_hash)
        if b.geom_hash and key in by_hash:
            groups.setdefault(key, []).append(bid)
    pairs: List[Tuple[str, str]] = []
    for key in sorted(groups):
        rs, as_ = groups[key], by_hash[key]
        # exact attribute matches first (deterministic: ids sorted)
        a_by_attr: Dict[str, List[str]] = {}
        for aid in as_:
            a_by_attr.setdefault(a_objs[aid].effective_attr_hash(), []).append(aid)
        used_a = set()
        left_r = []
        for bid in rs:
            lst = a_by_attr.get(b_objs[bid].effective_attr_hash())
            if lst:
                aid = lst.pop(0)
                used_a.add(aid)
                pairs.append((bid, aid))
            else:
                left_r.append(bid)
        left_a = [x for x in as_ if x not in used_a]
        if left_r and left_a:
            if len(left_r) * len(left_a) <= BRUTE_FORCE_PAIRS:
                edges = []
                for bid in left_r:
                    for aid in left_a:
                        edges.append((_attr_cost(b_objs[bid], a_objs[aid]), bid, aid))
                pairs.extend(_greedy_edges(edges))
            else:
                pairs.extend(zip(left_r, left_a))
    return pairs


def _attr_cost(b: ObjectRecord, a: ObjectRecord) -> int:
    ba, aa = b.attrs or {}, a.attrs or {}
    cost = (b.layer != a.layer) * 2 + (b.name != a.name) * 2
    for k in set(ba) | set(aa):
        if _norm_val(ba.get(k)) != _norm_val(aa.get(k)):
            cost += 1
    return cost


def _greedy_edges(edges: List[Tuple[Any, str, str]]) -> List[Tuple[str, str]]:
    edges.sort()
    used_r, used_a = set(), set()
    out = []
    for _, bid, aid in edges:
        if bid in used_r or aid in used_a:
            continue
        used_r.add(bid)
        used_a.add(aid)
        out.append((bid, aid))
    return out


def _match_same_shape(removed: List[str], added: List[str], b_objs, a_objs, tol: float) -> List[Tuple[str, str]]:
    """Stage 3: pair objects of the same kind whose shape signatures are equal within tol.

    1. bucket by (kind, coarse signature key); inside a bucket cluster by exact sig_equal,
       then pair each cluster greedily by smallest bbox-centre distance;
    2. fallback for the (rare) bucket-boundary misses when the leftover set is small.
    """
    quantum = max(tol, 1e-12) * 50.0
    rb: Dict[Any, List[str]] = {}
    ab: Dict[Any, List[str]] = {}
    for bid in removed:
        b = b_objs[bid]
        if b.shape_sig:
            rb.setdefault((b.kind, G.sig_bucket_key(b.shape_sig, quantum)), []).append(bid)
    for aid in added:
        a = a_objs[aid]
        if a.shape_sig:
            ab.setdefault((a.kind, G.sig_bucket_key(a.shape_sig, quantum)), []).append(aid)

    pairs: List[Tuple[str, str]] = []
    for key in sorted(rb, key=repr):
        if key not in ab:
            continue
        pairs.extend(_match_bucket(rb[key], ab[key], b_objs, a_objs, tol))

    # fallback for bucket-boundary misses: index the leftovers under every half-cell-shifted dims
    # grid (<= 16 keys each), verify candidates with sig_equal, pair greedily by distance
    left_r, left_a = _drop_paired(removed, added, pairs)
    left_r = [x for x in left_r if b_objs[x].shape_sig]
    left_a = [x for x in left_a if a_objs[x].shape_sig]
    if left_r and left_a:
        index: Dict[Any, List[str]] = {}
        for aid in left_a:
            a = a_objs[aid]
            for m in G.dims_masks(a.shape_sig):
                index.setdefault((a.kind, m, G.sig_bucket_key(a.shape_sig, quantum, mask=m)), []).append(aid)
        edges: List[Tuple[Any, str, str]] = []
        for bid in left_r:
            b = b_objs[bid]
            cb = G.bbox_center(b.bbox)
            seen = set()
            for m in G.dims_masks(b.shape_sig):
                for aid in index.get((b.kind, m, G.sig_bucket_key(b.shape_sig, quantum, mask=m)), ()):
                    if aid in seen:
                        continue
                    seen.add(aid)
                    a = a_objs[aid]
                    if G.sig_equal(b.shape_sig, a.shape_sig, tol):
                        edges.append((_d2(cb, G.bbox_center(a.bbox)), bid, aid))
            if len(edges) > MAX_FALLBACK_EDGES:
                break
        pairs.extend(_greedy_edges(edges))
    return pairs


def _match_bucket(rs: List[str], as_: List[str], b_objs, a_objs, tol: float) -> List[Tuple[str, str]]:
    # cluster both sides by sig_equal against cluster representatives (first member, ids sorted)
    reps: List[Tuple[dict, List[str], List[str]]] = []
    for side, ids, objs in ((0, rs, b_objs), (1, as_, a_objs)):
        for oid in ids:
            sig = objs[oid].shape_sig
            for rep in reps:
                if G.sig_equal(rep[0], sig, tol):
                    (rep[1] if side == 0 else rep[2]).append(oid)
                    break
            else:
                reps.append((sig, [oid] if side == 0 else [], [oid] if side == 1 else []))
    pairs: List[Tuple[str, str]] = []
    for _, cr, ca in reps:
        if cr and ca:
            pts_r = [(oid, G.bbox_center(b_objs[oid].bbox)) for oid in cr]
            pts_a = [(oid, G.bbox_center(a_objs[oid].bbox)) for oid in ca]
            for i, j in greedy_nearest(pts_r, pts_a):
                pairs.append((pts_r[i][0], pts_a[j][0]))
    return pairs


# ============================================================================ greedy nearest pairing

def _d2(p: Sequence[float], q: Sequence[float]) -> float:
    dx, dy, dz = p[0] - q[0], p[1] - q[1], p[2] - q[2]
    return dx * dx + dy * dy + dz * dz


def greedy_nearest(rem: Sequence[Tuple[str, Sequence[float]]], add: Sequence[Tuple[str, Sequence[float]]],
                   brute_limit: int = BRUTE_FORCE_PAIRS) -> List[Tuple[int, int]]:
    """Exact global greedy matching by smallest distance (ties: removed id, then added id).

    Equivalent to: sort all (distance², rem_id, add_id) edges and take each edge whose endpoints
    are both still free. Returns index pairs (i into rem, j into add). Uses brute force for small
    inputs and a grid k-nearest-neighbour index with a lazy heap otherwise.
    """
    nr, na = len(rem), len(add)
    if not nr or not na:
        return []
    if nr * na <= brute_limit:
        edges = [(_d2(rem[i][1], add[j][1]), rem[i][0], add[j][0], i, j) for i in range(nr) for j in range(na)]
        edges.sort()
        used_r, used_a = set(), set()
        out = []
        for _, _, _, i, j in edges:
            if i in used_r or j in used_a:
                continue
            used_r.add(i)
            used_a.add(j)
            out.append((i, j))
        return out

    grid = _Grid([p for _, p in add], [aid for aid, _ in add])
    cand: List[List[Tuple[float, str, int]]] = [[] for _ in range(nr)]
    ptr = [0] * nr
    heap: List[Tuple[float, str, str, int]] = []
    for i in range(nr):
        lst = grid.knn(rem[i][1], KNN)
        cand[i] = lst
        if lst:
            heap.append((lst[0][0], rem[i][0], lst[0][1], i))
    heapq.heapify(heap)
    out = []
    remaining = na
    while heap and remaining:
        d2, rid, aid, i = heapq.heappop(heap)
        lst, p = cand[i], ptr[i]
        j = lst[p][2]
        if grid.taken[j]:
            p += 1
            while p < len(lst) and grid.taken[lst[p][2]]:
                p += 1
            if p >= len(lst):
                if len(lst) < KNN:
                    continue  # it had seen every remaining point: nothing left for this one
                lst = grid.knn(rem[i][1], KNN)
                cand[i] = lst
                p = 0
                if not lst:
                    continue
            ptr[i] = p
            heapq.heappush(heap, (lst[p][0], rid, lst[p][1], i))
            continue
        grid.take(j)
        remaining -= 1
        out.append((i, j))
    return out


class _Grid:
    """Uniform 3D grid over the 'added' points for k-nearest queries that skip taken points."""

    def __init__(self, pts: List[Sequence[float]], ids: List[str]):
        self.pts = pts
        self.ids = ids
        self.taken = [False] * len(pts)
        lo = [min(p[k] for p in pts) for k in range(3)]
        hi = [max(p[k] for p in pts) for k in range(3)]
        ext = [hi[k] - lo[k] for k in range(3)]
        cell = 1.0
        big = [e for e in ext if e > 1e-9]
        for _ in range(3):  # drop "flat" axes (extent below one cell) and re-size: e.g. a city plan
            if not big:
                cell = 1.0
                break
            vol = 1.0
            for e in big:
                vol *= e
            cell = (vol / max(1, len(pts))) ** (1.0 / len(big)) * 1.5
            cell = max(cell, max(big) * 1e-6)
            flat = [e for e in big if e < cell]
            if not flat:
                break
            big = [e for e in big if e >= cell]
        self.cell = cell
        self.lo = lo
        self.cells: Dict[Tuple[int, int, int], List[int]] = {}
        for j, p in enumerate(pts):
            self.cells.setdefault(self._key(p), []).append(j)
        keys = list(self.cells)
        self.kmin = [min(k[a] for k in keys) for a in range(3)]
        self.kmax = [max(k[a] for k in keys) for a in range(3)]
        self.live = len(pts)

    def _key(self, p: Sequence[float]) -> Tuple[int, int, int]:
        c = self.cell
        lo = self.lo
        return (int(math.floor((p[0] - lo[0]) / c)), int(math.floor((p[1] - lo[1]) / c)),
                int(math.floor((p[2] - lo[2]) / c)))

    def take(self, j: int) -> None:
        if not self.taken[j]:
            self.taken[j] = True
            self.live -= 1

    def knn(self, q: Sequence[float], k: int) -> List[Tuple[float, str, int]]:
        """k nearest untaken points as sorted [(d2, id, index)] (exact; ties by id)."""
        if self.live <= 0:
            return []
        qk = self._key(q)
        kmin, kmax = self.kmin, self.kmax
        max_r = max(max(abs(qk[a] - kmin[a]), abs(qk[a] - kmax[a])) for a in range(3))
        found: List[Tuple[float, str, int]] = []
        cells, pts, ids, taken = self.cells, self.pts, self.ids, self.taken
        # rings closer than the occupied box are empty: start at the box's Chebyshev distance
        r = max(max(kmin[a] - qk[a], qk[a] - kmax[a], 0) for a in range(3))
        while True:
            for key in _shell(qk, r, kmin, kmax):
                bucket = cells.get(key)
                if bucket:
                    for j in bucket:
                        if not taken[j]:
                            found.append((_d2(q, pts[j]), ids[j], j))
            if len(found) >= k:
                found.sort()
                bound = r * self.cell
                if found[k - 1][0] < bound * bound:
                    return found[:k]
            if r >= max_r:
                found.sort()
                return found[:k]
            r += 1


def _shell(c: Tuple[int, int, int], r: int, kmin: List[int], kmax: List[int]):
    """Cell keys at Chebyshev distance exactly r from c, clamped to the occupied index range."""
    if r == 0:
        yield c
        return
    x0, x1 = max(c[0] - r, kmin[0]), min(c[0] + r, kmax[0])
    y0, y1 = max(c[1] - r, kmin[1]), min(c[1] + r, kmax[1])
    z0, z1 = max(c[2] - r, kmin[2]), min(c[2] + r, kmax[2])
    for x in range(x0, x1 + 1):
        xe = abs(x - c[0]) == r
        for y in range(y0, y1 + 1):
            if xe or abs(y - c[1]) == r:
                for z in range(z0, z1 + 1):
                    yield (x, y, z)
            else:
                for z in (c[2] - r, c[2] + r):
                    if z0 <= z <= z1:
                        yield (x, y, z)


# ============================================================================ finishing

def step_index(steps: List[Step]) -> Dict[str, int]:
    """object id -> index of the LAST step whose touched list contains it."""
    idx: Dict[str, int] = {}
    for n, s in enumerate(steps):
        for oid in s.touched:
            idx[oid] = n
    return idx


def assign_step(change_like: Any, steps: List[Step], index: Optional[Dict[str, int]] = None) -> Optional[str]:
    index = step_index(steps) if index is None else index
    after_id = change_like.get("after_id") if isinstance(change_like, dict) else change_like.after_id
    before_id = change_like.get("before_id") if isinstance(change_like, dict) else change_like.before_id
    for oid in (after_id, before_id):
        if oid and oid in index:
            return steps[index[oid]].step_id
    return None


def _finish(raw, steps: List[Step], unchanged: int, remaps, b_objs, a_objs) -> Review:
    index = step_index(steps)
    order = {s.step_id: n for n, s in enumerate(steps)}
    for d in raw:
        d["step_id"] = assign_step(d, steps, index)
    raw.sort(key=lambda d: (order.get(d["step_id"], len(steps)) if d["step_id"] is not None else len(steps) + 1,
                            _TYPE_RANK[d["type"]], d["_sort"], d["before_id"] or "", d["after_id"] or ""))
    changes = []
    counts = {"added": 0, "removed": 0, "modified": 0}
    for n, d in enumerate(raw, 1):
        d.pop("_sort", None)
        changes.append(Change(change_id="c{}".format(n), **d))
        counts[d["type"]] += 1
    remaps.sort()
    return Review(changes=changes, steps=list(steps), counts=counts, unchanged=unchanged, id_remaps=remaps)
