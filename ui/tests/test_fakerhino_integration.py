"""ui/ against the Rhino layer's fakerhino + rhino.adapter: real snapshots of a fake document, real core session,
conduit frames through fakerhino.display.redraw, panel built on fakerhino's Eto."""
from __future__ import annotations

import importlib
import sys

import pytest

fakerhino = pytest.importorskip("fakerhino")


@pytest.fixture()
def env():
    fakerhino.install()
    for n in ("ui.conduit", "ui.panel", "rhino.adapter"):
        sys.modules.pop(n, None)
    try:
        yield fakerhino
    finally:
        try:
            fakerhino.display.reset()
        except Exception:
            pass
        fakerhino.uninstall()
        for n in ("ui.conduit", "ui.panel", "rhino.adapter"):
            sys.modules.pop(n, None)


def _block(rg, x, y, w, d, h):
    pts = [rg.Point3d(x, y, 0), rg.Point3d(x + w, y, 0), rg.Point3d(x + w, y + d, 0), rg.Point3d(x, y + d, 0),
           rg.Point3d(x, y, 0)]
    return rg.Extrusion.Create(rg.PolylineCurve(pts), h, True)


def _scenario(preview=True):
    import Rhino.Geometry as rg  # the fake
    from core import ReviewSession
    from rhino import adapter

    doc = fakerhino.new_doc("block.3dm")
    ids = [doc.Objects.AddExtrusion(_block(rg, i * 30.0, 0, 20, 20, 12 + i * 3)) if hasattr(doc.Objects, "AddExtrusion")
           else doc.Objects.Add(_block(rg, i * 30.0, 0, 20, 20, 12 + i * 3)) for i in range(4)]
    s = ReviewSession()
    s.checkpoint(adapter.snapshot_doc(doc, preview=preview))
    tower = doc.Objects.Add(_block(rg, 150, 0, 18, 18, 90))
    doc.Objects.Delete(ids[1], True)
    doc.Objects.Transform(ids[2], rg.Transform.Translation(rg.Vector3d(5, 0, 0)), True)
    s.refresh(adapter.snapshot_doc(doc, preview=preview))
    return doc, s, ids, tower


def _patch_missing(env):
    """Fill gaps in fakerhino that ui/ needs; no-ops once B adds them."""
    import types
    sdr = sys.modules["System.Drawing"]
    if not hasattr(sdr, "PointF"):
        sdr.PointF = lambda x, y: types.SimpleNamespace(X=x, Y=y)
    if not hasattr(sdr, "Rectangle"):
        sdr.Rectangle = lambda x, y, w, h: types.SimpleNamespace(X=x, Y=y, Width=w, Height=h)
    ed = sys.modules["Eto.Drawing"]
    sc = ed.SystemColors
    for name, rgb in (("ControlText", (0.1, 0.1, 0.1)), ("ControlBackground", (1.0, 1.0, 1.0)),
                      ("Highlight", (0.2, 0.4, 0.9))):
        try:
            ok = getattr(sc, name) is not None and hasattr(getattr(sc, name), "R")
        except Exception:
            ok = False
        if not ok:
            setattr(sc, name, types.SimpleNamespace(R=rgb[0], G=rgb[1], B=rgb[2], A=1.0))
    rgm = sys.modules["Rhino.Geometry"]
    if not hasattr(rgm, "Point2d"):
        rgm.Point2d = lambda x, y: types.SimpleNamespace(X=float(x), Y=float(y))
    ef = sys.modules["Eto.Forms"]
    enums = {"SegmentedSelectionMode": ["None", "Single", "Multiple"], "Orientation": ["Horizontal", "Vertical"],
             "VerticalAlignment": ["Top", "Center", "Bottom", "Stretch"],
             "HorizontalAlignment": ["Left", "Center", "Right", "Stretch"], "WrapMode": ["None", "Word", "Character"],
             "BorderType": ["Bezel", "Line", "None"], "MessageBoxButtons": ["OK", "OKCancel", "YesNo"],
             "MessageBoxType": ["Information", "Warning", "Error", "Question"],
             "MessageBoxDefaultButton": ["Default", "OK", "Yes", "No", "Cancel"],
             "DialogResult": ["None", "Ok", "Cancel", "Yes", "No"]}
    for en, members in enums.items():
        obj = getattr(ef, en, None)
        if obj is None or not all(_has(obj, m) for m in members):
            setattr(ef, en, types.SimpleNamespace(**{m: "%s.%s" % (en, m) for m in members}))
    edm = sys.modules["Eto.Drawing"]
    if not _has(getattr(edm, "FontDecoration", None), "None"):
        edm.FontDecoration = types.SimpleNamespace(**{"None": 0, "Underline": 1})
    _patch_viewport(env)


def _has(obj, name):
    try:
        return obj is not None and name in getattr(obj, "__dict__", {}) or hasattr(type(obj), name)
    except Exception:
        return False


def _patch_viewport(env):
    """fakerhino's viewport has no Bounds/WorldToClient yet."""
    vp = env.display._Viewport
    if not hasattr(vp, "Bounds"):
        import types
        vp.Bounds = types.SimpleNamespace(Width=1200, Height=800)
    if not hasattr(vp, "WorldToClient"):
        import Rhino.Geometry as rg
        vp.WorldToClient = lambda self, p: rg.Point2d(p.X, p.Y) if hasattr(rg, "Point2d") else p


@pytest.mark.parametrize("preview", [True, False])
def test_conduit_frames_on_fake_doc(env, preview):
    doc, s, ids, tower = _scenario(preview)
    types_ = sorted(c.type for c in s.review.changes)
    assert types_ == ["added", "modified", "removed"]
    _patch_missing(env)
    conduit = importlib.import_module("ui.conduit")
    c = conduit.ReviewConduit(lambda: s)
    c.enable()
    frames = env.display.redraw(doc)
    assert len(frames) == 1
    _, pipe, bb = frames[0]
    names = pipe.names()
    assert c.errors == [], c.errors
    assert "DrawMeshShaded" in names  # ghost of the removed block / skin of the tower
    assert any(n in names for n in ("DrawLines", "DrawExtrusionWires", "DrawBrepWires", "DrawMeshWires"))
    assert "Draw2dText" in names  # legend
    if not preview:  # no preview meshes: ghosts come from rhino.adapter.decode_record(payload)
        assert any(g.geometry is not None for g in c._ghosts.values())
        assert "DrawExtrusionWires" in names or "DrawBrepWires" in names
    assert bb.IsValid
    n_ghosts = len(c._ghosts)
    for _ in range(3):
        env.display.redraw(doc)
    assert len(c._ghosts) == n_ghosts and c.errors == []
    c.disable()
    assert env.display.redraw(doc) == []


def test_panel_on_fake_eto(env):
    doc, s, ids, tower = _scenario(True)
    _patch_missing(env)
    panel_mod = importlib.import_module("ui.panel")
    decided = []

    def on_decide(cid, v):
        decided.append((cid, v))
        s.decide(cid, v)
    p = panel_mod.show_review_panel(s, on_decide, lambda: None, lambda: None, lambda cid: None, doc=doc)
    assert set(p._rows) == {c.change_id for c in s.review.changes}
    p.controller.handle_key("j")
    p.controller.handle_key("a")
    p.refresh()
    assert decided and decided[0][1] == "accept"
    p.close()
