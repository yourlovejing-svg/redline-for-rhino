from __future__ import annotations

import copy

import pytest

from ui import viewmodel as vm
from ui.demo_fixture import urban_block_fixture


@pytest.fixture()
def fx():
    return urban_block_fixture()


def _change(cid, ctype="added", step=None, summary="", after="a", before=None, bb_b=None, bb_a=None, aspects=None,
            translation=None):
    return {"change_id": cid, "type": ctype, "step_id": step, "summary": summary, "after_id": after,
            "before_id": before, "bbox_before": bb_b, "bbox_after": bb_a, "aspects": aspects or [],
            "rematched": False, "translation": translation}


def _review(changes, steps=()):
    return {"changes": list(changes), "steps": list(steps), "counts": {}, "unchanged": 0, "id_remaps": []}


# ---------------------------------------------------------------- labels / formatting

@pytest.mark.parametrize("raw,expected", [
    ("_Move", "Move"),
    ("RunPythonScript", "Python script"),
    ("_-RunPythonScript", "Python script"),
    ("BooleanUnion", "Boolean union"),
    ("ExtrudeCrv", "Extrude curve"),
    ("SomeNewCommand", "Some new command"),
    ("MakeHTMLReport", "Make HTML report"),
    ("mcp:create_box", "MCP \u00b7 create box"),
    ("", "Agent step"),
    (None, "Agent step"),
])
def test_pretty_step_label(raw, expected):
    assert vm.pretty_step_label(raw) == expected


def test_time_formatting():
    assert vm.format_clock("2026-12-20T14:02:03") == "14:02:03"
    assert vm.format_clock("2026-12-20T14:02:03.123456+00:00") == "14:02:03"
    assert vm.format_clock("2026-12-20T14:02:03Z") == "14:02:03"
    assert vm.format_clock("garbage") == ""
    assert vm.format_clock(None) == ""
    assert vm.format_date("2026-12-20T14:02:03") == "Dec 20, 2026"
    assert vm.format_duration("2026-12-20T14:02:03", "2026-12-20T14:02:05") == "2 s"
    assert vm.format_duration("2026-12-20T14:02:03", "2026-12-20T14:04:05") == "2 min 02 s"
    assert vm.format_duration("2026-12-20T14:02:03", "2026-12-20T14:02:03") == "<1 s"
    assert vm.format_duration("2026-12-20T14:02:03", "2026-12-20T14:02:01") == ""
    assert vm.format_duration(None, "2026-12-20T14:02:01") == ""


def test_pluralize_and_headers():
    c = vm.Counts()
    assert vm.header_title(c) == "No changes"
    assert vm.legend_title(c) == "Redline \u00b7 no changes"
    assert vm.progress_text(c) == ""
    c.total, c.added, c.pending = 1, 1, 1
    assert vm.header_title(c) == "1 change"
    assert vm.header_subtitle(c) == "1 added"
    assert vm.legend_title(c) == "Redline \u00b7 1 change \u00b7 1 pending"
    c.pending, c.accepted = 0, 1
    assert vm.progress_text(c) == "All 1 reviewed"
    assert vm.legend_title(c).endswith("all reviewed")


def test_object_label_and_layer():
    assert vm.object_label({"name": "Tower", "kind": "brep", "id": "x"}) == "Tower"
    assert vm.object_label({"name": "", "kind": "brep", "id": "3f2a9c1e-aaaa"}) == "Brep 3f2a9c1e"
    assert vm.object_label({"name": " ", "kind": "weird", "id": "12345678"}) == "Weird 12345678"
    assert vm.object_label(None, "abcdef0123") == "Object abcdef01"
    assert vm.object_label(None) == "Object"
    assert vm.layer_leaf("A::B::C") == "C"
    assert vm.layer_leaf(None) == ""


def test_hex_and_palette():
    assert vm.hex_color((34, 160, 96)) == "#22A060"
    for t in vm.CHANGE_TYPES:
        assert len(vm.type_color(t)) == 3
    assert vm.type_color("nope") == vm.PALETTE["muted"]


