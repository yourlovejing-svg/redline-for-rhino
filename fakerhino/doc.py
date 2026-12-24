"""Fake RhinoDoc + tables + undo, RhinoApp, Rhino.Commands.Command events.

Event semantics follow the RhinoCommon source/docs (see fakerhino/README.md):
  * ObjectTable.Add* fires AddRhinoObject.
  * Delete fires DeleteRhinoObject; the deleted object stays in the doc (IsDeleted) and can be undeleted.
  * Replace (and Transform with deleteOriginal) fires ReplaceRhinoObject, then DeleteRhinoObject (old object),
    then AddRhinoObject (new object, SAME id). During Undo/Redo: Replace, Delete, then UndeleteRhinoObject.
  * ModifyAttributes fires ModifyObjectAttributes (same RhinoObject, new attributes).
  * Command.BeginCommand / EndCommand are static events; CommandEventArgs are only valid inside the handler.
  * BeginUndoRecord returns 0 if an undo record is already active (e.g. inside a command).
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from ._base import FakeEvent, Guid, make_enum
from .docobjects import (InstanceDefinition, Layer, ObjectAttributes, ObjectEnumeratorSettings, ObjectMode,
                         ObjRef, RhinoModifyObjectAttributesEventArgs, RhinoObject, RhinoObjectEventArgs,
                         RhinoReplaceObjectEventArgs)
from .geometry import (IDEF_BBOX, BoundingBox, GeometryBase, InstanceReferenceGeometry, Line,  # noqa: F401
                       LineCurve, ObjectType, Point, Point3d, PolylineCurve, Transform)

UnitSystem = make_enum("UnitSystem", {
    "None": 0, "Angstroms": 12, "Nanometers": 13, "Microns": 1, "Millimeters": 2, "Centimeters": 3,
    "Decimeters": 14, "Meters": 4, "Dekameters": 15, "Hectometers": 16, "Kilometers": 5, "Megameters": 17,
    "Gigameters": 18, "Microinches": 6, "Mils": 7, "Inches": 8, "Feet": 9, "Yards": 19, "Miles": 10,
    "PrinterPoints": 20, "PrinterPicas": 21, "NauticalMiles": 22, "AstronomicalUnits": 23, "LightYears": 24,
    "Parsecs": 25, "CustomUnits": 11, "Unset": 255,
})

Result = make_enum("Result", {"Success": 0, "Cancel": 1, "Nothing": 2, "Failure": 3, "UnknownCommand": 4,
                              "CancelModelessDialog": 5, "ExitRhino": 268435455})

ACTIVE_DOC: List[Any] = [None]


# ============================================================================== RhinoApp
class RhinoApp:
    OUTPUT: List[str] = []
    SCRIPTS: List[str] = []
    Idle = FakeEvent("RhinoApp.Idle")
    EscapeKeyPressed = FakeEvent("RhinoApp.EscapeKeyPressed")

    @staticmethod
    def WriteLine(*args: Any) -> None:
        if not args:
            RhinoApp.OUTPUT.append("")
            return
        text = str(args[0])
        if len(args) > 1:
            text = text.format(*args[1:])
        RhinoApp.OUTPUT.append(text)

    @staticmethod
    def Write(*args: Any) -> None:
        RhinoApp.WriteLine(*args)

    @staticmethod
    def RunScript(script: str, echo: bool = True) -> bool:
        RhinoApp.SCRIPTS.append(script)
        return True

    @staticmethod
    def InvokeOnUiThread(method: Callable[..., Any], *args: Any) -> None:
        method(*args)

    @staticmethod
    def SetCommandPrompt(prompt: str) -> None:
        RhinoApp.OUTPUT.append("[prompt] " + prompt)

    Version = "8.0.0.0 (fake)"
    ExeVersion = 8


# ============================================================================== commands
class CommandEventArgs:
    """Valid only inside the event handler (RhinoCommon nulls the native pointer afterwards)."""

    def __init__(self, doc: Any, english: str, result: Any, command_id: Optional[Guid] = None,
                 plugin: str = ""):
        self._valid = True
        self._doc = doc
        self._english = english
        self._result = result
        self._id = command_id or Guid.NewGuid()
        self._plugin = plugin

    def _check(self) -> None:
        if not self._valid:
            raise RuntimeError("CommandEventArgs used after the event handler returned (native pointer is null)")

    @property
    def CommandEnglishName(self) -> str:
        self._check()
        return self._english

    @property
    def CommandLocalName(self) -> str:
        self._check()
        return self._english

    @property
    def CommandId(self) -> Guid:
        self._check()
        return self._id

    @property
    def CommandPluginName(self) -> str:
        self._check()
        return self._plugin

    @property
    def CommandResult(self) -> Any:
        return self._result

    @property
    def Document(self) -> Any:
        return self._doc

    @property
    def DocumentRuntimeSerialNumber(self) -> int:
        return self._doc.RuntimeSerialNumber if self._doc is not None else 0


class Command:
    BeginCommand = FakeEvent("Command.BeginCommand")
    EndCommand = FakeEvent("Command.EndCommand")
    _running: List[str] = []

    @staticmethod
    def InCommand() -> bool:
        return bool(Command._running)

    @staticmethod
    def InScriptRunnerCommand() -> bool:
        return bool(Command._running)


def run_command(doc: "RhinoDoc", english_name: str, body: Optional[Callable[[], Any]] = None,
                result: Any = None) -> Any:
    """Fake-only: run `body` as if it were Rhino command `english_name` (Begin/EndCommand + undo record)."""
    res = Result.Success if result is None else result
    args = CommandEventArgs(doc, english_name, Result.Nothing)
    Command._running.append(english_name)
    Command.BeginCommand.fire(None, args)
    args._valid = False
    outer = doc._begin_record("Command: " + english_name, command=True)
    value = None
    try:
        if body is not None:
            value = body()
    finally:
        doc._end_record(outer)
        Command._running.pop()
        end = CommandEventArgs(doc, english_name, res)
        Command.EndCommand.fire(None, end)
        end._valid = False
    return value


# ============================================================================== tables
class LayerTable:
    def __init__(self, doc: "RhinoDoc"):
        self._doc = doc
        self._layers: List[Layer] = []
        self.CurrentLayerIndex = 0
        d = Layer()
        d.Name = "Default"
        self.Add(d)

    def _full_path(self, layer: Layer) -> str:
        parts = [layer.Name]
        pid = layer.ParentLayerId
        guard = 0
        while pid != Guid.Empty and guard < 100:
            parent = self.FindId(pid)
            if parent is None:
                break
            parts.append(parent.Name)
            pid = parent.ParentLayerId
            guard += 1
        return "::".join(reversed(parts))

    def Add(self, *args: Any) -> int:
        if len(args) == 2:
            lay = Layer()
            lay.Name, lay.Color = args[0], args[1]
        else:
            src = args[0]
            lay = Layer()
            lay.Name, lay.ParentLayerId, lay.Color = src.Name, src.ParentLayerId, src.Color
            lay.IsVisible, lay.IsLocked = src.IsVisible, src.IsLocked
        if not lay.Name or "::" in lay.Name:
            return -1
        for other in self._layers:
            if not other.IsDeleted and other.Name == lay.Name and other.ParentLayerId == lay.ParentLayerId:
                return -1
        lay.Index = lay.LayerIndex = len(self._layers)
        lay.FullPath = self._full_path(lay)
        self._layers.append(lay)
        return lay.Index

    def AddPath(self, path: str) -> int:
        """Fake-only helper: create every layer of "A::B::C" and return the index of the last."""
        parent = Guid.Empty
        idx = -1
        acc = []
        for name in path.split("::"):
            acc.append(name)
            idx = self.FindByFullPath("::".join(acc), -1)
            if idx < 0:
                lay = Layer()
                lay.Name, lay.ParentLayerId = name, parent
                idx = self.Add(lay)
            parent = self._layers[idx].Id
        return idx

    def FindByFullPath(self, layerPath: str, notFoundReturnValue: int) -> int:
        for lay in self._layers:
            if not lay.IsDeleted and lay.FullPath == layerPath:
                return lay.Index
        return notFoundReturnValue

    def FindId(self, layerId: Guid) -> Optional[Layer]:
        for lay in self._layers:
            if lay.Id == layerId and not lay.IsDeleted:
                return lay
        return None

    def FindIndex(self, index: int) -> Optional[Layer]:
        return self._layers[index] if 0 <= index < len(self._layers) else None

    def FindName(self, name: str) -> Optional[Layer]:
        for lay in self._layers:
            if lay.Name == name and not lay.IsDeleted:
                return lay
        return None

    def Delete(self, index: int, quiet: bool = True) -> bool:
        lay = self.FindIndex(index)
        if lay is None or index == self.CurrentLayerIndex:
            return False
        if any(o.Attributes.LayerIndex == index for o in self._doc.Objects._active.values()):
            return False
        lay.IsDeleted = True
        lay.FullPath = ""
        return True

    def __getitem__(self, index: int) -> Layer:
        return self._layers[index]

    def __len__(self) -> int:
        return len(self._layers)

    def __iter__(self) -> Iterator[Layer]:
        return iter(list(self._layers))

    @property
    def Count(self) -> int:
        return len(self._layers)

    @property
    def ActiveCount(self) -> int:
        return sum(1 for lay in self._layers if not lay.IsDeleted)


class InstanceDefinitionTable:
    def __init__(self, doc: "RhinoDoc"):
        self._doc = doc
        self._defs: List[InstanceDefinition] = []

    def Add(self, name: str, description: str, basePoint: Point3d, geometry: Iterable[GeometryBase],
            attributes: Any = None) -> int:
        geoms = [g.Duplicate() for g in geometry]
        idef = InstanceDefinition(len(self._defs), name, geoms, basePoint)
        bb = BoundingBox()
        for g in geoms:
            bb.Union(g.GetBoundingBox(True))
        IDEF_BBOX[str(idef.Id)] = bb
        self._defs.append(idef)
        return idef.Index

    def FindId(self, instanceId: Guid) -> Optional[InstanceDefinition]:
        for d in self._defs:
            if d.Id == instanceId and not d.IsDeleted:
                return d
        return None

    def Find(self, name: str) -> Optional[InstanceDefinition]:
        for d in self._defs:
            if d.Name == name and not d.IsDeleted:
                return d
        return None

    def __getitem__(self, i: int) -> InstanceDefinition:
        return self._defs[i]

    @property
    def Count(self) -> int:
        return len(self._defs)


class _Viewport:
    def __init__(self) -> None:
        self.zoomed: List[BoundingBox] = []
        self.Name = "Perspective"

    def ZoomBoundingBox(self, box: BoundingBox) -> bool:
        self.zoomed.append(box)
        return True


class _View:
    def __init__(self, views: "ViewTable"):
        self._views = views
        self.ActiveViewport = _Viewport()
        self.MainViewport = self.ActiveViewport

    def Redraw(self) -> None:
        self._views.redraw_count += 1


class ViewTable:
    def __init__(self, doc: "RhinoDoc"):
        self._doc = doc
        self.redraw_count = 0
        self.ActiveView = _View(self)
        self.EnableRedraw = True

    def Redraw(self) -> None:
        self.redraw_count += 1


# ============================================================================== undo
class _UndoRecord:
    def __init__(self, serial: int, description: str, command: bool):
        self.serial = serial
        self.description = description
        self.command = command
        self.actions: List[Tuple[str, Any, Any]] = []   # (kind, before, after)


# ============================================================================== object table
class ObjectTable:
    def __init__(self, doc: "RhinoDoc"):
        self._doc = doc
        self._active: Dict[str, RhinoObject] = {}       # id str -> object (insertion order kept)
        self._deleted: List[RhinoObject] = []

    # ---------------------------------------------------------------- helpers
    def _resolve(self, ref: Any) -> Optional[RhinoObject]:
        if isinstance(ref, RhinoObject):
            return ref if not ref.IsDeleted else None
        if isinstance(ref, ObjRef):
            return self.FindId(ref.ObjectId)
        return self.FindId(Guid(ref))

    def _fire(self, name: str, args: Any) -> None:
        getattr(RhinoDocType, name).fire(self._doc, args)

    def _log(self, kind: str, before: Any, after: Any) -> None:
        rec = self._doc._current_record
        if rec is not None and not self._doc._in_undo:
            rec.actions.append((kind, before, after))
        self._doc.Modified = True

    @staticmethod
    def _modes_block(obj: RhinoObject) -> bool:
        return obj._attrs.Mode in (ObjectMode.Locked, ObjectMode.Hidden) or not obj._attrs.Visible

    # ---------------------------------------------------------------- queries
    def FindId(self, id: Any) -> Optional[RhinoObject]:
        return self._active.get(str(Guid(id)))

    def Find(self, id: Any) -> Optional[RhinoObject]:
        return self.FindId(id)

    def __iter__(self) -> Iterator[RhinoObject]:
        return iter(list(self._active.values()))

    @property
    def Count(self) -> int:
        return len(self._active)

    def GetObjectList(self, settings: Any) -> List[RhinoObject]:
        if not isinstance(settings, ObjectEnumeratorSettings):
            s = ObjectEnumeratorSettings()
            if settings is not None and not isinstance(settings, type):
                s.ObjectTypeFilter = settings
            settings = s
        out: List[RhinoObject] = []
        candidates = list(self._active.values())
        if settings.DeletedObjects:
            candidates += list(self._deleted)
        for o in candidates:
            if o.IsDeleted and not settings.DeletedObjects:
                continue
            mode = o._attrs.Mode
            hidden = mode == ObjectMode.Hidden or not o._attrs.Visible
            locked = mode == ObjectMode.Locked
            if hidden and not settings.HiddenObjects:
                continue
            if locked and not settings.LockedObjects:
                continue
            if not hidden and not locked and not settings.NormalObjects and not o.IsDeleted:
                continue
            if o.IsReference and not settings.ReferenceObjects:
                continue
            if not o.IsReference and not settings.ActiveObjects:
                continue
            tf = int(settings.ObjectTypeFilter)
            if tf and not (int(o.ObjectType) & tf):
                continue
            if settings.LayerIndexFilter >= 0 and o._attrs.LayerIndex != settings.LayerIndexFilter:
                continue
            if settings.NameFilter and o._attrs.Name != settings.NameFilter:
                continue
            if settings.SelectedObjectsFilter and not o._selected:
                continue
            out.append(o)
        return out

    # ---------------------------------------------------------------- add
    def _new_attrs(self, attributes: Optional[ObjectAttributes]) -> ObjectAttributes:
        a = attributes.Duplicate() if attributes is not None else self._doc.CreateDefaultAttributes()
        lay = self._doc.Layers.FindIndex(a.LayerIndex)
        if lay is None or lay.IsDeleted:
            a.LayerIndex = self._doc.Layers.CurrentLayerIndex
        # ObjectAttributes.ObjectId docs: keep the id if it is not empty and not used by another object.
        if a.ObjectId == Guid.Empty or str(a.ObjectId) in self._active:
            a.ObjectId = Guid.NewGuid()
        return a

    def Add(self, geometry: GeometryBase, attributes: Optional[ObjectAttributes] = None, history: Any = None,
            reference: bool = False) -> Guid:
        if geometry is None:
            raise ValueError("geometry")  # ArgumentNullException
        if isinstance(geometry, InstanceReferenceGeometry):
            idef = self._doc.InstanceDefinitions.FindId(geometry.ParentIdefId)
            if idef is None:
                return Guid.Empty
        obj = RhinoObject(self._doc, geometry.Duplicate(), self._new_attrs(attributes))
        obj.IsReference = bool(reference)
        self._active[str(obj.Id)] = obj
        self._log("add", None, obj)
        self._fire("AddRhinoObject", RhinoObjectEventArgs(obj))
        return obj.Id

    def AddInstanceObject(self, instanceDefinitionIndex: int, instanceXform: Transform,
                          attributes: Optional[ObjectAttributes] = None, history: Any = None,
                          reference: bool = False) -> Guid:
        idef = self._doc.InstanceDefinitions[instanceDefinitionIndex]
        return self.Add(InstanceReferenceGeometry(idef.Id, instanceXform), attributes, history, reference)

    def AddPoint(self, point: Any, attributes: Optional[ObjectAttributes] = None) -> Guid:
        return self.Add(Point(point), attributes)

    def AddLine(self, a: Any, b: Optional[Point3d] = None, attributes: Optional[ObjectAttributes] = None) -> Guid:
        return self.Add(LineCurve(a, b) if b is not None else LineCurve(a), attributes)

    def AddPolyline(self, points: Iterable[Point3d], attributes: Optional[ObjectAttributes] = None) -> Guid:
        return self.Add(PolylineCurve(points), attributes)

    def _typed_add(self, geometry: GeometryBase, attributes: Optional[ObjectAttributes] = None,
                   *rest: Any) -> Guid:
        return self.Add(geometry, attributes)

    AddCurve = AddBrep = AddMesh = AddExtrusion = AddSubD = AddPointCloud = AddTextDot = AddHatch = _typed_add
    AddText = AddSurface = _typed_add

    # ---------------------------------------------------------------- delete / undelete / purge
    def Delete(self, ref: Any, quiet: bool = True, ignoreModes: bool = False) -> Any:
        if isinstance(ref, (list, tuple)):
            return sum(1 for r in ref if self.Delete(r, quiet))
        obj = self._resolve(ref)
        if obj is None:
            return False
        if not ignoreModes and self._modes_block(obj):
            return False
        self._delete_obj(obj)
        return True

    def _delete_obj(self, obj: RhinoObject) -> None:
        del self._active[str(obj.Id)]
        obj.IsDeleted = True
        self._deleted.append(obj)
        self._log("delete", obj, None)
        self._fire("DeleteRhinoObject", RhinoObjectEventArgs(obj))

    def Undelete(self, ref: Any) -> bool:
        obj = ref if isinstance(ref, RhinoObject) else next(
            (o for o in self._deleted if o.RuntimeSerialNumber == ref), None)
        if obj is None or not obj.IsDeleted or str(obj.Id) in self._active:
            return False
        self._deleted.remove(obj)
        obj.IsDeleted = False
        self._active[str(obj.Id)] = obj
        self._log("undelete", None, obj)
        self._fire("UndeleteRhinoObject", RhinoObjectEventArgs(obj))
        return True

    def Purge(self, ref: Any) -> bool:
        obj = ref if isinstance(ref, RhinoObject) else self.FindId(ref)
        if obj is None:
            return False
        self._active.pop(str(obj.Id), None)
        if obj in self._deleted:
            self._deleted.remove(obj)
        self._fire("PurgeRhinoObject", RhinoObjectEventArgs(obj))
        return True

    # ---------------------------------------------------------------- replace / transform
    def Replace(self, ref: Any, geometry: Any, ignoreModes: Any = None) -> bool:
        # typed overloads Replace(id, Point3d / Line / Polyline / Brep ...) and Replace(id, GeometryBase, bool)
        if isinstance(geometry, Point3d):
            geometry = Point(geometry)
        elif isinstance(geometry, Line):
            geometry = LineCurve(geometry)
        elif isinstance(geometry, RhinoObject):
            geometry = geometry.Geometry
        old = self._resolve(ref)
        if old is None or geometry is None:
            return False
        if not ignoreModes and self._modes_block(old):
            return False   # conservative: 2-arg overloads refuse locked/hidden objects in the fake
        self._replace_obj(old, geometry.Duplicate(), undo=False)
        return True

    def _replace_obj(self, old: RhinoObject, new_geom: GeometryBase, undo: bool,
                     new_obj: Optional[RhinoObject] = None) -> RhinoObject:
        new = new_obj if new_obj is not None else RhinoObject(self._doc, new_geom, old._attrs.Duplicate())
        self._fire("ReplaceRhinoObject", RhinoReplaceObjectEventArgs(self._doc, old, new))
        del self._active[str(old.Id)]
        old.IsDeleted = True
        self._deleted.append(old)
        self._fire("DeleteRhinoObject", RhinoObjectEventArgs(old))
        if new in self._deleted:
            self._deleted.remove(new)
        new.IsDeleted = False
        self._active[str(new.Id)] = new
        if undo:
            self._fire("UndeleteRhinoObject", RhinoObjectEventArgs(new))
        else:
            self._log("replace", old, new)
            self._fire("AddRhinoObject", RhinoObjectEventArgs(new))
        return new

    def Transform(self, ref: Any, xform: Transform, deleteOriginal: bool) -> Guid:
        obj = self._resolve(ref)
        if obj is None:
            return Guid.Empty
        g = obj.Geometry.Duplicate()
        g.Transform(xform)
        if deleteOriginal:
            if self._modes_block(obj):
                return Guid.Empty
            return self._replace_obj(obj, g, undo=False).Id
        a = obj._attrs.Duplicate()
        a.ObjectId = Guid.Empty
        return self.Add(g, a)

    def ReplaceInstanceObject(self, ref: Any, instanceDefinitionIndex: int) -> bool:
        obj = self._resolve(ref)
        if obj is None or not isinstance(obj.Geometry, InstanceReferenceGeometry):
            return False
        idef = self._doc.InstanceDefinitions[instanceDefinitionIndex]
        g = InstanceReferenceGeometry(idef.Id, obj.Geometry.Xform)
        self._replace_obj(obj, g, undo=False)
        return True

    # ---------------------------------------------------------------- attributes
    def ModifyAttributes(self, ref: Any, newAttributes: ObjectAttributes, quiet: bool) -> bool:
        obj = self._resolve(ref)
        if obj is None or newAttributes is None:
            return False
        old = obj._attrs
        new = newAttributes.Duplicate()
        new.ObjectId = Guid(old.ObjectId)  # "Cannot be used to change object id."
        lay = self._doc.Layers.FindIndex(new.LayerIndex)
        if lay is None or lay.IsDeleted:
            return False
        obj._attrs = new
        obj._edited = None
        self._log("attrs", old, new)
        self._fire("ModifyObjectAttributes", RhinoModifyObjectAttributesEventArgs(self._doc, obj, old, new))
        return True

    # ---------------------------------------------------------------- selection
    def UnselectAll(self, ignorePersistentSelections: bool = True) -> int:
        n = 0
        for o in self._active.values():
            if o._selected:
                o._selected = 0
                n += 1
        return n

    def Select(self, ref: Any, select: bool = True) -> bool:
        o = self._resolve(ref)
        if o is None:
            return False
        o._selected = 1 if select else 0
        return True


# ============================================================================== RhinoDoc
class RhinoDoc:
    # static events (RhinoDoc.AddRhinoObject += handler)
    AddRhinoObject = FakeEvent("RhinoDoc.AddRhinoObject")
    DeleteRhinoObject = FakeEvent("RhinoDoc.DeleteRhinoObject")
    ReplaceRhinoObject = FakeEvent("RhinoDoc.ReplaceRhinoObject")
    UndeleteRhinoObject = FakeEvent("RhinoDoc.UndeleteRhinoObject")
    PurgeRhinoObject = FakeEvent("RhinoDoc.PurgeRhinoObject")
    ModifyObjectAttributes = FakeEvent("RhinoDoc.ModifyObjectAttributes")
    BeforeTransformObjects = FakeEvent("RhinoDoc.BeforeTransformObjects")
    SelectObjects = FakeEvent("RhinoDoc.SelectObjects")
    DeselectObjects = FakeEvent("RhinoDoc.DeselectObjects")
    DeselectAllObjects = FakeEvent("RhinoDoc.DeselectAllObjects")
    LayerTableEvent = FakeEvent("RhinoDoc.LayerTableEvent")
    CloseDocument = FakeEvent("RhinoDoc.CloseDocument")
    NewDocument = FakeEvent("RhinoDoc.NewDocument")
    EndOpenDocument = FakeEvent("RhinoDoc.EndOpenDocument")
    ActiveDocumentChanged = FakeEvent("RhinoDoc.ActiveDocumentChanged")

    _serials = 0

    def __init__(self, name: str = "fake.3dm", tolerance: float = 0.001, units: Any = None):
        RhinoDoc._serials += 1
        self.RuntimeSerialNumber = RhinoDoc._serials
        self.Name = name
        self.Path = "/tmp/" + name if name else ""
        self.ModelAbsoluteTolerance = tolerance
        self.ModelAngleToleranceRadians = 0.0174532925199433
        self.ModelUnitSystem = units if units is not None else UnitSystem.Meters
        self.Modified = False
        self.UndoRecordingEnabled = True
        self.Objects = ObjectTable(self)
        self.Layers = LayerTable(self)
        self.InstanceDefinitions = InstanceDefinitionTable(self)
        self.Views = ViewTable(self)
        self._undo_serial = 0
        self._current_record: Optional[_UndoRecord] = None
        self._undo_stack: List[_UndoRecord] = []
        self._redo_stack: List[_UndoRecord] = []
        self._in_undo = False
        self.UndoActive = False
        self.RedoActive = False
        self.undo_log: List[Tuple[Any, ...]] = []   # fake-only: ("begin", desc, serial) / ("end", serial, ok)
        ACTIVE_DOC[0] = self

    ActiveDoc: Any = None   # replaced by a class property below

    # --------------------------------------------------------------- attributes
    def CreateDefaultAttributes(self) -> ObjectAttributes:
        a = ObjectAttributes()
        a.LayerIndex = self.Layers.CurrentLayerIndex
        return a

    # --------------------------------------------------------------- undo
    def _begin_record(self, description: str, command: bool = False) -> int:
        if self._current_record is not None or not self.UndoRecordingEnabled:
            return 0
        self._undo_serial += 1
        self._current_record = _UndoRecord(self._undo_serial, description, command)
        return self._undo_serial

    def _end_record(self, serial: int) -> bool:
        rec = self._current_record
        if serial == 0 or rec is None or rec.serial != serial:
            return False
        self._current_record = None
        if rec.actions:
            self._undo_stack.append(rec)
            self._redo_stack = []
        return True

    def BeginUndoRecord(self, description: str) -> int:
        """0 if recording was not started because undo information is already being recorded."""
        sn = self._begin_record(description)
        self.undo_log.append(("begin", description, sn))
        return sn

    def EndUndoRecord(self, undoRecordSerialNumber: int) -> bool:
        ok = self._end_record(undoRecordSerialNumber)
        self.undo_log.append(("end", undoRecordSerialNumber, ok))
        return ok

    @property
    def undo_records(self) -> List[_UndoRecord]:   # fake-only inspection
        return list(self._undo_stack)

    def Undo(self) -> bool:
        if not self._undo_stack:
            return False
        rec = self._undo_stack.pop()
        self._in_undo = True
        self.UndoActive = True
        try:
            for kind, before, after in reversed(rec.actions):
                self._revert(kind, before, after)
        finally:
            self._in_undo = False
            self.UndoActive = False
        self._redo_stack.append(rec)
        return True

    def _revert(self, kind: str, before: Any, after: Any) -> None:
        t = self.Objects
        if kind in ("add", "undelete"):
            if str(after.Id) in t._active and t._active[str(after.Id)] is after:
                t._delete_obj(after)
        elif kind == "delete":
            t.Undelete(before)
        elif kind == "replace":
            cur = t._active.get(str(after.Id))
            if cur is after:
                t._replace_obj(after, before.Geometry, undo=True, new_obj=before)
        elif kind == "attrs":
            obj = t._active.get(str(before.ObjectId))
            if obj is not None:
                cur = obj._attrs
                obj._attrs = before.Duplicate()
                t._fire("ModifyObjectAttributes",
                        RhinoModifyObjectAttributesEventArgs(self, obj, cur, obj._attrs))


class _ActiveDocDescriptor:
    def __get__(self, inst: Any, owner: Any) -> Any:
        return ACTIVE_DOC[0]


RhinoDoc.ActiveDoc = _ActiveDocDescriptor()  # type: ignore[assignment]
RhinoDocType = RhinoDoc
