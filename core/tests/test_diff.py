from __future__ import annotations

import random

import pytest

from core import compute_review
from core.diff import greedy_nearest
from core.model import ObjectRecord
from core.tests.helpers import TOL, box, default_attrs, gid, record_from_verts, restyle, snap, step, with_id


def only(review):
    assert len(review.changes) == 1, [c.summary for c in review.changes]
    return review.changes[0]


# ------------------------------------------------------------------ trivial / empty

def test_empty_docs():
    r = compute_review(snap([]), snap([]))
    assert r.changes == [] and r.unchanged == 0 and r.id_remaps == []
    assert r.counts == {"added": 0, "removed": 0, "modified": 0}


def test_identical_docs():
    recs = [box(gid(i), origin=(i * 3, 0, 0)) for i in range(10)]
    r = compute_review(snap(recs), snap(list(recs)))
    assert r.changes == [] and r.unchanged == 10


def test_all_added():
    recs = [box(gid(i), origin=(i * 3, 0, 0), layer="Massing::Towers") for i in range(5)]
    r = compute_review(snap([]), snap(recs))
    assert r.counts == {"added": 5, "removed": 0, "modified": 0}
    assert all(c.type == "added" and c.before_id is None and c.bbox_after for c in r.changes)
    assert r.changes[0].summary == "New extrusion on layer Massing::Towers"
    assert [c.change_id for c in r.changes] == ["c1", "c2", "c3", "c4", "c5"]


def test_all_deleted():
    recs = [box(gid(i), origin=(i * 3, 0, 0), kind="brep") for i in range(4)]
    r = compute_review(snap(recs), snap([]))
    assert r.counts == {"added": 0, "removed": 4, "modified": 0}
    assert r.changes[0].summary == "Deleted brep (Massing)"
    assert all(c.after_id is None and c.bbox_before for c in r.changes)


def test_named_add_and_delete_summaries():
    a = box(gid(1), name="Tower A")
    r = compute_review(snap([]), snap([a]))
    assert only(r).summary == 'New extrusion "Tower A" on layer Massing'
    r = compute_review(snap([a]), snap([]))
    assert only(r).summary == 'Deleted extrusion "Tower A" (Massing)'


# ------------------------------------------------------------------ same-id modifications

def test_pure_move_same_id():
    b = box(gid(1), origin=(0, 0, 0), size=(10, 20, 24))
    a = box(gid(1), origin=(3.2, 0, 1.0), size=(10, 20, 24))
    c = only(compute_review(snap([b]), snap([a])))
    assert c.type == "modified" and c.aspects == ["transform"] and not c.rematched
    assert c.translation == pytest.approx([3.2, 0, 1.0])
    assert c.summary == "Moved 3.20 m east (+x), 1.00 m up"


def test_move_directions_and_units():
    b = box(gid(1))
    a = box(gid(1), origin=(-1500, -250, -2))
    c = only(compute_review(snap([b], units="Millimeters"), snap([a], units="Millimeters")))
    assert c.summary == "Moved 1,500 mm west (-x), 250 mm south (-y), 2.00 mm down"


def test_move_without_preview_trusts_bbox():
    b = box(gid(1), preview=False)
    a = box(gid(1), origin=(0, 5, 0), preview=False)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"] and c.translation == pytest.approx([0, 5, 0])
    assert c.summary == "Moved 5.00 m north (+y)"


def test_move_below_tolerance_is_ignored():
    b = box(gid(1))
    a = box(gid(1), origin=(0.0004, 0, 0))
    r = compute_review(snap([b]), snap([a]))
    assert r.changes == [] and r.unchanged == 1


def test_noise_geom_hash_differs_but_unchanged():
    b = box(gid(1), size=(10, 10, 10))
    a = box(gid(1), size=(10, 10, 10), noise=1e-9)
    assert a.geom_hash != b.geom_hash
    r = compute_review(snap([b]), snap([a]))
    assert r.changes == [] and r.unchanged == 1


def test_noise_without_preview_unchanged():
    b = box(gid(1), size=(10, 10, 10), preview=False)
    a = box(gid(1), size=(10, 10, 10), noise=1e-7, preview=False)
    assert compute_review(snap([b]), snap([a])).changes == []


