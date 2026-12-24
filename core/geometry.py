"""Small geometric helpers for the diff engine: tolerant comparisons, shape-signature
equality, unit formatting, preview-mesh vertex checks and plan-rotation detection.

Pure Python, std-lib only, Python 3.9+.
"""
from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence, Tuple

DEFAULT_TOL = 1e-3
REL_TOL_MEASURE = 1e-5   # relative tolerance for areas / volumes in shape signatures
REL_TOL_LENGTH = 1e-9    # relative slack for lengths (float noise far from the origin)
SIG_LEN_FACTOR = 1.5     # dims are "rounded to tol" -> neighbours may differ by one quantum
MAX_PREVIEW_SAMPLES = 2000

Vec = Tuple[float, float, float]

# ---------------------------------------------------------------------------- units

_UNIT_ABBR = {
    "meters": "m", "meter": "m", "metres": "m", "metre": "m", "m": "m",
    "millimeters": "mm", "millimeter": "mm", "millimetres": "mm", "mm": "mm",
    "centimeters": "cm", "centimeter": "cm", "centimetres": "cm", "cm": "cm",
    "decimeters": "dm", "dm": "dm",
    "kilometers": "km", "kilometer": "km", "kilometres": "km", "km": "km",
    "microns": "µm", "micrometers": "µm",
    "feet": "ft", "foot": "ft", "ft": "ft",
    "inches": "in", "inch": "in", "in": "in",
    "yards": "yd", "yard": "yd", "yd": "yd",
    "miles": "mi", "mile": "mi", "mi": "mi",
    "none": "", "": "", "unset": "",
}


def unit_abbr(units: Any) -> str:
    """'Meters' / 'UnitSystem.Meters' / 'm' -> 'm'. Unknown strings are returned lower-cased."""
    if units is None:
        return ""
    s = str(units).strip()
    if "." in s:
        s = s.rsplit(".", 1)[1]
    key = s.lower()
    return _UNIT_ABBR.get(key, key)


def fmt_num(value: float, ref: Optional[float] = None) -> str:
    """Human number formatting; precision is chosen from |ref| (defaults to |value|)."""
    a = abs(value if ref is None else ref)
    if a >= 1000:
        return "{:,.0f}".format(value)
    if a >= 100:
        return "{:.0f}".format(value)
    if a >= 10:
        return "{:.1f}".format(value)
    if a >= 0.01 or a == 0:
        return "{:.2f}".format(value)
    decimals = min(8, int(-math.floor(math.log10(a))) + 1)
    return "{:.{}f}".format(value, decimals)


def with_unit(text: str, unit: str) -> str:
    return "{} {}".format(text, unit) if unit else text


# ---------------------------------------------------------------------------- bboxes

def bbox_extents(bbox: Optional[Sequence[Sequence[float]]]) -> Vec:
    if not bbox:
        return (0.0, 0.0, 0.0)
    lo, hi = bbox[0], bbox[1]
    return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])


