"""Apply core.plan_ops() operations to the Rhino document, all inside ONE undo record.

    result = apply_ops(doc, ops, recorder=rec)
    result == {"ok": bool, "applied": n, "failed": m, "undo_serial": int,
               "results": [{"op", "change_id", "id", "ok", "error", "new_id", "id_preserved", "detail"}, ...]}

Ops (from core.plan.plan_ops):
  {"op": "delete",  "id": after_id}                    -> ObjectTable.Delete(RhinoObject, quiet=True, ignoreModes=True)
  {"op": "restore", "record": before_record_dict}      -> ObjectTable.Add(geometry, attributes) with
                                                          attributes.ObjectId = original id (Rhino keeps it
                                                          when not used by another object; else assigns a new one)
  {"op": "replace", "id": after_id, "record": before}  -> ObjectTable.Replace(Guid, GeometryBase, ignoreModes=True)
                                                          (Rhino 7.9+) if geometry differs, then
                                                          ObjectTable.ModifyAttributes(Guid, attrs, quiet=True)
                                                          if attributes differ. Same id.
Every op runs in its own try/except: a failing op is reported (ok=False, error=...) and the remaining
ops still run — nothing fails silently and nothing crashes halfway. The recorder (if given) is
suspended while ops run so our own edits don't show up as agent steps.

Undo: doc.BeginUndoRecord(...) returns 0 when undo is already being recorded (e.g. we run inside the
RunPythonScript command, whose own undo record then contains our edits). In both cases one Undo reverts
the whole batch.
"""
from __future__ import annotations

import contextlib
from typing import Any, Dict, Iterator, List, Optional

import Rhino  # type: ignore
import Rhino.DocObjects as rd  # type: ignore
import Rhino.Geometry as rg  # type: ignore

from . import adapter

UNDO_LABEL = "Redline"


@contextlib.contextmanager
def _maybe_suspended(recorder: Any) -> Iterator[None]:
    if recorder is None:
        yield
    else:
        with recorder.suspended():
            yield


def _rec_get(record: Any, key: str, default: Any = None) -> Any:
    if isinstance(record, dict):
        return record.get(key, default)
    return getattr(record, key, default)


def _result(op: Dict[str, Any]) -> Dict[str, Any]:
    rec = op.get("record")
    oid = op.get("id") or (_rec_get(rec, "id") if rec is not None else None)
    return {"op": op.get("op"), "change_id": op.get("change_id"), "id": oid, "ok": False, "error": None,
            "new_id": None, "id_preserved": None, "detail": ""}


# ------------------------------------------------------------------------------------- ops
def _do_delete(doc: Rhino.RhinoDoc, op: Dict[str, Any], res: Dict[str, Any]) -> None:
    obj = doc.Objects.FindId(adapter.to_guid(op["id"]))
    if obj is None:
        res["ok"] = True
        res["detail"] = "already gone"
        return
    if not doc.Objects.Delete(obj, True, True):
        raise RuntimeError("ObjectTable.Delete returned False")
    res["ok"] = True


def _add_instance(doc: Rhino.RhinoDoc, geom: Any, attrs: Any) -> Any:
    idef = doc.InstanceDefinitions.FindId(geom.ParentIdefId)
    if idef is None:
        raise RuntimeError("block definition {} no longer exists".format(adapter.guid_str(geom.ParentIdefId)))
    return doc.Objects.AddInstanceObject(int(idef.Index), geom.Xform, attrs)


def _do_restore(doc: Rhino.RhinoDoc, op: Dict[str, Any], res: Dict[str, Any]) -> None:
    record = op["record"]
    want = str(_rec_get(record, "id") or "").lower()
    if want and doc.Objects.FindId(adapter.to_guid(want)) is not None:
        res["detail"] = "original id is in use by another object; restored under a new id"
    geom, attrs = adapter.decode_record(record, doc)
    if isinstance(geom, rg.InstanceReferenceGeometry):
        new_id = _add_instance(doc, geom, attrs)
    else:
        new_id = doc.Objects.Add(geom, attrs)
    got = adapter.guid_str(new_id)
    if got == "00000000-0000-0000-0000-000000000000":
        raise RuntimeError("ObjectTable.Add returned Guid.Empty")
    res["new_id"] = got
    res["id_preserved"] = (got == want)
    res["ok"] = True


def _transform_instance(doc: Rhino.RhinoDoc, target: Any, geom: Any) -> str:
    """Move a block instance back: Transform(id, old * inverse(current), deleteOriginal=True).
    Returns the resulting object id ('' on failure). Rhino's own _Move keeps the id this way."""
    cur = target.Geometry.Xform
    ok, inv = cur.TryGetInverse()  # pythonnet returns (bool, out Transform)
    if not ok:
        return ""
    delta = rg.Transform.Multiply(geom.Xform, inv)   # = geom.Xform * inv (static form; no operator binding needed)
    new_id = adapter.guid_str(doc.Objects.Transform(target.Id, delta, True))
    return "" if new_id == "00000000-0000-0000-0000-000000000000" else new_id


