"""Shared building blocks of the fake RhinoCommon: .NET-like enums, events, Guid, Color, collections.

These mimic how RhinoCommon objects *look from Python 3 under pythonnet* (Rhino 8 CPython):
  * enums print as their member name (``str(ObjectMode.Locked) == "Locked"``) and compare/int() like ints;
  * events are attributes supporting ``+=`` / ``-=`` with a Python callable ``handler(sender, e)``;
    removing a handler that was never added raises ValueError (pythonnet: "unknown event handler");
    exceptions raised by handlers are swallowed (RhinoCommon raises events through SafeInvoke) but
    recorded in ``HANDLER_ERRORS`` so tests can assert that no handler failed;
  * Guid is a value type with lowercase ``str()``.
"""
from __future__ import annotations

import traceback
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

HANDLER_ERRORS: List[Tuple[str, str]] = []   # (event name, formatted traceback)


# --------------------------------------------------------------------------------------- enums
class EnumValue(int):
    """An int that prints as its .NET member name (pythonnet 3 behaviour)."""

    _enum_name = ""
    _member = ""

    def __new__(cls, value: int, enum_name: str = "", member: str = "") -> "EnumValue":
        obj = int.__new__(cls, value)
        obj._enum_name = enum_name
        obj._member = member
        return obj

    def __str__(self) -> str:
        return self._member or int.__repr__(self)

    def __repr__(self) -> str:
        return "<{}.{}: {}>".format(self._enum_name, self._member, int(self))

    def ToString(self) -> str:
        return str(self)

    def HasFlag(self, other: int) -> bool:
        return (int(self) & int(other)) == int(other)

    def __or__(self, other: Any) -> "EnumValue":   # flags enums (ObjectType)
        v = int(self) | int(other)
        return EnumValue(v, self._enum_name, "{}, {}".format(self._member, getattr(other, "_member", other)))

    def __and__(self, other: Any) -> int:
        return int(self) & int(other)


def make_enum(name: str, members: Dict[str, int]) -> type:
    attrs: Dict[str, Any] = {k: EnumValue(v, name, k) for k, v in members.items()}
    attrs["_members"] = dict(members)

    def _from_int(cls: Any, value: int) -> EnumValue:
        for k, v in cls._members.items():
            if v == value:
                return getattr(cls, k)
        return EnumValue(value, cls.__name__, str(value))

    attrs["from_int"] = classmethod(_from_int)
    return type(name, (object,), attrs)


# --------------------------------------------------------------------------------------- events
class FakeEvent:
    """pythonnet-like event binding. Used as a class attribute (static events) or instance attribute."""

    def __init__(self, name: str = "event"):
        self.name = name
        self._handlers: List[Callable[..., Any]] = []

    def __iadd__(self, handler: Callable[..., Any]) -> "FakeEvent":
        if not callable(handler):
            raise TypeError("event handler must be callable")
        # pythonnet wraps every += in a new delegate, so adding the same callable twice registers it twice.
        self._handlers.append(handler)
        return self

    def __isub__(self, handler: Callable[..., Any]) -> "FakeEvent":
        for i, h in enumerate(self._handlers):
            if h is handler or h == handler:
                del self._handlers[i]
                return self
        raise ValueError("unknown event handler")

    def fire(self, sender: Any, args: Any) -> None:
        for h in list(self._handlers):
            try:
                h(sender, args)
            except Exception:  # SafeInvoke semantics: never propagate into Rhino
                HANDLER_ERRORS.append((self.name, traceback.format_exc()))

    @property
    def handler_count(self) -> int:
        return len(self._handlers)

    def clear(self) -> None:
        self._handlers = []


# --------------------------------------------------------------------------------------- System.Guid
class Guid:
    """System.Guid: value semantics, lowercase str(), Guid(str) / Guid.NewGuid() / Guid.Empty / Guid.Parse."""

    Empty: "Guid"

    __slots__ = ("_u",)

    def __init__(self, value: Any = None):
        if value is None:
            self._u = uuid.UUID(int=0)
        elif isinstance(value, Guid):
            self._u = value._u
        elif isinstance(value, uuid.UUID):
            self._u = value
        else:
            self._u = uuid.UUID(str(value).strip().strip("{}"))  # raises ValueError like FormatException

    @staticmethod
    def NewGuid() -> "Guid":
        return Guid(uuid.uuid4())

    @staticmethod
    def Parse(s: str) -> "Guid":
        return Guid(s)

    @staticmethod
    def TryParse(s: str) -> Tuple[bool, "Guid"]:
        try:
            return True, Guid(s)
        except (ValueError, TypeError):
            return False, Guid()

    def __str__(self) -> str:
        return str(self._u)

    def ToString(self) -> str:
        return str(self._u)

    def __repr__(self) -> str:
        return "<System.Guid {}>".format(self._u)

    def __eq__(self, other: Any) -> bool:
        return isinstance(other, Guid) and other._u == self._u

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return hash(self._u)

    def Equals(self, other: Any) -> bool:
        return self == other


Guid.Empty = Guid()


