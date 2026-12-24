"""Viewport preview for the headroom panel: added storeys in green (orange where they lift a building over a
building-code step), the edge height limit as a red sheet."""
from __future__ import annotations

from typing import Any, List

import Rhino.Display as rd  # type: ignore
import Rhino.Geometry as rg  # type: ignore
from System.Collections.Generic import List as NetList  # type: ignore

from .conduit import color, material
from .headroom_view import HeadroomController, added_volumes, edge_plane

GREEN = (27, 149, 92)
RED = (213, 39, 54)
ORANGE = (235, 133, 26)


def _mesh(v: List[Any], f: List[Any]) -> Any:
    if not f:
        return None
    m = rg.Mesh()
    for x, y, z in v:
        m.Vertices.Add(float(x), float(y), float(z))
    for a, b, c in f:
        m.Faces.AddFace(a, b, c)
    m.Normals.ComputeNormals()
    return m


def _lines(segs: List[Any]) -> Any:
    out = NetList[rg.Line]()
    for a, b in segs:
        out.Add(rg.Line(rg.Point3d(*[float(q) for q in a]), rg.Point3d(*[float(q) for q in b])))
    return out


class HeadroomConduit(rd.DisplayConduit):
    def __init__(self) -> None:
        super().__init__()
        self.volumes = None          # type: Any
        self.volume_lines = None     # type: Any
        self.crossing = None         # type: Any
        self.crossing_lines = None   # type: Any
        self.plane = None            # type: Any
        self.plane_lines = None      # type: Any
        self.bbox = None             # type: Any
        self.error = ""

    def update(self, c: HeadroomController) -> None:
        over = set(u for q in c.result.crossed for u in q["new"])
        raised = c.h.raised(c.result)
        v, f, segs = added_volumes([b for b in raised if b["uid"] not in over])
        self.volumes, self.volume_lines = _mesh(v, f), _lines(segs)
        ov, of, osegs = added_volumes([b for b in raised if b["uid"] in over])
        self.crossing, self.crossing_lines = _mesh(ov, of), _lines(osegs)
        pv, pf, psegs = edge_plane(c.h, c.limits)
        self.plane, self.plane_lines = _mesh(pv, pf), _lines(psegs)
        pts = v + ov + pv
        self.bbox = None
        if pts:
            lo = [float(min(p[i] for p in pts)) for i in range(3)]
            hi = [float(max(p[i] for p in pts)) for i in range(3)]
            self.bbox = rg.BoundingBox(rg.Point3d(*lo), rg.Point3d(*hi))

    def CalculateBoundingBox(self, e: Any) -> None:  # noqa: N802
        if self.bbox is not None:
            e.IncludeBoundingBox(self.bbox)

    def PostDrawObjects(self, e: Any) -> None:  # noqa: N802
        try:
            d = e.Display
            if self.volumes is not None:
                d.DrawMeshShaded(self.volumes, material(GREEN + (215,)))
                d.DrawLines(self.volume_lines, color((14, 92, 56, 255)), 1)
            if self.crossing is not None:
                d.DrawMeshShaded(self.crossing, material(ORANGE + (230,)))
                d.DrawLines(self.crossing_lines, color((138, 70, 8, 255)), 1)
            if self.plane is not None:
                d.PushDepthWriting(False)
                try:
                    d.DrawMeshShaded(self.plane, material(RED + (70,)))
                finally:
                    d.PopDepthWriting()
                d.DrawLines(self.plane_lines, color(RED + (255,)), 2)
        except Exception as ex:      # never break Rhino's redraw
            self.error = "{}: {}".format(type(ex).__name__, ex)
            self.Enabled = False
