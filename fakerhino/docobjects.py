"""Fake Rhino.DocObjects: ObjectAttributes, RhinoObject, Layer, enums, event args, enumerator settings."""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from ._base import Color, Guid, NameValueCollection, make_enum
from .geometry import CommonObject, GeometryBase, MeshType, ObjectType

ObjectMode = make_enum("ObjectMode", {"Normal": 0, "Hidden": 1, "Locked": 2, "InstanceDefinitionObject": 3})
ObjectColorSource = make_enum("ObjectColorSource", {"ColorFromLayer": 0, "ColorFromObject": 1,
                                                    "ColorFromMaterial": 2, "ColorFromParent": 3})
ObjectMaterialSource = make_enum("ObjectMaterialSource", {"MaterialFromLayer": 0, "MaterialFromObject": 1,
                                                          "MaterialFromParent": 3})
__all__ = ["ObjectType", "ObjectMode", "ObjectColorSource", "ObjectMaterialSource", "ObjectAttributes",
           "RhinoObject", "Layer", "ObjectEnumeratorSettings", "RhinoObjectEventArgs",
           "RhinoReplaceObjectEventArgs", "RhinoModifyObjectAttributesEventArgs", "InstanceDefinition", "ObjRef"]


class ObjectAttributes(CommonObject):
    def __init__(self) -> None:
        self.ObjectId = Guid.Empty
        self.LayerIndex = 0
        self.Name: Optional[str] = None
        self.ObjectColor = Color.FromArgb(255, 0, 0, 0)
        self.ColorSource = ObjectColorSource.ColorFromLayer
        self.MaterialIndex = -1
        self.MaterialSource = ObjectMaterialSource.MaterialFromLayer
        self.Mode = ObjectMode.Normal
        self.Visible = True
        self.LinetypeIndex = -1
        self.PlotWeight = 0.0
        self._groups: List[int] = []
        self._us: Dict[str, str] = {}

    # --- user strings (ObjectAttributes.SetUserString / GetUserString / GetUserStrings / DeleteUserString)
    def SetUserString(self, key: str, value: Optional[str]) -> bool:
        if value is None:
            self._us.pop(key, None)
        else:
            self._us[key] = str(value)
        return True

    def GetUserString(self, key: str) -> Optional[str]:
        return self._us.get(key)

    def GetUserStrings(self) -> NameValueCollection:
        return NameValueCollection(self._us)

    def DeleteUserString(self, key: str) -> bool:
        return self._us.pop(key, None) is not None

    def DeleteAllUserStrings(self) -> None:
        self._us = {}

    @property
    def UserStringCount(self) -> int:
        return len(self._us)

    # --- groups
    def GetGroupList(self) -> Optional[List[int]]:
        return list(self._groups) if self._groups else None

    def AddToGroup(self, groupIndex: int) -> None:
        if groupIndex not in self._groups:
            self._groups.append(groupIndex)

    def RemoveFromAllGroups(self) -> None:
        self._groups = []

    @property
    def GroupCount(self) -> int:
        return len(self._groups)

    def Duplicate(self) -> "ObjectAttributes":
        return copy.deepcopy(self)

    def _state(self) -> Dict[str, Any]:
        c = self.ObjectColor
        return {"id": str(self.ObjectId), "layer": self.LayerIndex, "name": self.Name,
                "color": [c.A, c.R, c.G, c.B], "cs": int(self.ColorSource), "mat": self.MaterialIndex,
                "ms": int(self.MaterialSource), "mode": int(self.Mode), "vis": self.Visible,
                "lt": self.LinetypeIndex, "pw": self.PlotWeight, "groups": list(self._groups),
                "us": dict(sorted(self._us.items()))}

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "ObjectAttributes":
        a = cls()
        a.ObjectId = Guid(s["id"])
        a.LayerIndex = s["layer"]
        a.Name = s["name"]
        a.ObjectColor = Color.FromArgb(*s["color"])
        a.ColorSource = ObjectColorSource.from_int(s["cs"])  # type: ignore[attr-defined]
        a.MaterialIndex = s["mat"]
        a.MaterialSource = ObjectMaterialSource.from_int(s["ms"])  # type: ignore[attr-defined]
        a.Mode = ObjectMode.from_int(s["mode"])  # type: ignore[attr-defined]
        a.Visible = s["vis"]
        a.LinetypeIndex = s["lt"]
        a.PlotWeight = s["pw"]
        a._groups = list(s["groups"])
        a._us = dict(s["us"])
        return a


# register ObjectAttributes for CommonObject.FromJSON (RhinoCommon's CreateCommonObjectHelper handles
# ON_3dmObjectAttributes -> ObjectAttributes)
from .geometry import _REGISTRY  # noqa: E402

_REGISTRY["ObjectAttributes"] = ObjectAttributes


