from __future__ import annotations

import json

import pytest

from core import ReviewSession, advance_baseline, compute_review, plan_ops
from core.model import Change, ObjectRecord, Review, Snapshot, Step
from core.tests.helpers import box, default_attrs, gid, restyle, snap, step, with_id


# ------------------------------------------------------------------ a tiny in-memory "executor"

def apply(doc_snapshot, ops):
    """Mimics rhino/executor.apply_ops on a Snapshot (records keyed by id)."""
    objs = dict(doc_snapshot.objects)
    for op in ops:
        if op["op"] == "delete":
            assert op["id"] in objs, op
            del objs[op["id"]]
        elif op["op"] == "restore":
            rec = ObjectRecord.from_dict(op["record"])
            assert rec.id not in objs, "restore must not collide"
            objs[rec.id] = rec
        elif op["op"] == "replace":
            rec = ObjectRecord.from_dict(op["record"])
            rec.id = op["id"]
            objs[op["id"]] = rec
        else:
            raise AssertionError(op)
    return Snapshot(doc_snapshot.taken_at, doc_snapshot.doc_name, doc_snapshot.units, doc_snapshot.tolerance, objs)


def scenario():
    """Baseline of 6 objects; the agent adds, deletes, moves, restyles and re-creates things."""
    base = [
        box(gid(1), origin=(0, 0, 0), size=(10, 20, 24), layer="Massing", name="Tower A"),
        box(gid(2), origin=(30, 0, 0), size=(10, 10, 12), layer="Massing"),
        box(gid(3), origin=(60, 0, 0), size=(5, 5, 5), layer="Trees"),
        box(gid(4), origin=(90, 0, 0), size=(8, 8, 8), layer="Massing"),
        box(gid(5), origin=(120, 0, 0), size=(3, 3, 3), layer="Street"),
        box(gid(6), origin=(150, 0, 0), size=(6, 6, 6), layer="Massing"),
    ]
    cur = [
        box(gid(1), origin=(0, 0, 0), size=(10, 20, 30.4), layer="Massing", name="Tower A"),  # taller
        restyle(base[1], layer="Retail"),                                                     # layer
        # gid 3 deleted
        box(gid(4), origin=(93.2, 0, 1), size=(8, 8, 8), layer="Massing"),                  # moved
        with_id(base[4], gid(50)),                                                             # re-bake
        box(gid(60), origin=(150, 5, 0), size=(6, 6, 6), layer="Massing"),                  # del+add = move
        box(gid(70), origin=(200, 0, 0), size=(1, 2, 3), layer="Massing::New"),             # added
    ]
    steps = [step("s1", [gid(1), gid(2)], "_Scale1D"), step("s2", [gid(3), gid(4), gid(70)]),
             step("s3", [gid(6), gid(60)])]
    return snap(base), snap(cur), steps


def change_by(review, type_, ident):
    for c in review.changes:
        if c.type == type_ and ident in (c.before_id, c.after_id):
            return c
    raise AssertionError((type_, ident, [c.summary for c in review.changes]))


def test_scenario_review():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    assert r.counts == {"added": 1, "removed": 1, "modified": 4}
    assert r.id_remaps == [[gid(5), gid(50)]]
    assert change_by(r, "modified", gid(1)).summary == "Height 24.0 → 30.4 m"
    assert change_by(r, "modified", gid(2)).summary == "Layer Massing → Retail"
    assert change_by(r, "removed", gid(3)).summary == "Deleted extrusion (Trees)"
    assert change_by(r, "modified", gid(4)).summary == "Moved 3.20 m east (+x), 1.00 m up"
    m6 = change_by(r, "modified", gid(6))
    assert m6.rematched and m6.after_id == gid(60) and m6.step_id == "s3"
    assert change_by(r, "added", gid(70)).summary == "New extrusion on layer Massing::New"


# ------------------------------------------------------------------ plan_ops

def test_plan_ops_accept_produces_nothing():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    assert plan_ops(r, {ch.change_id: "accept" for ch in r.changes}, b, c) == []
    assert plan_ops(r, {}, b, c) == []


def test_plan_ops_each_type():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    ids = {k: change_by(r, *k).change_id for k in
           [("added", gid(70)), ("removed", gid(3)), ("modified", gid(1)), ("modified", gid(6))]}
    ops = plan_ops(r, {v: "reject" for v in ids.values()}, b, c)
    by_change = {}
    for o in ops:
        by_change.setdefault(o["change_id"], []).append(o["op"])
    assert by_change == {ids[("added", gid(70))]: ["delete"], ids[("removed", gid(3))]: ["restore"],
                         ids[("modified", gid(1))]: ["replace"], ids[("modified", gid(6))]: ["delete", "restore"]}
    # deletes first, then replaces, then restores
    assert [o["op"] for o in ops] == ["delete", "delete", "replace", "restore", "restore"]
    deletes = {o["id"] for o in ops if o["op"] == "delete"}
    restores = {o["record"]["id"] for o in ops if o["op"] == "restore"}
    assert deletes == {gid(70), gid(60)} and restores == {gid(3), gid(6)}
    rep = [o for o in ops if o["op"] == "replace"][0]
    assert rep["record"] == b.objects[gid(1)].to_dict()
    json.dumps(ops)  # JSON serialisable


