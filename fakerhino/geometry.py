"""Fake Rhino.Geometry: value types, transforms and a small set of geometry classes.

Names, members and static factories follow RhinoCommon (so code under test reads like real Rhino code),
but the math is deliberately simple:
  * Brep / Extrusion are polyhedra (planar faces). Area/volume are exact for polyhedra.
  * Curves are polylines over their points; NurbsCurve evaluation uses the control polygon.
  * SubD is its control-net mesh. Text bbox is an approximate rectangle.
  * Serialization (CommonObject.ToJSON / FromJSON) uses the real RhinoCommon *envelope*
    {"version":10000,"archive3dm":..,"opennurbs":..,"data":"<base64>"} but the base64 payload is a
    deterministic JSON of the fake object's state, NOT an openNURBS archive.
"""
from __future__ import annotations

import base64
import copy
import json
import math
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from ._base import Guid, NameValueCollection, make_enum

# ObjectType lives in Rhino.DocObjects; defined here to avoid an import cycle and re-exported there.
ObjectType = make_enum("ObjectType", {
    "None": 0, "Point": 1, "PointSet": 2, "Curve": 4, "Surface": 8, "Brep": 16, "Mesh": 32, "Light": 256,
    "Annotation": 512, "InstanceDefinition": 2048, "InstanceReference": 4096, "TextDot": 8192, "Grip": 16384,
    "Detail": 32768, "Hatch": 65536, "MorphControl": 131072, "SubD": 262144, "BrepLoop": 524288,
    "PolysrfFilter": 2097152, "EdgeFilter": 4194304, "PolyedgeFilter": 8388608, "MeshVertex": 16777216,
    "MeshEdge": 33554432, "MeshFace": 67108864, "Cage": 134217728, "Phantom": 268435456,
    "ClipPlane": 536870912, "Extrusion": 1073741824, "AnyObject": 4294967295,
})

MeshType = make_enum("MeshType", {"Default": 0, "Render": 1, "Analysis": 2, "Preview": 3, "Any": 4})

ARCHIVE_3DM = 80
OPENNURBS = 2180000000  # fake openNURBS version number in the JSON envelope


def _f(v: float) -> float:
    return float(v)


# ============================================================================== value types
class Point3d:
    __slots__ = ("X", "Y", "Z")

    def __init__(self, x: Any = 0.0, y: float = 0.0, z: float = 0.0):
        if hasattr(x, "X"):
            self.X, self.Y, self.Z = _f(x.X), _f(x.Y), _f(x.Z)
        else:
            self.X, self.Y, self.Z = _f(x), _f(y), _f(z)

    Origin: "Point3d"
    Unset: "Point3d"

    def __add__(self, o: Any) -> "Point3d":
        return Point3d(self.X + o.X, self.Y + o.Y, self.Z + o.Z)

    def __sub__(self, o: Any) -> Any:
        if isinstance(o, Point3d):
            return Vector3d(self.X - o.X, self.Y - o.Y, self.Z - o.Z)
        return Point3d(self.X - o.X, self.Y - o.Y, self.Z - o.Z)

    def __mul__(self, s: float) -> "Point3d":
        return Point3d(self.X * s, self.Y * s, self.Z * s)

    __rmul__ = __mul__

    def __truediv__(self, s: float) -> "Point3d":
        return Point3d(self.X / s, self.Y / s, self.Z / s)

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Point3d) and (self.X, self.Y, self.Z) == (o.X, o.Y, o.Z)

    def __hash__(self) -> int:
        return hash((self.X, self.Y, self.Z))

    def __getitem__(self, i: int) -> float:
        return (self.X, self.Y, self.Z)[i]

    def __repr__(self) -> str:
        return "{},{},{}".format(self.X, self.Y, self.Z)

    def DistanceTo(self, o: "Point3d") -> float:
        return math.sqrt((self.X - o.X) ** 2 + (self.Y - o.Y) ** 2 + (self.Z - o.Z) ** 2)

    def Transform(self, xform: "Transform") -> None:
        p = xform._apply(self)
        self.X, self.Y, self.Z = p.X, p.Y, p.Z

    @property
    def IsValid(self) -> bool:
        return all(math.isfinite(v) and abs(v) < 1e300 for v in (self.X, self.Y, self.Z))


Point3d.Origin = Point3d(0, 0, 0)
Point3d.Unset = Point3d(-1.23432101234321e308, -1.23432101234321e308, -1.23432101234321e308)


class Point2d:
    __slots__ = ("X", "Y")

    def __init__(self, x: float = 0.0, y: float = 0.0):
        self.X, self.Y = float(x), float(y)

    def __repr__(self) -> str:
        return "{},{}".format(self.X, self.Y)


class Point3f:
    __slots__ = ("X", "Y", "Z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0):
        self.X, self.Y, self.Z = _f(x), _f(y), _f(z)

    def __repr__(self) -> str:
        return "{},{},{}".format(self.X, self.Y, self.Z)


class Vector3d:
    __slots__ = ("X", "Y", "Z")

    def __init__(self, x: Any = 0.0, y: float = 0.0, z: float = 0.0):
        if hasattr(x, "X"):
            self.X, self.Y, self.Z = _f(x.X), _f(x.Y), _f(x.Z)
        else:
            self.X, self.Y, self.Z = _f(x), _f(y), _f(z)

    XAxis: "Vector3d"
    YAxis: "Vector3d"
    ZAxis: "Vector3d"
    Zero: "Vector3d"

    @property
    def Length(self) -> float:
        return math.sqrt(self.X ** 2 + self.Y ** 2 + self.Z ** 2)

    def Unitize(self) -> bool:
        n = self.Length
        if n == 0:
            return False
        self.X, self.Y, self.Z = self.X / n, self.Y / n, self.Z / n
        return True

    def __add__(self, o: Any) -> "Vector3d":
        return Vector3d(self.X + o.X, self.Y + o.Y, self.Z + o.Z)

    def __sub__(self, o: Any) -> "Vector3d":
        return Vector3d(self.X - o.X, self.Y - o.Y, self.Z - o.Z)

    def __mul__(self, s: Any) -> Any:
        if isinstance(s, Vector3d):
            return self.X * s.X + self.Y * s.Y + self.Z * s.Z
        return Vector3d(self.X * s, self.Y * s, self.Z * s)

    __rmul__ = __mul__

    def __neg__(self) -> "Vector3d":
        return Vector3d(-self.X, -self.Y, -self.Z)

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Vector3d) and (self.X, self.Y, self.Z) == (o.X, o.Y, o.Z)

    def __hash__(self) -> int:
        return hash((self.X, self.Y, self.Z))

    def __getitem__(self, i: int) -> float:
        return (self.X, self.Y, self.Z)[i]

    def __repr__(self) -> str:
        return "{},{},{}".format(self.X, self.Y, self.Z)

    @staticmethod
    def CrossProduct(a: "Vector3d", b: "Vector3d") -> "Vector3d":
        return Vector3d(a.Y * b.Z - a.Z * b.Y, a.Z * b.X - a.X * b.Z, a.X * b.Y - a.Y * b.X)


