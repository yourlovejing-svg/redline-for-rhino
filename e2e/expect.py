"""Compare a core Review against a hand-written scenarios/<name>/expected.json.

Expected changes refer to objects by scenario *keys*; callers pass key->id maps for the before and after
documents, so the same expected.json works for the rhino3dm path (deterministic ids), the fakerhino path
(ids assigned by the fake document) and a live Rhino run (ids printed by the simulation script).

check_review() returns (errors, soft). errors = contract/intent violations (tests fail);
soft = tolerated deviations from the ideal (tests pass).
"""
from __future__ import annotations

import io
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCEN = os.path.join(ROOT, "scenarios")


def load_expected(name):
    with io.open(os.path.join(SCEN, name, "expected.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def load_session(name):
    with io.open(os.path.join(SCEN, name, "session.json"), "r", encoding="utf-8") as f:
        return json.load(f)


def _close(a, b, eps=1e-6):
    return a is not None and b is not None and all(abs(x - y) <= eps for x, y in zip(a, b))


def _center(bb):
    return [(bb[0][i] + bb[1][i]) * 0.5 for i in range(3)]


def check_review(review, expected, ids_before, ids_after, steps=None, before=None, after=None):
    """ids_before/ids_after: {key: id}. steps: the Step list the review was computed with (index -> step)."""
    errors, soft = [], []
    exp_counts = expected["counts"]
    got_counts = dict((k, review.counts.get(k, 0)) for k in ("added", "removed", "modified"))
    if got_counts != exp_counts:
        errors.append("counts: expected %s, got %s" % (exp_counts, got_counts))
    if review.unchanged != expected["unchanged"]:
        if review.unchanged in expected.get("unchanged_alt", []):
            soft.append("unchanged=%d (alt convention; intent %d)" % (review.unchanged, expected["unchanged"]))
        else:
            errors.append("unchanged: expected %d, got %d" % (expected["unchanged"], review.unchanged))

    exp_remaps = set((ids_before[b], ids_after[a]) for b, a in expected.get("id_remaps", []))
    got_remaps = set((p[0], p[1]) for p in review.id_remaps)
    if exp_remaps != got_remaps:
        errors.append("id_remaps: missing %s, unexpected %s" % (sorted(exp_remaps - got_remaps),
                                                                sorted(got_remaps - exp_remaps)))

    step_ids = [s.step_id for s in (steps or [])]
    unused = list(review.changes)
    matched = {}
    for ex in expected["changes"]:
        cand = None
        for ch in unused:
            if ch.type != ex["type"]:
                continue
            if ex["type"] == "added" and ch.after_id == ids_after.get(ex["after_key"]):
                cand = ch
            elif ex["type"] == "removed" and ch.before_id == ids_before.get(ex["before_key"]):
                cand = ch
            elif ex["type"] == "modified":
                if "key" in ex:
                    if ch.before_id == ids_before.get(ex["key"]) and ch.after_id == ids_after.get(ex["key"]):
                        cand = ch
                else:
                    if (ch.before_id in set(ids_before.get(k) for k in ex["before_key_in"])
                            and ch.after_id in set(ids_after.get(k) for k in ex["after_key_in"])):
                        cand = ch
            if cand is not None:
                break
        if cand is None:
            errors.append("missing change %s (%s)" % (ex["ref"], ex.get("intent", "")))
            continue
        unused.remove(cand)
        matched[ex["ref"]] = cand
        tag = "%s/%s" % (ex["ref"], cand.change_id)
        # aspects
        if "aspects_one_of" in ex:
            options = [sorted(o) for o in ex["aspects_one_of"]]
            got = sorted(cand.aspects)
            if got not in options:
                errors.append("%s aspects %s not in %s" % (tag, got, options))
            elif got != options[0]:
                soft.append("%s aspects %s (intent %s)" % (tag, got, options[0]))
        if "rematched" in ex and bool(cand.rematched) != ex["rematched"]:
            errors.append("%s rematched=%s expected %s" % (tag, cand.rematched, ex["rematched"]))
        if "translation" in ex:
            t = ex["translation"]
            if t is None:
                if cand.translation is not None:
                    errors.append("%s translation %s expected None" % (tag, cand.translation))
            elif t == "rigid":
                if cand.translation is None:
                    errors.append("%s translation missing for rigid move" % tag)
                elif cand.bbox_before and cand.bbox_after:
                    d = [a - b for a, b in zip(_center(cand.bbox_after), _center(cand.bbox_before))]
                    if not _close(d, cand.translation, 1e-4):
                        errors.append("%s translation %s != bbox centre shift %s" % (tag, cand.translation, d))
            elif not _close(cand.translation, t):
                errors.append("%s translation %s expected %s" % (tag, cand.translation, t))
        # kind / layer of the record
        rec = None
        if ex["type"] == "added" and after is not None:
            rec = after.get(cand.after_id)
        elif ex["type"] == "removed" and before is not None:
            rec = before.get(cand.before_id)
        if rec is not None:
            if "kind" in ex and rec.kind != ex["kind"]:
                errors.append("%s kind %s expected %s" % (tag, rec.kind, ex["kind"]))
            if "layer" in ex and rec.layer != ex["layer"]:
                errors.append("%s layer %s expected %s" % (tag, rec.layer, ex["layer"]))
        # step attribution
        if steps is not None and "step" in ex:
            want = step_ids[ex["step"] - 1] if ex["step"] - 1 < len(step_ids) else None
            if cand.step_id != want:
                errors.append("%s step_id %s expected %s" % (tag, cand.step_id, want))
        if not cand.summary:
            errors.append("%s has empty summary" % tag)
        elif ex.get("summary_contains") and ex["summary_contains"] not in cand.summary:
            errors.append("%s summary %r lacks %r" % (tag, cand.summary, ex["summary_contains"]))
    for ch in unused:
        errors.append("unexpected change %s %s before=%s after=%s aspects=%s: %s"
                      % (ch.change_id, ch.type, ch.before_id, ch.after_id, ch.aspects, ch.summary))
    bad = set(ids_before.get(k) for k in expected.get("must_not_change", [])) | \
        set(ids_after.get(k) for k in expected.get("must_not_change", []))
    bad.discard(None)
    for ch in review.changes:
        if ch.before_id in bad or ch.after_id in bad:
            errors.append("noise object reported as change: %s %s" % (ch.change_id, ch.summary))
    return errors, soft, matched
