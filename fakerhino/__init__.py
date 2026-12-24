"""fakerhino — an in-memory fake of the RhinoCommon / scriptcontext / System surface used by rhino/ and ui/.

    import fakerhino
    fakerhino.install()            # inject Rhino, Rhino.Geometry, ..., scriptcontext, System, Eto into sys.modules
    doc = fakerhino.new_doc()      # fresh RhinoDoc, also scriptcontext.doc and RhinoDoc.ActiveDoc
    ...
    fakerhino.uninstall()          # remove the fake modules again (restores anything they shadowed)

Fake-only helpers (NOT RhinoCommon API): new_doc, run_command, reset, display.redraw, inputs.push,
LayerTable.AddPath, doc.undo_records, RhinoObject.render_meshes, HANDLER_ERRORS.
See fakerhino/README.md for what is faithful and what is approximated.
"""
from __future__ import annotations

import sys
import types
from typing import Any, Dict, List, Optional

from . import display as _display
from . import doc as _doc
from . import docobjects as _docobjects
from . import eto as _eto
from . import geometry as _geometry
from . import inputs as _inputs
from ._base import (HANDLER_ERRORS, Color, FakeEvent, GenericList, Guid, NameValueCollection, PointF, Rectangle,
                    make_enum)

__all__ = ["install", "uninstall", "reset", "new_doc", "run_command", "HANDLER_ERRORS", "is_installed"]

_SAVED: Dict[str, Optional[types.ModuleType]] = {}
_MODULES: Dict[str, types.ModuleType] = {}
_BUILT: Dict[str, types.ModuleType] = {}


def _mod(name: str, **attrs: Any) -> types.ModuleType:
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    m.__fakerhino__ = True  # type: ignore[attr-defined]
    return m


class SerializationOptions:
    def __init__(self) -> None:
        self.RhinoVersion = 8
        self.WriteUserData = True
        self.WriteRenderMeshes = True
        self.WriteAnalysisMeshes = True


class _CommandAliasList:
    _aliases: Dict[str, str] = {}

    @staticmethod
    def Add(alias: str, macro: str) -> bool:
        if alias in _CommandAliasList._aliases:
            return False
        _CommandAliasList._aliases[alias] = macro
        return True

    @staticmethod
    def SetMacro(alias: str, macro: str) -> bool:
        if alias not in _CommandAliasList._aliases:
            return False
        _CommandAliasList._aliases[alias] = macro
        return True

    @staticmethod
    def GetMacro(alias: str) -> Optional[str]:
        return _CommandAliasList._aliases.get(alias)

    @staticmethod
    def IsAlias(alias: str) -> bool:
        return alias in _CommandAliasList._aliases

    @staticmethod
    def Delete(alias: str) -> bool:
        return _CommandAliasList._aliases.pop(alias, None) is not None

    @staticmethod
    def GetNames() -> List[str]:
        return list(_CommandAliasList._aliases)

    @staticmethod
    def Clear() -> None:
        _CommandAliasList._aliases.clear()

    @classmethod
    def _get_count(cls) -> int:
        return len(cls._aliases)


class RhinoMath:
    UnsetIntIndex = -2147483647
    UnsetValue = -1.23432101234321e308
    ZeroTolerance = 2.3283064365386963e-10

    @staticmethod
    def ToRadians(deg: float) -> float:
        import math
        return math.radians(deg)

    @staticmethod
    def ToDegrees(rad: float) -> float:
        import math
        return math.degrees(rad)


