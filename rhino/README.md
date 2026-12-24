# rhino/ — the RhinoCommon layer of Redline for Rhino

Runs inside Rhino 8/9 (CPython 3.9 via pythonnet). Tested here against `fakerhino/` (87 tests; also pass on
CPython 3.9.25), type-checked with pyright (`pyright -p rhino`, basic mode, 0 errors) against the RhinoCommon stubs, and every RhinoCommon member used was looked up in the
RhinoCommon source or docs (citations below). Nothing here has been run in a real Rhino yet — see
**Known risks** for what to check first.

## Files

| File | What it does |
|---|---|
| `adapter.py` | `snapshot_doc(doc, preview=True, reuse=None, cache=None) -> Snapshot`, `record_from_rhino_object(obj, tol)`, `decode_record(record, doc=None) -> (GeometryBase, ObjectAttributes)`, `decode_geometry(record)` (cached, for ghosts), `ensure_layer(doc, "A::B")`, `GeometryCache` |
| `recorder.py` | `Recorder(doc)`: `start()`, `stop()`, `steps() -> [core.Step]`, `suspended()`, `clear()` |
| `executor.py` | `apply_ops(doc, ops, recorder=None) -> {"ok","applied","failed","undo_serial","results":[per op]}` |
| `controller.py` | `ReviewController`: start / refresh / decide / decide_all / commit / zoom / show_ui (glue for commands and the panel) |
| `cli.py` | Command-line review when the Eto panel isn't available: numbered list, Accept/Reject by number (`1,3-5`, `all`), type a number to zoom |
| `commands_impl.py` | `agent_review_start / agent_review / agent_accept_all / agent_reject_all / agent_review_stop / agent_review_export` |
| `commands/*.py` | Thin launchers (first line `#! python 3`) that find the install folder and call `commands_impl` |
| `state.py` | One `AgentReviewState` per document in `scriptcontext.sticky["agentreview.state.v1"]` |
| `installer.py`, `install.py` | Registers the command aliases (`install.py` is what you run in Rhino) |
| `tests/` | pytest suite on fakerhino (+ core and ui when present) |
| `typings/` | stubs for pyright only: hand-written `System`, `scriptcontext`; RhinoCommon/Eto come from `../ui/typings` (Rhino-stubs 7.7 patched by `ui/tools/patch_stubs.py`) via `extraPaths` |

## How it works

```
RedlineStart ─ snapshot_doc ─► baseline Snapshot ─┐        Recorder (+= RhinoDoc/Command events)
                                                     │              │ steps: one per top-level command,
agent edits the model (MCP / script / GH bake / you) │              │ "Agent/script activity" bursts
                                                     ▼              ▼   (1.5 s idle gap, timestamps only)
Redline ─ snapshot_doc(reuse, cache) ─► core.ReviewSession.refresh(current, steps) ─► Review
   ├─ ui.panel + ui.conduit (another module) ─ on_decide ─┐
   └─ cli fallback (numbers)          ─────────────┤
                                                   ▼
   ReviewController.decide(cid, "reject") ─ core.plan_ops ─► executor.apply_ops (one undo record,
   recorder suspended) ; decide(cid, None) after a reject puts the agent's version back ;
   accept = no model edit.  commit(): accepted → baseline, rejected stay reverted (next Redline).
```

* **Snapshot record** (`core.model.ObjectRecord`): `id` (lowercase GUID), `kind`, `layer` (full path), `name`,
  `attrs` {color (only when ColorFromObject), color_source, material_index, visible, locked, user_strings,
  linetype_index, plot_weight, groups}, `bbox` (accurate), `geom_hash`, `attr_hash`
  (`core.compute_attr_hash`), `shape_sig` {kind, dims, counts, area, volume, length}, `payload`, `preview`.
* **geom_hash** = sha1 of a quantised descriptor (quantum = model tolerance / 1000) built from public members:
  NURBS control points + weights + knots (curves, extrusion profiles, hatch loops), brep vertices + edge
  lengths + area + counts, mesh vertex/face arrays (raw bytes via the buffer protocol if pythonnet offers it,
  else quantised values), SubD control net, text plane/height/string, block definition id + transform.
  Not the opennurbs bytes, because those can embed caches/user data and would report false changes.
