from __future__ import annotations

import json
import os
import re

import pytest

from ui import report
from ui.demo_fixture import as_core, urban_block_fixture


@pytest.fixture()
def fx():
    return urban_block_fixture()


def _data(html_text):
    m = re.search(r'<script type="application/json" id="review-data">(.*?)</script>', html_text, re.S)
    assert m, "data block missing"
    return json.loads(m.group(1))


def test_export_cdn_structure(tmp_path, fx):
    out = report.export_html(fx["review"], fx["baseline"], fx["current"], str(tmp_path / "r" / "review.html"),
                             decisions=fx["decisions"], generated_at="2026-12-20T14:05:00")
    assert out.endswith("review.html") and os.path.isfile(out)
    t = open(out, encoding="utf-8").read()
    assert t.startswith("<!DOCTYPE html>")
    assert "<title>Redline \u2014 Harlem_Block_v3 \u2014 Dec 20, 2026</title>" in t
    assert '<script type="importmap">' in t and report.THREE_CDN in t
    assert "cdn.jsdelivr.net/npm/three@" in t
    assert 'id="three-src"' not in t
    for needle in ('data-mode="before"', 'data-mode="after"', 'data-mode="diff"', 'id="list"', 'id="tb"',
                   'id="replay"', 'id="filters"'):
        assert needle in t
    assert "__DATA__" not in t and "__TITLE__" not in t and "__THREE__" not in t
    assert len(t) < 400_000


def test_report_data(fx):
    d = report.build_report_data(fx["review"], fx["baseline"], fx["current"], fx["decisions"],
                                 generated_at="2026-12-20T14:05:00")
    assert d["doc"] == "Harlem_Block_v3" and d["docFile"] == "Harlem_Block_v3.3dm"
    assert d["counts"]["total"] == 7 and d["counts"]["pending"] == 4
    assert [g["label"] for g in d["groups"]] == ["Python script", "Delete", "Move", "Scale 1-D", "Change layer"]
    assert [g["n"] for g in d["groups"]] == [1, 2, 3, 4, 5]
    assert [c["id"] for c in d["changes"]] == ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]
    by = {c["id"]: c for c in d["changes"]}
    assert by["c3"]["state"] == "rejected" and by["c3"]["stateLabel"] == "Reverted"
    assert by["c1"]["state"] == "accepted" and by["c2"]["state"] == "pending"
    assert by["c4"]["translation"] == [6.5, 0.0, 0.0]
    assert by["c7"]["layer"] == "Massing / Commercial"
    # object partition: 26 current objects = 20 context + 6 changed-after; 5 changed-before (c3..c7)
    assert len(d["context"]) == 20
    assert len(d["after"]) == 6 and len(d["before"]) == 5
    # meshes are deduplicated: c7 (layer only) before/after share one mesh
    c7 = by["c7"]
    assert d["before"][c7["before"]]["mesh"] == d["after"][c7["after"]]["mesh"]
    for ent in list(d["context"]) + list(d["before"].values()) + list(d["after"].values()):
        assert ent["mesh"] in d["meshes"]
    # coordinates are re-centred
    xs = [v for m in d["meshes"].values() for v in m["v"][0::3]]
    assert abs((min(xs) + max(xs)) / 2.0) < 1.0
    assert d["origin"][2] == 0.0
    assert d["palette"]["added"] == "#22A060"
    json.dumps(d)  # serialisable


def test_works_with_core_dataclasses(tmp_path, fx):
    c = as_core(fx)
    out = report.export_html(c["review"], c["baseline"], c["current"], str(tmp_path / "x.html"))
    d = _data(open(out, encoding="utf-8").read())
    assert d["counts"]["pending"] == 7  # no decisions passed
    assert d["title"].startswith("Redline \u2014 Harlem_Block_v3")


def test_script_injection_is_escaped(tmp_path, fx):
    fx["review"]["changes"][0]["summary"] = "</script><script>alert(1)</script> \u2028"
    fx["current"]["doc_name"] = "<b>evil<i>.3dm"
    out = report.export_html(fx["review"], fx["baseline"], fx["current"], str(tmp_path / "x.html"))
    t = open(out, encoding="utf-8").read()
    assert "</script><script>alert(1)" not in t
    assert "<title>Redline \u2014 &lt;b&gt;evil&lt;i&gt;" in t
    d = _data(t)
    assert d["changes"][0]["title"].startswith("</script>")  # round-trips intact


def test_missing_previews_fall_back_to_bbox(fx):
    for snap in (fx["baseline"], fx["current"]):
        for rec in snap["objects"].values():
            rec["preview"] = None
    d = report.build_report_data(fx["review"], fx["baseline"], fx["current"])
    assert d["meshes"] == {}
    assert all(e["mesh"] is None and e["bbox"] for e in d["context"])


def test_empty_review(tmp_path):
    snap = {"taken_at": "2026-12-20T10:00:00", "doc_name": "", "units": "", "tolerance": 0.001, "objects": {}}
    out = report.export_html({"changes": [], "steps": []}, snap, snap, str(tmp_path / "e.html"))
    d = _data(open(out, encoding="utf-8").read())
    assert d["counts"]["total"] == 0 and d["groups"] == [] and d["doc"] == "Untitled"


def test_inline_three(tmp_path, fx):
    try:
        report._find_three(None)
    except FileNotFoundError:
        pytest.skip("three.js not installed locally (npm install three)")
    out = report.export_html(fx["review"], fx["baseline"], fx["current"], str(tmp_path / "i.html"), inline_three=True)
    t = open(out, encoding="utf-8").read()
    assert 'id="three-src"' in t and 'type="importmap"' not in t
    assert t.count("</script>") == t.count("<script")


def test_inline_three_missing_raises(tmp_path, fx, monkeypatch):
    monkeypatch.setattr(report.os.path, "isfile", lambda p: False)
    with pytest.raises(FileNotFoundError):
        report.export_html(fx["review"], fx["baseline"], fx["current"], str(tmp_path / "i.html"), inline_three=True,
                           three_path="/nope/three.js")


@pytest.mark.skipif(not os.environ.get("AGENT_REVIEW_BROWSER_TESTS"), reason="set AGENT_REVIEW_BROWSER_TESTS=1")
def test_render_in_headless_chromium(tmp_path):
    from ui.tools.render_report import render

    for cdn in (False, True):
        res = render(str(tmp_path / ("cdn" if cdn else "inline")), cdn=cdn, shots=False)
        assert res["errors"] == [], res
        assert not [c for c in res["console"] if c.startswith("error")], res["console"]


@pytest.mark.parametrize("name", ["C:\\Users\\someone\\Desktop\\Harlem_Block_v3.3dm",
                                  "/Users/someone/Projects/Harlem_Block_v3.3dm", "Harlem_Block_v3.3dm"])
def test_local_paths_never_leak(tmp_path, fx, name):
    fx["current"]["doc_name"] = name
    fx["baseline"]["doc_name"] = name
    out = report.export_html(fx["review"], fx["baseline"], fx["current"], str(tmp_path / "p.html"))
    t = open(out, encoding="utf-8").read()
    assert "someone" not in t and "Users" not in t
    d = _data(t)
    assert d["doc"] == "Harlem_Block_v3" and d["docFile"] == "Harlem_Block_v3.3dm"
    assert d["headline"] == "Harlem_Block_v3"


def test_custom_title_drives_headline(fx):
    d = report.build_report_data(fx["review"], fx["baseline"], fx["current"], title="Tower study, option B")
    assert d["title"] == d["headline"] == "Tower study, option B"
