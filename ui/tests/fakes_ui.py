"""Minimal recording fakes of the RhinoCommon / System.Drawing / Eto surface used by ui/conduit.py and
ui/panel.py, so their logic can be smoke-tested without Rhino. (the Rhino layer's fakerhino models the document
side; these model only display + UI calls and record them.)

install() puts the fakes into sys.modules and returns a restore() callable.
"""
from __future__ import annotations

import sys
import types
from typing import Any, Callable, Dict, List


# ------------------------------------------------------------------------------------------ generic bits
class Event(object):
    def __init__(self) -> None:
        self.handlers: List[Callable[..., Any]] = []

    def __iadd__(self, h: Callable[..., Any]) -> "Event":
        self.handlers.append(h)
        return self

    def __isub__(self, h: Callable[..., Any]) -> "Event":
        self.handlers.remove(h)
        return self

    def fire(self, sender: Any = None, e: Any = None) -> None:
        for h in list(self.handlers):
            h(sender, e)


class Coll(list):
    def Add(self, x: Any) -> int:
        self.append(x)
        return len(self) - 1

    def Clear(self) -> None:
        del self[:]

    @property
    def Count(self) -> int:
        return len(self)


class Enum(object):
    def __init__(self, name: str, members: List[str]) -> None:
        for i, m in enumerate(members):
            setattr(self, m, "%s.%s" % (name, m))


# ------------------------------------------------------------------------------------------ System
class Guid(object):
    def __init__(self, s: str) -> None:
        self.s = str(s).lower()

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Guid) and o.s == self.s

    def __hash__(self) -> int:
        return hash(self.s)

    def __str__(self) -> str:
        return self.s


class SColor(object):
    def __init__(self, a: int, r: int, g: int, b: int) -> None:
        self.A, self.R, self.G, self.B = a, r, g, b

    @staticmethod
    def FromArgb(a: int, r: int, g: int, b: int) -> "SColor":
        for v in (a, r, g, b):
            assert 0 <= int(v) <= 255, (a, r, g, b)
        return SColor(int(a), int(r), int(g), int(b))

    def __repr__(self) -> str:
        return "Color(%d,%d,%d,%d)" % (self.A, self.R, self.G, self.B)


SColor.Transparent = SColor(0, 0, 0, 0)  # type: ignore[attr-defined]
SColor.White = SColor(255, 255, 255, 255)  # type: ignore[attr-defined]


class PointF(object):
    def __init__(self, x: float, y: float) -> None:
        assert isinstance(x, float) and isinstance(y, float)
        self.X, self.Y = x, y


class Rectangle(object):
    def __init__(self, x: int, y: int, w: int, h: int) -> None:
        for v in (x, y, w, h):
            assert isinstance(v, int), (x, y, w, h)
        self.X, self.Y, self.Width, self.Height = x, y, w, h


class _GenericList(object):
    def __getitem__(self, t: Any) -> Callable[[], Coll]:
        return Coll


# ------------------------------------------------------------------------------------------ Rhino.Geometry
class Point3d(object):
    def __init__(self, x: float, y: float, z: float) -> None:
        self.X, self.Y, self.Z = float(x), float(y), float(z)


class Point2d(object):
    def __init__(self, x: float, y: float) -> None:
        self.X, self.Y = float(x), float(y)


class BoundingBox(object):
    def __init__(self, a: Point3d, b: Point3d) -> None:
        self.Min, self.Max = a, b

    @property
    def IsValid(self) -> bool:
        return self.Min.X <= self.Max.X and self.Min.Y <= self.Max.Y and self.Min.Z <= self.Max.Z


class Line(object):
    def __init__(self, a: Point3d, b: Point3d) -> None:
        self.From, self.To = a, b

    @property
    def Length(self) -> float:
        return ((self.To.X - self.From.X) ** 2 + (self.To.Y - self.From.Y) ** 2 + (self.To.Z - self.From.Z) ** 2) ** .5


