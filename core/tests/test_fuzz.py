"""Randomised invariants: whatever an 'agent' does, the review accounts for every object exactly once,
reject-all restores the baseline and accept-all reaches the current document."""
from __future__ import annotations

import random

import pytest

from core import ReviewSession, advance_baseline, compute_review, plan_ops
from core.geometry import unit_abbr
from core.tests.helpers import box, gid, restyle, snap, step, with_id
from core.tests.test_plan_session import apply


def random_agent(seed, n=120):
    rnd = random.Random(seed)
    sizes = [(2, 2, 3), (4, 5, 6), (10, 20, 24), (1.2, 0.2, 1.5)]
    base = [box(gid(i), origin=(rnd.randrange(0, 40) * 5.0, rnd.randrange(0, 40) * 5.0, 0),
                size=rnd.choice(sizes), layer=rnd.choice(["Massing", "Trees", "Facade"])) for i in range(n)]
    cur = {}
    touched = {"s1": [], "s2": [], "s3": []}
    nxt = 10000
    for r in base:
        sid = rnd.choice(list(touched))
        op = rnd.random()
        if op < 0.45:
            cur[r.id] = r
            continue
        if op < 0.55:                      # delete
            touched[sid].append(r.id)
        elif op < 0.65:                    # move
            cur[r.id] = box(r.id, origin=(r.bbox[0][0] + rnd.uniform(-9, 9), r.bbox[0][1], r.bbox[0][2]),
                            size=_size(r), layer=r.layer)
            touched[sid].append(r.id)
        elif op < 0.72:                    # restyle
            cur[r.id] = restyle(r, layer="Changed", name="n%d" % rnd.randrange(3))
            touched[sid].append(r.id)
        elif op < 0.80:                    # re-bake under a new id
            nid = gid(nxt)
            nxt += 1
            cur[nid] = with_id(r, nid)
            touched[sid] += [r.id, nid]
        elif op < 0.88:                    # delete + re-add moved (rematch candidate)
            nid = gid(nxt)
            nxt += 1
            cur[nid] = box(nid, origin=(r.bbox[0][0], r.bbox[0][1] + rnd.uniform(1, 30), 0), size=_size(r),
                           layer=r.layer)
            touched[sid] += [r.id, nid]
        else:                              # resize
            s = _size(r)
            cur[r.id] = box(r.id, origin=tuple(r.bbox[0]), size=(s[0], s[1], s[2] * 1.5), layer=r.layer)
            touched[sid].append(r.id)
    for _ in range(rnd.randrange(0, 15)):  # brand-new objects
        nid = gid(nxt)
        nxt += 1
        cur[nid] = box(nid, origin=(rnd.uniform(0, 200), rnd.uniform(0, 200), 0), size=rnd.choice(sizes))
        touched["s3"].append(nid)
    steps = [step(k, v) for k, v in touched.items()]
    return snap(base), snap(list(cur.values())), steps


def _size(r):
    return tuple(r.bbox[1][k] - r.bbox[0][k] for k in range(3))


@pytest.mark.parametrize("seed", range(25))
def test_invariants(seed):
    b, c, steps = random_agent(seed)
    r = compute_review(b, c, steps)
    before_ids = [ch.before_id for ch in r.changes if ch.before_id] + [p[0] for p in r.id_remaps]
    after_ids = [ch.after_id for ch in r.changes if ch.after_id] + [p[1] for p in r.id_remaps]
    assert len(before_ids) == len(set(before_ids)), "an old object was used twice"
    assert len(after_ids) == len(set(after_ids)), "a new object was used twice"
    same_id_unchanged = [oid for oid in b.objects if oid in c.objects and oid not in set(before_ids)]
    assert len(same_id_unchanged) == r.unchanged
    assert set(before_ids) | set(same_id_unchanged) == set(b.objects)
    assert set(after_ids) | set(same_id_unchanged) == set(c.objects)
    for ch in r.changes:
        assert ch.summary
        assert ch.step_id in ("s1", "s2", "s3")
        if ch.type == "modified":
            assert ch.aspects
            assert ch.rematched == (ch.before_id != ch.after_id)
    # determinism
    assert compute_review(b, c, steps).to_dict() == r.to_dict()

    # reject all -> document equals baseline (up to id remaps)
    doc = apply(c, plan_ops(r, {ch.change_id: "reject" for ch in r.changes}, b, c))
    r2 = compute_review(b, doc)
    assert r2.changes == []

    # accept all -> baseline equals current
    nb = advance_baseline(b, c, r, {ch.change_id: "accept" for ch in r.changes})
    assert set(nb.objects) == set(c.objects)
    assert compute_review(nb, c).changes == []

    # random mix through a session, twice (decide some, commit, decide the rest)
    rnd = random.Random(seed)
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(c, steps)
    for ch in s.review.changes:
        v = rnd.choice(["accept", "reject", None])
        if v:
            s.decide(ch.change_id, v)
    undecided = len(s.pending())
    doc = apply(c, s.plan())
    s.commit(doc)
    assert len(s.review.changes) == undecided
    s.decide_all("reject")
    doc = apply(doc, s.plan())
    s.commit(doc)
    assert s.review.changes == []


@pytest.mark.parametrize("units,abbr", [("Meters", "m"), ("UnitSystem.Millimeters", "mm"), ("Feet", "ft"),
                                        ("inches", "in"), ("None", ""), ("", ""), ("furlongs", "furlongs")])
def test_unit_abbreviations(units, abbr):
    assert unit_abbr(units) == abbr


def test_georeferenced_coordinates():
    """UTM-sized coordinates: tiny float noise ignored, real 0.5 m move reported exactly."""
    x0, y0 = 583000.123, 4507000.456
    b = box(gid(1), origin=(x0, y0, 12.0), size=(30, 40, 60))
    noisy = box(gid(1), origin=(x0 + 1e-7, y0 - 1e-7, 12.0), size=(30, 40, 60))
    assert compute_review(snap([b]), snap([noisy])).changes == []
    moved = box(gid(1), origin=(x0, y0 + 0.5, 12.0), size=(30, 40, 60))
    c = compute_review(snap([b]), snap([moved])).changes[0]
    assert c.summary == "Moved 0.50 m north (+y)"


def test_point_objects_move():
    from core.tests.helpers import record_from_verts
    sig = {"counts": {"verts": 1}, "dims": [0.0, 0.0, 0.0]}
    b = record_from_verts(gid(1), [(1, 1, 0)], kind="point", sig=dict(sig))
    a = record_from_verts(gid(1), [(1, 3, 0)], kind="point", sig=dict(sig))
    c = compute_review(snap([b]), snap([a])).changes[0]
    assert c.aspects == ["transform"] and c.summary == "Moved 2.00 m north (+y)"