def test_plan_ops_rejects_bad_decision_value():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    with pytest.raises(ValueError):
        plan_ops(r, {"c1": "maybe"}, b, c)


def test_plan_ops_skips_delete_of_object_already_gone():
    b = snap([])
    c = snap([box(gid(1))])
    r = compute_review(b, c)
    assert plan_ops(r, {"c1": "reject"}, b, snap([])) == []
    assert len(plan_ops(r, {"c1": "reject"}, b)) == 1


def test_reject_all_restores_baseline_exactly():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    doc = apply(c, plan_ops(r, {ch.change_id: "reject" for ch in r.changes}, b, c))
    after = compute_review(b, doc)
    assert after.changes == []
    assert after.id_remaps == [[gid(5), gid(50)]]  # the re-bake is not a change, so it is not reverted
    assert set(doc.objects) == (set(b.objects) - {gid(5)}) | {gid(50)}


# ------------------------------------------------------------------ advance_baseline

def test_advance_baseline_semantics():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    acc_add = change_by(r, "added", gid(70)).change_id
    acc_rm = change_by(r, "removed", gid(3)).change_id
    rej_mod = change_by(r, "modified", gid(1)).change_id
    acc_move = change_by(r, "modified", gid(6)).change_id
    dec = {acc_add: "accept", acc_rm: "accept", rej_mod: "reject", acc_move: "accept"}
    nb = advance_baseline(b, c, r, dec)
    assert gid(70) in nb.objects                         # accepted add
    assert gid(3) not in nb.objects                      # accepted delete
    assert nb.objects[gid(1)] is b.objects[gid(1)]       # rejected: baseline version kept
    assert gid(6) not in nb.objects and gid(60) in nb.objects  # accepted rematched move re-keyed
    assert gid(5) not in nb.objects and gid(50) in nb.objects  # id remap re-keyed
    assert nb.objects[gid(4)] is b.objects[gid(4)]       # undecided keeps baseline
    assert nb.objects[gid(2)] is b.objects[gid(2)]
    assert nb.taken_at == c.taken_at and nb.units == c.units

    # apply the rejection to the document, then only the undecided changes remain
    doc = apply(c, plan_ops(r, dec, b, c))
    r2 = compute_review(nb, doc, steps)
    assert sorted(ch.summary for ch in r2.changes) == ["Layer Massing → Retail", "Moved 3.20 m east (+x), 1.00 m up"]
    assert r2.id_remaps == []


def test_advance_baseline_does_not_mutate_inputs():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    before = b.to_dict()
    advance_baseline(b, c, r, {ch.change_id: "accept" for ch in r.changes})
    assert b.to_dict() == before


def test_accept_all_makes_baseline_equal_current():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    nb = advance_baseline(b, c, r, {ch.change_id: "accept" for ch in r.changes})
    assert set(nb.objects) == set(c.objects)
    assert compute_review(nb, c).changes == []


# ------------------------------------------------------------------ session

def test_session_flow_and_decision_persistence():
    b, c, steps = scenario()
    s = ReviewSession()
    s.checkpoint(b)
    assert s.review.changes == [] and s.pending() == []
    s.refresh(c, steps)
    n = len(s.review.changes)
    taller = change_by(s.review, "modified", gid(1)).change_id
    added = change_by(s.review, "added", gid(70)).change_id
    s.decide(taller, "reject")
    s.decide(added, "accept")
    assert len(s.pending()) == n - 2

    # the agent keeps working: a new object appears early in the ordering -> ids get re-numbered
    c2 = snap(list(c.objects.values()) + [box(gid(80), origin=(0, 100, 0), size=(1, 1, 1))])
    steps2 = [step("s0", [gid(80)])] + steps
    s.refresh(c2, steps2)
    assert len(s.review.changes) == n + 1
    assert change_by(s.review, "added", gid(80)).change_id == "c1"     # re-numbered
    assert s.decision(change_by(s.review, "modified", gid(1)).change_id) == "reject"
    assert s.decision(change_by(s.review, "added", gid(70)).change_id) == "accept"
    assert s.decision("c1") is None