def bbox_center(bbox: Optional[Sequence[Sequence[float]]]) -> Vec:
    if not bbox:
        return (0.0, 0.0, 0.0)
    lo, hi = bbox[0], bbox[1]
    return ((lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, (lo[2] + hi[2]) * 0.5)


def bbox_equal(a, b, tol: float) -> bool:
    if not a or not b:
        return not a and not b
    for i in range(2):
        for j in range(3):
            if abs(a[i][j] - b[i][j]) > tol:
                return False
    return True


def extents_equal(ea: Vec, eb: Vec, tol: float) -> bool:
    return all(abs(ea[i] - eb[i]) <= tol for i in range(3))


def rigid_shift(before, after) -> Vec:
    """Average displacement of the bbox min and max corners."""
    if not before or not after:
        return (0.0, 0.0, 0.0)
    return tuple(  # type: ignore[return-value]
        ((after[0][i] - before[0][i]) + (after[1][i] - before[1][i])) * 0.5 for i in range(3)
    )


# ---------------------------------------------------------------------------- shape signatures

def _num_close(a: float, b: float, tol: float, key: str) -> bool:
    k = key.lower()
    m = max(abs(a), abs(b))
    if "vol" in k:
        slack = max(tol ** 3, REL_TOL_MEASURE * m)
    elif "area" in k:
        slack = max(tol ** 2, REL_TOL_MEASURE * m)
    else:
        slack = max(tol * SIG_LEN_FACTOR, REL_TOL_LENGTH * m)
    return abs(a - b) <= slack


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def sig_equal(a: Any, b: Any, tol: float, key: str = "") -> bool:
    """Tolerant structural equality of two shape signatures.

    ints compare exactly (topology counts), floats with a key-aware tolerance
    (lengths: absolute tol; *area*: tol^2 or 1e-5 relative; *vol*: tol^3 or 1e-5 relative).
    """
    if a == b and type(a) is type(b):  # fast path (C-level comparison), most calls end here
        return True
    if isinstance(a, dict) or isinstance(b, dict):
        if not (isinstance(a, dict) and isinstance(b, dict)) or set(a) != set(b):
            return False
        return all(sig_equal(a[k], b[k], tol, str(k)) for k in a)
    if isinstance(a, (list, tuple)) or isinstance(b, (list, tuple)):
        if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple))) or len(a) != len(b):
            return False
        return all(sig_equal(x, y, tol, key) for x, y in zip(a, b))
    if _is_num(a) and _is_num(b):
        if isinstance(a, int) and isinstance(b, int):
            return a == b
        if not (math.isfinite(a) and math.isfinite(b)):
            return a == b
        return _num_close(float(a), float(b), tol, key)
    return a == b


def sig_bucket_key(sig: Any, quantum: float, key: str = "", mask: int = 0) -> Any:
    """Hashable coarse key: equal signatures (almost always) share a key.

    Integers / strings are kept exactly, 'dims' are quantised with cell size ``quantum``, other
    floats are dropped. Bit i of ``mask`` shifts the quantisation grid of dims[i] by half a cell:
    two signatures that are sig_equal (dims differ by <= 1.5 tol << quantum / 2) share the key for
    at least one of the 2**len(dims) masks (see dims_masks()).
    """
    if isinstance(sig, dict):
        return tuple(sorted((str(k), sig_bucket_key(v, quantum, str(k), mask)) for k, v in sig.items()))
    if isinstance(sig, (list, tuple)):
        if key == "dims":
            return ("D",) + tuple(_quant(v, quantum, _OFFSETS[(mask >> i) & 1]) for i, v in enumerate(sig))
        return ("L",) + tuple(sig_bucket_key(v, quantum, key, mask) for v in sig)
    if _is_num(sig):
        if key == "dims":
            return _quant(sig, quantum, _OFFSETS[mask & 1])
        if isinstance(sig, int):
            return sig
        return "~"
    try:
        hash(sig)
        return sig
    except TypeError:
        return repr(sig)


# Grid offsets (in cells). 0.37 keeps cell boundaries away from "round" dimensions: dims are
# multiples of tol and quantum = 50 tol, so a boundary never coincides with a tol multiple.
_OFFSETS = (0.37, 0.87)


def _quant(v: Any, quantum: float, offset: float) -> Any:
    if not _is_num(v):
        return sig_bucket_key(v, quantum)
    try:
        return int(math.floor(float(v) / quantum + offset))
    except (OverflowError, ValueError):
        return "nan"


def dims_masks(sig: Any) -> range:
    """Masks to try with sig_bucket_key so that tolerant-equal signatures always meet in one key."""
    dims = sig.get("dims") if isinstance(sig, dict) else None
    if isinstance(dims, (list, tuple)):
        return range(2 ** min(len(dims), 4))
    if _is_num(dims):
        return range(2)
    return range(1)


# ---------------------------------------------------------------------------- preview meshes

def preview_points(record: Any) -> Optional[List[Vec]]:
    """Vertices of record.preview as a list of tuples, or None when unavailable/malformed."""
    prev = getattr(record, "preview", None)
    if not isinstance(prev, dict):
        return None
    v = prev.get("v")
    if not v or len(v) % 3 != 0:
        return None
    try:
        return [(float(v[i]), float(v[i + 1]), float(v[i + 2])) for i in range(0, len(v), 3)]
    except (TypeError, ValueError):
        return None