# ---------------------------------------------------------------- build_view

def test_build_view_fixture(fx):
    v = vm.build_view(fx["review"], fx["decisions"], baseline=fx["baseline"], current=fx["current"])
    c = v.counts
    assert (c.total, c.added, c.removed, c.modified) == (7, 2, 1, 4)
    assert (c.pending, c.accepted, c.rejected) == (4, 2, 1)
    assert [g.step_id for g in v.groups] == ["s1", "s2", "s3", "s4", "s5"]
    assert [g.label for g in v.groups] == ["Python script", "Delete", "Move", "Scale 1-D", "Change layer"]
    assert v.groups[0].header == "Step 1 \u00b7 Python script"
    assert v.groups[0].meta == "14:02:03 \u00b7 2 changes \u00b7 1 pending"
    assert v.groups[1].meta == "14:02:41 \u00b7 1 change \u00b7 reviewed"
    assert v.groups[0].duration == "2 s"
    assert [r.change_id for r in v.rows] == ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]
    r3 = v.row("c3")
    assert r3.type == "removed" and r3.state == "rejected" and r3.state_label == "Reverted"
    assert r3.subtitle.startswith("Block C4 \u00b7 Massing \u203a ")
    r7 = v.row("c7")
    assert r7.subtitle.endswith("\u00b7 layer")
    assert r7.object_label == "Block E2"
    assert v.row("c4").translation == [6.5, 0.0, 0.0]
    assert v.title == "7 changes"
    assert v.subtitle == "2 added \u00b7 1 removed \u00b7 4 modified"
    assert not v.all_decided and not v.is_empty
    assert v.row("nope") is None
    assert v.filter_counts() == {"all": 7, "pending": 4, "added": 2, "removed": 1, "modified": 4, "issues": 0}


@pytest.mark.parametrize("flt,ids", [
    ("all", ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]),
    ("pending", ["c2", "c5", "c6", "c7"]),
    ("added", ["c1", "c2"]),
    ("removed", ["c3"]),
    ("modified", ["c4", "c5", "c6", "c7"]),
    ("decided", ["c1", "c3", "c4"]),
])
def test_filters(fx, flt, ids):
    v = vm.build_view(fx["review"], fx["decisions"], filter_name=flt)
    assert [r.change_id for r in v.rows] == ids
    # counts are always unfiltered
    assert v.counts.total == 7
    # groups that end up empty are omitted, but group totals are unfiltered
    for g in v.groups:
        assert g.rows
        assert g.total >= len(g.rows)


def test_filter_empty_message(fx):
    dec = {c["change_id"]: "accept" for c in fx["review"]["changes"]}
    v = vm.build_view(fx["review"], dec, filter_name="pending")
    assert v.rows == []
    assert v.empty_message == "Nothing matches \u201cPending\u201d."
    assert v.all_decided
    assert vm.build_view(_review([]), {}).empty_message == "No changes since the checkpoint."
    assert vm.build_view(fx["review"], {}).empty_message == ""


def test_unknown_filter_raises(fx):
    with pytest.raises(ValueError):
        vm.build_view(fx["review"], {}, filter_name="bogus")
    with pytest.raises(ValueError):
        vm.passes_filter(vm.ChangeRow(state="pending", type="added"), "bogus")


def test_ordering_natural_and_chronological():
    steps = [
        {"step_id": "s10", "label": "B", "started_at": "2026-01-01T10:00:05", "ended_at": None, "touched": []},
        {"step_id": "s2", "label": "A", "started_at": "2026-01-01T10:00:01", "ended_at": None, "touched": []},
        {"step_id": "s3", "label": "Empty", "started_at": "2026-01-01T10:00:03", "ended_at": None, "touched": []},
    ]
    chs = [_change("c10", step="s2"), _change("c2", step="s2"), _change("c1", step="s10"),
           _change("c5", step=None), _change("c6", step="ghost-step")]
    v = vm.build_view(_review(chs, steps), {})
    assert [g.step_id for g in v.groups] == ["s2", "s10", vm.NO_STEP_ID]
    assert [r.change_id for r in v.groups[0].rows] == ["c2", "c10"]
    # step numbering is chronological among all steps (incl. empty ones)
    assert v.groups[0].index == 1 and v.groups[1].index == 3
    assert v.groups[2].header == vm.NO_STEP_LABEL
    assert [r.change_id for r in v.groups[2].rows] == ["c5", "c6"]
    assert [r.index for r in v.rows] == list(range(5))


