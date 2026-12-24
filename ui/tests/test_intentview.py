"""Design-intent view logic: rows, Issues filter, intent box, viewport markers, process book."""
import pytest

from core import compute_review
from scenarios import district as D
from ui import intentview as iv
from ui import viewmodel as vm
from urban import Preset, compute_intent_review


@pytest.fixture(scope="module")
def run():
    specs = D.baseline()
    steps = D.session()
    after = D.apply_session(specs, steps)
    b, a = D.snapshot(specs), D.snapshot(after)
    review = compute_review(b, a, D.steps_for(specs, steps))
    return review, b, a, compute_intent_review(review, b, a, Preset.load())


def test_rows_carry_meaning_badge_and_stage(run):
    review, b, a, intent = run
    v = vm.build_view(review, {}, baseline=b, current=a, intent=intent)
    gf = [r for r in v.all_rows if r.meaning.startswith("GF-3")][0]
    assert gf.title == "GF-3 area 1.61 ha → 0.83 ha (-49%); GF-3 narrowest width 35.0 m → 18.0 m"
    assert gf.subtitle.startswith("Open space · X extent 35.0 → 18.0 m")
    assert gf.badge.startswith("✕ Green finger GF-3 narrows to 18.0 m") and gf.severity == "error"
    off = [r for r in v.all_rows if r.meaning.startswith("P-E2-3-2")][0]
    assert off.severity == "" and off.badge == "↓ 1 building broken"
    assert v.filter_counts()["issues"] == 7
    issues = vm.build_view(review, {}, "issues", baseline=b, current=a, intent=intent)
    assert len(issues.rows) == 7


def test_rows_without_intent_are_unchanged(run):
    review, b, a, _ = run
    v = vm.build_view(review, {}, baseline=b, current=a)
    assert all(r.badge == "" and r.severity == "" for r in v.all_rows)
    assert v.filter_counts()["issues"] == 0


def test_intent_box_and_resolution_by_rejects(run):
    review, b, a, intent = run
    box = iv.intent_box(intent)
    assert box.severity == "error" and box.headline.startswith("5 design rules broken")
    assert [l.rule_id for l in box.lines][:5] == ["R01", "R03", "R04", "R05", "R11"]
    assert box.more == len([d for d in intent.rule_deltas if d.kind == "newly_failing"]) - iv.MAX_RULE_LINES
    assert ("Open space", "needs attention") in box.stages
    dec = {c: "reject" for c in ("c2", "c3")}
    box2 = iv.intent_box(intent, dec)
    r03 = [l for l in box2.lines if l.rule_id == "R03"][0]
    assert r03.severity == "ok" and r03.text.startswith("Resolved by your rejects")


def test_markers_focus_and_overview(run):
    _, _, _, intent = run
    all_m = iv.markers(intent)
    assert any(m.kind == "break" and m.text == "✕ R01" for m in all_m)
    assert all(m.severity == "error" for m in all_m if m.kind == "break")
    assert sum(1 for m in all_m if m.kind == "impact") == 25
    c4 = iv.markers(intent, "c4")
    assert sum(1 for m in c4 if m.kind == "impact") > 25          # broken + re-check outlines of the street move
    assert iv.markers(intent, None, {c: "reject" for c in intent.notes}) == []


def test_intent_box_absent_for_classic_models():
    assert iv.intent_box(None) is None
    assert iv.intent_box({"elements_before": 0, "elements_after": 0}) is None


def test_process_book_renders(run, tmp_path):
    from ui.processbook import write_process_book
    review, b, a, intent = run
    p = write_process_book(review, b, a, intent, str(tmp_path / "book.html"), decisions={"c1": "reject"},
                           generated_at="test")
    html = open(p, encoding="utf-8").read()
    assert html.count('<article class="change') == 7
    assert "Newly failing" in html and "R01" in html and 'id="plan-before"' in html
    assert '<span class="verdict rejected">Rejected</span>' in html
    assert "/home/" not in html and "/tmp" not in html   # no local paths leak into a shareable file


def test_pretty_labels_unwrap_paste_and_scripts():
    assert vm.pretty_step_label("Paste (_Move, _Delete)") == "Move, Delete"
    assert vm.pretty_step_label("ScriptEditor (Move)") == "Move"
    assert vm.pretty_step_label("Paste") == "Paste"


def test_intent_box_after_decisions(run):
    _, _, _, intent = run
    dec = {"c1": "reject", "c2": "reject", "c3": "reject", "c4": "reject",
           "c5": "accept", "c6": "accept", "c7": "accept"}
    box = iv.intent_box(intent, dec)
    assert box.headline == "After your decisions: 1 warning, 8 resolved by your rejects"
    assert box.lines[0].rule_id == "R09" and box.severity == "warning"
    assert all("ST-C2" not in t and "GF-3" not in t for t in box.impacts)


def test_process_book_review_rounds_and_pass_headline():
    from ui.processbook import _is_passing, _rounds
    led = {"reviews": [
        {"at": "2026-12-20T23:09:03", "headline": "4 design rules broken", "failing": ["B01", "B02", "B03", "B04"],
         "metrics": {"gfa_m2": 1045525.0, "residential_gfa_m2": 756960.0, "gross_far": 2.37, "max_height_m": 61.6}},
        {"at": "2026-12-20T23:20:56", "headline": "All 16 design rules pass", "failing": [],
         "metrics": {"gfa_m2": 949996.0, "residential_gfa_m2": 661432.0, "gross_far": 2.15, "max_height_m": 64.8}},
    ]}
    html_ = _rounds(led)
    assert "Review rounds" in html_ and "B01, B02, B03, B04" in html_ and "All 16 design rules pass" in html_
    assert _rounds({"reviews": led["reviews"][:1]}) == ""
    assert _is_passing("All 16 design rules pass") and _is_passing("After your decisions: no design rule broken")
    assert not _is_passing("4 design rules broken")
