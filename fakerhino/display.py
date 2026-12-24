"""Fake Rhino.Display: DisplayConduit base, a call-recording DisplayPipeline, event args, DisplayMaterial.

Use ``fakerhino.display.redraw(doc)`` to run every *enabled* conduit through one frame:
CalculateBoundingBox -> PreDrawObjects -> PostDrawObjects -> DrawForeground -> DrawOverlay.
Each conduit's draw calls are recorded on ``pipeline.calls`` as (method_name, args) tuples.
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional, Tuple

from ._base import Color, Rectangle, make_enum
from .geometry import BoundingBox, Point2d

_CONDUITS: List["DisplayConduit"] = []

DisplayPipelineAttributesMode = make_enum("DisplayMode", {"Wireframe": 0, "Shaded": 1})


class DisplayConduit:
    """Subclass and override CalculateBoundingBox / PreDrawObjects / PostDrawObjects / DrawForeground / DrawOverlay.

    Real RhinoCommon: setting ``Enabled = True`` registers the conduit with the display pipeline.
    """

    def __init__(self) -> None:
        self._enabled = False

    @property
    def Enabled(self) -> bool:
        return self._enabled

    @Enabled.setter
    def Enabled(self, value: bool) -> None:
        value = bool(value)
        if value and self not in _CONDUITS:
            _CONDUITS.append(self)
        if not value and self in _CONDUITS:
            _CONDUITS.remove(self)
        self._enabled = value

    # overridable hooks (no-ops in the base class, like RhinoCommon's virtual methods)
    def CalculateBoundingBox(self, e: "CalculateBoundingBoxEventArgs") -> None:
        pass

    def CalculateBoundingBoxZoomExtents(self, e: "CalculateBoundingBoxEventArgs") -> None:
        pass

    def PreDrawObjects(self, e: "DrawEventArgs") -> None:
        pass

    def PostDrawObjects(self, e: "DrawEventArgs") -> None:
        pass

    def DrawForeground(self, e: "DrawEventArgs") -> None:
        pass

    def DrawOverlay(self, e: "DrawEventArgs") -> None:
        pass


class DisplayPipeline:
    """Records every Draw*/other call: pipeline.calls == [("DrawBrepShaded", (brep, material)), ...]."""

    def __init__(self) -> None:
        self.calls: List[Tuple[str, Tuple[Any, ...]]] = []
        self.DepthMode = 0
        self.ZBiasMode = 0

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)

        def _rec(*args: Any) -> bool:
            self.calls.append((name, args))
            return True
        return _rec

    def names(self) -> List[str]:
        return [c[0] for c in self.calls]


class _Viewport:
    """Fake RhinoViewport for draw events: 1200 x 800 client area, top-view projection (x, -y)."""

    Name = "Perspective"
    Bounds = Rectangle(0, 0, 1200, 800)

    def WorldToClient(self, worldPoint: Any) -> Point2d:
        return Point2d(600.0 + worldPoint.X, 400.0 - worldPoint.Y)


class DrawEventArgs:
    def __init__(self, doc: Any, pipeline: DisplayPipeline):
        self.Display = pipeline
        self.RhinoDoc = doc
        self.Viewport = _Viewport()


class CalculateBoundingBoxEventArgs(DrawEventArgs):
    def __init__(self, doc: Any, pipeline: DisplayPipeline):
        super().__init__(doc, pipeline)
        self.BoundingBox = BoundingBox()

    def IncludeBoundingBox(self, box: BoundingBox) -> None:
        self.BoundingBox.Union(box)


class DisplayMaterial:
    def __init__(self, diffuse: Optional[Color] = None, transparency: float = 0.0):
        self.Diffuse = diffuse if diffuse is not None else Color.FromArgb(255, 255, 255)
        self.Transparency = float(transparency)
        self.Emission = Color.FromArgb(0, 0, 0)
        self.Specular = Color.FromArgb(255, 255, 255)
        self.Shine = 0.0
        self.IsTwoSided = False


def enabled_conduits() -> List[DisplayConduit]:
    return list(_CONDUITS)


def redraw(doc: Any = None) -> List[Tuple[DisplayConduit, DisplayPipeline, BoundingBox]]:
    """Fake-only: run one frame for every enabled conduit. Returns (conduit, pipeline, bbox) per conduit."""
    out = []
    for c in list(_CONDUITS):
        pipe = DisplayPipeline()
        bb_args = CalculateBoundingBoxEventArgs(doc, pipe)
        c.CalculateBoundingBox(bb_args)
        args = DrawEventArgs(doc, pipe)
        c.PreDrawObjects(args)
        c.PostDrawObjects(args)
        c.DrawForeground(args)
        c.DrawOverlay(args)
        out.append((c, pipe, bb_args.BoundingBox))
    return out


def reset() -> None:
    for c in list(_CONDUITS):
        c._enabled = False
    del _CONDUITS[:]