Vector3d.XAxis = Vector3d(1, 0, 0)
Vector3d.YAxis = Vector3d(0, 1, 0)
Vector3d.ZAxis = Vector3d(0, 0, 1)
Vector3d.Zero = Vector3d(0, 0, 0)


class Interval:
    __slots__ = ("T0", "T1")

    def __init__(self, t0: float = 0.0, t1: float = 0.0):
        self.T0, self.T1 = _f(t0), _f(t1)

    @property
    def Length(self) -> float:
        return self.T1 - self.T0

    @property
    def Mid(self) -> float:
        return 0.5 * (self.T0 + self.T1)

    @property
    def Min(self) -> float:
        return min(self.T0, self.T1)

    @property
    def Max(self) -> float:
        return max(self.T0, self.T1)

    def ParameterAt(self, normalized: float) -> float:
        return self.T0 + normalized * (self.T1 - self.T0)


class Line:
    __slots__ = ("From", "To")

    def __init__(self, a: Point3d, b: Point3d):
        self.From, self.To = Point3d(a), Point3d(b)

    @property
    def Length(self) -> float:
        return self.From.DistanceTo(self.To)


class Plane:
    def __init__(self, origin: Optional[Point3d] = None, xaxis: Optional[Vector3d] = None,
                 yaxis: Optional[Vector3d] = None):
        self.Origin = Point3d(origin) if origin is not None else Point3d(0, 0, 0)
        if xaxis is not None and yaxis is None:
            # Plane(Point3d origin, Vector3d normal): x axis is some perpendicular of the normal
            n = Vector3d(xaxis)
            n.Unitize()
            ref = Vector3d(0, 0, 1) if abs(n.Z) < 0.9 else Vector3d(0, 1, 0)
            x = Vector3d.CrossProduct(ref, n) if abs(n.Z) < 0.9 else Vector3d(1, 0, 0) * (1 if n.Z > 0 else -1)
            x.Unitize()
            yaxis = Vector3d.CrossProduct(n, x)
        else:
            x = Vector3d(xaxis) if xaxis is not None else Vector3d(1, 0, 0)
        y = Vector3d(yaxis) if yaxis is not None else Vector3d(0, 1, 0)
        x.Unitize()
        z = Vector3d.CrossProduct(x, y)
        z.Unitize()
        y = Vector3d.CrossProduct(z, x)
        self.XAxis, self.YAxis, self.ZAxis = x, y, z

    WorldXY: "Plane"

    @property
    def Normal(self) -> Vector3d:
        return Vector3d(self.ZAxis)

    def PointAt(self, u: float, v: float, w: float = 0.0) -> Point3d:
        o, x, y, z = self.Origin, self.XAxis, self.YAxis, self.ZAxis
        return Point3d(o.X + u * x.X + v * y.X + w * z.X, o.Y + u * x.Y + v * y.Y + w * z.Y,
                       o.Z + u * x.Z + v * y.Z + w * z.Z)

    def Transform(self, xform: "Transform") -> bool:
        o = xform._apply(self.Origin)
        px = xform._apply(self.Origin + self.XAxis)
        py = xform._apply(self.Origin + self.YAxis)
        new = Plane(o, px - o, py - o)
        self.Origin, self.XAxis, self.YAxis, self.ZAxis = new.Origin, new.XAxis, new.YAxis, new.ZAxis
        return True

    def _state(self) -> List[List[float]]:
        return [_xyz(self.Origin), _xyz(self.XAxis), _xyz(self.YAxis)]

    @staticmethod
    def _from_state(s: List[List[float]]) -> "Plane":
        return Plane(Point3d(*s[0]), Vector3d(*s[1]), Vector3d(*s[2]))


Plane.WorldXY = Plane()


class Polyline(list):
    """Rhino.Geometry.Polyline: a list of Point3d with .Add / .Count / indexer."""

    def __init__(self, points: Optional[Iterable[Any]] = None):
        super().__init__(Point3d(p) for p in (points or []))

    def Add(self, *args: Any) -> None:
        self.append(Point3d(*args) if len(args) == 3 else Point3d(args[0]))

    @property
    def Count(self) -> int:
        return len(self)

    @property
    def IsClosed(self) -> bool:
        return len(self) > 2 and self[0].DistanceTo(self[-1]) < 1e-12

    @property
    def Length(self) -> float:
        return sum(self[i].DistanceTo(self[i + 1]) for i in range(len(self) - 1))


class Circle:
    def __init__(self, a: Any, b: Any = None, c: Any = None):
        # Circle(Point3d center, double radius) | Circle(Plane plane, double radius) | Circle(Plane, Point3d, r)
        if isinstance(a, Plane):
            self.Plane = Plane(a.Origin, a.XAxis, a.YAxis)
            self.Radius = float(b)
        else:
            self.Plane = Plane(Point3d(a), Vector3d(1, 0, 0), Vector3d(0, 1, 0))
            self.Radius = float(b)

    @property
    def Center(self) -> Point3d:
        return Point3d(self.Plane.Origin)

    def ToPoints(self, n: int = 32) -> List[Point3d]:
        """Fake-only: n-gon through the circle (includes the 4 quadrant points when n % 4 == 0)."""
        return [self.Plane.PointAt(self.Radius * math.cos(2 * math.pi * i / n),
                                   self.Radius * math.sin(2 * math.pi * i / n)) for i in range(n)]


class Cylinder:
    def __init__(self, baseCircle: Circle, height: float):
        self.BaseCircle = baseCircle
        self.Height1 = 0.0
        self.Height2 = float(height)

    @property
    def TotalHeight(self) -> float:
        return self.Height2 - self.Height1


