from __future__ import annotations

import time

from core import ReviewSession, compute_review
from core.tests.helpers import box, gid, restyle, snap, with_id

N = 20000


def _city(n=N):
    """n objects on a 2D grid (a 'city'): mixed sizes, plus 2,000 identical 'windows'."""
    recs = []
    side = int(n ** 0.5) + 1
    for i in range(n):
        x, y = (i % side) * 12.0, (i // side) * 12.0
        if i % 10 == 0:
            recs.append(box(gid(i), origin=(x, y, 0), size=(1.2, 0.2, 1.5), layer="Facade::Windows"))
        else:
            recs.append(box(gid(i), origin=(x, y, 0), size=(4 + i % 7, 5 + i % 5, 3 + i % 40),
                            layer="Massing"))
    return recs


def test_20k_objects_under_two_seconds():
    base = _city()
    cur = list(base)
    # 1,000 same-id moves, 500 restyles, 500 height edits
    for i in range(1, 6000, 6):
        r = cur[i]
        if i % 10 == 0:
            continue
        k = i % 3
        if k == 0:
            cur[i] = box(r.id, origin=(r.bbox[0][0] + 2.5, r.bbox[0][1], 0), size=_size(r), layer=r.layer)
        elif k == 1:
            cur[i] = restyle(r, layer="Retail")
        else:
            s = _size(r)
            cur[i] = box(r.id, origin=tuple(r.bbox[0]), size=(s[0], s[1], s[2] + 3), layer=r.layer)
    # 2,000 Grasshopper re-bakes (identical geometry, new ids)
    for i in range(6001, 10001, 2):
        cur[i] = with_id(cur[i], gid(100000 + i))
    # all 2,000 windows deleted and re-created 0.3 m higher under new ids (identical shapes)
    for i in range(0, N, 10):
        r = base[i]
        cur[i] = box(gid(200000 + i), origin=(r.bbox[0][0], r.bbox[0][1], 0.3), size=(1.2, 0.2, 1.5),
                     layer="Facade::Windows")
    # 500 deleted, 500 brand-new
    deleted = set(range(12001, 13001, 2))
    cur = [r for j, r in enumerate(cur) if j not in deleted]
    cur += [box(gid(300000 + i), origin=(i * 3.0, -50, 0), size=(2, 3, 50 + i)) for i in range(500)]
    b, c = snap(base), snap(cur)

    t0 = time.perf_counter()
    r = compute_review(b, c)
    dt = time.perf_counter() - t0
    print("\n20k objects: compute_review %.3f s, counts=%s remaps=%d" % (dt, r.counts, len(r.id_remaps)))
    assert len(r.id_remaps) == 2000
    assert r.counts["added"] == 500 and r.counts["removed"] == 500
    moved_windows = [ch for ch in r.changes if ch.rematched]
    assert len(moved_windows) == 2000
    assert all(ch.summary == "Moved 0.30 m up" for ch in moved_windows)
    # every window paired with the window directly below it
    assert all(int(ch.after_id.replace("-", ""), 16) - 1 - 200000 == int(ch.before_id.replace("-", ""), 16) - 1
               for ch in moved_windows)
    assert dt < 2.0, dt

    s = ReviewSession()
    s.checkpoint(b)
    t0 = time.perf_counter()
    s.refresh(c)
    s.decide_all("accept")
    s.commit(c)
    dt2 = time.perf_counter() - t0
    print("session refresh+accept all+commit %.3f s" % dt2)
    assert s.review.changes == []


def test_many_identical_objects_scattered_greedy_fast():
    # 5,000 identical columns all deleted and re-created at random nearby spots
    import random
    rnd = random.Random(11)
    base = [box(gid(i), origin=(rnd.uniform(0, 2000), rnd.uniform(0, 2000), 0), size=(0.5, 0.5, 3))
            for i in range(5000)]
    cur = [box(gid(10000 + i), origin=(r.bbox[0][0] + rnd.uniform(-1, 1), r.bbox[0][1] + rnd.uniform(-1, 1), 0),
               size=(0.5, 0.5, 3)) for i, r in enumerate(base)]
    t0 = time.perf_counter()
    r = compute_review(snap(base), snap(cur))
    dt = time.perf_counter() - t0
    print("\n5k identical scattered re-created: %.3f s" % dt)
    assert r.counts["modified"] + len(r.id_remaps) == 5000
    assert dt < 2.0, dt


def _size(r):
    return tuple(r.bbox[1][k] - r.bbox[0][k] for k in range(3))