class RhinoObject:
    _serial = 1000

    def __init__(self, doc: Any, geometry: GeometryBase, attributes: ObjectAttributes):
        RhinoObject._serial += 1
        self._doc = doc
        self._geom = geometry
        self._attrs = attributes
        self._edited: Optional[ObjectAttributes] = None
        self.IsDeleted = False
        self.RuntimeSerialNumber = RhinoObject._serial
        self.IsReference = False
        self._selected = 0
        self.render_meshes: List[Any] = []   # fake-only: what GetMeshes(MeshType.Render) returns

    @property
    def Id(self) -> Guid:
        return Guid(self._attrs.ObjectId)

    @property
    def Document(self) -> Any:
        return self._doc

    @property
    def Geometry(self) -> GeometryBase:
        # NOTE real RhinoCommon returns doc-owned geometry; modifying it makes a private copy. Don't mutate.
        return self._geom

    def DuplicateGeometry(self) -> GeometryBase:
        return self._geom.Duplicate()

    @property
    def Attributes(self) -> ObjectAttributes:
        # A cached editable copy (like RhinoCommon's private copy); refreshed whenever the document
        # changed the object's attributes (ModifyAttributes, Undo) since it was handed out.
        if self._edited is None or getattr(self, "_edited_src", None) is not self._attrs:
            self._edited = self._attrs.Duplicate()
            self._edited_src = self._attrs
        return self._edited

    @Attributes.setter
    def Attributes(self, value: ObjectAttributes) -> None:
        self._edited = value.Duplicate()
        self._edited.ObjectId = Guid(self._attrs.ObjectId)
        self._edited_src = self._attrs

    def CommitChanges(self) -> bool:
        if self._edited is None:
            return True
        ok = self._doc.Objects.ModifyAttributes(self.Id, self._edited, True)
        self._edited = None
        return ok

    @property
    def ObjectType(self) -> Any:
        return self._geom.ObjectType

    @property
    def Name(self) -> Optional[str]:
        return self._attrs.Name

    @property
    def IsInstanceDefinitionGeometry(self) -> bool:
        return False

    @property
    def IsLocked(self) -> bool:
        return self._attrs.Mode == ObjectMode.Locked

    @property
    def IsHidden(self) -> bool:
        return self._attrs.Mode == ObjectMode.Hidden

    def IsSelected(self, checkSubObjects: bool = False) -> int:
        return self._selected

    def Select(self, on: bool, syncHighlight: bool = True) -> int:
        self._selected = 1 if on else 0
        return 1

    def GetMeshes(self, meshType: Any) -> List[Any]:
        return list(self.render_meshes) if meshType == MeshType.Render else []

    def __repr__(self) -> str:
        return "<RhinoObject {} {} deleted={}>".format(self.Id, type(self._geom).__name__, self.IsDeleted)


class ObjRef:
    def __init__(self, *args: Any):
        if len(args) == 2:
            self._doc, self._id = args[0], Guid(args[1])
        else:
            obj = args[0]
            self._doc, self._id = obj.Document, obj.Id

    @property
    def ObjectId(self) -> Guid:
        return self._id

    def Object(self) -> Optional[RhinoObject]:
        return self._doc.Objects.FindId(self._id)

    def Geometry(self) -> Optional[GeometryBase]:
        o = self.Object()
        return o.Geometry if o is not None else None

    def Dispose(self) -> None:
        pass


class Layer(CommonObject):
    def __init__(self) -> None:
        self.Name = ""
        self.Id = Guid.NewGuid()
        self.ParentLayerId = Guid.Empty
        self.Index = -1
        self.Color = Color.FromArgb(255, 0, 0, 0)
        self.IsVisible = True
        self.IsLocked = False
        self.IsDeleted = False
        self.FullPath = ""   # maintained by LayerTable
        self.LayerIndex = -1

    @staticmethod
    def GetDefaultLayerProperties() -> "Layer":
        return Layer()

    def _state(self) -> Dict[str, Any]:
        return {"name": self.Name, "id": str(self.Id), "parent": str(self.ParentLayerId)}

    @classmethod
    def _from_state(cls, s: Dict[str, Any]) -> "Layer":
        lay = cls()
        lay.Name, lay.Id, lay.ParentLayerId = s["name"], Guid(s["id"]), Guid(s["parent"])
        return lay


class InstanceDefinition:
    def __init__(self, index: int, name: str, objects: List[Any], base_point: Any):
        self.Index = index
        self.Id = Guid.NewGuid()
        self.Name = name
        self._objects = objects
        self.BasePoint = base_point
        self.IsDeleted = False

    def GetObjects(self) -> List[Any]:
        return list(self._objects)


class ObjectEnumeratorSettings:
    """Defaults per RhinoCommon: normal + locked, active objects, no lights/grips/hidden/deleted."""

    def __init__(self) -> None:
        self.NormalObjects = True
        self.LockedObjects = True
        self.HiddenObjects = False
        self.DeletedObjects = False
        self.ActiveObjects = True
        self.ReferenceObjects = False
        self.IdefObjects = False
        self.IncludeLights = False
        self.IncludeGrips = False
        self.IncludePhantoms = False
        self.SelectedObjectsFilter = False
        self.VisibleFilter = False
        self.ObjectTypeFilter = ObjectType.AnyObject
        self.LayerIndexFilter = -1
        self.NameFilter: Optional[str] = None


class _StaleArgsError(RuntimeError):
    pass


class RhinoObjectEventArgs:
    def __init__(self, obj: RhinoObject):
        self._obj = obj
        self._oid = obj.Id

    @property
    def ObjectId(self) -> Guid:
        return self._oid

    @property
    def TheObject(self) -> RhinoObject:
        return self._obj


class RhinoReplaceObjectEventArgs:
    def __init__(self, doc: Any, old: RhinoObject, new: RhinoObject):
        self.Document = doc
        self.OldRhinoObject = old
        self.NewRhinoObject = new
        self.ObjectId = old.Id


class RhinoModifyObjectAttributesEventArgs:
    def __init__(self, doc: Any, obj: RhinoObject, old: ObjectAttributes, new: ObjectAttributes):
        self.Document = doc
        self.RhinoObject = obj
        self.OldAttributes = old
        self.NewAttributes = new