class BoundingBox:
    def __init__(self, *args: Any):
        if len(args) == 2:
            a, b = args
            self.Min, self.Max = Point3d(a), Point3d(b)
        elif len(args) == 6:
            self.Min, self.Max = Point3d(*args[:3]), Point3d(*args[3:])
        elif len(args) == 1:  # iterable of points
            pts = list(args[0])
            if not pts:
                self.Min, self.Max = Point3d(1, 1, 1), Point3d(-1, -1, -1)
            else:
                self.Min = Point3d(min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts))
                self.Max = Point3d(max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts))
        else:
            self.Min, self.Max = Point3d(1, 1, 1), Point3d(-1, -1, -1)

    Empty: "BoundingBox"
    Unset: "BoundingBox"

    @property
    def IsValid(self) -> bool:
        return self.Min.X <= self.Max.X and self.Min.Y <= self.Max.Y and self.Min.Z <= self.Max.Z

    @property
    def Center(self) -> Point3d:
        return Point3d((self.Min.X + self.Max.X) / 2, (self.Min.Y + self.Max.Y) / 2, (self.Min.Z + self.Max.Z) / 2)

    @property
    def Diagonal(self) -> Vector3d:
        return self.Max - self.Min

    def GetCorners(self) -> List[Point3d]:
        a, b = self.Min, self.Max
        return [Point3d(a.X, a.Y, a.Z), Point3d(b.X, a.Y, a.Z), Point3d(b.X, b.Y, a.Z), Point3d(a.X, b.Y, a.Z),
                Point3d(a.X, a.Y, b.Z), Point3d(b.X, a.Y, b.Z), Point3d(b.X, b.Y, b.Z), Point3d(a.X, b.Y, b.Z)]

    def _union_inplace(self, other: Any) -> None:
        if isinstance(other, Point3d):
            other = BoundingBox(other, other)
        if not other.IsValid:
            return
        if not self.IsValid:
            self.Min, self.Max = Point3d(other.Min), Point3d(other.Max)
            return
        self.Min = Point3d(min(self.Min.X, other.Min.X), min(self.Min.Y, other.Min.Y), min(self.Min.Z, other.Min.Z))
        self.Max = Point3d(max(self.Max.X, other.Max.X), max(self.Max.Y, other.Max.Y), max(self.Max.Z, other.Max.Z))

    @staticmethod
    def _union_static(a: "BoundingBox", b: "BoundingBox") -> "BoundingBox":
        r = BoundingBox(a.Min, a.Max) if a.IsValid else BoundingBox()
        r._union_inplace(b)
        return r

    Union = None  # replaced below by a descriptor: bbox.Union(other) and BoundingBox.Union(a, b)

    def Inflate(self, amount: float) -> None:
        self.Min = Point3d(self.Min.X - amount, self.Min.Y - amount, self.Min.Z - amount)
        self.Max = Point3d(self.Max.X + amount, self.Max.Y + amount, self.Max.Z + amount)

    def Contains(self, p: Point3d) -> bool:
        return (self.Min.X <= p.X <= self.Max.X and self.Min.Y <= p.Y <= self.Max.Y
                and self.Min.Z <= p.Z <= self.Max.Z)

    def Transform(self, xform: "Transform") -> bool:
        if not self.IsValid:
            return False
        nb = BoundingBox([xform._apply(c) for c in self.GetCorners()])
        self.Min, self.Max = nb.Min, nb.Max
        return True

    def __repr__(self) -> str:
        return "BoundingBox({!r} - {!r})".format(self.Min, self.Max)


class _UnionDescriptor:
    def __get__(self, inst: Any, owner: Any) -> Any:
        if inst is None:
            return BoundingBox._union_static
        return inst._union_inplace


BoundingBox.Union = _UnionDescriptor()  # type: ignore[assignment]
BoundingBox.Empty = BoundingBox()
BoundingBox.Unset = BoundingBox()


class Transform:
    """4x4 row-major matrix. Transform * Transform and Transform * Point3d like RhinoCommon."""

    def __init__(self, diagonal: float = 0.0):
        self._m = [[0.0] * 4 for _ in range(4)]
        for i in range(4):
            self._m[i][i] = float(diagonal)

    @staticmethod
    def _from(m: Sequence[Sequence[float]]) -> "Transform":
        t = Transform()
        t._m = [[float(v) for v in row] for row in m]
        return t

    @staticmethod
    def Identity_() -> "Transform":
        return Transform(1.0)

    Identity: "Transform"

    @staticmethod
    def Translation(*args: Any) -> "Transform":
        v = args[0] if len(args) == 1 else Vector3d(*args)
        t = Transform(1.0)
        t._m[0][3], t._m[1][3], t._m[2][3] = v.X, v.Y, v.Z
        return t

    @staticmethod
    def Scale(anchor: Any, *factors: float) -> "Transform":
        """Scale(Point3d anchor, factor) | Scale(Plane plane, xScale, yScale, zScale)."""
        if len(factors) == 3 and isinstance(anchor, Plane):
            pl = anchor
            # change of basis: world -> plane coords, scale, back
            axes = [pl.XAxis, pl.YAxis, pl.ZAxis]
            o = pl.Origin
            m = [[0.0] * 4 for _ in range(4)]
            for i in range(3):
                for j in range(3):
                    m[i][j] = sum(getattr(axes[k], "XYZ"[i]) * factors[k] * getattr(axes[k], "XYZ"[j])
                                  for k in range(3))
            op = [o.X, o.Y, o.Z]
            for i in range(3):
                m[i][3] = op[i] - sum(m[i][j] * op[j] for j in range(3))
            m[3][3] = 1.0
            return Transform._from(m)
        factor = float(factors[0])
        a = anchor.Origin if isinstance(anchor, Plane) else anchor
        t = Transform(1.0)
        for i in range(3):
            t._m[i][i] = factor
        t._m[0][3], t._m[1][3], t._m[2][3] = a.X * (1 - factor), a.Y * (1 - factor), a.Z * (1 - factor)
        return t

    @staticmethod
    def Rotation(angle: float, axis: Vector3d, center: Point3d) -> "Transform":
        u = Vector3d(axis)
        u.Unitize()
        c, s = math.cos(angle), math.sin(angle)
        x, y, z = u.X, u.Y, u.Z
        r = [[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
             [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
             [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]]
        t = Transform(1.0)
        for i in range(3):
            for j in range(3):
                t._m[i][j] = r[i][j]
        cp = [center.X, center.Y, center.Z]
        for i in range(3):
            t._m[i][3] = cp[i] - sum(r[i][j] * cp[j] for j in range(3))
        return t

    @staticmethod
    def Multiply(a: "Transform", b: "Transform") -> "Transform":
        return a * b

    def __mul__(self, o: Any) -> Any:
        if isinstance(o, Transform):
            return Transform._from([[sum(self._m[i][k] * o._m[k][j] for k in range(4)) for j in range(4)]
                                    for i in range(4)])
        if isinstance(o, Point3d):
            return self._apply(o)
        if isinstance(o, Vector3d):
            m = self._m
            return Vector3d(m[0][0] * o.X + m[0][1] * o.Y + m[0][2] * o.Z,
                            m[1][0] * o.X + m[1][1] * o.Y + m[1][2] * o.Z,
                            m[2][0] * o.X + m[2][1] * o.Y + m[2][2] * o.Z)
        return NotImplemented

    def _apply(self, p: Any) -> Point3d:
        m = self._m
        x = m[0][0] * p.X + m[0][1] * p.Y + m[0][2] * p.Z + m[0][3]
        y = m[1][0] * p.X + m[1][1] * p.Y + m[1][2] * p.Z + m[1][3]
        z = m[2][0] * p.X + m[2][1] * p.Y + m[2][2] * p.Z + m[2][3]
        w = m[3][0] * p.X + m[3][1] * p.Y + m[3][2] * p.Z + m[3][3]
        if w != 1.0 and w != 0.0:
            x, y, z = x / w, y / w, z / w
        return Point3d(x, y, z)

    def TryGetInverse(self) -> Tuple[bool, "Transform"]:
        """pythonnet returns `out` parameters as a tuple: (bool, Transform)."""
        n = 4
        a = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(self._m)]
        for col in range(n):
            piv = max(range(col, n), key=lambda r: abs(a[r][col]))
            if abs(a[piv][col]) < 1e-14:
                return False, Transform()
            a[col], a[piv] = a[piv], a[col]
            pv = a[col][col]
            a[col] = [v / pv for v in a[col]]
            for r in range(n):
                if r != col:
                    f = a[r][col]
                    a[r] = [vr - f * vc for vr, vc in zip(a[r], a[col])]
        return True, Transform._from([row[n:] for row in a])

    def ToFloatArray(self, rowDominant: bool) -> List[float]:
        if rowDominant:
            return [float(v) for row in self._m for v in row]
        return [float(self._m[i][j]) for j in range(4) for i in range(4)]

    @property
    def IsIdentity(self) -> bool:
        return all(abs(self._m[i][j] - (1.0 if i == j else 0.0)) < 1e-12 for i in range(4) for j in range(4))

    def __getattr__(self, name: str) -> float:
        if len(name) == 3 and name[0] == "M" and name[1:].isdigit():
            return self._m[int(name[1])][int(name[2])]
        raise AttributeError(name)

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Transform) and self._m == o._m

    def __hash__(self) -> int:
        return hash(tuple(tuple(r) for r in self._m))


