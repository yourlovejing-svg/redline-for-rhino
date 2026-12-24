"""Fixtures for rhino/ tests: fakerhino installed for the test, a fresh fake document, helpers."""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fakerhino  # noqa: E402


@pytest.fixture()
def fake():
    """Install the fake RhinoCommon for one test (same module objects every time), then remove it."""
    mods = fakerhino.install()
    fakerhino.reset()
    yield mods
    fakerhino.uninstall()


@pytest.fixture()
def doc(fake):
    d = fakerhino.new_doc("block7.3dm", tolerance=0.001)
    return d


class Clock:
    """Deterministic clock for the recorder's idle-gap logic."""

    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


@pytest.fixture()
def clock():
    return Clock()


def add_box(doc, x0=0.0, y0=0.0, z0=0.0, dx=10.0, dy=10.0, dz=30.0, layer="Massing::Towers", name=None,
            obj_id=None, attrs_fn=None):
    import Rhino.DocObjects as D
    import Rhino.Geometry as G
    import System
    a = D.ObjectAttributes()
    a.LayerIndex = doc.Layers.AddPath(layer) if layer else 0
    if name:
        a.Name = name
    if obj_id:
        a.ObjectId = System.Guid(obj_id)
    if attrs_fn:
        attrs_fn(a)
    brep = G.Brep.CreateFromBox(G.BoundingBox(G.Point3d(x0, y0, z0), G.Point3d(x0 + dx, y0 + dy, z0 + dz)))
    return str(doc.Objects.Add(brep, a))


def add_extrusion(doc, pts, height, layer="Massing", name=None):
    import Rhino.DocObjects as D
    import Rhino.Geometry as G
    a = D.ObjectAttributes()
    a.LayerIndex = doc.Layers.AddPath(layer)
    if name:
        a.Name = name
    crv = G.PolylineCurve([G.Point3d(*p) for p in pts] + [G.Point3d(*pts[0])])
    return str(doc.Objects.Add(G.Extrusion.Create(crv, height, True), a))


def move(doc, oid, dx=0.0, dy=0.0, dz=0.0):
    import Rhino.Geometry as G
    import System
    return doc.Objects.Transform(System.Guid(oid), G.Transform.Translation(dx, dy, dz), True)