class Mesh(object):
    def __init__(self) -> None:
        self.Vertices = Coll()
        self.Faces = Coll()
        self.Faces.AddFace = lambda a, b, c: self.Faces.Add((a, b, c))  # type: ignore[attr-defined]
        self.Vertices_raw = self.Vertices
        self.Vertices.Add = lambda x, y, z: Coll.Add(self.Vertices, (x, y, z))  # type: ignore[assignment]
        self.Normals = types.SimpleNamespace(ComputeNormals=lambda: True)
        self.appended: List[Any] = []

    def Compact(self) -> bool:
        return True

    def Append(self, other: Any) -> None:
        self.appended.append(other)

    @staticmethod
    def CreateFromBrep(brep: Any, mp: Any) -> List["Mesh"]:
        m = Mesh()
        m.Vertices.Add(0, 0, 0)
        return [m]


class GeometryBase(object):
    def GetBoundingBox(self, accurate: bool) -> BoundingBox:
        return BoundingBox(Point3d(0, 0, 0), Point3d(1, 1, 1))


class Brep(GeometryBase):
    pass


class Extrusion(GeometryBase):
    def ToBrep(self, split_kinky_faces: bool) -> Brep:
        return Brep()


class Curve(GeometryBase):
    pass


class Point(GeometryBase):
    Location = Point3d(0, 0, 0)


# ------------------------------------------------------------------------------------------ Rhino.Display
class DisplayConduit(object):
    def __init__(self) -> None:
        self.Enabled = False
        self.base_init = True


class DisplayMaterial(object):
    def __init__(self, diffuse: SColor, transparency: float) -> None:
        assert 0.0 <= transparency <= 1.0
        self.Diffuse = diffuse
        self.Transparency = transparency
        self.Emission = None


class Pipeline(object):
    """Records every call: name -> list of args."""

    def __init__(self) -> None:
        self.calls: List[Any] = []
        self.depth_writing = 0

    def PushDepthWriting(self, on: bool) -> None:
        self.calls.append(("PushDepthWriting", (on,)))
        self.depth_writing += 1

    def PopDepthWriting(self) -> None:
        self.calls.append(("PopDepthWriting", ()))
        self.depth_writing -= 1

    def Measure2dText(self, text: str, p: Any, mid: bool, rot: float, height: int, font: str) -> Any:
        return types.SimpleNamespace(Width=int(len(text) * height * 0.55), Height=height + 2)

    def __getattr__(self, name: str) -> Callable[..., None]:
        if not name.startswith("Draw"):
            raise AttributeError(name)

        def rec(*args: Any) -> None:
            self.calls.append((name, args))
        return rec

    def names(self) -> List[str]:
        return [c[0] for c in self.calls]


class Viewport(object):
    Bounds = types.SimpleNamespace(Width=1200, Height=800)

    def WorldToClient(self, p: Point3d) -> Point2d:
        return Point2d(p.X * 2 + 300, 500 - p.Z * 2)

    def ZoomBoundingBox(self, bb: BoundingBox) -> bool:
        self.zoomed = bb
        return True


class DrawArgs(object):
    def __init__(self, doc: Any = None) -> None:
        self.Display = Pipeline()
        self.Viewport = Viewport()
        self.RhinoDoc = doc
        self.included: List[BoundingBox] = []

    def IncludeBoundingBox(self, bb: BoundingBox) -> None:
        self.included.append(bb)


# ------------------------------------------------------------------------------------------ Eto
EVENTS = {"Click", "MouseDown", "KeyDown", "Closed", "Paint", "SelectedIndexChanged", "MouseEnter", "MouseLeave"}