def test_dataclass_like_objects_work():
    class Obj(object):
        def __init__(self, **kw):
            self.__dict__.update(kw)

    ch = Obj(**_change("c1", "removed", step="s1", before="b1", after=None, bb_b=[[0, 0, 0], [1, 1, 1]]))
    st = Obj(step_id="s1", label="_Delete", started_at="2026-01-01T10:00:00", ended_at=None, touched=["b1"])
    rec = Obj(id="b1", name="", kind="mesh", layer="L::M")
    base = Obj(objects={"b1": rec})
    rv = Obj(changes=[ch], steps=[st])
    v = vm.build_view(rv, {"c1": "accept"}, baseline=base)
    r = v.rows[0]
    assert r.title == "Deleted mesh from M"  # default summary when core gives none
    assert r.state == "accepted"
    assert r.bbox == [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]


def test_default_titles():
    rv = _review([_change("c1", "added", after="x"), _change("c2", "modified", before="y", after="y")])
    cur = {"objects": {"x": {"id": "x", "kind": "curve", "layer": "Roads", "name": ""},
                       "y": {"id": "y", "kind": "brep", "layer": "", "name": "Y"}}}
    v = vm.build_view(rv, {}, current=cur)
    assert v.row("c1").title == "New curve on Roads"
    assert v.row("c2").title == "Changed brep"


def test_focus_flag_and_session_builder(fx):
    class Session(object):
        pass

    s = Session()
    s.review = fx["review"]
    s.decisions = {"c2": "reject"}
    s.baseline = fx["baseline"]
    v = vm.build_view_for_session(s, focus_id="c2", current=fx["current"])
    assert v.row("c2").is_focus and not v.row("c1").is_focus
    assert v.row("c2").state == "rejected"
    s.review = None
    assert vm.build_view_for_session(s).is_empty


def test_bbox_helpers():
    assert vm.bbox_union(None, [[0, 0, 0], [1, 1, 1]], [[-1, 2, 0], [0, 3, 5]]) == [[-1, 0, 0], [1, 3, 5]]
    assert vm.bbox_union(None, []) is None
    assert vm.bbox_union([["x", 0, 0], [1, 1, 1]]) is None
    p = vm.bbox_pad([[0, 0, 0], [10, 2, 2]], 0.1)
    assert p == [[-1, -1, -1], [11, 3, 3]]
    assert vm.bbox_pad([[0, 0, 0], [0, 0, 0]], 0.1, minimum=2.0) == [[-2, -2, -2], [2, 2, 2]]
    assert vm.bbox_pad(None) is None
    assert vm.bbox_center([[0, 0, 0], [2, 4, 6]]) == [1, 2, 3]
    assert vm.bbox_center(None) is None


# ---------------------------------------------------------------- navigation / decisions

def test_step_to_pending_wraps(fx):
    v = vm.build_view(fx["review"], fx["decisions"])  # pending: c2 c5 c6 c7
    assert vm.step_to(v, None, +1) == "c2"
    assert vm.step_to(v, None, -1) == "c7"
    assert vm.step_to(v, "c2", +1) == "c5"
    assert vm.step_to(v, "c7", +1) == "c2"  # wraps
    assert vm.step_to(v, "c2", -1) == "c7"
    assert vm.step_to(v, "c3", +1) == "c5"  # from a decided row
    assert vm.step_to(v, "c3", -1) == "c2"
    assert vm.step_to(v, "c1", +1, pending_only=False) == "c2"
    assert vm.step_to(v, "c7", +1, pending_only=False) == "c1"