def _do_replace(doc: Rhino.RhinoDoc, op: Dict[str, Any], res: Dict[str, Any]) -> None:
    record = op["record"]
    oid = op["id"]
    target = doc.Objects.FindId(adapter.to_guid(oid))
    if target is None:
        # object vanished since the review was computed: fall back to restoring it
        res["detail"] = "object missing; restored instead"
        _do_restore(doc, {"record": record}, res)
        return
    tol = float(doc.ModelAbsoluteTolerance)
    geom, attrs = adapter.decode_record(record, doc)
    kind = adapter.geometry_kind(target.Geometry)
    did = []
    cur_hash = adapter.geom_hash_of(target.Geometry, kind, tol)
    rec_hash = _rec_get(record, "geom_hash") or ""
    if cur_hash != rec_hash:
        if isinstance(geom, rg.InstanceReferenceGeometry) and isinstance(target.Geometry, rg.InstanceReferenceGeometry):
            if adapter.guid_str(geom.ParentIdefId) != adapter.guid_str(target.Geometry.ParentIdefId):
                idef = doc.InstanceDefinitions.FindId(geom.ParentIdefId)
                if idef is None or not doc.Objects.ReplaceInstanceObject(target.Id, int(idef.Index)):
                    raise RuntimeError("could not switch the block instance back to its old definition")
                target = doc.Objects.FindId(adapter.to_guid(oid))
            # generic Replace first (Rhino 7.9+); if it refuses instance geometry, transform the instance back
            if not doc.Objects.Replace(adapter.to_guid(oid), geom, True):
                new_id = _transform_instance(doc, target, geom)
                if not new_id:
                    raise RuntimeError("could not move the block instance back (locked?)")
                if new_id != adapter.guid_str(oid):
                    res["new_id"], res["id_preserved"] = new_id, False
                    res["ok"], res["detail"] = True, "restored geometry under a new id"
                    return
        else:
            if not doc.Objects.Replace(adapter.to_guid(oid), geom, True):
                raise RuntimeError("ObjectTable.Replace returned False")
        did.append("geometry")
    target = doc.Objects.FindId(adapter.to_guid(oid))
    if target is None:
        raise RuntimeError("object disappeared after Replace")
    cur_attr_hash = adapter.compute_attr_hash(
        adapter.layer_full_path(doc, target.Attributes.LayerIndex), str(target.Attributes.Name or ""),
        adapter.normalize_attributes(target.Attributes))
    if cur_attr_hash != (_rec_get(record, "attr_hash") or ""):
        attrs.ObjectId = target.Id
        if not doc.Objects.ModifyAttributes(target.Id, attrs, True):
            raise RuntimeError("ObjectTable.ModifyAttributes returned False")
        did.append("attributes")
    res["ok"] = True
    res["id_preserved"] = True
    res["detail"] = ("restored " + " + ".join(did)) if did else "already matches the baseline"


_HANDLERS = {"delete": _do_delete, "restore": _do_restore, "replace": _do_replace}


# ------------------------------------------------------------------------------------- public
def apply_ops(doc: Rhino.RhinoDoc, ops: List[Dict[str, Any]], recorder: Any = None, undo_label: Optional[str] = None,
              redraw: bool = True) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    if not ops:
        return {"ok": True, "applied": 0, "failed": 0, "undo_serial": 0, "results": results}
    label = undo_label or "{}: revert {} change(s)".format(UNDO_LABEL, len({o.get("change_id") for o in ops}))
    serial = 0
    try:
        serial = int(doc.BeginUndoRecord(label))
    except Exception:
        serial = 0
    try:
        with _maybe_suspended(recorder):
            for op in ops:
                res = _result(op)
                handler = _HANDLERS.get(str(op.get("op")))
                try:
                    if handler is None:
                        raise ValueError("unknown op {!r}".format(op.get("op")))
                    handler(doc, op, res)
                except Exception as ex:
                    res["ok"] = False
                    res["error"] = "{}: {}".format(type(ex).__name__, ex)
                results.append(res)
    finally:
        if serial:
            try:
                doc.EndUndoRecord(serial)
            except Exception:
                pass
        if redraw:
            try:
                doc.Views.Redraw()
            except Exception:
                pass
    failed = sum(1 for r in results if not r["ok"])
    return {"ok": failed == 0, "applied": len(results) - failed, "failed": failed, "undo_serial": serial,
            "results": results}


def summarize(result: Dict[str, Any]) -> List[str]:
    """Human-readable lines for the command line."""
    lines = []
    for r in result.get("results", []):
        status = "ok" if r["ok"] else "FAILED"
        extra = r.get("error") or r.get("detail") or ""
        if r.get("id_preserved") is False:
            extra = (extra + "; " if extra else "") + "new id " + str(r.get("new_id"))
        lines.append("  {} {} {} {}{}".format(r.get("change_id") or "-", r.get("op"), (r.get("id") or "")[:8],
                                               status, (" - " + extra) if extra else ""))
    return lines