* **payload** = JSON `{"v":1,"kind","id","layer","geometry": geom.ToJSON(opts), "attributes": attrs.ToJSON(opts)}`
  with `opts = Rhino.FileIO.SerializationOptions()` and `WriteRenderMeshes = WriteAnalysisMeshes = False`
  (8.4+). The envelope `{"version":10000,"archive3dm":N,"opennurbs":N,"data":base64}` is the same one rhino3dm's
  `Encode()/Decode()` uses, so payloads are readable outside Rhino too. Decoded with
  `Rhino.Runtime.CommonObject.FromJSON(str)` (7.5+). If the attributes can't be decoded, they are rebuilt from
  the normalized `attrs`. The layer is resolved by full path, recreating deleted layers parent-first.
* **preview** = `{"v":[xyz...], "f":[tri indices]}` from `Mesh.CreateFromBrep(brep, MeshingParameters.FastRenderMesh)`
  (deterministic for the same geometry — core compares preview vertices to detect rotations/noise); curves and
  hatches add `"l": [[vertex indices of a polyline], ...]` with `"f": []`; points/point clouds have only `"v"`.
  Meshes over 30k vertices fall back to the bounding box (`"bbox_only": true`).
* **Speed**: `GeometryCache` keys geometry work by `RhinoObject.RuntimeSerialNumber`. Rhino never edits doc
  geometry in place (Move/Replace create a new RhinoObject with the same id; attribute edits keep the object),
  so a known serial means unchanged geometry and only attributes are re-read. `reuse=` additionally recycles
  payload/preview by id + hashes.