Transform.Identity = Transform(1.0)


def _xyz(p: Any) -> List[float]:
    return [float(p.X), float(p.Y), float(p.Z)]


def _pt(v: Sequence[float]) -> Point3d:
    return Point3d(v[0], v[1], v[2])


# ============================================================================== CommonObject & serialization
_REGISTRY: Dict[str, type] = {}


def _register(cls: type) -> type:
    _REGISTRY[cls.__name__] = cls
    return cls


class CommonObject:
    """Rhino.Runtime.CommonObject (fake). Subclasses implement _state() / _from_state()."""

    def _state(self) -> Dict[str, Any]:
        raise NotImplementedError

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "CommonObject":
        raise NotImplementedError

    def ToJSON(self, options: Any) -> str:
        blob = json.dumps({"type": type(self).__name__, "state": self._state()}, sort_keys=True,
                          separators=(",", ":"))
        data = base64.b64encode(blob.encode("utf-8")).decode("ascii")
        return '{{"version":10000,"archive3dm":{},"opennurbs":{},"data":"{}"}}'.format(ARCHIVE_3DM, OPENNURBS, data)

    @staticmethod
    def FromJSON(json_or_dict: Any) -> "CommonObject":
        d = json.loads(json_or_dict) if isinstance(json_or_dict, str) else dict(json_or_dict)
        if not d.get("archive3dm") or not d.get("opennurbs") or d.get("data") is None:
            raise ValueError("Could not extract keys from dictionary")  # SerializationException in Rhino
        blob = json.loads(base64.b64decode(d["data"]).decode("utf-8"))
        cls = _REGISTRY.get(blob["type"])
        if cls is None:
            raise ValueError("Unable to read CommonObject")
        return cls._from_state(blob["state"])  # type: ignore[attr-defined]

    @property
    def IsValid(self) -> bool:
        return True

    @property
    def IsDocumentControlled(self) -> bool:
        return False

    def Dispose(self) -> None:
        pass


class GeometryBase(CommonObject):
    _object_type = getattr(ObjectType, "None")

    def __init__(self) -> None:
        self._user_strings: Dict[str, str] = {}

    # --- points-based default implementation (subclasses override _get_pts/_set_pts)
    def _get_pts(self) -> List[Point3d]:
        return []

    def _set_pts(self, pts: List[Point3d]) -> None:
        pass

    @property
    def ObjectType(self) -> Any:
        return self._object_type

    def GetBoundingBox(self, accurate: Any = True) -> BoundingBox:
        if isinstance(accurate, Transform):
            return BoundingBox([accurate._apply(p) for p in self._get_pts()])
        return BoundingBox(self._get_pts())

    def Transform(self, xform: Transform) -> bool:
        self._set_pts([xform._apply(p) for p in self._get_pts()])
        return True

    def Translate(self, *args: Any) -> bool:
        v = args[0] if len(args) == 1 else Vector3d(*args)
        return self.Transform(Transform.Translation(v))

    def Rotate(self, angle: float, axis: Vector3d, center: Point3d) -> bool:
        return self.Transform(Transform.Rotation(angle, axis, center))

    def Scale(self, factor: float) -> bool:
        return self.Transform(Transform.Scale(Point3d.Origin, factor))

    def Duplicate(self) -> "GeometryBase":
        return copy.deepcopy(self)

    def SetUserString(self, key: str, value: Optional[str]) -> bool:
        if value is None:
            self._user_strings.pop(key, None)
        else:
            self._user_strings[key] = value
        return True

    def GetUserString(self, key: str) -> Optional[str]:
        return self._user_strings.get(key)

    def GetUserStrings(self) -> NameValueCollection:
        return NameValueCollection(self._user_strings)

    def _base_state(self) -> Dict[str, Any]:
        return {"us": dict(sorted(self._user_strings.items()))}

    def _load_base(self, s: Dict[str, Any]) -> None:
        self._user_strings = dict(s.get("us") or {})


# ============================================================================== points
@_register
class Point(GeometryBase):
    _object_type = ObjectType.Point

    def __init__(self, location: Point3d):
        super().__init__()
        self.Location = Point3d(location)

    def _get_pts(self) -> List[Point3d]:
        return [self.Location]

    def _set_pts(self, pts: List[Point3d]) -> None:
        self.Location = pts[0]

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), p=_xyz(self.Location))

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Point":
        o = cls(_pt(s["p"]))
        o._load_base(s)
        return o


