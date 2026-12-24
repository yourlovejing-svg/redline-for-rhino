"""Smoke tests of ui/conduit.py and ui/panel.py against recording fakes (ui/tests/fakes_ui.py)."""
from __future__ import annotations

import importlib

import pytest

from ui.demo_fixture import as_core, urban_block_fixture
from ui.tests import fakes_ui


@pytest.fixture()
def fakes():
    restore = fakes_ui.install()
    try:
        yield fakes_ui
    finally:
        restore()


@pytest.fixture()
def session():
    from core import ReviewSession

    fx = as_core(urban_block_fixture())
    return ReviewSession(baseline=fx["baseline"], steps=fx["steps"], review=fx["review"],
                         decisions={"c1": "accept", "c3": "reject"}, current=fx["current"])


class FakeDoc(object):
    def __init__(self, ids):
        self.ids = set(ids)
        self.redraws = 0
        vp = fakes_ui.Viewport()
        self.Views = type("V", (), {})()
        self.Views.ActiveView = type("AV", (), {"ActiveViewport": vp})()
        self.Views.Redraw = self._redraw
        self.Objects = self

    def _redraw(self):
        self.redraws += 1

    def FindId(self, guid):
        if str(guid) in self.ids:
            return type("O", (), {"Geometry": fakes_ui.Brep()})()
        return None


# ------------------------------------------------------------------------------------ conduit