class EtoColor(object):
    def __init__(self, *a: Any) -> None:
        if len(a) == 2:  # (Color, alpha)
            c, al = a
            self.R, self.G, self.B, self.A = c.R, c.G, c.B, float(al)
        else:
            self.R, self.G, self.B, self.A = [float(x) for x in a]
        for v in (self.R, self.G, self.B, self.A):
            assert 0.0 <= v <= 1.0001, a

    @staticmethod
    def FromArgb(r: int, g: int, b: int, a: int) -> "EtoColor":
        return EtoColor(r / 255.0, g / 255.0, b / 255.0, a / 255.0)


class Widget(object):
    def __init__(self, *args: Any) -> None:
        self.args = args
        self.Items = Coll()
        self.Rows = Coll()
        self.Cells = Coll()
        self.Enabled = True
        self.Width = 300
        self.Height = 20
        self.Text = ""
        self._events: Dict[str, Event] = {}
        self.shown = False
        self.closed = False
        self.SelectedIndex = -1
        self.invalidated = 0

    def __getattr__(self, name: str) -> Any:
        if name in EVENTS:
            ev = self.__dict__.setdefault("_events", {}).setdefault(name, Event())
            return ev
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in EVENTS:
            assert isinstance(value, Event)  # result of +=
            self.__dict__.setdefault("_events", {})[name] = value
            return
        if name == "SelectedIndex" and "_events" in self.__dict__ and self.__dict__.get("SelectedIndex") != value:
            object.__setattr__(self, name, value)
            ev = self._events.get("SelectedIndexChanged")
            if ev:
                ev.fire(self, None)
            return
        object.__setattr__(self, name, value)

    def Show(self) -> None:
        self.shown = True

    def Close(self) -> None:
        self.closed = True
        ev = self._events.get("Closed")
        if ev:
            ev.fire(self, None)

    def SuspendLayout(self) -> None:
        pass

    def ResumeLayout(self) -> None:
        pass

    def Invalidate(self) -> None:
        self.invalidated += 1


class TableCell(Widget):
    def __init__(self, control: Any = None, scale: bool = False) -> None:
        super().__init__(control, scale)
        self.Control = control
        self.ScaleWidth = scale


class StackLayoutItem(Widget):
    def __init__(self, control: Any = None, expand: bool = False) -> None:
        super().__init__(control, expand)
        self.Control = control


class Graphics(object):
    def __init__(self) -> None:
        self.calls: List[Any] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        def rec(*a: Any) -> None:
            self.calls.append((name, a))
        return rec


class MessageBox(object):
    answer = "DialogResult.Yes"
    shown: List[Any] = []

    @classmethod
    def Show(cls, *a: Any) -> Any:
        cls.shown.append(a)
        return cls.answer


def _module(name: str, **attrs: Any) -> types.ModuleType:
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


