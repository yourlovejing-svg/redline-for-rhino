"""End-to-end through the real plug-in code on fakerhino.

  scenario before.3dm --(e2e/load3dm.py)--> fake RhinoDoc
  RedlineStart (rhino/commands_impl)  -> checkpoint + recorder subscribed to doc/command events
  the GENERATED live script scenarios/<s>/simulate_agent_in_rhino.py performs the agent session, one simulated
     Rhino command per session step (GrasshopperBake = no command: event-only step, like a real GH bake)
  Redline (with UI: ui/panel + ui/conduit on fake Eto/DisplayConduit) -> core diff
  compare with the hand-written expected.json (counts, aspects, translation, steps + labels, id remaps, noise)
  decisions through ReviewController.decide (what the panel buttons call) -> executor
  assert: rejected changes reverted with ORIGINAL ids, accepted kept, one undo record per reject, recorder
  suspended while applying, Undo of a reject brings the change back, AcceptAll + refresh -> empty review,
  RedlineExport writes a self-contained report without local paths, RedlineStop unsubscribes cleanly.
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys

import pytest

from e2e.expect import SCEN, check_review, load_expected  # noqa: E402


def _rhino3dm9():
    try:
        import rhino3dm
        return int(rhino3dm.__version__.split(".")[0]) >= 9
    except Exception:
        return False


HAVE_R3DM9 = _rhino3dm9()

COMMAND_LABELS = {"_Move": "Move", "_Rotate": "Rotate", "_Delete": "Delete", "RunPythonScript": "RunPythonScript"}


class Clock(object):
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def tick(self, s=10.0):
        self.t += s


@pytest.fixture()
def fr():
    fakerhino = pytest.importorskip("fakerhino")
    was = fakerhino.is_installed()
    fakerhino.install()
    fakerhino.reset()
    try:  # the UI's shim for fake-Eto gaps requested from it (no-op once fakerhino has them)
        from ui.tests.test_fakerhino_integration import _patch_missing
        _patch_missing(fakerhino)
    except ImportError:
        pass
    yield fakerhino
    fakerhino.reset()
    if not was:
        fakerhino.uninstall()


def _load_sim(name):
    path = os.path.join(SCEN, name, "simulate_agent_in_rhino.py")
    spec = importlib.util.spec_from_file_location("sim_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.USE_RHINO_COMMANDS = False
    return mod


class Harness(object):
    """Drive one scenario through the plug-in."""

    def __init__(self, fr, name):
        import Rhino
        import System
        from rhino import commands_impl, controller
        self.fr, self.name = fr, name
        self.Rhino = Rhino
        self.ci, self.controller = commands_impl, controller
        self.doc = fr.new_doc(name + ".3dm")
        if HAVE_R3DM9:   # the exact file one opens in Rhino
            from e2e.load3dm import load_3dm
            load_3dm(os.path.join(SCEN, name, "before.3dm"), Rhino, System, self.doc)
        else:            # same objects/GUIDs built from scenarios/spec.py (e.g. CPython 3.9 without rhino3dm 9)
            from e2e.loadspec import load_spec
            load_spec(name, Rhino, System, self.doc)
        self.expected = load_expected(name)
        self.sim = _load_sim(name)
        self.clock = Clock()

    def cmd(self, english, fn):
        """Run fn as Rhino command `english` (our commands run inside ScriptEditor in real Rhino)."""
        self.clock.tick(0.1)
        return self.fr.run_command(self.doc, english, fn)

    def output(self):
        return "\n".join(self.Rhino.RhinoApp.OUTPUT[-15:])

    @property
    def ctl(self):
        return self.controller.get_controller(self.doc)

    def start(self):
        res = self.cmd("ScriptEditor", self.ci.agent_review_start)
        assert str(res).endswith("Success"), (res, self.output())
        self.ctl.recorder.clock = self.clock
        return res

    def run_agent(self):
        agent = self.sim.Agent(self.doc)
        agent.check_baseline()
        for i, step in enumerate(self.sim.SESSION):
            self.clock.tick(10.0)   # agent "thinks" between steps (> recorder idle gap)
            english = COMMAND_LABELS.get(step["label"])
            if english:
                self.cmd(english, lambda i=i, step=step: agent.run_step(i, step))
            else:
                agent.run_step(i, step)
        self.clock.tick(10.0)
        self.agent = agent
        return agent

    def ids(self):
        ids_b = dict(self.sim.BASELINE_IDS)
        ids_a = dict(ids_b)
        ids_a.update((k, str(v).lower()) for k, v in self.agent.ids.items())
        return ids_b, ids_a

    def review(self, use_ui=True):
        res = self.cmd("ScriptEditor", lambda: self.ci.agent_review(use_ui=use_ui))
        assert str(res).endswith("Success"), (res, self.output())
        return self.ctl.session.review


def _expected_labels(session):
    out = []
    for st in session:
        english = COMMAND_LABELS.get(st["label"])
        out.append(english if english else "Agent/script activity")
    return out


@pytest.mark.parametrize("name", ["s1_tower_proposal", "s2_grasshopper_rebake", "s3_noise_only"])
def test_review_matches_expected(fr, name):
    h = Harness(fr, name)
    h.start()
    assert len(h.ctl.session.baseline.objects) == h.expected["baseline_object_count"]
    h.run_agent()
    rv = h.review()
    ids_b, ids_a = h.ids()
    steps = h.ctl.session.steps
    errors, soft, _ = check_review(rv, h.expected, ids_b, ids_a, steps=steps,
                                   before=h.ctl.session.baseline, after=h.ctl.session.current)
    assert not errors, "\n".join(errors)
    assert not soft, soft
    # one recorder step per session step, labelled by the command (or event-only for the GH bake)
    labels = [s.label for s in steps]
    assert labels == _expected_labels(h.sim.SESSION), labels
    assert not h.ctl.recorder.errors, h.ctl.recorder.errors
    assert not fr.HANDLER_ERRORS, fr.HANDLER_ERRORS


def test_s1_full_flow_decisions_undo_export_stop(fr, tmp_path):
    h = Harness(fr, "s1_tower_proposal")
    doc = h.doc
    h.start()
    h.run_agent()
    rv = h.review(use_ui=True)
    ids_b, ids_a = h.ids()
    _, _, m = check_review(rv, h.expected, ids_b, ids_a, steps=h.ctl.session.steps,
                           before=h.ctl.session.baseline, after=h.ctl.session.current)
    ctl = h.ctl
    baseline0 = ctl.session.baseline
    rec = ctl.recorder
    steps_before = [s.to_dict() for s in rec.steps()]
    n_undo = len(_undo_records(doc))
    ignored0 = rec.ignored_while_suspended

    rej = h.expected["e2e_decisions"]["reject"]
    acc = h.expected["e2e_decisions"]["accept"]
    for ref in rej:
        r = ctl.decide(m[ref].change_id, "reject")
        assert r["ok"], r
    for ref in acc:
        assert ctl.decide(m[ref].change_id, "accept")["ok"]

    # each reject = one undo record; recorder ignored the executor's own edits
    assert len(_undo_records(doc)) == n_undo + len(rej)
    assert rec.ignored_while_suspended > ignored0
    assert [s.to_dict() for s in rec.steps()] == steps_before, "executor edits leaked into agent steps"

    # document state: rejected reverted with ORIGINAL ids, accepted kept
    find = lambda key, ids: doc.Objects.FindId(h.Rhino.Geometry.__dict__.get("Guid", None) or ids[key]) \
        if False else doc.Objects.FindId(_guid(ids[key]))
    assert find("tower_t3", ids_a) is None
    c = find("bldg_c", ids_b)
    assert c is not None and not c.IsDeleted and str(c.Id).lower() == ids_b["bldg_c"]
    assert find("bldg_f", ids_b).Geometry.GetBoundingBox(True).Max.Z == pytest.approx(18.0)
    g = find("bldg_g", ids_b)
    assert doc.Layers[g.Attributes.LayerIndex].FullPath == "Massing::Base"
    assert find("bldg_d", ids_b).Geometry.GetBoundingBox(True).Min.X == pytest.approx(84.0)
    assert find("tower_t1", ids_a) is not None and find("tower_t2", ids_a) is not None

    # the final model vs the ORIGINAL checkpoint == exactly the accepted changes
    import core
    from rhino import adapter
    final = adapter.snapshot_doc(doc)
    r2 = core.compute_review(baseline0, final)
    assert r2.counts == {"added": 2, "removed": 0, "modified": 5}, [c.summary for c in r2.changes]
    assert sorted(c.after_id for c in r2.changes) == sorted(m[r].after_id for r in acc)

    # Ctrl+Z of the last reject (layer_g) puts the agent's version back; refresh shows it pending again
    assert doc.Undo()
    g = find("bldg_g", ids_b)
    assert doc.Layers[g.Attributes.LayerIndex].FullPath == "Massing::Towers"
    rv2 = h.review(use_ui=True)
    pend = ctl.session.pending()
    assert [p.after_id for p in pend] == [ids_b["bldg_g"]], [p.summary for p in pend]
    assert rv2.counts == {"added": 0, "removed": 0, "modified": 1}

    # RedlineAcceptAll then Redline -> nothing left
    assert str(h.cmd("ScriptEditor", h.ci.agent_accept_all)).endswith("Success")
    rv3 = h.review(use_ui=True)
    assert rv3.changes == [] and ctl.session.pending() == []

    # export: self-contained HTML, no local path, mentions the doc name
    out = str(tmp_path / "report.html")
    res = h.cmd("ScriptEditor", lambda: h.ci.agent_review_export(path=out, open_browser=False))
    assert str(res).endswith("Success")
    html = open(out, encoding="utf-8").read()
    assert "s1_tower_proposal" in html and "/tmp/" not in html and str(tmp_path) not in html
    assert re.search(r"three(@|\.module)", html)

    # stop: unsubscribed, no handler errors, further edits not recorded
    assert str(h.cmd("ScriptEditor", h.ci.agent_review_stop)).endswith("Success")
    assert not rec.running
    n = rec.event_count
    doc.Objects.Delete(_guid(ids_a["tower_t1"]), True)
    assert rec.event_count == n
    assert not fr.HANDLER_ERRORS, fr.HANDLER_ERRORS


def test_s1_reject_all_is_one_undo_record(fr):
    h = Harness(fr, "s1_tower_proposal")
    h.start()
    h.run_agent()
    h.review(use_ui=True)
    n_undo = len(_undo_records(h.doc))
    res = h.cmd("ScriptEditor", lambda: h.ci.agent_reject_all(confirm=False))
    assert str(res).endswith("Success")
    assert len(_undo_records(h.doc)) == n_undo + 1  # ScriptEditor command's own record holds every revert
    from rhino import adapter
    import core
    final = adapter.snapshot_doc(h.doc)
    original = h.ctl.session.baseline
    assert core.compute_review(original, final).changes == []
    ids_b, ids_a = h.ids()
    for key in ("bldg_c", "bldg_f", "bldg_i"):
        assert h.doc.Objects.FindId(_guid(ids_b[key])) is not None
    assert h.doc.Undo()   # one undo brings the whole agent result back
    final2 = adapter.snapshot_doc(h.doc)
    assert core.compute_review(original, final2).counts == {"added": 3, "removed": 1, "modified": 7}


def test_s2_reject_rematched_bollard_restores_original_guid(fr):
    h = Harness(fr, "s2_grasshopper_rebake")
    h.start()
    h.run_agent()
    rv = h.review()
    ids_b, ids_a = h.ids()
    target = [c for c in rv.changes if c.after_id == ids_a["bollard_new_1"]][0]
    for c in rv.changes:
        r = h.ctl.decide(c.change_id, "reject" if c is target else "accept")
        assert r["ok"], r
    res = r if False else h.ctl.last_result
    restored = h.doc.Objects.FindId(_guid(target.before_id))
    assert restored is not None and not restored.IsDeleted
    assert restored.Geometry.GetBoundingBox(True).Min.Y == pytest.approx(27.0 - 0.125, abs=1e-6)
    assert h.doc.Objects.FindId(_guid(ids_a["bollard_new_1"])) is None or \
        h.doc.Objects.FindId(_guid(ids_a["bollard_new_1"])).IsDeleted
    for i in range(1, 6):   # re-baked trees untouched
        assert h.doc.Objects.FindId(_guid(ids_a["tree_%d_rebaked" % i])) is not None
    assert h.review(use_ui=True).changes == []
    del res


def _undo_records(doc):
    u = doc.undo_records   # fake-only inspection (property)
    return u() if callable(u) else u


def _guid(s):
    import System
    return System.Guid(str(s))


@pytest.mark.skipif(not HAVE_R3DM9, reason="needs rhino3dm >= 9")
@pytest.mark.parametrize("name", ["s1_tower_proposal", "s2_grasshopper_rebake"])
def test_spec_loader_equals_3dm_loader(fr, name):
    """Both ways of building the baseline give identical snapshots (so the 3.9 run tests the same model)."""
    import Rhino
    import System
    from e2e.load3dm import load_3dm
    from e2e.loadspec import load_spec
    from rhino import adapter
    d1 = fr.new_doc("a.3dm")
    load_3dm(os.path.join(SCEN, name, "before.3dm"), Rhino, System, d1)
    s1 = adapter.snapshot_doc(d1)
    d2 = fr.new_doc("a.3dm")
    load_spec(name, Rhino, System, d2)
    s2 = adapter.snapshot_doc(d2)
    assert sorted(s1.objects) == sorted(s2.objects)
    for oid, r1 in s1.objects.items():
        r2 = s2.objects[oid]
        assert (r1.kind, r1.layer, r1.name, r1.attrs, r1.geom_hash, r1.attr_hash) == \
            (r2.kind, r2.layer, r2.name, r2.attrs, r2.geom_hash, r2.attr_hash), r1.name
