"""Minimal, permissive Eto.Forms / Eto.Drawing / Rhino.UI fakes.

Goal: let UI code *construct and wire* its controls in tests (no rendering). Any capitalised name on
these modules resolves to a generic control/value class. Controls:
  * accept constructor args/kwargs and arbitrary property assignment;
  * expose events (Click, CheckedChanged, SelectionChanged, ... any name in EVENT_NAMES or ending in a
    known suffix) as FakeEvent supporting += / -= and ``.fire(sender, args)`` for tests;
  * expose collections (Items, Rows, Cells, Columns, Controls, Children, Items) as lists with .Add();
  * Show()/Close()/Invalidate()/Focus() are recorded no-ops.
Reading an attribute that was never set (and is not an event/collection) raises AttributeError, so
typos still fail tests. Static analysis of real Eto usage is done by pyright with Eto-stubs, not here.
"""
from __future__ import annotations

import types
from typing import Any, Dict, List

from ._base import FakeEvent

EVENT_NAMES = {
    "Click", "CheckedChanged", "TextChanged", "SelectionChanged", "SelectedIndexChanged", "SelectedValueChanged",
    "CellDoubleClick", "CellClick", "CellFormatting", "CellEdited", "Closed", "Closing", "Shown", "Load",
    "LoadComplete", "KeyDown", "KeyUp", "MouseDown", "MouseUp", "MouseMove", "MouseDoubleClick", "MouseEnter",
    "MouseLeave", "Paint", "ValueChanged", "SizeChanged", "GotFocus", "LostFocus", "Executed", "ItemClick",
    "SelectedItemsChanged", "ColumnHeaderClick", "Activated", "UnLoad", "DocumentLoaded", "Navigated",
}
COLLECTION_NAMES = {"Items", "Rows", "Cells", "Columns", "Controls", "Children", "Commands", "SelectedRows"}


class _Collection(list):
    def Add(self, *items: Any) -> Any:
        for it in items:
            self.append(it)
        return items[0] if items else None

    def AddRange(self, items: Any) -> None:
        self.extend(items)

    def Clear(self) -> None:
        del self[:]

    def Remove(self, item: Any) -> bool:
        if item in self:
            self.remove(item)
            return True
        return False

    @property
    def Count(self) -> int:
        return len(self)


class _LooseMeta(type):
    """Class-level attribute access (enums, SystemColors.ControlText, Fonts...) yields a named EtoObject."""

    def __getattr__(cls, name: str) -> Any:
        if name.startswith("_") or not name[:1].isupper():
            raise AttributeError(name)
        val = EtoObject(name="{}.{}".format(cls.__name__, name))
        type.__setattr__(cls, name, val)
        return val


class EtoObject(metaclass=_LooseMeta):
    calls: List[Any]

    def __init__(self, *args: Any, **kwargs: Any):
        object.__setattr__(self, "_props", {})
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "args", args)
        for k, v in kwargs.items():
            setattr(self, k, v)

    def __setattr__(self, name: str, value: Any) -> None:
        self._props[name] = value

    def __getattr__(self, name: str) -> Any:
        props = object.__getattribute__(self, "_props")
        if name in props:
            return props[name]
        if name in EVENT_NAMES:
            ev = FakeEvent("Eto.{}.{}".format(type(self).__name__, name))
            props[name] = ev
            return ev
        if name in COLLECTION_NAMES:
            col = _Collection()
            props[name] = col
            return col
        if name in ("Show", "ShowModal", "Close", "Invalidate", "Focus", "BringToFront", "Minimize",
                    "Dispose", "SuspendLayout", "ResumeLayout", "ReloadData", "ScrollToRow", "UnselectAll",
                    "SelectRow", "Create", "AddRow", "AddSeparateRow", "BeginVertical", "EndVertical",
                    "BeginHorizontal", "EndHorizontal", "AddSpace", "AddCentered", "AddAutoSized",
                    "Add", "Update", "Remove", "ShowModalAsync", "Clear"):
            def _call(*a: Any, **k: Any) -> Any:
                self.calls.append((name, a, k))
                if name in ("BeginVertical", "BeginHorizontal"):
                    return EtoObject()
                return None
            return _call
        raise AttributeError("{} has no attribute {!r} (fake Eto: set it first)".format(type(self).__name__, name))

    def __repr__(self) -> str:
        return "<fake {}>".format(type(self).__name__)


