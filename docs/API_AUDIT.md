# API audit — RhinoCommon / Eto / .NET calls in `rhino/` and `ui/`

Auditor: integration pass. Date: 2026-12-20. Scope: every RhinoCommon, Eto, `System` and `scriptcontext` name used by
`rhino/` and `ui/` (plus `scenarios/simulate_template.py`, which is run live).

## Method (three independent layers)

1. **pyright** (`pyright -p pyrightconfig.json` from the repo root) against `Rhino-stubs` 7.7 / `Eto-stubs`, using
   **the UI's patched copy** in `ui/typings` (`ui/tools/patch_stubs.py`). The raw 7.7 stubs have systematic defects that
   produce hundreds of false positives: static overloads without `@staticmethod` (e.g. `Transform.Translation`,
   `RhinoApp.RunScript`), invalid annotations such as `Set(Polyline)` that break overloaded constructors (e.g.
   `Polyline()`, `Circle(Point3d, float)` reported as "argument missing"), enum members typed as `int`.
2. **Name inventory** (`python -m e2e.api_inventory rhino ui`): every fully-resolved module chain and every PascalCase member
   (our code is snake_case, .NET is PascalCase), checked against the stub index. Because most RhinoCommon objects are
   typed `Any` in our code (e.g. `doc`), pyright cannot check instance calls — so 128 `(receiver class, member)` pairs
   (`doc.Objects.Delete`, `e.Display.DrawMeshShaded`, `attrs.ColorSource` …) were mapped to their classes and checked
   against the stubs separately. Unresolved names went to layer 3.
3. **Official docs** for everything not in the 7.7 stubs, version-sensitive, or semantics-sensitive: the RhinoCommon
   reference at `developer.rhino3d.com/api/RhinoCommon/html/…` (server-rendered pages of the **current v9** reference;
   the new `developer.rhino3d.com/api/rhinocommon/…` site is client-rendered and unreadable to tools), and the official
   guides at `developer.rhino3d.com/guides/…`. (fuget.org redirects to an unrelated domain and was not used.)

RhinoCommon keeps backward compatibility (members are obsoleted, not removed), so *present in the 7.7 stubs* ⇒ present in
Rhino 8 and 9. The real residual risk is behaviour (event order, ids, undo, threading), which the "check live" column covers.

## Result

| | |
|---|---|
| pyright errors (rhino/ + ui/) | **0** (the 4 Optional-narrowing errors in `rhino/controller.py` were reported as D-B5 and fixed). `scenarios/simulate_template.py`: 0 (one justified ignore: enum member typed `int` in the stubs). |
| pyright warnings | 6: `scriptcontext` has no stubs (expected, one per command launcher) |
| names not found in stubs nor docs | **0** (no hallucinated API names) |
| Rhino 8+-only APIs used | 4 — all verified, all guarded or with fallbacks (see table) |
| behaviour facts verified and turned into tests | Replace event order; ObjectId-on-Add semantics; BeginUndoRecord returns 0 inside a record; RunScript deferral |

## Call table

Legend: ✅ verified · 🟡 verified but behaviour must be checked live · source: **S** = present in Rhino-stubs 7.7 /
Eto-stubs (so in Rhino 8/9), **D** = official RhinoCommon v9 reference page, **G** = official guide.

### Document events and commands (rhino/recorder.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `RhinoDoc.AddRhinoObject / DeleteRhinoObject / ReplaceRhinoObject / UndeleteRhinoObject / ModifyObjectAttributes` `+=` / `-=` | ✅ | S (`add_X/remove_X`), D | pythonnet event syntax; handler must keep same callable for `-=` (it does: bound methods stored on the instance) | TESTING 5.3: `RedlineStop`, then edit — nothing recorded, no errors |
| Replace event order: Replace → Delete → Add (same id); during undo/redo → Delete → Undelete | ✅ | D (`E_Rhino_RhinoDoc_ReplaceRhinoObject.htm`, remarks) | recorder must not count a move as delete+add | fakerhino mirrors it; e2e asserts step `touched` |
| `RhinoObjectEventArgs.TheObject/ObjectId`, `RhinoReplaceObjectEventArgs.ObjectId/Document`, `RhinoModifyObjectAttributesEventArgs.RhinoObject/Document` | ✅ | S | — | — |
| `Command.BeginCommand / EndCommand`, `CommandEventArgs.CommandEnglishName/CommandResult/DocumentRuntimeSerialNumber` | ✅ | S | args only valid inside the handler (code reads them there) | TESTING 1.5 / stepwise macro: step labels |
| `RhinoObject.Document`, `RhinoDoc.RuntimeSerialNumber`, `RhinoObject.ObjectType` (grip filter) | ✅ | S | — | — |