def _build() -> Dict[str, types.ModuleType]:
    g = _geometry
    geometry = _mod("Rhino.Geometry", **{k: getattr(g, k) for k in [
        "Point3d", "Point3f", "Vector3d", "Interval", "Line", "Plane", "BoundingBox", "Transform", "GeometryBase",
        "Point2d", "Point", "PointCloud", "Curve", "LineCurve", "PolylineCurve", "NurbsCurve", "ControlPoint", "Mesh",
        "MeshFace", "MeshingParameters", "MeshType", "Brep", "BrepVertex", "BrepEdge", "Extrusion", "SubD",
        "AnnotationBase", "TextEntity", "TextDot", "Hatch", "InstanceReferenceGeometry", "Surface", "Polyline",
        "Circle", "Cylinder", "CommonObject"]})
    d = _docobjects
    docobjects = _mod("Rhino.DocObjects", **{k: getattr(d, k) for k in d.__all__})
    docobjects.InstanceDefinition = d.InstanceDefinition  # type: ignore[attr-defined]
    tables = _mod("Rhino.DocObjects.Tables", ObjectTable=_doc.ObjectTable, LayerTable=_doc.LayerTable,
                  InstanceDefinitionTable=_doc.InstanceDefinitionTable, ViewTable=_doc.ViewTable)
    docobjects.Tables = tables  # type: ignore[attr-defined]
    commands = _mod("Rhino.Commands", Command=_doc.Command, CommandEventArgs=_doc.CommandEventArgs,
                    Result=_doc.Result)
    display = _mod("Rhino.Display", **{k: getattr(_display, k) for k in [
        "DisplayConduit", "DisplayPipeline", "DrawEventArgs", "CalculateBoundingBoxEventArgs", "DisplayMaterial"]})
    fileio = _mod("Rhino.FileIO", SerializationOptions=SerializationOptions)
    runtime = _mod("Rhino.Runtime", CommonObject=g.CommonObject)
    inp = _mod("Rhino.Input", RhinoGet=_inputs.RhinoGet, GetResult=_inputs.GetResult)
    custom = _mod("Rhino.Input.Custom", GetOption=_inputs.GetOption, GetString=_inputs.GetString,
                  GetInteger=_inputs.GetInteger, CommandLineOption=_inputs.CommandLineOption)
    inp.Custom = custom  # type: ignore[attr-defined]
    appsettings = _mod("Rhino.ApplicationSettings", CommandAliasList=_CommandAliasList)
    eto_mods = _eto.make_modules()
    rhino = _mod("Rhino", RhinoDoc=_doc.RhinoDoc, RhinoApp=_doc.RhinoApp, UnitSystem=_doc.UnitSystem,
                 RhinoMath=RhinoMath, Geometry=geometry, DocObjects=docobjects, Commands=commands,
                 Display=display, FileIO=fileio, Runtime=runtime, Input=inp, ApplicationSettings=appsettings,
                 UI=eto_mods["Rhino.UI"])

    drawing = _mod("System.Drawing", Color=Color, PointF=PointF, Rectangle=Rectangle)
    generic = _mod("System.Collections.Generic", List=GenericList)
    specialized = _mod("System.Collections.Specialized", NameValueCollection=NameValueCollection)
    collections = _mod("System.Collections", Generic=generic, Specialized=specialized)

    def _passthrough(fn: Any) -> Any:
        return fn

    class _GenericDelegate:
        def __getitem__(self, _t: Any) -> Any:
            return _passthrough

        def __call__(self, fn: Any) -> Any:
            return fn

    system = _mod("System", Guid=Guid, Drawing=drawing, Collections=collections, EventHandler=_GenericDelegate(),
                  Action=_GenericDelegate(), Func=_GenericDelegate(), Array=list, String=str, Double=float,
                  Int32=int, Boolean=bool)

    def _escape_test(throw_exception: bool = True, reset: bool = False) -> bool:
        return False

    scriptcontext = _mod("scriptcontext", doc=None, sticky={}, id=1, escape_test=_escape_test,
                         errorhandler=None)

    mods = {
        "Rhino": rhino, "Rhino.Geometry": geometry, "Rhino.DocObjects": docobjects,
        "Rhino.DocObjects.Tables": tables, "Rhino.Commands": commands, "Rhino.Display": display,
        "Rhino.FileIO": fileio, "Rhino.Runtime": runtime, "Rhino.Input": inp, "Rhino.Input.Custom": custom,
        "Rhino.ApplicationSettings": appsettings, "Rhino.UI": eto_mods["Rhino.UI"],
        "System": system, "System.Drawing": drawing, "System.Collections": collections,
        "System.Collections.Generic": generic, "System.Collections.Specialized": specialized,
        "scriptcontext": scriptcontext, "Eto": eto_mods["Eto"], "Eto.Forms": eto_mods["Eto.Forms"],
        "Eto.Drawing": eto_mods["Eto.Drawing"],
    }
    for m in mods.values():
        m.__fakerhino__ = True  # type: ignore[attr-defined]
    return mods


def is_installed() -> bool:
    return bool(_MODULES) and sys.modules.get("Rhino") is _MODULES.get("Rhino")


def install() -> Dict[str, types.ModuleType]:
    """Inject the fake modules into sys.modules (idempotent). Returns the module dict."""
    global _MODULES, _BUILT
    if is_installed():
        return _MODULES
    # Build the module objects once per process and re-use them on every install(), so modules that
    # imported the fake earlier (e.g. rhino.adapter, ui.conduit) keep seeing the very same classes.
    if not _BUILT:
        _BUILT = _build()
    _MODULES = dict(_BUILT)
    for name, mod in _MODULES.items():
        if name not in _SAVED:
            _SAVED[name] = sys.modules.get(name)
        sys.modules[name] = mod
    reset()
    return _MODULES


def uninstall() -> None:
    """Remove the fake modules, restoring whatever was in sys.modules before install()."""
    global _MODULES
    reset()
    for name in list(_MODULES):
        prev = _SAVED.pop(name, None)
        if prev is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = prev
    _MODULES = {}


def reset() -> None:
    """Clear global fake state: event handlers, sticky, output, conduits, input queue, aliases."""
    for ev_owner in (_doc.RhinoDoc, _doc.Command, _doc.RhinoApp):
        for v in vars(ev_owner).values():
            if isinstance(v, FakeEvent):
                v.clear()
    del HANDLER_ERRORS[:]
    del _doc.RhinoApp.OUTPUT[:]
    del _doc.RhinoApp.SCRIPTS[:]
    _doc.ACTIVE_DOC[0] = None
    _doc.Command._running = []
    _geometry.IDEF_BBOX.clear()
    _display.reset()
    _inputs.reset()
    _CommandAliasList.Clear()
    sc = _MODULES.get("scriptcontext")
    if sc is not None:
        sc.sticky.clear()  # type: ignore[attr-defined]
        sc.doc = None  # type: ignore[attr-defined]


def new_doc(name: str = "fake.3dm", tolerance: float = 0.001, units: Any = None) -> Any:
    """Create a RhinoDoc, make it the active doc and scriptcontext.doc."""
    d = _doc.RhinoDoc(name, tolerance, units)
    sc = _MODULES.get("scriptcontext")
    if sc is not None:
        sc.doc = d  # type: ignore[attr-defined]
    return d


run_command = _doc.run_command
display = _display
inputs = _inputs
output = _doc.RhinoApp.OUTPUT
