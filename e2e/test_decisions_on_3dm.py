"""Independent path, decisions: before/after .3dm -> core review -> decisions from expected.json ->
core.plan_ops -> a record-level executor (pure Python stand-in for rhino/executor.py) -> final state.

Checks the *semantics* of accept/reject without any Rhino layer:
  * each rejected change produces exactly the intended op(s) (delete / restore with ORIGINAL id / replace);
  * after applying, rejected changes are gone and accepted ones remain (diff vs. the original baseline);
  * advance_baseline() makes the review empty;
  * ReviewSession reproduces the same flow and survives a JSON round trip mid-review.
"""
from __future__ import annotations

import os

import pytest

pytest.importorskip("rhino3dm", minversion="9")

import core  # noqa: E402
from core.model import ObjectRecord, Snapshot  # noqa: E402
from e2e.expect import SCEN, check_review, load_expected, load_session  # noqa: E402
from e2e.snapshot3dm import snapshot_3dm, steps_from_session  # noqa: E402


def apply_record_ops(current, ops):
    """Pure-python executor at the record level (what rhino/executor.py does to a real document)."""
    objs = dict(current.objects)
    for op in ops:
        if op["op"] == "delete":
            assert op["id"] in objs, "delete of missing object %s" % op["id"]
            del objs[op["id"]]
        elif op["op"] == "restore":
            rec = ObjectRecord.from_dict(op["record"])
            assert rec.id not in objs, "restore would collide with live id %s" % rec.id
            objs[rec.id] = rec
        elif op["op"] == "replace":
            assert op["id"] in objs
            rec = ObjectRecord.from_dict(op["record"])
            rec.id = op["id"]
            objs[op["id"]] = rec
        else:
            raise AssertionError(op)
    return Snapshot(current.taken_at, current.doc_name, current.units, current.tolerance, objs)


def _setup(name):
    d = os.path.join(SCEN, name)
    if not os.path.exists(os.path.join(d, "after.3dm")):
        from scenarios import make_all
        make_all.build(name)
    session = load_session(name)
    before = snapshot_3dm(os.path.join(d, "before.3dm"))
    after = snapshot_3dm(os.path.join(d, "after.3dm"))
    steps = steps_from_session(session)
    review = core.compute_review(before, after, steps=steps)
    ids_b = dict(session["baseline_ids"])
    ids_a = dict(ids_b)
    ids_a.update(session["added_ids_in_after_3dm"])
    exp = load_expected(name)
    errors, _, matched = check_review(review, exp, ids_b, ids_a, steps=steps, before=before, after=after)
    assert not errors, errors
    return before, after, steps, review, exp, matched, ids_b, ids_a


def test_s1_reject_some_accept_rest():
    before, after, steps, review, exp, m, ids_b, ids_a = _setup("s1_tower_proposal")
    rej = exp["e2e_decisions"]["reject"]
    acc = exp["e2e_decisions"]["accept"]
    decisions = dict((m[r].change_id, "reject") for r in rej)
    decisions.update((m[r].change_id, "accept") for r in acc)
    assert len(decisions) == len(review.changes)

    ops = core.plan_ops(review, decisions, before, after)
    by_change = {}
    for op in ops:
        by_change.setdefault(op["change_id"], []).append(op)
    # intended ops, written from the scenario intent
    assert [o["op"] for o in by_change[m["add_t3"].change_id]] == ["delete"]
    assert by_change[m["add_t3"].change_id][0]["id"] == ids_a["tower_t3"]
    assert [o["op"] for o in by_change[m["del_c"].change_id]] == ["restore"]
    assert by_change[m["del_c"].change_id][0]["record"]["id"] == ids_b["bldg_c"]
    for ref, key in (("raise_f", "bldg_f"), ("layer_g", "bldg_g")):
        (op,) = by_change[m[ref].change_id]
        assert op["op"] == "replace" and op["id"] == ids_b[key]
        assert op["record"]["geom_hash"] == before.get(ids_b[key]).geom_hash
        assert op["record"]["layer"] == before.get(ids_b[key]).layer
    assert set(by_change) == set(m[r].change_id for r in rej), "accepted changes must not produce ops"
    kinds = [o["op"] for o in ops]
    assert kinds == sorted(kinds, key=["delete", "replace", "restore"].index), "deletes before replaces before restores"

    final = apply_record_ops(after, ops)
    # rejected changes reverted with original ids; accepted kept
    assert ids_a["tower_t3"] not in final.objects
    assert final.get(ids_b["bldg_c"]).geom_hash == before.get(ids_b["bldg_c"]).geom_hash
    assert final.get(ids_b["bldg_f"]).bbox[1][2] == pytest.approx(18.0)
    assert final.get(ids_b["bldg_g"]).layer == "Massing::Base"
    assert final.get(ids_b["bldg_d"]).bbox[0][0] == pytest.approx(84.0)
    assert final.get(ids_b["bldg_h"]).attrs["color"][:3] == [255, 140, 0]
    assert ids_a["tower_t1"] in final.objects and ids_a["tower_t2"] in final.objects

    # diff of the final state vs the ORIGINAL baseline == exactly the accepted changes
    r2 = core.compute_review(before, final)
    assert r2.counts == {"added": 2, "removed": 0, "modified": 5}
    assert sorted(c.after_id for c in r2.changes) == sorted(m[r].after_id for r in acc)

    # advancing the baseline makes the review empty
    nb = core.advance_baseline(before, after, review, decisions)
    r3 = core.compute_review(nb, final)
    assert r3.changes == [] and r3.id_remaps == []