### Snapshot / payload (rhino/adapter.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `CommonObject.ToJSON(SerializationOptions)` (geometry and `ObjectAttributes`, both derive from `CommonObject`) | ✅ since 7.0 | D, S | payload size on heavy breps | TESTING 1.2: checkpoint time printed |
| `CommonObject.FromJSON(string)` | ✅ since **7.5** | D (overload page) | — | TESTING 1.10–1.11 (restore) |
| `SerializationOptions.WriteRenderMeshes / WriteAnalysisMeshes` | ✅ since **8.4** | D | older Rhino 8 SRs lack them → wrapped in try/except | — |
| `Extrusion.Profile3d/PathStart/PathEnd/IsCappedAtBottom/Top`, `Curve.GetLength`, `Mesh.CreateFromBrep/CreateFromSubD(ControlNet)`, `MeshingParameters.FastRenderMesh`, `Brep.CreateFromBox`, `InstanceReferenceGeometry.Xform/ParentIdefId`, `TextEntity.PlainText/TextHeight/Plane`, `Hatch.PatternIndex/…` | ✅ | S | preview meshing time on big models | TESTING 1.2 timing |
| `ObjectEnumeratorSettings` + `ObjectTable.GetObjectList(settings)` | ✅ | S | must exclude grips/deleted/instance-definition geometry | — |
| `RhinoGet.GetString(prompt, acceptNothing, "")` → `(Result, str)` | ✅ | S (ref param ⇒ tuple in pythonnet) | — | CLI fallback only |

