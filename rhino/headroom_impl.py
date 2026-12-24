"""RedlineHeadroom: open the headroom panel, preview the storeys that fit, apply them as one Undo step."""
from __future__ import annotations

from typing import Any, Dict, List

import Rhino  # type: ignore
import Rhino.Commands  # type: ignore # noqa: F401
import Rhino.Geometry as rg  # type: ignore
import scriptcontext  # type: ignore
import System  # type: ignore

from . import adapter
from .commands_impl import _guard, agent_review, agent_review_start, write
from .controller import get_controller

STICKY = "agentreview.headroom"


class HeadroomSession(object):
    def __init__(self, doc: Any) -> None:
        from ui.headroom_conduit import HeadroomConduit
        from ui.headroom_panel import HeadroomPanel
        from ui.headroom_view import HeadroomController
        self.doc = doc
        self.conduit = HeadroomConduit()
        self.controller = HeadroomController(build(doc), self._changed)
        self.conduit.Enabled = True
        self.panel = HeadroomPanel(self.controller, self.apply, self._closed, doc)
        self.panel.show()
        self._redraw()

    def _changed(self, c: Any) -> None:
        self.conduit.update(c)
        self._redraw()

    def _redraw(self) -> None:
        self.doc.Views.Redraw()

    def _closed(self) -> None:
        self.conduit.Enabled = False
        self._redraw()

    def close(self) -> None:
        self.panel.close()
        self.conduit.Enabled = False

    def apply(self) -> None:
        raised = self.controller.h.raised(self.controller.result)
        ctl = get_controller(self.doc)
        if ctl is None or not ctl.active:
            agent_review_start()     # checkpoint first, so the review can show exactly what this adds
        done, failed = apply_storeys(self.doc, raised)
        self.close()
        write("RedlineHeadroom: {} buildings raised (one Undo step).".format(done))
        for uid, err in failed[:5]:
            write("  not changed: {} ({})".format(uid, err))
        moved = self.controller.changed_limits()
        if moved:
            write("  Limits moved in the panel: {}. Redline still checks the preset's limits.".format(
                "; ".join(moved)))
        agent_review()


def build(doc: Any) -> Any:
    from urban import Preset  # type: ignore
    from urban.elements import UrbanModel  # type: ignore
    from urban.headroom import Headroom  # type: ignore
    model = UrbanModel.from_snapshot(adapter.snapshot_doc(doc, preview=True))
    if not model.buildings():
        raise RuntimeError("no buildings with ud.* data in this model")
    try:
        name = doc.Strings.GetValue("ud.preset")
    except Exception:
        name = None
    p = Preset.load(str(name) if name else None)
    h = Headroom(model, p.rules, p.assumptions)
    if not h.buildings:
        raise RuntimeError("no residential buildings in this model")
    return h


def storey_geometry(b: Dict[str, Any]) -> Any:
    """The building's prism rebuilt from its base to the new top."""
    pl = rg.Polyline()
    for p in b["pts"]:
        pl.Add(rg.Point3d(float(p[0]), float(p[1]), float(b["z0"])))
    if not pl.IsClosed:
        pl.Add(pl[0])
    height = float(b["new_z1"] - b["z0"])
    new = rg.Extrusion.Create(rg.PolylineCurve(pl), height, True)
    if new is not None and new.GetBoundingBox(True).Min.Z < b["z0"] - 1e-6:
        new = rg.Extrusion.Create(rg.PolylineCurve(pl), -height, True)   # a clockwise profile extrudes downward
    return new


def apply_storeys(doc: Any, raised: List[Dict[str, Any]]) -> Any:
    done = 0
    failed = []                      # type: List[Any]
    serial = doc.BeginUndoRecord("Redline Headroom: add storeys")
    try:
        for b in raised:
            obj = doc.Objects.FindId(System.Guid(str(b["obj_id"])))
            if obj is None:
                failed.append((b["uid"], "no longer in the model"))
                continue
            if not isinstance(obj.Geometry, rg.Extrusion):
                failed.append((b["uid"], "not an extrusion"))      # never flatten a detailed building into a box
                continue
            geo = storey_geometry(b)
            if geo is None or not doc.Objects.Replace(obj.Id, geo):
                failed.append((b["uid"], "could not rebuild it"))
                continue
            new = doc.Objects.FindId(System.Guid(str(b["obj_id"])))
            a = new.Attributes.Duplicate()
            a.SetUserString("ud.floors", str(b["floors"]))
            doc.Objects.ModifyAttributes(new, a, True)
            done += 1
    finally:
        doc.EndUndoRecord(serial)
    return done, failed


def agent_headroom() -> Any:
    def run(doc: Any) -> Any:
        old = scriptcontext.sticky.get(STICKY)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass                 # a window from an earlier code version
        s = HeadroomSession(doc)
        scriptcontext.sticky[STICKY] = s
        write("RedlineHeadroom: {}. Drag a limit to see what it does.".format(s.controller.view.headline))
        return Rhino.Commands.Result.Success
    return _guard("RedlineHeadroom", run)