def test_conduit_draws_every_change_type(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    c = conduit.ReviewConduit(lambda: session, decode=lambda r: None)
    assert c.base_init and c.Enabled is False
    c.enable()
    assert c.Enabled
    doc = FakeDoc(session.current.objects.keys())
    e = fakes.DrawArgs(doc)
    c.PostDrawObjects(e)
    names = e.Display.names()
    assert c.errors == []
    # translucent fills drawn with depth writing off, balanced push/pop
    assert names.count("DrawMeshShaded") >= 5
    assert e.Display.depth_writing == 0
    assert "DrawLines" in names
    assert "DrawLineArrow" in names  # c5 is a pending pure translation (c4 is accepted -> no arrow)
    colors = [args[1] for (n, args) in e.Display.calls if n == "DrawLines"]
    reds = [col for col in colors if (col.R, col.G, col.B) == (220, 68, 68)]
    greens = [col for col in colors if (col.R, col.G, col.B) == (34, 160, 96)]
    oranges = [col for col in colors if (col.R, col.G, col.B) == (232, 140, 28)]
    assert greens and oranges and reds
    # c1 accepted -> one faint green outline; c2 pending -> strong green
    assert sorted(g.A for g in greens) == [45, 255]
    # c3 (removed) was rejected -> no red ghost fill drawn for it; reds come from modified-old outlines only
    assert all(col.A < 128 for col in reds)


def test_conduit_skips_old_ghost_for_attribute_only_change(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    session.decisions = {}
    c = conduit.ReviewConduit(lambda: session, decode=lambda r: None)
    c.set_focus("c7")  # layer change only
    e = fakes.DrawArgs(FakeDoc(session.current.objects.keys()))
    c.PostDrawObjects(e)
    red_lines = [a for (n, a) in e.Display.calls if n == "DrawLines" and (a[1].R, a[1].G) == (220, 68)]
    # red outlines come from c3 (removed) + c4/c5 (moved) + c6 (heightened); not from c7
    assert len(red_lines) == 4
    assert "DrawBoxCorners" in e.Display.names()  # focus box


def test_conduit_bbox_and_legend_and_callout(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    c = conduit.ReviewConduit(lambda: session, decode=lambda r: None)
    e = fakes.DrawArgs()
    c.CalculateBoundingBox(e)
    assert len(e.included) == 1 and e.included[0].IsValid
    e2 = fakes.DrawArgs()
    c.CalculateBoundingBoxZoomExtents(e2)
    assert len(e2.included) == 1
    # rejected removal (c3) is not part of the zoom box: its object is back in the model anyway
    c.set_focus("c2")
    f = fakes.DrawArgs()
    c.DrawForeground(f)
    texts = [a[0] for (n, a) in f.Display.calls if n == "Draw2dText"]
    assert "Redline \u00b7 7 changes \u00b7 5 pending" in texts
    assert "Added 2" in texts and "Removed 1" in texts and "Modified 4" in texts
    assert any(t.startswith("New tower on Towers") for t in texts)  # callout of the focused change
    assert f.Display.names().count("DrawRoundedRectangle") == 2
    c.show_legend = False
    c.set_focus(None)
    g = fakes.DrawArgs()
    c.DrawForeground(g)
    assert g.Display.calls == []


def test_conduit_caches_geometry(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    calls = []
    c = conduit.ReviewConduit(lambda: session, decode=lambda r: calls.append(r) or None)
    for _ in range(3):
        c.PostDrawObjects(fakes.DrawArgs())
    n = len(c._ghosts)
    assert n > 0
    for _ in range(3):
        c.PostDrawObjects(fakes.DrawArgs())
    assert len(c._ghosts) == n
    assert calls == []  # previews present -> decode never needed
    c.clear_cache()
    assert c._ghosts == {}


def test_conduit_decodes_records_without_preview_once(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    for rec in list(session.baseline.objects.values()) + list(session.current.objects.values()):
        rec.preview = None
        rec.payload = "{}"
    decoded = []

    def decode(r):
        decoded.append(r.id)
        return (fakes.Extrusion(), None)
    session.decisions = {}
    c = conduit.ReviewConduit(lambda: session, decode=decode)
    c.PostDrawObjects(fakes.DrawArgs(FakeDoc(session.current.objects.keys())))
    first = list(decoded)
    for _ in range(4):
        c.PostDrawObjects(fakes.DrawArgs(FakeDoc(session.current.objects.keys())))
    assert c.errors == []
    assert decoded == first  # nothing decoded per frame after the first
    # at most once per object state (old + new for a modified object with the same id)
    assert max(first.count(i) for i in first) <= 2 and len(first) == len(c._ghosts)


def test_conduit_survives_bad_session_and_disables_after_errors(fakes):
    conduit = importlib.import_module("ui.conduit")

    def boom():
        raise RuntimeError("no session")
    c = conduit.ReviewConduit(boom)
    e = fakes.DrawArgs()
    c.PostDrawObjects(e)
    c.DrawForeground(e)
    c.CalculateBoundingBox(e)
    assert e.Display.calls == [] and c.errors == []

    class Broken(object):
        review = property(lambda self: (_ for _ in ()).throw(ValueError("bad")))
    c2 = conduit.ReviewConduit(lambda: Broken())
    c2.Enabled = True
    for _ in range(6):
        c2.PostDrawObjects(fakes.DrawArgs())
    assert c2.Enabled is False and len(c2.errors) >= 5
    import Rhino  # the fake
    assert any("turned off" in w for w in Rhino.RhinoApp.written)


def test_zoom_to_change(fakes, session):
    conduit = importlib.import_module("ui.conduit")
    doc = FakeDoc([])
    assert conduit.zoom_to_change(doc, session, "c4") is True
    assert doc.redraws == 1
    bb = doc.Views.ActiveView.ActiveViewport.zoomed
    assert bb.Min.X < bb.Max.X
    assert conduit.zoom_to_change(doc, session, "nope") is False
    assert conduit.zoom_to_change(None, session, "c4") is False


def test_material_and_color_helpers(fakes):
    conduit = importlib.import_module("ui.conduit")
    m = conduit.material((10, 20, 30, 51))
    assert abs(m.Transparency - 0.8) < 1e-9
    col = conduit.color((1, 2, 3))
    assert (col.A, col.R) == (255, 1)
    assert conduit.to_bbox(None) is None
    mesh = conduit.mesh_from_preview({"v": [0, 0, 0, 1, 0, 0, 0, 1, 0], "f": [0, 1, 2]})
    assert len(mesh.Vertices) == 3 and mesh.Faces == [(0, 1, 2)]
    assert conduit.mesh_from_preview(None) is None


# ------------------------------------------------------------------------------------ panel

def _labels(w, out=None):
    """Collect all Label texts in a fake widget tree."""
    out = [] if out is None else out
    if w is None:
        return out
    if type(w).__name__ == "Label":
        out.append(w.Text)
    for attr in ("Content", "Control"):
        _labels(getattr(w, attr, None) if attr in w.__dict__ else None, out)
    for coll in ("Items", "Rows", "Cells"):
        for x in w.__dict__.get(coll, []):
            _labels(x, out)
    return out


def _buttons(w, out=None):
    out = [] if out is None else out
    if w is None:
        return out
    if type(w).__name__ == "Button":
        out.append(w)
    for attr in ("Content", "Control"):
        if attr in w.__dict__:
            _buttons(w.__dict__[attr], out)
    for coll in ("Items", "Rows", "Cells"):
        for x in w.__dict__.get(coll, []):
            _buttons(x, out)
    return out


def test_panel_renders_and_dispatches(fakes, session):
    panel_mod = importlib.import_module("ui.panel")
    calls = []

    def on_decide(cid, v):
        calls.append(("decide", cid, v))
        session.decide(cid, v)

    p = panel_mod.show_review_panel(session, on_decide, lambda: calls.append("all+"), lambda: calls.append("all-"),
                                    lambda cid: calls.append(("focus", cid)), doc="DOC")
    assert p.form.shown and p.form.Owner == "MAIN:DOC" and getattr(p.form, "rhino_style", False)
    assert panel_mod.active_panel() is p
    texts = _labels(p.form.Content)
    assert "7 changes" in texts
    assert "5 pending \u00b7 1 accepted \u00b7 1 reverted" in texts
    assert "Step 1 \u00b7 Python script" in texts and "Step 5 \u00b7 Change layer" in texts
    assert "Moved 6.50 m east (+x)" in texts
    assert any(x.startswith("Accepted \u00b7") for x in texts) and any(x.startswith("Reverted \u00b7") for x in texts)
    assert [it.Text for it in p._filter_items] == ["All 7", "Pending 5", "Issues", "Added 2", "Removed 1", "Modified 4"]
    # accept c2 with its row's ✓ button
    row = p._rows["c2"]
    ok = [b for b in _buttons(row) if b.Text == "\u2713"][0]
    ok.Click.fire(ok, None)
    assert ("decide", "c2", "accept") in calls
    assert p.controller.focus_id == "c4" or p.controller.focus_id is not None
    assert "Accepted Tower T2." in _labels(p.form.Content)
    # clicking a row focuses it, clicking again clears
    p._rows["c6"].MouseDown.fire(None, None)
    assert calls[-1] == ("focus", "c6")
    assert p._rows["c6"].BackgroundColor is p.theme.selected
    p._rows["c6"].MouseDown.fire(None, None)
    assert calls[-1] == ("focus", None)
    # filters
    p.filters.SelectedIndex = 4  # Removed (after All, Pending, Issues, Added)
    assert p.controller.filter == "removed" and list(p._rows) == ["c3"]
    p.filters.SelectedIndex = 0


def test_panel_keyboard_and_reject_all_confirm(fakes, session):
    panel_mod = importlib.import_module("ui.panel")
    rejected = []

    def on_decide(cid, v):
        session.decide(cid, v)

    def on_reject_all():
        rejected.append(True)
        for c in session.pending():
            session.decide(c.change_id, "reject")
    p = panel_mod.show_review_panel(session, on_decide, lambda: None, on_reject_all, lambda cid: None)

    class KE(object):
        def __init__(self, key, mods=0):
            self.Key = key
            self.Modifiers = mods
            self.Handled = False
    keys = fakes.sys.modules["Eto.Forms"].Keys
    e = KE(keys.J)
    p.form.KeyDown.fire(p.form, e)
    assert e.Handled and p.controller.focus_id == "c2"
    e = KE(keys.A)
    p.form.KeyDown.fire(p.form, e)
    assert session.decisions.get("c2") == "accept"
    e = KE(keys.Z, 1)
    p.form.KeyDown.fire(p.form, e)
    assert not e.Handled
    # reject all asks first; "No" keeps everything
    fakes.MessageBox.answer = "DialogResult.No"
    p.reject_all_btn.Click.fire(None, None)
    assert rejected == [] and fakes.MessageBox.shown
    fakes.MessageBox.answer = "DialogResult.Yes"
    p.reject_all_btn.Click.fire(None, None)
    assert rejected == [True]
    assert p.accept_all_btn.Enabled is False  # nothing pending any more
    assert "All 7 reviewed" in _labels(p.form.Content)
    # showing again closes the old one
    p2 = panel_mod.show_review_panel(session, on_decide, lambda: None, on_reject_all, lambda cid: None)
    assert p.closed and p2 is panel_mod.active_panel()
    p2.close()
    assert panel_mod.active_panel() is None


def test_panel_empty_and_bar(fakes):
    from core import ReviewSession
    panel_mod = importlib.import_module("ui.panel")
    p = panel_mod.show_review_panel(ReviewSession(), lambda *a: None, lambda: None, lambda: None, lambda c: None)
    texts = _labels(p.form.Content)
    assert "No changes" in texts and "No changes since the checkpoint." in texts
    g = fakes.Graphics()
    p.bar._paint(None, type("E", (), {"Graphics": g})())
    assert g.calls and g.calls[0][0] == "FillRectangle"


def test_panel_bar_and_dots_paint(fakes, session):
    panel_mod = importlib.import_module("ui.panel")
    p = panel_mod.show_review_panel(session, lambda *a: None, lambda: None, lambda: None, lambda c: None)
    g = fakes.Graphics()
    p.bar._paint(None, type("E", (), {"Graphics": g})())
    assert [c[0] for c in g.calls] == ["FillRectangle"] * 3
    for state, expected in (("pending", "FillEllipse"), ("accepted", "FillEllipse"), ("rejected", "DrawEllipse")):
        d = panel_mod._Dot(p.theme.type["added"], state)
        g = fakes.Graphics()
        d._paint(None, type("E", (), {"Graphics": g})())
        assert g.calls[0][0] == expected