@_register
class PointCloud(GeometryBase):
    _object_type = ObjectType.PointSet

    def __init__(self, points: Optional[Iterable[Point3d]] = None):
        super().__init__()
        self._pts = [Point3d(p) for p in (points or [])]

    @property
    def Count(self) -> int:
        return len(self._pts)

    def Add(self, p: Point3d) -> None:
        self._pts.append(Point3d(p))

    def GetPoints(self) -> List[Point3d]:
        return [Point3d(p) for p in self._pts]

    def _get_pts(self) -> List[Point3d]:
        return list(self._pts)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._pts = list(pts)

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), p=[_xyz(p) for p in self._pts])

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "PointCloud":
        o = cls([_pt(v) for v in s["p"]])
        o._load_base(s)
        return o


# ============================================================================== curves
class ControlPoint:
    __slots__ = ("Location", "Weight")

    def __init__(self, location: Point3d, weight: float = 1.0):
        self.Location, self.Weight = Point3d(location), float(weight)


class Curve(GeometryBase):
    """Polyline over self._pts (parameter i at point i)."""

    _object_type = ObjectType.Curve

    def __init__(self, pts: Optional[Iterable[Point3d]] = None, degree: int = 1):
        super().__init__()
        self._pts: List[Point3d] = [Point3d(p) for p in (pts or [])]
        self._degree = int(degree)

    def _get_pts(self) -> List[Point3d]:
        return list(self._pts)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._pts = list(pts)

    @property
    def Degree(self) -> int:
        return self._degree

    @property
    def Domain(self) -> Interval:
        return Interval(0.0, float(max(len(self._pts) - 1, 0)))

    @property
    def IsClosed(self) -> bool:
        return len(self._pts) > 2 and self._pts[0].DistanceTo(self._pts[-1]) < 1e-12

    @property
    def PointAtStart(self) -> Point3d:
        return Point3d(self._pts[0])

    @property
    def PointAtEnd(self) -> Point3d:
        return Point3d(self._pts[-1])

    @property
    def SpanCount(self) -> int:
        return max(len(self._pts) - 1, 0)

    def SpanDomain(self, i: int) -> Interval:
        return Interval(float(i), float(i + 1))

    def PointAt(self, t: float) -> Point3d:
        n = len(self._pts) - 1
        if n <= 0:
            return Point3d(self._pts[0])
        t = min(max(t, 0.0), float(n))
        i = min(int(math.floor(t)), n - 1)
        f = t - i
        a, b = self._pts[i], self._pts[i + 1]
        return Point3d(a.X + (b.X - a.X) * f, a.Y + (b.Y - a.Y) * f, a.Z + (b.Z - a.Z) * f)

    def GetLength(self) -> float:
        return sum(self._pts[i].DistanceTo(self._pts[i + 1]) for i in range(len(self._pts) - 1))

    def DivideByCount(self, segmentCount: int, includeEnds: bool) -> List[float]:
        if segmentCount < 1:
            return []
        total = self.GetLength()
        cum = [0.0]
        for i in range(len(self._pts) - 1):
            cum.append(cum[-1] + self._pts[i].DistanceTo(self._pts[i + 1]))
        out = []
        rng = range(0, segmentCount + 1) if includeEnds else range(1, segmentCount)
        for k in rng:
            target = total * k / segmentCount
            j = 0
            while j < len(cum) - 2 and cum[j + 1] < target:
                j += 1
            seg = cum[j + 1] - cum[j]
            out.append(j + ((target - cum[j]) / seg if seg > 0 else 0.0))
        return out

    def ToNurbsCurve(self) -> "NurbsCurve":
        return NurbsCurve(self._degree, [ControlPoint(p) for p in self._pts])

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), p=[_xyz(p) for p in self._pts], d=self._degree)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Curve":
        o = cls.__new__(cls)
        Curve.__init__(o, [_pt(v) for v in s["p"]], s.get("d", 1))
        o._load_base(s)
        return o


@_register
class LineCurve(Curve):
    def __init__(self, a: Any, b: Optional[Point3d] = None):
        if isinstance(a, Line):
            a, b = a.From, a.To
        super().__init__([a, b], 1)

    @property
    def Line(self) -> Line:
        return Line(self._pts[0], self._pts[1])


@_register
class PolylineCurve(Curve):
    def __init__(self, points: Optional[Iterable[Point3d]] = None):
        super().__init__(points, 1)

    @property
    def PointCount(self) -> int:
        return len(self._pts)

    def Point(self, i: int) -> Point3d:
        return Point3d(self._pts[i])


@_register
class NurbsCurve(Curve):
    """Control-polygon curve. Points -> list of ControlPoint; Knots -> clamped uniform knot list."""

    def __init__(self, degree: int = 1, cps: Optional[List[ControlPoint]] = None):
        cps = cps or []
        super().__init__([c.Location for c in cps], degree)
        self._w = [c.Weight for c in cps]

    @staticmethod
    def Create(periodic: bool, degree: int, points: Iterable[Point3d]) -> "NurbsCurve":
        pts = [Point3d(p) for p in points]
        return NurbsCurve(min(degree, max(len(pts) - 1, 1)), [ControlPoint(p) for p in pts])

    @property
    def Points(self) -> List[ControlPoint]:
        w = self._w if len(self._w) == len(self._pts) else [1.0] * len(self._pts)
        return [ControlPoint(p, wi) for p, wi in zip(self._pts, w)]

    @property
    def Knots(self) -> List[float]:
        n, d = len(self._pts), self._degree
        inner = max(n - d - 1, 0)
        return [0.0] * d + [float(i) for i in range(inner + 2)] + [float(inner + 1)] * max(d - 1, 0)

    def ToNurbsCurve(self) -> "NurbsCurve":
        return copy.deepcopy(self)

    def _state(self) -> Dict[str, Any]:
        s = super()._state()
        s["w"] = list(self._w)
        return s

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "NurbsCurve":
        w = s.get("w") or [1.0] * len(s["p"])
        o = cls(s.get("d", 1), [ControlPoint(_pt(v), wi) for v, wi in zip(s["p"], w)])
        o._load_base(s)
        return o


# ============================================================================== mesh
class MeshFace:
    __slots__ = ("A", "B", "C", "D")

    def __init__(self, a: int, b: int, c: int, d: Optional[int] = None):
        self.A, self.B, self.C = a, b, c
        self.D = c if d is None else d

    @property
    def IsQuad(self) -> bool:
        return self.C != self.D

    @property
    def IsTriangle(self) -> bool:
        return self.C == self.D


