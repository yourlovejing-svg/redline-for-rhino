"""Display units for the urban layer.

The engine always computes in metres (Rhino model units are converted on the way in). What changes is how numbers
are *written*: a Boston reviewer reads "220 ft", "10,520,000 sf" and "12.0 acres"; a Manila reviewer reads metres
and hectares. The active system is set from the preset (``"units": "us"``) when a review is computed and stays set
for everything rendered from that review (panel text, viewport callouts, process book).

Presets may also write thresholds in their native units: any parameter whose key ends in ``_ft``, ``_sf`` or
``_ac`` is converted to the metric key (``max_ft`` -> ``max_m``, ``min_sf`` -> ``min_m2``; ``min_sf`` on a metric
rule becomes ``min``) by :func:`normalize_params`, so the rule kinds only ever see metres.
"""
from __future__ import annotations

from typing import Any, Dict

FT = 0.3048
SF = FT * FT                  # 0.09290304 m²
ACRE = 4046.8564224           # m²

_SYSTEMS = ("metric", "us")
_current = "metric"


def set_system(name: str) -> str:
    """Set the display system ('metric' or 'us'); returns the previous one."""
    global _current
    prev = _current
    _current = name if name in _SYSTEMS else "metric"
    return prev


def system() -> str:
    return _current


def is_us() -> bool:
    return _current == "us"


def _num(v: float, dec: int) -> str:
    return "{:,.{d}f}".format(v, d=max(0, dec))


def length(m: float, dec: int = 0) -> str:
    """A length or distance."""
    if is_us():
        return _num(m / FT, dec) + " ft"
    return _num(m, dec) + " m"


def elevation(m: float, datum: str = "") -> str:
    """An absolute elevation (``datum`` like 'BCB' or 'NAVD88')."""
    if is_us():
        s = "{:,.1f} ft".format(m / FT)
    else:
        s = "{:,.2f} m".format(m)
    return s + (" " + datum if datum else "")


def area(m2: float, big: bool = True) -> str:
    """An area; large areas in ha / acres when ``big``."""
    if is_us():
        if big and m2 >= 0.5 * ACRE:
            return "{:,.1f} acres".format(m2 / ACRE)
        return "{:,.0f} sf".format(round(m2 / SF, -1) if m2 / SF >= 1000 else m2 / SF)
    if big and m2 >= 5000:
        return "{:.2f} ha".format(m2 / 1e4)
    return "{:,.0f} m²".format(m2)


def floor_area(m2: float) -> str:
    """A gross floor area: never in acres / hectares."""
    if is_us():
        v = m2 / SF
        return "{:,.0f} sf".format(round(v, -3) if v >= 100000 else round(v, -1))
    return "{:,.0f} m²".format(m2)


def area_unit() -> str:
    return "sf" if is_us() else "m²"


def site_unit() -> str:
    return "acres" if is_us() else "ha"


def site_area(m2: float) -> float:
    """Site-scale area in acres or ha (number only)."""
    return m2 / ACRE if is_us() else m2 / 1e4


# ------------------------------------------------------------------------------------------------ preset params
_SUFFIX = (("_ft", "_m", FT), ("_sf", "_m2", SF), ("_ac", "_m2", ACRE))


def _convert(key: str, value: Any, metric_rule: bool) -> "tuple[str, Any]":
    for suf, new, k in _SUFFIX:
        if key.endswith(suf):
            base = key[: -len(suf)]
            if metric_rule and base in ("min", "max"):
                new_key = base
            else:
                new_key = base + new
            return new_key, _scale(value, k)
    return key, normalize_params(value, metric_rule) if isinstance(value, (dict, list)) else value


def _scale(value: Any, k: float) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) * k
    if isinstance(value, list):
        return [_scale(v, k) for v in value]
    if isinstance(value, dict):
        return {kk: _scale(vv, k) for kk, vv in value.items()}
    return value


def normalize_params(params: Any, metric_rule: bool = False) -> Any:
    """Convert ``*_ft / *_sf / *_ac`` keys (recursively) to metric keys and values."""
    if isinstance(params, list):
        return [normalize_params(v, metric_rule) for v in params]
    if not isinstance(params, dict):
        return params
    out: Dict[str, Any] = {}
    for k, v in params.items():
        nk, nv = _convert(k, v, metric_rule)
        out[nk] = nv
    return out