def test_session_decision_dropped_when_change_disappears_or_changes():
    b, c, steps = scenario()
    s = ReviewSession(tol=None)
    s.checkpoint(b)
    s.refresh(c, steps)
    added = change_by(s.review, "added", gid(70)).change_id
    moved = change_by(s.review, "modified", gid(4)).change_id
    s.decide(added, "accept")
    s.decide(moved, "accept")
    # agent deletes the added object (change disappears) and moves gid4 further (after-state differs)
    objs = [r for r in c.objects.values() if r.id not in (gid(70), gid(4))]
    objs.append(box(gid(4), origin=(99, 0, 1), size=(8, 8, 8), layer="Massing"))
    s.refresh(snap(objs))
    assert len(s.decisions) == 0
    assert change_by(s.review, "modified", gid(4)).summary == "Moved 9.00 m east (+x), 1.00 m up"


def test_session_decide_validation_and_decide_all():
    b, c, steps = scenario()
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(c, steps)
    with pytest.raises(KeyError):
        s.decide("c999", "accept")
    with pytest.raises(ValueError):
        s.decide("c1", "yes")
    assert s.decide_all("reject", step_id="s2") == 3
    assert {s.review.get(cid).step_id for cid in s.decisions} == {"s2"}
    s.decide("c1", None)
    assert s.decide_all("accept") == len(s.review.changes)
    assert s.pending() == []
    assert s.decide_all(None) == len(s.review.changes) and s.decisions == {}


def test_session_full_cycle_plan_commit():
    b, c, steps = scenario()
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(c, steps)
    s.decide(change_by(s.review, "added", gid(70)).change_id, "reject")
    s.decide(change_by(s.review, "removed", gid(3)).change_id, "reject")
    s.decide(change_by(s.review, "modified", gid(6)).change_id, "reject")
    s.decide(change_by(s.review, "modified", gid(1)).change_id, "accept")
    ops = s.plan()
    doc = apply(c, ops)
    s.commit(doc)
    # only the undecided changes remain, with no decisions
    assert sorted(ch.summary for ch in s.review.changes) == ["Layer Massing → Retail", "Moved 3.20 m east (+x), 1.00 m up"]
    assert s.decisions == {}
    assert s.baseline.objects[gid(1)].bbox[1][2] == pytest.approx(30.4)
    assert gid(6) in doc.objects and gid(3) in doc.objects and gid(70) not in doc.objects
    # accept the rest
    s.decide_all("accept")
    assert s.plan() == []
    s.commit(doc)
    assert s.review.changes == []


def test_session_commit_without_new_snapshot():
    b, c, steps = scenario()
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(c, steps)
    s.decide_all("accept")
    s.commit()
    assert s.review.changes == []
    with pytest.raises(RuntimeError):
        ReviewSession().commit()
    with pytest.raises(RuntimeError):
        ReviewSession().refresh(c)


def test_session_json_round_trip_keeps_decisions_working():
    b, c, steps = scenario()
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(c, steps)
    s.decide(change_by(s.review, "modified", gid(1)).change_id, "reject")
    text = s.to_json()
    s2 = ReviewSession.from_json(text)
    assert s2.to_json() == text
    assert s2.review.to_dict() == s.review.to_dict()
    assert s2.plan() == s.plan()
    # decisions still carried across refresh after a reload
    c2 = snap(list(c.objects.values()) + [box(gid(81), origin=(0, -100, 0), size=(1, 1, 1))])
    s2.refresh(c2, [step("s0", [gid(81)])] + steps)
    assert s2.decision(change_by(s2.review, "modified", gid(1)).change_id) == "reject"
    ReviewSession.from_json(ReviewSession().to_json())   # empty session round-trips


# ------------------------------------------------------------------ model round trips

def test_model_json_round_trips():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    assert Snapshot.from_json(b.to_json()).to_dict() == b.to_dict()
    assert Review.from_json(r.to_json()).to_dict() == r.to_dict()
    for ch in r.changes:
        assert Change.from_dict(json.loads(json.dumps(ch.to_dict()))) == ch
    for st in steps:
        assert Step.from_dict(st.to_dict()) == st
    rec = b.objects[gid(1)]
    assert ObjectRecord.from_dict(json.loads(json.dumps(rec.to_dict()))) == rec


def test_model_normalises_ids_and_accepts_lists():
    rec = ObjectRecord.from_dict({"id": "{ABCDEF00-0000-0000-0000-000000000001}", "bbox": ((0, 0, 0), (1, 1, 1))})
    assert rec.id == "abcdef00-0000-0000-0000-000000000001" and rec.bbox == [[0, 0, 0], [1, 1, 1]]
    s = Snapshot.from_dict({"objects": [rec.to_dict()], "tolerance": "0.01"})
    assert s.tolerance == 0.01 and s.get(rec.id.upper()) is rec or s.get(rec.id.upper()) == rec
    st = Step(step_id="s1", touched=["ABC"])
    assert st.touched == ["abc"]


def test_review_by_step_grouping():
    b, c, steps = scenario()
    r = compute_review(b, c, steps)
    groups = r.by_step()
    assert [g[0].step_id for g in groups] == ["s1", "s2", "s3"]
    assert sum(len(g[1]) for g in groups) == len(r.changes)