class MeshVertexList:
    def __init__(self, mesh: "Mesh"):
        self._m = mesh

    def Add(self, *args: Any) -> int:
        p = args[0] if len(args) == 1 else Point3d(*args)
        self._m._v.append(Point3d(p))
        return len(self._m._v) - 1

    def AddVertices(self, pts: Iterable[Point3d]) -> None:
        for p in pts:
            self.Add(p)

    @property
    def Count(self) -> int:
        return len(self._m._v)

    def __len__(self) -> int:
        return len(self._m._v)

    def __getitem__(self, i: int) -> Point3f:
        p = self._m._v[i]
        return Point3f(p.X, p.Y, p.Z)

    def __iter__(self) -> Iterator[Point3f]:
        return iter([Point3f(p.X, p.Y, p.Z) for p in self._m._v])

    def SetVertex(self, i: int, x: float, y: float, z: float) -> bool:
        self._m._v[i] = Point3d(x, y, z)
        return True

    def ToFloatArray(self) -> List[float]:
        return [c for p in self._m._v for c in (p.X, p.Y, p.Z)]

    def ToPoint3dArray(self) -> List[Point3d]:
        return [Point3d(p) for p in self._m._v]


class MeshFaceList:
    def __init__(self, mesh: "Mesh"):
        self._m = mesh

    def AddFace(self, a: Any, b: int = 0, c: int = 0, d: Optional[int] = None) -> int:
        if isinstance(a, MeshFace):
            self._m._f.append(MeshFace(a.A, a.B, a.C, a.D))
        else:
            self._m._f.append(MeshFace(int(a), int(b), int(c), None if d is None else int(d)))
        return len(self._m._f) - 1

    @property
    def Count(self) -> int:
        return len(self._m._f)

    @property
    def QuadCount(self) -> int:
        return sum(1 for f in self._m._f if f.IsQuad)

    @property
    def TriangleCount(self) -> int:
        return sum(1 for f in self._m._f if not f.IsQuad)

    def __len__(self) -> int:
        return len(self._m._f)

    def __getitem__(self, i: int) -> MeshFace:
        return self._m._f[i]

    def __iter__(self) -> Iterator[MeshFace]:
        return iter(list(self._m._f))

    def ToIntArray(self, asTriangles: bool) -> List[int]:
        out: List[int] = []
        for f in self._m._f:
            if asTriangles:
                out += [f.A, f.B, f.C]
                if f.IsQuad:
                    out += [f.A, f.C, f.D]
            else:
                out += [f.A, f.B, f.C, f.D]
        return out


class _Normals:
    def ComputeNormals(self) -> bool:
        return True


class MeshingParameters:
    def __init__(self, density: float = 0.5):
        self.Density = density

    Default: "MeshingParameters"
    FastRenderMesh: "MeshingParameters"
    QualityRenderMesh: "MeshingParameters"
    Minimal: "MeshingParameters"


MeshingParameters.Default = MeshingParameters()
MeshingParameters.FastRenderMesh = MeshingParameters(0.0)
MeshingParameters.QualityRenderMesh = MeshingParameters(1.0)
MeshingParameters.Minimal = MeshingParameters(0.0)


def _tri_area(a: Point3d, b: Point3d, c: Point3d) -> float:
    return 0.5 * Vector3d.CrossProduct(b - a, c - a).Length


def _signed_tet(a: Point3d, b: Point3d, c: Point3d) -> float:
    return (a.X * (b.Y * c.Z - b.Z * c.Y) - a.Y * (b.X * c.Z - b.Z * c.X) + a.Z * (b.X * c.Y - b.Y * c.X)) / 6.0


def _loops_closed(loops: List[List[int]]) -> bool:
    edges: Dict[Tuple[int, int], int] = {}
    for lp in loops:
        for i in range(len(lp)):
            a, b = lp[i], lp[(i + 1) % len(lp)]
            if a == b:
                continue
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    return bool(edges) and all(v == 2 for v in edges.values())


@_register
class Mesh(GeometryBase):
    _object_type = ObjectType.Mesh

    def __init__(self) -> None:
        super().__init__()
        self._v: List[Point3d] = []
        self._f: List[MeshFace] = []
        self.Normals = _Normals()

    @property
    def Vertices(self) -> MeshVertexList:
        return MeshVertexList(self)

    @property
    def Faces(self) -> MeshFaceList:
        return MeshFaceList(self)

    def _get_pts(self) -> List[Point3d]:
        return list(self._v)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._v = list(pts)

    def _loops(self) -> List[List[int]]:
        return [[f.A, f.B, f.C, f.D] if f.IsQuad else [f.A, f.B, f.C] for f in self._f]

    @property
    def IsClosed(self) -> bool:
        return _loops_closed(self._loops())

    @property
    def IsSolid(self) -> bool:
        return self.IsClosed

    def Compact(self) -> bool:
        return True

    def Append(self, other: "Mesh") -> None:
        off = len(self._v)
        self._v += [Point3d(p) for p in other._v]
        self._f += [MeshFace(f.A + off, f.B + off, f.C + off, f.D + off) for f in other._f]

    def Volume(self) -> float:
        v = 0.0
        for lp in self._loops():
            for i in range(1, len(lp) - 1):
                v += _signed_tet(self._v[lp[0]], self._v[lp[i]], self._v[lp[i + 1]])
        return abs(v)

    def _area(self) -> float:
        a = 0.0
        for lp in self._loops():
            for i in range(1, len(lp) - 1):
                a += _tri_area(self._v[lp[0]], self._v[lp[i]], self._v[lp[i + 1]])
        return a

    @staticmethod
    def CreateFromBox(box: Any, xCount: int = 1, yCount: int = 1, zCount: int = 1) -> "Mesh":
        b = Brep.CreateFromBox(box)
        return Mesh._from_poly(b._v, b._faces)

    @staticmethod
    def _from_poly(verts: List[Point3d], faces: List[List[int]]) -> "Mesh":
        m = Mesh()
        for p in verts:
            m.Vertices.Add(p)
        for lp in faces:
            if len(lp) == 3:
                m.Faces.AddFace(lp[0], lp[1], lp[2])
            elif len(lp) == 4:
                m.Faces.AddFace(lp[0], lp[1], lp[2], lp[3])
            else:
                for i in range(1, len(lp) - 1):
                    m.Faces.AddFace(lp[0], lp[i], lp[i + 1])
        return m

    @staticmethod
    def CreateFromBrep(brep: "Brep", meshingParameters: Any = None) -> List["Mesh"]:
        return [Mesh._from_poly(brep._v, brep._faces)]

    @staticmethod
    def CreateFromSubD(subd: "SubD", displayDensity: int = 0) -> "Mesh":
        return subd._net.Duplicate()  # type: ignore[return-value]

    @staticmethod
    def CreateFromSubDControlNet(subd: "SubD") -> "Mesh":
        return subd._net.Duplicate()  # type: ignore[return-value]

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), v=[_xyz(p) for p in self._v], f=[[f.A, f.B, f.C, f.D] for f in self._f])

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Mesh":
        m = cls()
        m._v = [_pt(v) for v in s["v"]]
        m._f = [MeshFace(*f) for f in s["f"]]
        m._load_base(s)
        return m