def test_height_change():
    b = box(gid(1), size=(10, 20, 24))
    a = box(gid(1), size=(10, 20, 30.4))
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["geometry"] and c.translation is None
    assert c.summary == "Height 24.0 → 30.4 m"


def test_uniform_scale_is_geometry():
    b = box(gid(1), size=(10, 20, 24))
    a = box(gid(1), size=(10, 20, 24), scale=1.25)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["geometry"]
    assert c.summary == "Scaled ×1.25"


def test_single_axis_and_multi_axis_size_change():
    b = box(gid(1), size=(10, 20, 24))
    c = only(compute_review(snap([b]), snap([box(gid(1), size=(12, 20, 24))])))
    assert c.summary == "X extent 10.0 → 12.0 m"
    c = only(compute_review(snap([b]), snap([box(gid(1), size=(12, 22, 30))])))
    assert c.summary == "Size 10.0 × 20.0 × 24.0 → 12.0 × 22.0 × 30.0 m"


def test_geometry_edit_same_bbox_reports_volume():
    b = box(gid(1), size=(10, 10, 10))
    verts = _verts(b)
    a = record_from_verts(gid(1), verts, sig=dict(b.shape_sig, volume=900.0, counts={"faces": 7, "edges": 15, "verts": 10}))
    a.geom_hash = "different"
    a.preview = None
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["geometry"]
    assert c.summary == "Geometry edited (volume 1,000 → 900 m³)"


def _verts(rec):
    v = rec.preview["v"]
    return [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]


def test_rotation_90_in_plan_with_preview():
    b = box(gid(1), size=(10, 20, 5))
    a = box(gid(1), size=(10, 20, 5), rot_deg=90)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"] and c.translation is None
    assert c.summary == "Rotated 90° counter-clockwise in plan"


def test_rotation_90_without_preview_is_honest():
    b = box(gid(1), size=(10, 20, 5), preview=False)
    a = box(gid(1), size=(10, 20, 5), rot_deg=90, preview=False)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"]
    assert c.summary == "Rotated in plan (footprint 10.0 × 20.0 m → 20.0 × 10.0 m)"


def test_rotation_arbitrary_angle_detected_from_preview():
    b = box(gid(1), size=(10, 20, 5))
    a = box(gid(1), size=(10, 20, 5), rot_deg=-30)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"]
    assert c.summary == "Rotated 30° clockwise in plan"


def test_rotation_180_in_place_detected_from_preview():
    b = box(gid(1), size=(10, 20, 5))
    a = box(gid(1), size=(10, 20, 5), rot_deg=180)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"] and c.summary == "Rotated 180° in plan"


def test_mirror_in_plan():
    sig = {"counts": {"verts": 4}, "dims": [1.0, 3.0, 4.0]}
    b = record_from_verts(gid(1), [(0, 0, 0), (4, 0, 0), (0, 1, 0), (0, 0, 3)], kind="mesh", sig=dict(sig))
    a = record_from_verts(gid(1), [(4, 0, 0), (0, 0, 0), (4, 1, 0), (4, 0, 3)], kind="mesh", sig=dict(sig))
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform"] and c.summary == "Mirrored in plan"


def test_rotation_plus_move_mentions_centre():
    b = box(gid(1), size=(10, 20, 5))
    a = box(gid(1), origin=(100, 0, 0), size=(10, 20, 5), rot_deg=90)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.summary == "Rotated 90° counter-clockwise in plan; center moved 100 m east (+x)"


def test_kind_change():
    b = box(gid(1), kind="extrusion")
    a = box(gid(1), kind="brep")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["geometry"] and c.summary.startswith("Changed extrusion → brep")


# ------------------------------------------------------------------ attributes

def test_layer_change():
    b = box(gid(1), layer="Massing")
    a = restyle(b, layer="Retail")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["layer"] and c.summary == "Layer Massing → Retail"


