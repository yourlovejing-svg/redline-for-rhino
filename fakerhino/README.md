# fakerhino — in-memory fake of RhinoCommon for tests

Rhino cannot run in the sandbox, so `rhino/` and `ui/` are tested against this fake. It mirrors the
**names, call shapes and event semantics** of RhinoCommon 8 as seen from Python 3 under pythonnet; the
geometry math is deliberately simple. Every behaviour below that `rhino/` relies on was checked against
the RhinoCommon source (github.com/mcneel/rhino3dm `src/dotnet`, commit 0fee4d89, Dec 2026) — see
`rhino/README.md` for line references.

```python
import fakerhino
mods = fakerhino.install()         # sys.modules: Rhino, Rhino.Geometry, Rhino.DocObjects(.Tables), Rhino.Commands,
                                   # Rhino.Display, Rhino.FileIO, Rhino.Runtime, Rhino.Input(.Custom),
                                   # Rhino.ApplicationSettings, Rhino.UI, scriptcontext, System, System.Drawing,
                                   # System.Collections(.Generic/.Specialized), Eto, Eto.Forms, Eto.Drawing
doc = fakerhino.new_doc("block7.3dm")   # also scriptcontext.doc and Rhino.RhinoDoc.ActiveDoc
fakerhino.run_command(doc, "Move", fn)  # Command.BeginCommand -> fn() inside the command's undo record -> EndCommand
fakerhino.display.redraw(doc)           # run every enabled DisplayConduit through one frame, recording draw calls
fakerhino.inputs.push(("option", "Reject"), ("string", "1,3"), ("nothing",))   # scripted command-line answers
fakerhino.uninstall()                   # restore sys.modules
```

`install()` builds the module objects **once per process** and re-injects the same objects on every call,
so modules that imported the fake earlier keep seeing identical classes. `reset()` (called by `install`)
clears handlers, sticky, output, conduits, the input queue and aliases.

## Faithful (rhino/ depends on these)

| Behaviour | Fake |
|---|---|
| Static events `RhinoDoc.AddRhinoObject` etc. and `Command.BeginCommand/EndCommand`; `+=`/`-=` with a Python callable `(sender, e)` | `FakeEvent`; adding the same callable twice registers twice (pythonnet wraps each `+=` in a new delegate); removing an unknown handler raises `ValueError` like pythonnet |
| Handler exceptions never propagate (RhinoCommon `SafeInvoke`) | swallowed, recorded in `fakerhino.HANDLER_ERRORS` |
| `ObjectTable.Replace` / `Transform(..., deleteOriginal=True)` fire **Replace → Delete(old) → Add(new, same id)**; during Undo **Replace → Delete → Undelete** (documented on `RhinoDoc.ReplaceRhinoObject`) | exact order; new `RhinoObject` (new `RuntimeSerialNumber`), same id |
| `ModifyAttributes` fires `ModifyObjectAttributes`, keeps the same `RhinoObject`, cannot change the id | yes |
| `Add(geometry, attributes)`: `attributes.ObjectId` kept if not empty and not used by an active object, else a new id **silently** | yes; deleted objects don't block ids |
| `Delete(obj, quiet, ignoreModes=False)` refuses locked/hidden objects | yes (2-arg `Replace` also refuses them in the fake — conservative) |
| Deleted objects stay in the doc (`IsDeleted`), `Undelete`, `GetObjectList(settings)` honours Normal/Locked/Hidden/Deleted/Reference/type/layer filters | yes |
| `BeginUndoRecord` returns **0** if a record is already open (e.g. inside a command); `EndUndoRecord(sn)` | yes; `doc.undo_log`, `doc.undo_records`, and a working `doc.Undo()` (reverts add/delete/replace/attribute edits of the last record, firing the undo-time events) |
| `CommandEventArgs` only valid inside the handler (RhinoCommon nulls the native pointer) | reading `CommandEnglishName` afterwards raises |
| `CommonObject.ToJSON(options)` / `Rhino.Runtime.CommonObject.FromJSON(str)` envelope `{"version":10000,"archive3dm":..,"opennurbs":..,"data":"<base64>"}`; `ObjectAttributes` round-trips too | same envelope; `data` is base64 of a deterministic JSON of the fake state (NOT openNURBS) |
| `SerializationOptions` incl. `WriteRenderMeshes`/`WriteAnalysisMeshes` (8.4+) | yes |
| Enums print as member names (`str(ObjectMode.Locked) == "Locked"`) and compare as ints | `EnumValue` |
| `LayerTable.FindByFullPath(path, -1)`, `Add(Layer)` with `ParentLayerId`, `Layer.FullPath`, deleted layers | yes (+ fake-only `AddPath("A::B")`) |
| out/ref parameters come back as tuples (`ok, inv = xform.TryGetInverse()`, `rc, s = RhinoGet.GetString(...)`) | yes |
| `CommandAliasList.Add/SetMacro/GetMacro/IsAlias/Delete`, `RhinoApp.WriteLine` (collected in `fakerhino.output`) | yes |

## Approximations (don't rely on these for geometry truth)

* **Brep / Extrusion** are polyhedra with planar faces (`Brep.CreateFromBox`, `Extrusion.Create(curve, h, cap)`,
  `Extrusion.CreateCylinderExtrusion` → 32-gon prism, exact at the 4 quadrant points). Area/volume exact for those.
* **Curves** are polylines over their points; `NurbsCurve` evaluates on its control polygon; knots are synthetic.
* **SubD** is its control net; `Mesh.CreateFromSubD` returns the net.
* **Text** bbox is an estimated rectangle (0.6 × height per character). Hatch = boundary polygon.
* **Block instances**: `InstanceReferenceGeometry` bbox comes from the definition registered in the fake table.
* `RhinoObject.GetMeshes(MeshType.Render)` returns `obj.render_meshes` (empty unless a test sets it).
* `Plane(origin, normal)` picks an arbitrary perpendicular x-axis (RhinoCommon does too, but maybe a different one).
* **Display**: `DisplayPipeline` records any `Draw*` call by name; nothing is rendered or validated.
* **Eto** (`Eto.Forms`, `Eto.Drawing`, `Rhino.UI`) is permissive: any capitalised name is a generic control
  that accepts properties, exposes events (`Click`, `SelectionChanged`, …) and collections (`Items`, `Rows`, …).
  `Eto.Drawing.Color`/`Colors`/`SystemColors` return float RGBA colours. Use pyright + Eto-stubs for API checks.
* Runtime serial numbers, undo serials and document serials are simple counters.
* No threads, no Idle loop (`RhinoApp.Idle` is an event you can fire manually), no viewports beyond
  `doc.Views.ActiveView.ActiveViewport.ZoomBoundingBox` (recorded in `.zoomed`).