def test_step_to_single_and_none(fx):
    only = {c["change_id"]: "accept" for c in fx["review"]["changes"]}
    del only["c6"]
    v = vm.build_view(fx["review"], only)
    assert vm.step_to(v, "c6", +1) == "c6"
    assert vm.next_after_decision(v, "c6") is None
    all_done = {c["change_id"]: "accept" for c in fx["review"]["changes"]}
    v2 = vm.build_view(fx["review"], all_done)
    assert vm.step_to(v2, "c1", +1) is None
    assert vm.step_to(vm.build_view(_review([]), {}), None, 1) is None


def test_step_to_respects_filter(fx):
    v = vm.build_view(fx["review"], {}, filter_name="added")
    assert vm.step_to(v, "c2", +1) == "c1"
    assert vm.step_to(v, "c6", +1) == "c1"  # not visible -> start


def test_next_after_decision(fx):
    v = vm.build_view(fx["review"], fx["decisions"])
    assert vm.next_after_decision(v, "c2") == "c5"
    assert vm.next_after_decision(v, "c7") == "c2"


def test_toggle_and_keys():
    assert vm.toggle_decision(None, "accept") == "accept"
    assert vm.toggle_decision("accept", "accept") is None
    assert vm.toggle_decision("reject", "accept") == "accept"
    with pytest.raises(ValueError):
        vm.toggle_decision(None, "maybe")
    assert vm.key_action("A") == "accept"
    assert vm.key_action("r") == "reject"
    assert vm.key_action("J") == "next"
    assert vm.key_action("k") == "prev"
    assert vm.key_action("Escape") == "clear_focus"
    assert vm.key_action("q") is None
    assert vm.key_action("") is None


def test_decision_state():
    assert vm.decision_state(None, "c1") == "pending"
    assert vm.decision_state({"c1": "accept"}, "c1") == "accepted"
    assert vm.decision_state({"c1": "reject"}, "c1") == "rejected"
    assert vm.decision_state({"c1": None}, "c1") == "pending"


# ---------------------------------------------------------------- draw styles

def test_draw_styles_pending():
    a = vm.draw_style("added")
    assert a.visible and a.new_wire[:3] == vm.PALETTE["added"] and a.new_wire[3] == 255
    assert a.new_fill[3] < 128 and a.ghost_wire is None
    r = vm.draw_style("removed")
    assert r.ghost_wire[:3] == vm.PALETTE["removed"] and r.ghost_fill is not None and r.new_wire is None
    m = vm.draw_style("modified", has_translation=True)
    assert m.new_wire[:3] == vm.PALETTE["modified"]
    assert m.ghost_wire[:3] == vm.PALETTE["removed"] and m.ghost_wire[3] < 128  # faint old ghost
    assert m.show_arrow
    assert not vm.draw_style("modified").show_arrow


def test_draw_styles_focus_dims_others():
    f = vm.draw_style("added", focus="focused")
    o = vm.draw_style("added", focus="other")
    n = vm.draw_style("added", focus="none")
    assert f.new_thickness > n.new_thickness > o.new_thickness
    assert o.new_wire[3] < n.new_wire[3]
    assert o.new_fill[3] < n.new_fill[3] < f.new_fill[3]
    assert f.show_callout and f.show_box and not n.show_callout
    assert not vm.draw_style("modified", focus="other", has_translation=True).show_arrow


def test_draw_styles_decided():
    assert not vm.draw_style("added", "rejected").visible
    assert not vm.draw_style("removed", "accepted").visible
    acc = vm.draw_style("modified", "accepted")
    assert acc.visible and acc.new_wire[3] < 64 and acc.new_fill is None and acc.ghost_wire is None
    accf = vm.draw_style("added", "accepted", focus="focused")
    assert accf.new_wire[3] > acc.new_wire[3] and accf.show_box
    for st in (vm.draw_style(t, s, f) for t in vm.CHANGE_TYPES for s in ("pending", "accepted", "rejected")
               for f in ("none", "focused", "other")):
        for c in (st.new_wire, st.new_fill, st.ghost_wire, st.ghost_fill):
            if c is not None:
                assert len(c) == 4 and all(0 <= x <= 255 for x in c)
        assert isinstance(st.to_dict(), dict)