def test_name_changes():
    b = box(gid(1))
    c = only(compute_review(snap([b]), snap([restyle(b, name="Tower")])))
    assert c.aspects == ["name"] and c.summary == 'Named "Tower"'
    b2 = restyle(b, name="A")
    c = only(compute_review(snap([b2]), snap([restyle(b2, name="B")])))
    assert c.summary == 'Renamed "A" → "B"'
    c = only(compute_review(snap([b2]), snap([restyle(b2, name="")])))
    assert c.summary == 'Name "A" removed'


def test_color_change():
    b = box(gid(1))
    a = restyle(b, color=[255, 0, 0, 255], color_source="ColorFromObject")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["color"] and c.summary == "Color by layer → #ff0000"


def test_user_strings_change():
    b = box(gid(1), attrs=default_attrs(user_strings={"program": "office"}))
    a = restyle(b, user_strings={"program": "retail"})
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["user_strings"] and c.summary == 'User text program: "office" → "retail"'
    a2 = restyle(b, user_strings={"far": "4.5", "height": "30"})
    c = only(compute_review(snap([b]), snap([a2])))
    assert c.summary == "User text: +far, +height, -program"


def test_other_attributes():
    b = box(gid(1))
    a = restyle(b, visible=False, locked=True, material_index=3)
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["attributes"]
    assert c.summary == "Locked, Material -1 → 3, Hidden"


def test_attr_hash_differs_but_no_visible_field_difference():
    b = box(gid(1))
    a = with_id(b, gid(1))
    a.attr_hash = "something-else"
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["attributes"] and c.summary == "Attributes changed"


def test_attribute_plus_move_combined():
    b = box(gid(1), size=(5, 5, 5))
    a = restyle(box(gid(1), origin=(0, -2, 0), size=(5, 5, 5)), layer="Retail", name="Kiosk")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["transform", "layer", "name"]
    assert c.summary == 'Moved 2.00 m south (-y); Layer Massing → Retail; Named "Kiosk"'
    assert c.translation == pytest.approx([0, -2, 0])


def test_missing_attr_hash_is_computed():
    b = box(gid(1))
    a = restyle(b, layer="X")
    b.attr_hash = ""
    a.attr_hash = ""
    assert only(compute_review(snap([b]), snap([a]))).aspects == ["layer"]
    c = restyle(b)
    c.attr_hash = ""
    assert compute_review(snap([b]), snap([c])).changes == []


# ------------------------------------------------------------------ re-matching across ids

def test_identical_recreation_is_id_remap():
    recs = [box(gid(i), origin=(i * 3, 0, 0)) for i in range(5)]
    new = [with_id(r, gid(100 + i)) for i, r in enumerate(recs)]   # Grasshopper re-bake
    r = compute_review(snap(recs), snap(new))
    assert r.changes == []
    assert sorted(r.id_remaps) == sorted([[gid(i), gid(100 + i)] for i in range(5)])
    assert r.unchanged == 0


def test_recreation_with_noise_is_id_remap():
    b = box(gid(1), size=(10, 10, 10))
    a = box(gid(2), size=(10, 10, 10), noise=1e-9)
    r = compute_review(snap([b]), snap([a]))
    assert r.changes == [] and r.id_remaps == [[gid(1), gid(2)]]


def test_recreation_with_new_layer_is_rematched_attribute_change():
    b = box(gid(1))
    a = restyle(with_id(b, gid(2)), layer="Retail")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.type == "modified" and c.rematched and c.aspects == ["layer"]
    assert (c.before_id, c.after_id) == (gid(1), gid(2))


def test_delete_and_add_elsewhere_is_move():
    b = box(gid(1), size=(4, 4, 12))
    a = box(gid(2), origin=(0, 0, 3), size=(4, 4, 12))
    c = only(compute_review(snap([b]), snap([a])))
    assert c.type == "modified" and c.rematched and c.aspects == ["transform"]
    assert c.summary == "Moved 3.00 m up" and c.translation == pytest.approx([0, 0, 3])


def test_different_shape_recreated_is_add_and_remove():
    b = box(gid(1), size=(4, 4, 12))
    a = box(gid(2), size=(4, 4, 20))
    r = compute_review(snap([b]), snap([a]))
    assert r.counts == {"added": 1, "removed": 1, "modified": 0}


