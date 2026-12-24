"""Intent review on scenario s4 (Manila-region district + a yield-maximising agent)."""
import json

import pytest

from core import ReviewSession, compute_review
from scenarios import district as D
from urban import Ledger, Preset, agent_feedback, compute_intent_review, feedback_text


@pytest.fixture(scope="module")
def run():
    specs = D.baseline()
    steps = D.session()
    after = D.apply_session(specs, steps)
    b, a = D.snapshot(specs), D.snapshot(after)
    review = compute_review(b, a, D.steps_for(specs, steps))
    return review, b, a, compute_intent_review(review, b, a, Preset.load())


def _by_uid(review, intent, uid):
    for c in review.changes:
        n = intent.notes.get(c.change_id)
        if n is not None and n.uid == uid:
            return c, n
    raise KeyError(uid)


def test_geometric_review_is_seven_changes(run):
    review, *_ = run
    assert review.counts == {"added": 2, "removed": 0, "modified": 5}


def test_each_change_gets_meaning_and_its_own_consequences(run):
    review, b, a, intent = run
    _, gf = _by_uid(review, intent, "GF-3")
    assert gf.stage == "S5_open_space"
    assert "GF-3 narrowest width 35.0 m → 18.0 m" in gf.sentences
    assert [x["rule_id"] for x in gf.breaks] == ["R01", "R10"] and gf.severity == "error"
    _, st = _by_uid(review, intent, "ST-C2")
    assert st.sentences == ["ST-C2 moved 12.0 m north"]
    assert {x["rule_id"] for x in st.breaks} == {"R05"}
    assert st.downstream_text.startswith("24 parcels broken")
    _, tw = _by_uid(review, intent, "BLD-RIVER-1")
    assert {x["rule_id"] for x in tw.breaks} >= {"R03", "R04", "R11", "R13"}
    _, rz = _by_uid(review, intent, "P-E2-2-1")
    assert rz.stage == "S8_landuse" and rz.sentences == ["P-E2-2-1 land use light industrial → industrial"]
    assert [x["rule_id"] for x in rz.breaks] == ["R09", "R09"] and rz.severity == "warning"
    _, off = _by_uid(review, intent, "P-E2-3-2")
    assert off.breaks == [] and off.downstream_text == "1 building broken"


def test_rule_deltas_and_headline(run):
    _, _, _, intent = run
    nf = {d.rule_id for d in intent.rule_deltas if d.kind == "newly_failing"}
    assert nf == {"R01", "R03", "R04", "R05", "R09", "R10", "R11", "R13", "R14"}
    assert intent.headline().startswith("5 design rules broken, 4 warnings, 25 downstream elements broken")
    assert set(intent.blocking_change_ids()) == {"c1", "c2", "c3", "c4"}


def test_downstream_impact_reasons(run):
    _, _, _, intent = run
    inv = [i for i in intent.impacts if i.status == "invalid"]
    through = [i for i in inv if i.reason == "street ST-C2 now runs through it"]
    lost = [i for i in inv if i.reason == "it lost its street frontage"]
    assert len(through) == 16 and len(lost) == 8
    office = [i for i in inv if i.role == "building"]
    assert len(office) == 1 and office[0].reason == "a office does not fit industrial land use"
    assert all(i.change_ids for i in intent.impacts)


def test_metrics_and_stage_rows(run):
    _, _, _, intent = run
    keys = {m["key"] for m in intent.metric_changes}
    assert {"open_space_share", "gfa_m2", "dwellings"} <= keys
    rows = {r["id"]: r for r in intent.stages}
    assert rows["S5_open_space"]["status"] == "needs attention"
    assert rows["S7_parcels"]["invalid"] == 24
    assert rows["S0_base"]["status"] == "unchanged"


def test_rejecting_the_bad_changes_clears_the_failures(run):
    review, b, a, _ = run
    s = ReviewSession()
    s.checkpoint(b)
    s.refresh(a)
    bad = {"c1", "c2", "c3", "c4", "c5", "c6"}
    for c in review.changes:
        s.decide(c.change_id, "reject" if c.change_id in bad else "accept")
    # emulate the executor: build the document state after reverting the rejected changes
    from core import advance_baseline
    after_reject = advance_baseline(b, a, review, s.decisions)
    r2 = compute_review(b, after_reject)
    i2 = compute_intent_review(r2, b, after_reject, Preset.load())
    assert [d.rule_id for d in i2.rule_deltas if d.kind == "newly_failing"] == []
    assert [i.reason for i in i2.impacts if i.status == "invalid"] == ["a office does not fit industrial land use"]


def test_ledger_and_agent_feedback(tmp_path, run):
    review, b, a, intent = run
    path = str(tmp_path / "district.udx.json")
    led = Ledger.open(path)
    led.record_review(intent, "after agent run 1")
    led.record_decisions(review, intent, {"c1": "reject", "c4": "reject", "c7": "accept"},
                         {"c1": "GF-3 is the main path to the river; keep 35 m."})
    led.approve_stage("S5_open_space", intent, note="fingers fixed at 35 m")
    led.save()
    data = json.load(open(path, encoding="utf-8"))
    assert [d["decision"] for d in data["decisions"]] == ["reject", "reject", "accept"]
    assert data["stages"]["S5_open_space"]["status"] == "approved"
    led2 = Ledger.open(path)
    led2.mark_stale(["S5_open_space"], "GF-3 edited again")
    assert led2.stage_status("S5_open_space") == "stale"
    fb = agent_feedback(intent, led2)
    text = feedback_text(fb)
    assert "GF-3 is the main path to the river" in text
    assert "R05 Every parcel fronts a street [error]" in text
    assert "Regenerate these downstream elements" in text and "street ST-C2 now runs through it" in text
    json.dumps(intent.to_dict())     # fully serialisable


def test_intent_on_unannotated_model_is_quiet():
    """The classic block scenario has no ud.* data: the intent layer must stay silent, not invent findings."""
    import os
    from e2e.snapshot3dm import snapshot_3dm
    here = os.path.join(os.path.dirname(__file__), "..", "..", "scenarios", "s1_tower_proposal")
    b = snapshot_3dm(os.path.join(here, "before.3dm"))
    a = snapshot_3dm(os.path.join(here, "after.3dm"))
    review = compute_review(b, a)
    intent = compute_intent_review(review, b, a, Preset.load())
    assert intent.elements_before == 0 and intent.notes == {} and intent.impacts == []
    assert intent.headline() == "No design rules affected"