# --------------------------------------------------------------------------------------- System.Drawing.Color
class Color:
    """System.Drawing.Color (A, R, G, B bytes). Color.FromArgb(r,g,b) / (a,r,g,b) / (alpha, Color)."""

    __slots__ = ("A", "R", "G", "B", "Name")

    def __init__(self, a: int = 0, r: int = 0, g: int = 0, b: int = 0, name: str = ""):
        self.A, self.R, self.G, self.B = int(a), int(r), int(g), int(b)
        self.Name = name or "ff{:02x}{:02x}{:02x}".format(self.R, self.G, self.B)

    @staticmethod
    def FromArgb(*args: Any) -> "Color":
        if len(args) == 1:
            v = int(args[0]) & 0xFFFFFFFF
            return Color((v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255)
        if len(args) == 2:
            alpha, base = args
            return Color(alpha, base.R, base.G, base.B)
        if len(args) == 3:
            return Color(255, *args)
        if len(args) == 4:
            return Color(*args)
        raise TypeError("FromArgb expects 1-4 arguments")

    def ToArgb(self) -> int:
        v = (self.A << 24) | (self.R << 16) | (self.G << 8) | self.B
        return v - (1 << 32) if v >= (1 << 31) else v

    @property
    def IsEmpty(self) -> bool:
        return self.A == 0 and self.R == 0 and self.G == 0 and self.B == 0 and self.Name == "0"

    def __eq__(self, other: Any) -> bool:
        return isinstance(other, Color) and (self.A, self.R, self.G, self.B) == (other.A, other.R, other.G, other.B)

    def __hash__(self) -> int:
        return hash((self.A, self.R, self.G, self.B))

    def __repr__(self) -> str:
        return "Color [A={}, R={}, G={}, B={}]".format(self.A, self.R, self.G, self.B)


_NAMED = {
    "Black": (0, 0, 0), "White": (255, 255, 255), "Red": (255, 0, 0), "Green": (0, 128, 0), "Blue": (0, 0, 255),
    "Orange": (255, 165, 0), "Gray": (128, 128, 128), "LightGray": (211, 211, 211), "DarkGray": (169, 169, 169),
    "Yellow": (255, 255, 0), "Lime": (0, 255, 0), "Cyan": (0, 255, 255), "Magenta": (255, 0, 255),
}
for _n, (_r, _g, _b) in _NAMED.items():
    setattr(Color, _n, Color(255, _r, _g, _b, _n))
Color.Empty = Color(0, 0, 0, 0, "0")  # type: ignore[attr-defined]
Color.Transparent = Color(0, 255, 255, 255, "Transparent")  # type: ignore[attr-defined]


# --------------------------------------------------------------------------------------- collections
class NameValueCollection:
    """System.Collections.Specialized.NameValueCollection (only what RhinoCommon user strings need)."""

    def __init__(self, items: Optional[Dict[str, str]] = None):
        self._d: Dict[str, str] = dict(items or {})

    @property
    def AllKeys(self) -> List[str]:
        return list(self._d.keys())

    @property
    def Count(self) -> int:
        return len(self._d)

    def Get(self, key: Any) -> Optional[str]:
        if isinstance(key, int):
            return list(self._d.values())[key]
        return self._d.get(key)

    def GetKey(self, index: int) -> str:
        return list(self._d.keys())[index]

    def __getitem__(self, key: Any) -> Optional[str]:
        return self.Get(key)

    def __iter__(self) -> Iterator[str]:
        return iter(list(self._d.keys()))

    def __len__(self) -> int:
        return len(self._d)


class NetList(list):
    """System.Collections.Generic.List[T]: a Python list with .Add/.Count/.ToArray."""

    def Add(self, item: Any) -> None:
        self.append(item)

    def AddRange(self, items: Any) -> None:
        self.extend(items)

    @property
    def Count(self) -> int:
        return len(self)

    def ToArray(self) -> List[Any]:
        return list(self)

    def Clear(self) -> None:
        del self[:]


class _GenericList:
    """Supports ``List[Guid]()`` and ``List[Guid](iterable)`` like pythonnet generics."""

    def __getitem__(self, _t: Any) -> Callable[..., NetList]:
        def make(items: Any = None) -> NetList:
            return NetList(items or [])
        return make

    def __call__(self, items: Any = None) -> NetList:
        return NetList(items or [])


GenericList = _GenericList()


class PointF:
    __slots__ = ("X", "Y")

    def __init__(self, x: float = 0.0, y: float = 0.0):
        self.X, self.Y = float(x), float(y)


class Rectangle:
    """System.Drawing.Rectangle(x, y, width, height)."""

    def __init__(self, x: int = 0, y: int = 0, width: int = 0, height: int = 0):
        self.X, self.Y, self.Width, self.Height = int(x), int(y), int(width), int(height)

    @property
    def Left(self) -> int:
        return self.X

    @property
    def Top(self) -> int:
        return self.Y

    @property
    def Right(self) -> int:
        return self.X + self.Width

    @property
    def Bottom(self) -> int:
        return self.Y + self.Height