def install() -> Callable[[], None]:
    names = ["System", "System.Drawing", "System.Collections", "System.Collections.Generic", "Rhino",
             "Rhino.Display", "Rhino.Geometry", "Rhino.UI", "Eto", "Eto.Forms", "Eto.Drawing"]
    saved = {n: sys.modules.get(n) for n in names}
    ui_saved = {n: m for n, m in sys.modules.items() if n in ("ui.conduit", "ui.panel")}

    s_drawing = _module("System.Drawing", Color=SColor, PointF=PointF, Rectangle=Rectangle)
    s_generic = _module("System.Collections.Generic", List=_GenericList())
    s_coll = _module("System.Collections", Generic=s_generic)
    system = _module("System", Guid=Guid, Drawing=s_drawing, Collections=s_coll)
    geometry = _module("Rhino.Geometry", Point3d=Point3d, Point2d=Point2d, BoundingBox=BoundingBox, Line=Line,
                       Mesh=Mesh, Brep=Brep, Extrusion=Extrusion, Curve=Curve, Point=Point,
                       MeshingParameters=types.SimpleNamespace(FastRenderMesh="fast"))
    display = _module("Rhino.Display", DisplayConduit=DisplayConduit, DisplayMaterial=DisplayMaterial)
    written: List[str] = []
    rhino_ui = _module("Rhino.UI", RhinoEtoApp=types.SimpleNamespace(MainWindow="MAIN",
                                                                      MainWindowForDocument=lambda d: "MAIN:%s" % d),
                       EtoExtensions=types.SimpleNamespace(UseRhinoStyle=lambda f: setattr(f, "rhino_style", True)))
    rhino = _module("Rhino", Display=display, Geometry=geometry, UI=rhino_ui,
                    Runtime=types.SimpleNamespace(HostUtils=types.SimpleNamespace(RunningOnOSX=True)),
                    RhinoApp=types.SimpleNamespace(WriteLine=written.append, written=written))

    keys = Enum("Keys", ["A", "R", "U", "J", "K", "F", "Up", "Down", "Escape", "Z", "None"])
    forms = _module(
        "Eto.Forms",
        Form=type("Form", (Widget,), {}), Label=type("Label", (Widget,), {}), Button=type("Button", (Widget,), {}),
        Panel=type("Panel", (Widget,), {}), Drawable=type("Drawable", (Widget,), {}),
        Scrollable=type("Scrollable", (Widget,), {}), StackLayout=type("StackLayout", (Widget,), {}),
        TableLayout=type("TableLayout", (Widget,), {}), TableRow=type("TableRow", (Widget,), {}),
        SegmentedButton=type("SegmentedButton", (Widget,), {}),
        ButtonSegmentedItem=type("ButtonSegmentedItem", (Widget,), {}),
        TableCell=TableCell, StackLayoutItem=StackLayoutItem, MessageBox=MessageBox,
        Orientation=Enum("Orientation", ["Horizontal", "Vertical"]),
        VerticalAlignment=Enum("VerticalAlignment", ["Top", "Center", "Bottom", "Stretch"]),
        HorizontalAlignment=Enum("HorizontalAlignment", ["Left", "Center", "Right", "Stretch"]),
        SegmentedSelectionMode=Enum("SegmentedSelectionMode", ["None", "Single", "Multiple"]),
        WrapMode=Enum("WrapMode", ["None", "Word", "Character"]),
        BorderType=Enum("BorderType", ["Bezel", "Line", "None"]),
        MessageBoxButtons=Enum("MessageBoxButtons", ["OK", "OKCancel", "YesNo", "YesNoCancel"]),
        MessageBoxType=Enum("MessageBoxType", ["Information", "Warning", "Error", "Question"]),
        MessageBoxDefaultButton=Enum("MessageBoxDefaultButton", ["Default", "OK", "Yes", "No", "Cancel"]),
        DialogResult=Enum("DialogResult", ["None", "Ok", "Cancel", "Yes", "No"]),
        Keys=keys,
    )
    sysc = types.SimpleNamespace(ControlText=EtoColor(0.1, 0.1, 0.1, 1.0), ControlBackground=EtoColor(1, 1, 1, 1.0),
                                 Highlight=EtoColor(0.2, 0.4, 0.9, 1.0))
    drawing = _module("Eto.Drawing", Color=EtoColor, SystemColors=sysc, Size=lambda w, h: (w, h),
                      Padding=lambda *a: a, Font=lambda *a: ("Font",) + a,
                      SystemFont=Enum("SystemFont", ["Default", "Bold"]))
    eto = _module("Eto", Forms=forms, Drawing=drawing)
    mods = {"System": system, "System.Drawing": s_drawing, "System.Collections": s_coll,
            "System.Collections.Generic": s_generic, "Rhino": rhino, "Rhino.Display": display,
            "Rhino.Geometry": geometry, "Rhino.UI": rhino_ui, "Eto": eto, "Eto.Forms": forms, "Eto.Drawing": drawing}
    sys.modules.update(mods)
    for n in ("ui.conduit", "ui.panel"):
        sys.modules.pop(n, None)

    def restore() -> None:
        for n, m in saved.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m
        for n in ("ui.conduit", "ui.panel"):
            sys.modules.pop(n, None)
        sys.modules.update(ui_saved)
    return restore