### Executor (rhino/executor.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `RhinoDoc.BeginUndoRecord(str) -> uint` / `EndUndoRecord(uint)` | ✅ | D: "returns 0 if … undo information is already being recorded" | inside a ScriptEditor command the command's own record holds the edits (still one Ctrl+Z) | TESTING 1.13 |
| `ObjectTable.Add(GeometryBase, ObjectAttributes)` with `attributes.ObjectId` = original id | 🟡 | D (`P_…ObjectAttributes_ObjectId.htm`): id persists if unused, **silently replaced if in use** | executor compares the returned id and reports `id_preserved: False` | TESTING 1.11, 2.3 (original GUIDs) |
| `ObjectTable.Delete(RhinoObject, bool quiet, bool ignoreModes)` | ✅ | D (overload list) | locked/hidden agent objects | — |
| `ObjectTable.Replace(Guid, GeometryBase, bool ignoreModes)` | ✅ | D (v9 member list; absent from 7.7 stubs → added in 7.x, B says 7.9) | — | TESTING 1.10 (raise F rejected → old height) |
| `ObjectTable.ModifyAttributes(Guid, ObjectAttributes, bool)`, `Transform(Guid, Transform, bool)`, `AddInstanceObject(int, Transform, ObjectAttributes)`, `ReplaceInstanceObject(Guid, int)` | ✅ | S | — | — |
| `InstanceDefinitionTable.FindId(Guid)` | ✅ | D (inherited from `CommonComponentTable<T>`; not in 7.7 stubs' class body) | — | blocks not in scenarios: untested live |
| `Transform.TryGetInverse()` → `(bool, Transform)`; `Transform * Transform` | ✅ | S (out param ⇒ tuple) | — | — |

### Commands, install, state (rhino/commands_impl.py, installer.py, state.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| Alias macro `! _-ScriptEditor _R "<path>"`, `#! python 3` first line | ✅ | G (`guides/scripting/advanced-scripteditor-macros/`) | paths with spaces are quoted; `"` in path rejected | TESTING 0.1–0.2 |
| `_-RunPythonScript "<path>"` picking CPython via `#! python 3` (alternative runner only) | ⚠️ not found in official docs | — | not the default; docstring asked to say "untested" | — |
| `ApplicationSettings.CommandAliasList.Add/SetMacro/IsAlias/GetMacro/Delete` | ✅ | S | — | TESTING 0.2 |
| `scriptcontext.sticky`, `scriptcontext.doc` | ✅ | G (Rhino Python) | sticky survives script re-runs within a session only | TESTING 5.2 |
| `Rhino.Input.Custom.GetOption` (Yes/No), `Commands.Result.*` | ✅ | S | — | `RedlineRejectAll` prompt |

### Viewport conduit (ui/conduit.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `DisplayConduit` overrides `CalculateBoundingBox`, `CalculateBoundingBoxZoomExtents`, `PostDrawObjects`, `DrawForeground` | ✅ | D (`T_Rhino_Display_DisplayConduit.htm`: protected virtuals, exact names) | a misspelt override is silently never called — names match | TESTING 1.7 |
| `DisplayConduit.Enabled`, `DisplayMaterial`, `DisplayPipeline.DrawMeshShaded/DrawMeshWires/DrawLines/DrawBox/Draw2dText/Draw2dRectangle/PushDepthWriting/PopDepthWriting`, `CalculateBoundingBoxEventArgs.IncludeBoundingBox`, `RhinoViewport.WorldToClient/Bounds` | ✅ | S + pyright (typed calls) | draw cost per frame (geometry cached by id+hash) | orbit with 11 ghosts: smooth? |
| `System.Drawing.Color.FromArgb/Transparent/White`, `PointF`, `Rectangle`, `System.Guid` | ✅ | .NET BCL (no stubs installed) | — | — |

### Panel (ui/panel.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `Rhino.UI.RhinoEtoApp.MainWindowForDocument(doc)` as owner | ✅ | G (`guides/eto/rhino-specific/`: recommended; pass `sc.doc`) | lives in Rhino.UI.dll (not in RhinoCommon stubs/Sandcastle) | Mac: panel stays in front |
| `Rhino.UI.RhinoEtoApp.MainWindow` (fallback only when no doc) | 🟡 | G: "will not work correctly on Mac" | fallback path only | — |
| `Rhino.UI.EtoExtensions.UseRhinoStyle(form)` | ✅ | G (Python example calls it exactly so) | wrapped in try/except | dark mode: panel themed |
| `form.Show()` (modeless) | 🟡 | G suggests `EtoExtensions.Show(form, sc.doc)` for Python | form may open behind the ScriptEditor window (guide notes this) | TESTING 1.4; **Python callbacks after the script ended** (Reject buttons) |
| Eto: `Form, Drawable (Paint/MouseDown), Button, Label, Scrollable, StackLayout, TableLayout, SegmentedButton, MessageBox.Show(…YesNo…)`, `PaintEventArgs.Graphics`, `KeyEventArgs.Key/Modifiers/Handled`, `SystemColors.ControlText/ControlBackground/Highlight`, `SystemFont` | ✅ | S (Eto-stubs) + pyright | — | — |

### Live simulation script (scenarios/simulate_template.py)

| Call | Verified | Source | Risk | Check live |
|---|---|---|---|---|
| `RhinoApp.RunScript(string, bool)` for `_-Move/_-Rotate/_Delete` | 🟡 | D: runs synchronously only from a script-runner command; **deferred** otherwise; **throws inside an event watcher** | script verifies each command's effect and stops with instructions if deferred | TESTING 1.3 |
| `ObjectTable.FindId/Add/Delete(Guid,bool)/Transform/Replace(Guid, Extrusion\|Brep)/ModifyAttributes/Select/UnselectAll`, `LayerTable.FindByFullPath`, `Extrusion.Create/CreateCylinderExtrusion`, `Transform.Translation/Rotation/Scale(Plane,…)`, `Brep.TryConvertBrep/CreateFromBox` | ✅ | S, D (Replace overload list) | — | TESTING 1.3 |

## Findings sent to owners (and status)

| ID | Owner | Finding | Status |
|---|---|---|---|
| D-A1 | A | 15° rotation reported as "Size 18 × 18 × 30 → 22 × 22 × 30 m" (rotation only tried when shape_sig equal) | **fixed**, e2e asserts "Rotated 15°" |
| D-A2 | A | `Review.unchanged` excludes id remaps — undocumented | **documented**; expected.json aligned |
| D-B1 | B | `Snapshot.doc_name` must be `doc.Name`, never `doc.Path` (report is shared) | **done** (`doc.Name`) |
| D-B2 | B | use official `_-ScriptEditor _R` + `#! python 3` | **done** (installer + launchers) |
| D-B3 | B | fake gaps for running the live script (Circle, Cylinder, CreateCylinderExtrusion, TryConvertBrep, Scale(Plane…)…) | **done** |
| D-B4 | B | fakerhino `Plane(Point3d, Vector3d)` treats the vector as X axis; RhinoCommon's 2-arg ctor is origin + **normal** (caught by e2e summary check: "X extent 20.0 → 36.7 m" instead of "Height 18.0 → 33.0 m") | **fixed** |
| D-B5 | B | 4 pyright errors in `rhino/controller.py` (Optional) | **fixed** |
| D-C1 | C | report leaked absolute local paths; `title=` ignored in headline | **fixed** + tests |
| D-C2 | C | rejected "added" objects still drawn as green masses in the report | **fixed** |