# ============================================================================== brep / extrusion (polyhedra)
class BrepVertex:
    __slots__ = ("Location", "VertexIndex")

    def __init__(self, p: Point3d, i: int):
        self.Location, self.VertexIndex = Point3d(p), i


class BrepEdge(LineCurve):
    pass


class _CountList(list):
    @property
    def Count(self) -> int:
        return len(self)


def _poly_edges(verts: List[Point3d], faces: List[List[int]]) -> List[Tuple[int, int]]:
    seen = set()
    out = []
    for lp in faces:
        for i in range(len(lp)):
            a, b = lp[i], lp[(i + 1) % len(lp)]
            k = (min(a, b), max(a, b))
            if a != b and k not in seen:
                seen.add(k)
                out.append(k)
    return out


@_register
class Brep(GeometryBase):
    """Polyhedral brep: vertices + planar polygon faces (outward CCW loops)."""

    _object_type = ObjectType.Brep

    def __init__(self, verts: Optional[List[Point3d]] = None, faces: Optional[List[List[int]]] = None):
        super().__init__()
        self._v = [Point3d(p) for p in (verts or [])]
        self._faces = [list(f) for f in (faces or [])]

    @staticmethod
    def CreateFromBox(box: Any) -> "Brep":
        if isinstance(box, BoundingBox):
            c = box.GetCorners()
        else:
            c = [Point3d(p) for p in box]
        faces = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
        return Brep(c, faces)

    def _get_pts(self) -> List[Point3d]:
        return list(self._v)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._v = list(pts)

    @property
    def Vertices(self) -> _CountList:
        return _CountList(BrepVertex(p, i) for i, p in enumerate(self._v))

    @property
    def Faces(self) -> _CountList:
        return _CountList(list(f) for f in self._faces)

    @property
    def Edges(self) -> _CountList:
        return _CountList(BrepEdge(self._v[a], self._v[b]) for a, b in _poly_edges(self._v, self._faces))

    @property
    def IsSolid(self) -> bool:
        return _loops_closed(self._faces)

    def GetArea(self) -> float:
        return Mesh._from_poly(self._v, self._faces)._area()

    def GetVolume(self) -> float:
        return Mesh._from_poly(self._v, self._faces).Volume() if self.IsSolid else 0.0

    @staticmethod
    def TryConvertBrep(geometry: Any) -> Optional["Brep"]:
        if isinstance(geometry, Brep):
            return copy.deepcopy(geometry)
        if isinstance(geometry, Extrusion):
            return geometry.ToBrep(False)
        return None

    def DuplicateBrep(self) -> "Brep":
        return copy.deepcopy(self)

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), v=[_xyz(p) for p in self._v], f=self._faces)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Brep":
        o = cls([_pt(v) for v in s["v"]], s["f"])
        o._load_base(s)
        return o


@_register
class Extrusion(GeometryBase):
    """Prism: closed planar profile (bottom) swept by the path vector PathStart -> PathEnd."""

    _object_type = ObjectType.Extrusion

    def __init__(self, profile: Optional[List[Point3d]] = None, start: Optional[Point3d] = None,
                 end: Optional[Point3d] = None, capped: bool = True):
        super().__init__()
        self._profile = [Point3d(p) for p in (profile or [])]
        if self._profile and self._profile[0].DistanceTo(self._profile[-1]) < 1e-12:
            self._profile = self._profile[:-1]
        self._start = Point3d(start) if start is not None else Point3d(0, 0, 0)
        self._end = Point3d(end) if end is not None else Point3d(0, 0, 1)
        self._capped = capped

    @staticmethod
    def Create(planarCurve: Curve, height: float, cap: bool) -> "Extrusion":
        pts = planarCurve._get_pts()
        z = Vector3d(0, 0, height)
        start = Point3d(pts[0])
        return Extrusion(pts, start, start + z, cap)

    @staticmethod
    def CreateCylinderExtrusion(cylinder: "Cylinder", capBottom: bool, capTop: bool) -> "Extrusion":
        """Fake: 32-gon prism (exact at the 4 quadrant points, so the bbox matches the real cylinder)."""
        pts = cylinder.BaseCircle.ToPoints(32)
        z = cylinder.BaseCircle.Plane.ZAxis * cylinder.TotalHeight
        start = cylinder.BaseCircle.Center
        return Extrusion(pts, start, start + z, bool(capBottom and capTop))

    @staticmethod
    def CreateBoxExtrusion(box: Any, cap: bool) -> "Extrusion":
        bb = box if isinstance(box, BoundingBox) else box.BoundingBox
        c = bb.GetCorners()
        return Extrusion(c[:4], Point3d(bb.Min), Point3d(bb.Min.X, bb.Min.Y, bb.Max.Z), cap)

    @property
    def _vec(self) -> Vector3d:
        return self._end - self._start

    def _get_pts(self) -> List[Point3d]:
        return self._profile + [p + self._vec for p in self._profile] + [self._start, self._end]

    def _set_pts(self, pts: List[Point3d]) -> None:
        n = len(self._profile)
        self._profile = pts[:n]
        self._start, self._end = pts[2 * n], pts[2 * n + 1]

    def GetBoundingBox(self, accurate: Any = True) -> BoundingBox:
        pts = self._get_pts()[:-2]
        if isinstance(accurate, Transform):
            pts = [accurate._apply(p) for p in pts]
        return BoundingBox(pts)

    @property
    def PathStart(self) -> Point3d:
        return Point3d(self._start)

    @property
    def PathEnd(self) -> Point3d:
        return Point3d(self._end)

    @property
    def PathTangent(self) -> Vector3d:
        v = self._vec
        v.Unitize()
        return v

    @property
    def ProfileCount(self) -> int:
        return 1

    @property
    def IsCappedAtBottom(self) -> bool:
        return self._capped

    @property
    def IsCappedAtTop(self) -> bool:
        return self._capped

    def Profile3d(self, profileIndex: int, s: float) -> PolylineCurve:
        off = self._vec * s
        pts = [p + off for p in self._profile]
        return PolylineCurve(pts + [pts[0]])

    def ToBrep(self, splitKinkyFaces: bool = False) -> Brep:
        n = len(self._profile)
        verts = self._get_pts()[:2 * n]
        faces = []
        if self._capped:
            faces.append(list(range(n - 1, -1, -1)))
            faces.append(list(range(n, 2 * n)))
        for i in range(n):
            j = (i + 1) % n
            faces.append([i, j, n + j, n + i])
        return Brep(verts, faces)

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), p=[_xyz(p) for p in self._profile], s=_xyz(self._start),
                    e=_xyz(self._end), c=self._capped)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Extrusion":
        o = cls([_pt(v) for v in s["p"]], _pt(s["s"]), _pt(s["e"]), s.get("c", True))
        o._load_base(s)
        return o