def test_focus_relation():
    assert vm.focus_relation("c1", None) == "none"
    assert vm.focus_relation("c1", "c1") == "focused"
    assert vm.focus_relation("c1", "c2") == "other"


def test_conduit_draw_order(fx):
    v = vm.build_view(fx["review"], fx["decisions"], focus_id="c1")
    order = [r.change_id for r in vm.iter_rows_for_conduit(v)]
    assert order[-1] == "c1"  # focused on top even though accepted
    assert order[:2] == ["c3", "c4"]  # decided first


def test_legend_items(fx):
    v = vm.build_view(fx["review"], fx["decisions"])
    items = vm.legend_items(v.counts)
    assert [i[0] for i in items] == ["Added", "Removed", "Modified"]
    assert [i[2] for i in items] == [2, 1, 4]
    c = vm.Counts()
    c.added = 1
    assert [i[0] for i in vm.legend_items(c)] == ["Added"]


def test_to_dict_roundtrip(fx):
    v = vm.build_view(fx["review"], fx["decisions"])
    d = v.groups[0].to_dict()
    assert d["header"] == "Step 1 \u00b7 Python script" and len(d["rows"]) == 2
    assert d["rows"][0]["change_id"] == "c1"
    assert v.counts.to_dict()["total"] == 7


# ---------------------------------------------------------------- mesh helpers

def _box(x=0.0, y=0.0, z=0.0, s=1.0, shared=True):
    from ui.demo_fixture import extrude_mesh, rect
    m = extrude_mesh(rect(x, y, s, s), z, z + s)
    if shared:
        return m
    return m


def test_feature_edges_box_is_12_edges():
    edges = vm.feature_edges(_box())
    assert len(edges) == 12
    lengths = sorted(round(sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5, 6) for a, b in edges)
    assert lengths == [1.0] * 12


def test_feature_edges_lshape_and_open():
    from ui.demo_fixture import extrude_mesh, l_shape
    m = extrude_mesh(l_shape(0, 0, 10, 10, 4, 4), 0, 3)
    assert len(vm.feature_edges(m)) == 18  # 6 bottom + 6 top + 6 vertical
    # a single open quad (2 tris): 4 boundary edges, no diagonal
    quad = {"v": [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0], "f": [0, 1, 2, 0, 2, 3]}
    assert len(vm.feature_edges(quad)) == 4


def test_preview_arrays_sanitizes():
    v, f = vm.preview_arrays({"v": [0, 0, 0, 1, 0, 0, 0, 1, 0, 9], "f": [0, 1, 2, 0, 1, 7, 1]})
    assert len(v) == 9 and f == [0, 1, 2]
    assert vm.preview_arrays(None) == ([], [])
    assert vm.feature_edges(None) == []
    assert vm.feature_edges({"v": [0, 0, 0, 0, 0, 0, 0, 0, 0], "f": [0, 1, 2]}) == []  # degenerate
    assert vm.preview_bbox({"v": [0, 1, 2, 3, -1, 5], "f": []}) == [[0, -1, 2], [3, 1, 5]]
    assert vm.preview_bbox(None) is None


def test_fixture_is_consistent(fx):
    base, cur, rv = fx["baseline"], fx["current"], fx["review"]
    assert len(base["objects"]) == 25
    for ch in rv["changes"]:
        if ch["before_id"]:
            assert ch["before_id"] in base["objects"]
        if ch["after_id"]:
            assert ch["after_id"] in cur["objects"]
        assert ch["step_id"] in {s["step_id"] for s in rv["steps"]}
    assert len(cur["objects"]) == 26
    # deterministic
    assert copy.deepcopy(urban_block_fixture())["review"] == rv
