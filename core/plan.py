"""Turn review decisions into document operations, and move accepted changes into the baseline.

Pure Python, std-lib only, Python 3.9+.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from .model import DECISIONS, Change, Review, Snapshot

_OP_ORDER = {"delete": 0, "replace": 1, "restore": 2}


def _check_decisions(decisions: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for cid, val in (decisions or {}).items():
        if val is None:
            continue
        if val not in DECISIONS:
            raise ValueError("decision for {} must be 'accept', 'reject' or None, got {!r}".format(cid, val))
        out[cid] = val
    return out


def _before_record(change: Change, baseline: Snapshot) -> Dict[str, Any]:
    rec = baseline.get(change.before_id)
    if rec is None:
        raise ValueError("change {}: baseline has no object {}".format(change.change_id, change.before_id))
    return rec.to_dict()


def plan_ops(review: Review, decisions: Mapping[str, Any], baseline: Snapshot,
             current: Optional[Snapshot] = None) -> List[Dict[str, Any]]:
    """Operations that revert every REJECTED change (accepted / undecided produce none).

    * added     -> {"op": "delete",  "id": after_id}
    * removed   -> {"op": "restore", "record": before_record}           (re-add with its original id)
    * modified  -> {"op": "replace", "id": after_id, "record": before_record}   (same id)
    * modified with rematched=True (object was re-created under a new id) ->
                   {"op": "delete", "id": after_id} + {"op": "restore", "record": before_record}
                   so the original object id comes back.

    Every op carries "change_id". Ops are ordered deletes, then replaces, then restores (stable in
    change order), so a restore never collides with an object that is about to be deleted.
    ``current`` is optional; when given, deletes/replaces of objects no longer in the document are skipped.
    """
    dec = _check_decisions(decisions)
    ops: List[Dict[str, Any]] = []
    for ch in review.changes:
        if dec.get(ch.change_id) != "reject":
            continue
        cid = ch.change_id
        present = current is None or current.get(ch.after_id) is not None
        if ch.type == "added":
            if present:
                ops.append({"op": "delete", "id": ch.after_id, "change_id": cid})
        elif ch.type == "removed":
            ops.append({"op": "restore", "record": _before_record(ch, baseline), "change_id": cid})
        elif ch.type == "modified":
            if ch.rematched or ch.before_id != ch.after_id:
                if present:
                    ops.append({"op": "delete", "id": ch.after_id, "change_id": cid})
                ops.append({"op": "restore", "record": _before_record(ch, baseline), "change_id": cid})
            elif present:
                ops.append({"op": "replace", "id": ch.after_id, "record": _before_record(ch, baseline),
                            "change_id": cid})
            else:
                ops.append({"op": "restore", "record": _before_record(ch, baseline), "change_id": cid})
        else:
            raise ValueError("unknown change type {!r}".format(ch.type))
    ops.sort(key=lambda o: _OP_ORDER[o["op"]])  # stable sort keeps change order inside each kind
    return ops


def advance_baseline(baseline: Snapshot, current: Snapshot, review: Review,
                     decisions: Mapping[str, Any]) -> Snapshot:
    """New baseline after applying decisions. ``review`` must be compute_review(baseline, current).

    * accepted change      -> baseline takes the current version (added / deleted / modified)
    * rejected change      -> baseline keeps its version (the executor reverts the document to it)
    * undecided change     -> baseline keeps its version, so the change stays pending on refresh
    * unchanged objects    -> current record (identical within tolerance; refreshes payload/preview)
    * id remaps            -> the object is re-keyed under its new id (re-creation is not a change)

    Metadata (taken_at, doc_name, units, tolerance) comes from ``current``.
    """
    dec = _check_decisions(decisions)
    objs = dict(baseline.objects)
    touched = set()
    for ch in review.changes:
        if ch.before_id:
            touched.add(ch.before_id)
        if ch.after_id:
            touched.add(ch.after_id)
    remapped_old = set()
    for old, new in review.id_remaps:
        remapped_old.add(old)
        touched.add(old)
        touched.add(new)
        rec = current.get(new)
        objs.pop(old, None)
        if rec is not None:
            objs[new] = rec
    # unchanged same-id objects: take the fresh record
    for oid, rec in current.objects.items():
        if oid in objs and oid not in touched:
            objs[oid] = rec
    for ch in review.changes:
        if dec.get(ch.change_id) != "accept":
            continue
        if ch.before_id:
            objs.pop(ch.before_id, None)
        if ch.after_id:
            rec = current.get(ch.after_id)
            if rec is not None:
                objs[ch.after_id] = rec
    return Snapshot(taken_at=current.taken_at, doc_name=current.doc_name or baseline.doc_name,
                    units=current.units or baseline.units, tolerance=current.tolerance or baseline.tolerance,
                    objects=objs)