class _LooseModule(types.ModuleType):
    """Any capitalised attribute becomes a generic EtoObject subclass (cached)."""

    def __init__(self, name: str, overrides: Dict[str, Any] = None):  # type: ignore[assignment]
        super().__init__(name)
        self._cache: Dict[str, Any] = dict(overrides or {})

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        cache = self.__dict__["_cache"]
        if name in cache:
            return cache[name]
        if not name[:1].isupper():
            raise AttributeError(name)
        cls = type(name, (EtoObject,), {})
        cache[name] = cls
        return cls


class EtoColor:
    """Eto.Drawing.Color: float components 0..1; Color(r, g, b[, a]) and Color.FromArgb(r, g, b[, a]) (0..255)."""

    def __init__(self, r: float = 0.0, g: float = 0.0, b: float = 0.0, a: float = 1.0):
        self.R, self.G, self.B, self.A = float(r), float(g), float(b), float(a)

    @staticmethod
    def FromArgb(*args: int) -> "EtoColor":
        if len(args) == 4:
            r, g, b, a = args
        else:
            r, g, b = args[:3]
            a = 255
        return EtoColor(r / 255.0, g / 255.0, b / 255.0, a / 255.0)

    @staticmethod
    def FromGrayscale(v: float, a: float = 1.0) -> "EtoColor":
        return EtoColor(v, v, v, a)

    @property
    def Rb(self) -> int:
        return int(round(self.R * 255))

    @property
    def Gb(self) -> int:
        return int(round(self.G * 255))

    @property
    def Bb(self) -> int:
        return int(round(self.B * 255))

    @property
    def Ab(self) -> int:
        return int(round(self.A * 255))

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, EtoColor) and (self.R, self.G, self.B, self.A) == (o.R, o.G, o.B, o.A)

    def __hash__(self) -> int:
        return hash((self.R, self.G, self.B, self.A))

    def __repr__(self) -> str:
        return "EtoColor({:.3f},{:.3f},{:.3f},{:.3f})".format(self.R, self.G, self.B, self.A)


class _ColorTable:
    """Eto.Drawing.Colors / SystemColors: any member is a Color (dark text / light backgrounds)."""

    _DARK = ("Text", "ControlText", "WindowText", "HighlightText", "Black", "DisabledText")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in ("Transparent",):
            return EtoColor(0, 0, 0, 0)
        if any(name.endswith(d) for d in self._DARK):
            return EtoColor(0.1, 0.1, 0.1)
        if name in ("Highlight", "Blue", "Selection"):
            return EtoColor(0.16, 0.38, 0.84)
        return EtoColor(0.96, 0.96, 0.96)


class _Fonts:
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return EtoObject(name="SystemFont." + name)


def make_modules() -> Dict[str, types.ModuleType]:
    eto = types.ModuleType("Eto")
    forms = _LooseModule("Eto.Forms")
    drawing = _LooseModule("Eto.Drawing", {"Colors": _ColorTable(), "SystemColors": _ColorTable(),
                                           "Color": EtoColor, "SystemFont": _Fonts()})
    eto.Forms = forms  # type: ignore[attr-defined]
    eto.Drawing = drawing  # type: ignore[attr-defined]
    rui = _LooseModule("Rhino.UI")
    return {"Eto": eto, "Eto.Forms": forms, "Eto.Drawing": drawing, "Rhino.UI": rui}