def _sample(n: int) -> range:
    step = max(1, n // MAX_PREVIEW_SAMPLES)
    return range(0, n, step)


def vertices_translated(pb: Optional[List[Vec]], pa: Optional[List[Vec]], d: Sequence[float],
                        tol: float) -> Optional[bool]:
    """True if every (sampled) preview vertex moved by d, False if not, None if not checkable."""
    if pb is None or pa is None or len(pb) != len(pa) or not pb:
        return None
    lim = 2.0 * tol
    for i in _sample(len(pb)):
        p, q = pb[i], pa[i]
        if (abs(q[0] - p[0] - d[0]) > lim or abs(q[1] - p[1] - d[1]) > lim
                or abs(q[2] - p[2] - d[2]) > lim):
            return False
    return True


def plan_rotation(pb: Optional[List[Vec]], pa: Optional[List[Vec]], tol: float) -> Optional[Tuple[float, bool]]:
    """Detect a rigid motion about a vertical axis between two corresponding vertex lists.

    Returns (angle_degrees, mirrored) when after == R(angle) * [mirror] * before + t within tol
    (z only translated), else None. Angle is counter-clockwise in plan (Rhino Top view), in (-180, 180].
    """
    if pb is None or pa is None or len(pb) != len(pa) or len(pb) < 2:
        return None
    idx = list(_sample(len(pb)))
    n = float(len(idx))
    cb = [sum(pb[i][k] for i in idx) / n for k in range(3)]
    ca = [sum(pa[i][k] for i in idx) / n for k in range(3)]
    lim = 2.0 * tol
    # z must be a pure shift
    for i in idx:
        if abs((pa[i][2] - ca[2]) - (pb[i][2] - cb[2])) > lim:
            return None
    spread = max(abs(pb[i][0] - cb[0]) + abs(pb[i][1] - cb[1]) for i in idx)
    if spread <= tol:
        return None  # all points on a vertical line: rotation undefined
    for mirrored in (False, True):
        sgn = -1.0 if mirrored else 1.0
        sxx = sxy = 0.0
        for i in idx:
            px, py = pb[i][0] - cb[0], (pb[i][1] - cb[1]) * sgn
            qx, qy = pa[i][0] - ca[0], pa[i][1] - ca[1]
            sxx += px * qx + py * qy
            sxy += px * qy - py * qx
        if abs(sxx) < 1e-300 and abs(sxy) < 1e-300:
            continue
        th = math.atan2(sxy, sxx)
        c, s = math.cos(th), math.sin(th)
        ok = True
        for i in idx:
            px, py = pb[i][0] - cb[0], (pb[i][1] - cb[1]) * sgn
            qx, qy = pa[i][0] - ca[0], pa[i][1] - ca[1]
            if abs(c * px - s * py - qx) > lim or abs(s * px + c * py - qy) > lim:
                ok = False
                break
        if ok:
            deg = math.degrees(th)
            if deg <= -180.0 + 1e-9:
                deg += 360.0
            return (deg, mirrored)
    return None


def fmt_angle(deg: float) -> str:
    r = round(deg)
    if abs(deg - r) < 0.05:
        return "{:d}°".format(int(r))
    return "{:.1f}°".format(deg)


# ---------------------------------------------------------------------------- human phrases

def move_phrase(d: Sequence[float], tol: float, unit: str) -> str:
    """'3.20 m east (+x), 1.00 m up' ('' if below tol on every axis)."""
    parts = []
    names = (("east (+x)", "west (-x)"), ("north (+y)", "south (-y)"), ("up", "down"))
    for i in range(3):
        if abs(d[i]) > tol:
            parts.append("{} {}".format(with_unit(fmt_num(abs(d[i])), unit), names[i][0 if d[i] > 0 else 1]))
    return ", ".join(parts)


def size_text(e: Sequence[float], unit: str) -> str:
    ref = max(abs(x) for x in e) if e else 0.0
    return with_unit(" × ".join(fmt_num(x, ref) for x in e), unit)


def pair_text(a: float, b: float, unit: str, suffix: str = "") -> str:
    ref = max(abs(a), abs(b))
    u = unit + suffix if unit else ""
    return with_unit("{} → {}".format(fmt_num(a, ref), fmt_num(b, ref)), u)