def test_no_rematch_without_signature():
    b = box(gid(1))
    a = box(gid(2), origin=(5, 0, 0))
    b.shape_sig = {}
    a.shape_sig = {}
    r = compute_review(snap([b]), snap([a]))
    assert r.counts == {"added": 1, "removed": 1, "modified": 0}


def test_twenty_identical_boxes_delete_three_add_three():
    base = [box(gid(i), origin=(i * 10.0, 0, 0), size=(2, 2, 3)) for i in range(20)]
    cur = [r for r in base if r.id not in (gid(3), gid(9), gid(15))]
    # three new copies placed just north of the deleted ones (closest pairing is unambiguous)
    cur += [box(gid(100), origin=(30.0, 4, 0), size=(2, 2, 3)),
            box(gid(101), origin=(150.0, 4, 0), size=(2, 2, 3)),
            box(gid(102), origin=(90.0, 4, 0), size=(2, 2, 3))]
    r = compute_review(snap(base), snap(cur))
    assert r.counts == {"added": 0, "removed": 0, "modified": 3}
    pairs = sorted((c.before_id, c.after_id) for c in r.changes)
    assert pairs == sorted([(gid(3), gid(100)), (gid(9), gid(102)), (gid(15), gid(101))])
    assert all(c.summary == "Moved 4.00 m north (+y)" for c in r.changes)
    assert r.unchanged == 17


def test_more_deleted_than_added_identical():
    base = [box(gid(i), origin=(i * 10.0, 0, 0)) for i in range(6)]
    cur = [box(gid(50), origin=(0.5, 0, 0))]
    r = compute_review(snap(base), snap(cur))
    assert r.counts == {"added": 0, "removed": 5, "modified": 1}
    mod = [c for c in r.changes if c.type == "modified"][0]
    assert mod.before_id == gid(0)


def test_swap_two_identical_objects_same_ids():
    a0 = box(gid(1), origin=(0, 0, 0))
    b0 = box(gid(2), origin=(10, 0, 0))
    a1 = box(gid(1), origin=(10, 0, 0))
    b1 = box(gid(2), origin=(0, 0, 0))
    r = compute_review(snap([a0, b0]), snap([a1, b1]))
    assert r.counts["modified"] == 2
    assert {c.summary for c in r.changes} == {"Moved 10.0 m east (+x)", "Moved 10.0 m west (-x)"}


def test_swap_two_identical_recreated_is_noop():
    a0 = box(gid(1), origin=(0, 0, 0))
    b0 = box(gid(2), origin=(10, 0, 0))
    r = compute_review(snap([a0, b0]), snap([with_id(b0, gid(3)), with_id(a0, gid(4))]))
    assert r.changes == [] and sorted(r.id_remaps) == sorted([[gid(1), gid(4)], [gid(2), gid(3)]])


def test_coincident_duplicates_pair_deterministically():
    b = [box(gid(i)) for i in range(3)]
    cur = [with_id(b[0], gid(10)), with_id(b[0], gid(11)), with_id(b[0], gid(12))]
    r1 = compute_review(snap(b), snap(cur))
    r2 = compute_review(snap(list(reversed(b))), snap(list(reversed(cur))))
    assert r1.id_remaps == r2.id_remaps and len(r1.id_remaps) == 3


def test_same_geometry_different_attrs_prefers_closest_attributes():
    b1 = box(gid(1), layer="A")
    b2 = box(gid(2), layer="B")
    # same geometry (coincident), both recreated; B's copy also renamed
    a1 = restyle(with_id(b2, gid(11)), name="x")
    a2 = restyle(with_id(b1, gid(12)), name="y")
    r = compute_review(snap([b1, b2]), snap([a1, a2]))
    pairs = sorted((c.before_id, c.after_id) for c in r.changes)
    assert pairs == [(gid(1), gid(12)), (gid(2), gid(11))]
    assert all(c.aspects == ["name"] for c in r.changes)