@_register
class SubD(GeometryBase):
    """SubD represented by its control net (a Mesh)."""

    _object_type = ObjectType.SubD

    def __init__(self, net: Optional[Mesh] = None):
        super().__init__()
        self._net = net if net is not None else Mesh()

    @staticmethod
    def CreateFromMesh(mesh: Mesh) -> "SubD":
        return SubD(mesh.Duplicate())  # type: ignore[arg-type]

    def _get_pts(self) -> List[Point3d]:
        return list(self._net._v)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._net._v = list(pts)

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), net=self._net._state())

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "SubD":
        o = cls(Mesh._from_state(s["net"]))
        o._load_base(s)
        return o


# ============================================================================== annotations, dots, hatches, blocks
class AnnotationBase(GeometryBase):
    _object_type = ObjectType.Annotation

    def __init__(self, text: str = "", plane: Optional[Plane] = None, height: float = 1.0):
        super().__init__()
        self._text = text
        self.Plane = plane if plane is not None else Plane()
        self.TextHeight = float(height)

    @property
    def PlainText(self) -> str:
        return self._text

    @PlainText.setter
    def PlainText(self, v: str) -> None:
        self._text = v

    def _get_pts(self) -> List[Point3d]:
        w = max(len(self._text), 1) * 0.6 * self.TextHeight
        return [self.Plane.PointAt(0, 0), self.Plane.PointAt(w, 0), self.Plane.PointAt(w, self.TextHeight),
                self.Plane.PointAt(0, self.TextHeight)]

    def Transform(self, xform: Transform) -> bool:
        self.Plane.Transform(xform)
        return True

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), t=self._text, pl=self.Plane._state(), h=self.TextHeight)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "AnnotationBase":
        o = cls(s["t"], Plane._from_state(s["pl"]), s["h"])
        o._load_base(s)
        return o


@_register
class TextEntity(AnnotationBase):
    @staticmethod
    def Create(text: str, plane: Plane, style: Any = None, wrapped: bool = False, rectWidth: float = 0.0,
               rotationRadians: float = 0.0) -> "TextEntity":
        return TextEntity(text, Plane(plane.Origin, plane.XAxis, plane.YAxis),
                          getattr(style, "TextHeight", 1.0) if style is not None else 1.0)


@_register
class TextDot(GeometryBase):
    _object_type = ObjectType.TextDot

    def __init__(self, text: str, location: Point3d):
        super().__init__()
        self.Text = text
        self.Point = Point3d(location)
        self.FontHeight = 14

    def _get_pts(self) -> List[Point3d]:
        return [self.Point]

    def _set_pts(self, pts: List[Point3d]) -> None:
        self.Point = pts[0]

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), t=self.Text, p=_xyz(self.Point), fh=self.FontHeight)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "TextDot":
        o = cls(s["t"], _pt(s["p"]))
        o.FontHeight = s.get("fh", 14)
        o._load_base(s)
        return o


@_register
class Hatch(GeometryBase):
    _object_type = ObjectType.Hatch

    def __init__(self, boundary: Optional[List[Point3d]] = None, patternIndex: int = 0, rotation: float = 0.0,
                 scale: float = 1.0):
        super().__init__()
        self._b = [Point3d(p) for p in (boundary or [])]
        self.PatternIndex = int(patternIndex)
        self.PatternRotation = float(rotation)
        self.PatternScale = float(scale)

    @staticmethod
    def Create(curve: Curve, hatchPatternIndex: int, rotationRadians: float, scale: float,
               tolerance: float = 0.001) -> List["Hatch"]:
        return [Hatch(curve._get_pts(), hatchPatternIndex, rotationRadians, scale)]

    def Get3dCurves(self, outer: bool) -> List[Curve]:
        return [PolylineCurve(self._b)] if outer else []

    def _get_pts(self) -> List[Point3d]:
        return list(self._b)

    def _set_pts(self, pts: List[Point3d]) -> None:
        self._b = list(pts)

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), b=[_xyz(p) for p in self._b], i=self.PatternIndex,
                    r=self.PatternRotation, s=self.PatternScale)

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Hatch":
        o = cls([_pt(v) for v in s["b"]], s["i"], s["r"], s["s"])
        o._load_base(s)
        return o


# bounding boxes of instance definitions, keyed by idef id string (filled by the fake InstanceDefinitionTable)
IDEF_BBOX: Dict[str, BoundingBox] = {}


@_register
class InstanceReferenceGeometry(GeometryBase):
    _object_type = ObjectType.InstanceReference

    def __init__(self, instanceDefinitionId: Guid, transform: Transform):
        super().__init__()
        self.ParentIdefId = Guid(instanceDefinitionId)
        self.Xform = Transform._from(transform._m)

    def GetBoundingBox(self, accurate: Any = True) -> BoundingBox:
        base = IDEF_BBOX.get(str(self.ParentIdefId))
        if base is None or not base.IsValid:
            pts = [self.Xform._apply(Point3d(0, 0, 0))]
        else:
            pts = [self.Xform._apply(c) for c in base.GetCorners()]
        if isinstance(accurate, Transform):
            pts = [accurate._apply(p) for p in pts]
        return BoundingBox(pts)

    def Transform(self, xform: Transform) -> bool:
        self.Xform = xform * self.Xform
        return True

    def _state(self) -> Dict[str, Any]:
        return dict(self._base_state(), idef=str(self.ParentIdefId), x=self.Xform.ToFloatArray(True))

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "InstanceReferenceGeometry":
        v = s["x"]
        o = cls(Guid(s["idef"]), Transform._from([v[0:4], v[4:8], v[8:12], v[12:16]]))
        o._load_base(s)
        return o


@_register
class Surface(Brep):
    """Rarely used directly; represented like a single-face brep."""