* **Executor ops** (from `core.plan_ops`, sorted delete → replace → restore):
  `delete` → `Objects.Delete(RhinoObject, quiet=True, ignoreModes=True)`;
  `restore` → `Objects.Add(geometry, attributes)` with `attributes.ObjectId` = original id (Rhino keeps it if free,
  otherwise assigns a new one silently → we compare and report `id_preserved`), block instances via
  `AddInstanceObject(idef.Index, xform, attrs)`;
  `replace` → `Objects.Replace(Guid, GeometryBase, ignoreModes=True)` (7.9+) only if the geometry hash differs, then
  `Objects.ModifyAttributes(Guid, attrs, quiet=True)` only if the attribute hash differs; block instances: generic
  Replace, else `ReplaceInstanceObject` (definition) + `Transform(id, old·current⁻¹, deleteOriginal=True)`.
  Each op has its own try/except; the undo record is always closed; `BeginUndoRecord` returning 0 (already inside
  the ScriptEditor command's record) is fine — one Undo still reverts the batch.

## Install / run in Rhino

1. Rhino 8 or 9: `ScriptEditor` → open `rhino/install.py` → Run (or `_-ScriptEditor _R "<path>\rhino\install.py"`).
   It adds aliases `RedlineStart`, `Redline`, `RedlineAcceptAll`, `RedlineRejectAll`, `RedlineStop`,
   `RedlineExport` → `! _-ScriptEditor _R "<abs path>\rhino\commands\<Name>.py"`, and writes `~/.agentreview_root`.
   (`installer.install(runner="runpythonscript")` uses `! _-RunPythonScript "<path>"` instead — an untested
   alternative backed only by a community reference table, not by official docs.)
   Outside Rhino, `python rhino/install.py` prints the macros to paste in Options → Aliases.
2. `RedlineStart` → let the agent work → `Redline`.
3. After editing this code, restart Rhino (CPython keeps imported modules for the whole session).

## Verification sources

RhinoCommon source = `github.com/mcneel/rhino3dm`, `src/dotnet` (shares RhinoCommon's C# files), commit
`0fee4d8914752223dbdf7da78bc8758ff1cb12b0` (2026-12-09). `<since>` tags were checked so that every member
used exists in Rhino 8.0 unless noted.

| Topic | Source |
|---|---|
| Replace event semantics: "immediately after ReplaceRhinoObject there will be a DeleteRhinoObject event followed by AddRhinoObject (or UndeleteRhinoObject during undo/redo)" | `rhino/rhinosdkdoc.cs:3938` (RhinoDoc.ReplaceRhinoObject docs); user report of Replace/Delete/Add order: https://discourse.mcneel.com/t/add-delete-replace-events-history-undo-object-id/136228 |
| `RhinoDoc.AddRhinoObject / DeleteRhinoObject / UndeleteRhinoObject / ModifyObjectAttributes` (5.0), args `RhinoObjectEventArgs.ObjectId/TheObject`, `RhinoReplaceObjectEventArgs.Document/ObjectId`, `RhinoModifyObjectAttributesEventArgs.Document/RhinoObject` | `rhino/rhinosdkdoc.cs:3842-4198, 5560`; Rhino-stubs 7.7 |
| `Command.BeginCommand/EndCommand` (5.0); `CommandEventArgs.CommandEnglishName/CommandResult/DocumentRuntimeSerialNumber`; args are invalidated after the handler (`e.m_pCommand = IntPtr.Zero`) | `rhino/rhinosdkcommand.cs:620-700, 770-907` |
| `ObjectAttributes.ObjectId` get/set (5.0): empty or in-use id → new id; else kept; persists through Move | https://developer.rhino3d.com/api/rhinocommon/rhino.docobjects.objectattributes/objectid |
| `ObjectTable.Add(GeometryBase, ObjectAttributes)` dispatch incl. InstanceReference (needs the definition), Annotation, Hatch, SubD, Extrusion; throws for Detail/Grip | `rhino/rhinosdkdoc.cs:7236-7356`; https://developer.rhino3d.com/api/rhinocommon/rhino.docobjects.tables.objecttable/add |
| `ObjectTable.Replace(Guid, GeometryBase, bool ignoreModes)` (**7.9**), `Delete(RhinoObject, bool, bool)` (6.0), `ModifyAttributes(Guid, ObjectAttributes, bool)` ("cannot be used to change object id"), `Transform(Guid, Transform, bool)`, `ReplaceInstanceObject(Guid, int)`, `FindId` ("Deleted objects cannot be found by id … if an object is replaced … the guid persists"), `GetObjectList(ObjectEnumeratorSettings)` | `rhino/rhinosdkdoc.cs:10051, 9180, 9877, 11151, 10660, 6614, 11473`; enumerator flags `:12040-12260` |
| `BeginUndoRecord` returns 0 if undo is already being recorded; meant for changes outside a command | https://developer.rhino3d.com/api/rhinocommon/rhino.rhinodoc/beginundorecord ; `rhinosdkdoc.cs:2744-2756` |
| `CommonObject.ToJSON(SerializationOptions)` (7.0), `FromJSON(string)` (**7.5**), JSON envelope, ObjectAttributes handled by `CreateCommonObjectHelper` | `opennurbs/opennurbs_object.cs:838-940, 964-996`; https://developer.rhino3d.com/api/rhinocommon/rhino.runtime.commonobject/tojson , …/fromjson |
| `SerializationOptions` defaults write render + analysis meshes; `WriteRenderMeshes/WriteAnalysisMeshes` (**8.4**) | `opennurbs/opennurbs_archive.cs:4551-4600`; https://developer.rhino3d.com/api/rhinocommon/rhino.fileio.serializationoptions |
| `Mesh.CreateFromBrep(Brep, MeshingParameters)`, `MeshingParameters.FastRenderMesh` (6.0), `Mesh.CreateFromSubD(SubD, int)` (7.0; the 1-arg overload is 9.0 only — not used), `CreateFromSubDControlNet` (7.0), `Vertices.ToFloatArray()`, `Faces.ToIntArray(bool)` (5.9), `Mesh.Volume()` | `opennurbs/opennurbs_mesh.cs:3128, 1755, 3216, 3315, 9130, 11118, 4902` |
| `Brep.GetArea/GetVolume/IsSolid/Vertices/Edges` (IEnumerable), `Extrusion.PathStart/PathEnd/ProfileCount/Profile3d/IsCappedAtBottom/ToBrep(bool)`, `NurbsCurve.Points/Knots` (IEnumerable), `Curve.DivideByCount/SpanCount/SpanDomain`, `Hatch.Get3dCurves/PatternIndex/…`, `InstanceReferenceGeometry.ParentIdefId/Xform`, `Transform.TryGetInverse(out)`, `Transform.Multiply`, `AnnotationBase.PlainText` (6.0) | `opennurbs/*.cs` (grep the member name) |
| `LayerTable.FindByFullPath(string, int)` (6.0), `Layer.ParentLayerId`, `Layer.FullPath` | `rhino/rhinosdklayer.cs:1897, 383, 260` |
| `CommandAliasList.Add/SetMacro/IsAlias/Delete` (5.0) | `rhino/rhinosdkappsettings.cs:1396-1530` |
| Run a .py from a macro: `_-ScriptEditor _R "C:\path\script.py"`; language specifier `#! python 3` | https://developer.rhino3d.com/guides/scripting/advanced-scripteditor-macros/ ; engine table (RunPythonScript + `#! python 3` → CPython): https://discourse.mcneel.com/t/reference-running-python-scripts-via-ironpython-2-vs-cpython-3/216965 ; full paths in aliases: https://discourse.mcneel.com/t/rhino-9-requires-aliases-include-filename-extensions/224078 |
| `scriptcontext.sticky` = "a dictionary of values that can be reused between execution of scripts"; `scriptcontext.doc` | https://github.com/mcneel/rhinoscriptsyntax/blob/rhino-8.x/Scripts/scriptcontext.py ; https://discourse.mcneel.com/t/a-guide-on-how-to-navigate-scriptcontext-would-be-very-helpful/213868 |
| Unsubscribe needs the same delegate; keep handlers somewhere global | https://discourse.mcneel.com/t/scripting-component-how-to-unsubscribe-document-events/212796 ; https://developer.rhino3d.com/guides/rhinocommon/event-watchers/ |

## Known risks — check these first in Rhino (none could be run here)

1. **pythonnet event syntax** `Rhino.RhinoDoc.AddRhinoObject += self._h_add` / `-=` with a bound method kept on the
   instance (recorder.py). Check: `RedlineStart`, draw a box → `Redline` lists it; `RedlineStop` prints
   no warnings; a second Start doesn't double-record.
2. **`CommonObject.FromJSON` of ObjectAttributes** (decode_record). If a Rhino 8 build returns None/throws, we fall
   back to the normalized attrs (name, colour, material index, mode, user text) — linetype/plot weight/groups would be
   lost on restore. Check: delete a named, coloured object with user text → Redline → Reject → all back.
3. **`Objects.Add` keeping `ObjectId`** when a *deleted* object with that id is still on the undo stack (the doc says
   "used by another object"; FindId ignores deleted objects, Replace re-uses ids, so it should be free). The executor
   reports `id_preserved` either way; the next diff treats a new id as an id remap, not a change.
4. **`Objects.Replace(Guid, GeometryBase, True)`** (7.9+) for every geometry type we restore (Brep, Extrusion, Mesh,
   SubD, curves, text, hatch, point cloud, block instance). For block instances we fall back to `Transform` if it
   returns False. Check: move/scale/edit one of each type → Reject.
5. **`ModifyAttributes` on locked/hidden objects** and on objects whose layer the agent locked. Check: agent locks an
   object and moves it → Reject restores both.
6. **`SerializationOptions.WriteRenderMeshes/WriteAnalysisMeshes`** exist only in 8.4+; on older builds the setattr is
   skipped (payloads just get bigger). Check payload size isn't huge on a shaded model.
7. **`memoryview(System.Single[])`** for mesh hashing — if pythonnet doesn't expose the buffer protocol we fall back to
   iterating values (slower on big meshes, same correctness).
8. **out-parameter tuples** `ok, inv = xform.TryGetInverse()` (pythonnet returns `(bool, Transform)`), and
   `rc, text = Rhino.Input.RhinoGet.GetString(prompt, False, "")` in the CLI.
9. **Script runner**: aliases use `_-ScriptEditor _R "<path>"`; launchers fall back from `__file__` to
   `scriptcontext.sticky["agentreview.root"]`, `$AGENTREVIEW_ROOT`, then `~/.agentreview_root` (written by install).
   If ScriptEditor _R is slow or asks questions, re-run `installer.install(runner="runpythonscript")`.
   The package folders are named `core`, `rhino`, `ui` and the repo root is put first on `sys.path`; `import Rhino`
   (capital R, .NET namespace) is case-sensitive, but verify on Windows/macOS that nothing shadows it.
10. **Performance on large models**: first snapshot meshes every brep (FastRenderMesh) and computes `Brep.GetArea`;
    later snapshots reuse by runtime serial number. `RedlineStart` prints the timing — report it for a real
    urban model (e.g. 5k objects).
11. **Preview determinism**: `Mesh.CreateFromBrep` must give identical tessellation for identical geometry so core can
    recognise rigid moves/rotations from preview vertices; relative meshing tolerances could differ after rotation
    (then a rotation is reported as a geometry edit rather than "Rotated 15°").
12. **Steps**: commands we don't see as Begin/EndCommand (e.g. an MCP plug-in changing the doc from its own thread
    via `InvokeOnUiThread`) are grouped into 1.5 s "Agent/script activity" bursts. Undo by the user shows up as an
    "Undo" step. Grip objects (control points on) are ignored.
13. **Not handled**: lights, details (layout viewports), linked/worksession reference objects, instance *definition*
    edits (the definition table isn't diffed — only instance placements), layer-table changes other than layers we
    recreate on restore (colour of a recreated layer is default), document closing while recording (recorder keeps
    listening but ignores other documents; run RedlineStop).