def _straddling_pair(i, dz=0.0):
    # quantum = 50*tol = 0.05 with grid offset 0.37 -> a cell boundary at 0.0315; dims 0.031 / 0.032
    b = box(gid(i), origin=(i * 10.0, 0, 0), size=(1.0, 1.0, 0.031))
    a = box(gid(1000 + i), origin=(i * 10.0, 0, 2.0 + dz), size=(1.0, 1.0, 0.032))
    a.shape_sig["volume"] = b.shape_sig["volume"]
    a.shape_sig["area"] = b.shape_sig["area"]
    return b, a


def test_bucket_boundary_fallback_still_pairs():
    from core import geometry as G
    b, a = _straddling_pair(1)
    q = 50 * TOL
    assert G.sig_bucket_key(b.shape_sig, q) != G.sig_bucket_key(a.shape_sig, q)   # really straddles
    c = only(compute_review(snap([b]), snap([a])))
    assert c.rematched and c.summary == "Moved 2.00 m up"


def test_bucket_boundary_fallback_many_identical_pairs_greedily():
    pairs = [_straddling_pair(i, dz=0.1 * i) for i in range(30)]
    r = compute_review(snap([p[0] for p in pairs]), snap([p[1] for p in pairs]))
    assert r.counts == {"added": 0, "removed": 0, "modified": 30}
    assert all(int(c.after_id[-4:], 16) - 1000 == int(c.before_id[-4:], 16) for c in r.changes)


def test_shifted_bucket_keys_always_meet_for_equal_signatures():
    import random
    from core import geometry as G
    rnd = random.Random(3)
    q = 50 * TOL
    for _ in range(3000):
        d1 = [round(rnd.uniform(0, 3), 3) for _ in range(3)]
        d2 = [x + rnd.choice((-1, 0, 1)) * TOL for x in d1]
        s1, s2 = {"counts": {"faces": 6}, "dims": d1}, {"counts": {"faces": 6}, "dims": d2}
        assert G.sig_equal(s1, s2, TOL)
        keys1 = {(m, G.sig_bucket_key(s1, q, mask=m)) for m in G.dims_masks(s1)}
        keys2 = {(m, G.sig_bucket_key(s2, q, mask=m)) for m in G.dims_masks(s2)}
        assert keys1 & keys2


# ------------------------------------------------------------------ steps and ordering

def test_step_assignment_last_step_wins():
    b1 = box(gid(1))
    b2 = box(gid(2), origin=(5, 0, 0))
    cur = [box(gid(1), origin=(0, 1, 0)), box(gid(3), origin=(20, 0, 0), size=(2, 2, 2))]
    steps = [step("s1", [gid(1), gid(3)]), step("s2", [gid(1)]), step("s3", [gid(2)])]
    r = compute_review(snap([b1, b2]), snap(cur), steps)
    by = {(c.type, c.before_id or c.after_id): c.step_id for c in r.changes}
    assert by[("modified", gid(1))] == "s2"
    assert by[("added", gid(3))] == "s1"
    assert by[("removed", gid(2))] == "s3"
    # ordered by step, numbered c1..cn
    assert [c.step_id for c in r.changes] == ["s1", "s2", "s3"]
    assert [c.change_id for c in r.changes] == ["c1", "c2", "c3"]


def test_step_for_rematched_uses_after_then_before():
    b = box(gid(1))
    a = box(gid(2), origin=(3, 0, 0))
    r = compute_review(snap([b]), snap([a]), [step("s1", [gid(1)])])
    assert only(r).step_id == "s1"
    r = compute_review(snap([b]), snap([a]), [step("s1", [gid(1)]), step("s2", [gid(2)])])
    assert only(r).step_id == "s2"


def test_changes_without_step_are_none_and_last():
    b = box(gid(1))
    r = compute_review(snap([b]), snap([box(gid(2), size=(3, 3, 3))]), [{"step_id": "s1", "touched": [gid(2).upper()]}])
    assert [(c.type, c.step_id) for c in r.changes] == [("added", "s1"), ("removed", None)]