def test_s1_review_session_flow_with_json_roundtrip():
    before, after, steps, review, exp, m, ids_b, ids_a = _setup("s1_tower_proposal")
    s = core.ReviewSession()
    s.checkpoint(before)
    s.refresh(after, steps)
    assert len(s.pending()) == 11
    s.decide(m["add_t3"].change_id, "reject")
    s = core.ReviewSession.from_json(s.to_json())        # e.g. scriptcontext.sticky / file between script runs
    assert s.decision(m["add_t3"].change_id) == "reject"
    s.refresh(after, steps)                               # re-running Redline keeps decisions
    t3 = [c for c in s.review.changes if c.after_id == ids_a["tower_t3"]][0]
    assert s.decision(t3.change_id) == "reject"
    n = sum(1 for c in s.pending())
    assert s.decide_all("accept") == 11 and n == 10       # decide_all overrides every change
    s.decide(t3.change_id, "reject")
    ops = s.plan()
    assert [o["op"] for o in ops] == ["delete"]
    final = apply_record_ops(after, ops)
    s.commit(new_current=final)
    assert s.review.changes == [] and s.pending() == []


def test_s2_reject_rematched_bollard_restores_original_guid():
    before, after, steps, review, exp, m, ids_b, ids_a = _setup("s2_grasshopper_rebake")
    target = [c for c in review.changes if c.after_id == ids_a["bollard_new_1"]][0]
    decisions = dict((c.change_id, "accept") for c in review.changes)
    decisions[target.change_id] = "reject"
    ops = core.plan_ops(review, decisions, before, after)
    assert [o["op"] for o in ops] == ["delete", "restore"]
    assert ops[0]["id"] == ids_a["bollard_new_1"]
    original = ops[1]["record"]["id"]
    assert original == target.before_id and original in [ids_b[k] for k in ("bollard_03", "bollard_09", "bollard_15")]
    final = apply_record_ops(after, ops)
    assert original in final.objects and ids_a["bollard_new_1"] not in final.objects
    assert final.get(original).bbox[0][1] == pytest.approx(27.0 - 0.125)
    # trees keep their re-baked ids, and nothing is pending after advancing the baseline
    for k in ("tree_1", "tree_5"):
        assert ids_a[k + "_rebaked"] in final.objects
    nb = core.advance_baseline(before, after, review, decisions)
    assert core.compute_review(nb, final).changes == []


def test_s3_noise_only_accept_all_is_a_no_op():
    before, after, steps, review, exp, m, ids_b, ids_a = _setup("s3_noise_only")
    assert review.changes == []
    assert core.plan_ops(review, {}, before, after) == []
    nb = core.advance_baseline(before, after, review, {})
    assert core.compute_review(nb, after).changes == []
