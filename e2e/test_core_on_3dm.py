"""Independent path: before.3dm / after.3dm (rhino3dm) -> the test suite's own adapter -> core.compute_review
-> compare with the hand-written expected.json. No fakerhino, no rhino/adapter.py involved."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("rhino3dm", minversion="9")

from e2e.expect import SCEN, check_review, load_expected, load_session  # noqa: E402
from e2e.snapshot3dm import snapshot_3dm, steps_from_session  # noqa: E402

SCENARIOS = ["s1_tower_proposal", "s2_grasshopper_rebake", "s3_noise_only"]
SOFT = []


def _ensure_built(name):
    d = os.path.join(SCEN, name)
    if not (os.path.exists(os.path.join(d, "after.3dm")) and os.path.exists(os.path.join(d, "session.json"))):
        from scenarios import make_all
        make_all.build(name)
    return d


def _ids(session):
    before = dict(session["baseline_ids"])
    after = dict(before)
    after.update(session["added_ids_in_after_3dm"])
    return before, after


@pytest.mark.parametrize("name", SCENARIOS)
def test_compute_review_matches_expected(name):
    core = pytest.importorskip("core")
    d = _ensure_built(name)
    session = load_session(name)
    expected = load_expected(name)
    before = snapshot_3dm(os.path.join(d, "before.3dm"))
    after = snapshot_3dm(os.path.join(d, "after.3dm"))
    assert len(before.objects) == expected["baseline_object_count"]
    steps = steps_from_session(session)
    review = core.compute_review(before, after, steps=steps)
    ids_b, ids_a = _ids(session)
    errors, soft, _ = check_review(review, expected, ids_b, ids_a, steps=steps, before=before, after=after)
    SOFT.extend("[3dm %s] %s" % (name, s) for s in soft)
    for s in soft:
        print("SOFT:", s)
    assert not errors, "\n".join(errors)


@pytest.mark.parametrize("name", SCENARIOS)
def test_review_is_deterministic_and_serializable(name):
    core = pytest.importorskip("core")
    from core.model import Review
    d = _ensure_built(name)
    before = snapshot_3dm(os.path.join(d, "before.3dm"))
    after = snapshot_3dm(os.path.join(d, "after.3dm"))
    steps = steps_from_session(load_session(name))
    r1 = core.compute_review(before, after, steps=steps)
    r2 = core.compute_review(before, after, steps=steps)
    assert r1.to_dict() == r2.to_dict()
    assert Review.from_json(r1.to_json()).to_dict() == r1.to_dict()


@pytest.mark.parametrize("name", SCENARIOS)
def test_no_changes_when_comparing_a_file_with_itself(name):
    core = pytest.importorskip("core")
    d = _ensure_built(name)
    for f in ("before.3dm", "after.3dm"):
        s = snapshot_3dm(os.path.join(d, f))
        r = core.compute_review(s, s)
        assert r.changes == [] and r.unchanged == len(s.objects)


def test_without_previews_rotation_still_reported():
    """Adapters may omit preview meshes (preview=False). The rotated building must still be a change."""
    core = pytest.importorskip("core")
    d = _ensure_built("s1_tower_proposal")
    before = snapshot_3dm(os.path.join(d, "before.3dm"), preview=False)
    after = snapshot_3dm(os.path.join(d, "after.3dm"), preview=False)
    review = core.compute_review(before, after)
    assert review.counts == {"added": 3, "removed": 1, "modified": 7}