def test_determinism_independent_of_insertion_order():
    rnd = random.Random(7)
    base = [box(gid(i), origin=(rnd.uniform(0, 100), rnd.uniform(0, 100), 0)) for i in range(60)]
    cur = [box(gid(1000 + i), origin=(rnd.uniform(0, 100), rnd.uniform(0, 100), 0)) for i in range(50)]
    r1 = compute_review(snap(base), snap(cur))
    rnd.shuffle(base)
    rnd.shuffle(cur)
    r2 = compute_review(snap(base), snap(cur))
    assert r1.to_dict() == r2.to_dict()


def test_tol_argument_overrides_snapshot():
    b = box(gid(1))
    a = box(gid(1), origin=(0.004, 0, 0))
    assert len(compute_review(snap([b]), snap([a])).changes) == 1
    assert compute_review(snap([b]), snap([a]), tol=0.01).changes == []


def test_bad_tolerance_falls_back():
    b = box(gid(1))
    a = box(gid(1), origin=(0.5, 0, 0))
    assert len(compute_review(snap([b], tol=0), snap([a], tol=-1)).changes) == 1


def test_records_without_bbox_or_preview_do_not_crash():
    b = ObjectRecord(id=gid(1), kind="other", geom_hash="h1")
    a = ObjectRecord(id=gid(1), kind="other", geom_hash="h2")
    c = only(compute_review(snap([b]), snap([a])))
    assert c.aspects == ["geometry"]


def test_records_without_hashes_compare_by_bbox():
    b = ObjectRecord(id=gid(1), kind="other", bbox=[[0, 0, 0], [1, 1, 1]])
    a = ObjectRecord(id=gid(1), kind="other", bbox=[[0, 0, 0], [1, 1, 1]])
    assert compute_review(snap([b]), snap([a])).changes == []
    a2 = ObjectRecord(id=gid(1), kind="other", bbox=[[0, 0, 0], [1, 1, 2]])
    assert only(compute_review(snap([b]), snap([a2]))).summary == "Height 1.00 → 2.00 m"


def test_counts_and_unchanged_consistency():
    base = [box(gid(i), origin=(i * 5, 0, 0)) for i in range(10)]
    cur = [r for r in base[:7]] + [box(gid(50), origin=(0, 50, 0), size=(9, 9, 9))]
    cur[0] = restyle(cur[0], layer="Z")
    r = compute_review(snap(base), snap(cur))
    assert r.counts == {"added": 1, "removed": 3, "modified": 1}
    assert r.unchanged == 6
    assert sum(r.counts.values()) == len(r.changes)


# ------------------------------------------------------------------ greedy matcher

def _brute(rem, add):
    return greedy_nearest(rem, add, brute_limit=10 ** 12)


@pytest.mark.parametrize("seed,nr,na,flat", [(1, 300, 300, False), (2, 500, 200, True), (3, 150, 700, False),
                                             (4, 400, 400, True)])
def test_grid_greedy_equals_brute_force(seed, nr, na, flat):
    rnd = random.Random(seed)

    def pt():
        return (rnd.uniform(0, 500), rnd.uniform(0, 300), 0.0 if flat else rnd.uniform(0, 80))
    rem = [("r%05d" % i, pt()) for i in range(nr)]
    add = [("a%05d" % i, pt()) for i in range(na)]
    fast = greedy_nearest(rem, add, brute_limit=0)
    assert sorted(fast) == sorted(_brute(rem, add))
    assert len({i for i, _ in fast}) == len(fast) == min(nr, na)
    assert len({j for _, j in fast}) == len(fast)


def test_grid_greedy_far_apart_clusters_and_duplicates():
    rnd = random.Random(5)
    rem = [("r%04d" % i, (rnd.uniform(0, 10), rnd.uniform(0, 10), 0.0)) for i in range(200)]
    add = [("a%04d" % i, (5000 + rnd.uniform(0, 10), rnd.uniform(0, 10), 0.0)) for i in range(150)]
    add += [("b%04d" % i, (1.0, 1.0, 0.0)) for i in range(100)]   # coincident points
    fast = greedy_nearest(rem, add, brute_limit=0)
    assert sorted(fast) == sorted(_brute(rem, add))
