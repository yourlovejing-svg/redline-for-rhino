# ui/ — what the designer sees

Three surfaces, one palette, one view-model:

| Module | What it is | Runs in |
|---|---|---|
| `viewmodel.py` | Pure logic: row models, grouping by step, filters, labels, ordering, navigation, keyboard map, draw styles, mesh outlines. | anywhere (std-lib) |
| `controller.py` | Pure panel behaviour: focus, toggle decisions, next pending after a decision, Accept/Reject all, keys. | anywhere |
| `conduit.py` | `ReviewConduit(session_getter)`: viewport overlay (ghosts, highlights, focus, legend). | Rhino 8/9 (pythonnet) |
| `panel.py` | `show_review_panel(...)`: modeless Eto form with the change list. | Rhino 8/9 |
| `report.py` | `export_html(...)`: one self-contained HTML file to share (3D before/after/changes, replay). | anywhere (std-lib) |
| `demo_fixture.py` | Realistic urban block + agent session (25 blocks, 2 towers added, 1 removed, 2 moved, 1 raised, 1 re-layered). | anywhere |
| `tools/render_report.py` | Headless Chromium render of the demo report into `screenshots/`. | dev only |
| `tools/patch_stubs.py` | Fixes McNeel's stubs for pyright (see below). | dev only |

Palette (`viewmodel.PALETTE`): added `#22A060`, removed `#DC4444`, modified `#E88C1C`; ink/muted/hairline neutrals.

## API 

```python
from ui.conduit import ReviewConduit, zoom_to_change
c = ReviewConduit(session_getter, decode=None)   # decode defaults to rhino.adapter.decode_record (lazy)
c.enable(); c.disable(); c.set_focus(change_id_or_None); c.invalidate(); c.clear_cache(); c.show_legend = False
zoom_to_change(doc, session, change_id)          # padded before∪after bbox in the active viewport + Redraw

from ui.panel import show_review_panel, active_panel
p = show_review_panel(session, on_decide, on_accept_all, on_reject_all, on_focus, doc=None, session_getter=None)
#   on_decide(change_id, "accept" | "reject" | None)   None = back to pending (buttons toggle)
#   on_accept_all(); on_reject_all()                     (Reject all confirms first when >1 pending)
#   on_focus(change_id | None)
p.refresh(); p.close()

from ui.report import export_html
export_html(review, baseline, current, path, title=None, decisions=None, inline_three=False, three_path=None)
```
`review/baseline/current` may be core dataclasses or the equivalent dicts (`to_dict()` output).
See `rhino/controller.py` for the wiring.

## Viewport conduit
- **Pending**: added = green outline (2 px) + translucent green skin; removed = red translucent ghost + red outline;
  modified = orange outline + skin on the new shape, faint red outline of the old shape (only if geometry/transform
  changed; layer/colour/name changes don't get a ghost), and an arrow for pure translations.
- **Focus**: 3 px, stronger fill, box corners, a dark label above the object ("Moved 6.50 m east (+x) · Block B2 ·
  Pending"); every other change dims to ~30 %.
- **Decided**: accepted fades to a 45-alpha hairline; reverted is not drawn (the model already shows the original).
- **Legend** (bottom-left card): "Redline · 7 changes · 4 pending" + colour keys with counts.
- Zoom Extents includes ghosts (`CalculateBoundingBox` + `CalculateBoundingBoxZoomExtents`).
- Geometry is prepared once per (side, object id, geom_hash): preview mesh → Rhino `Mesh` + feature-edge `Line`s
  (flat-quad diagonals removed) + a skin offset outwards by max(2·tol, 0.08 % of the diagonal) so the tint doesn't
  z-fight with the real object. Records without a preview are decoded once via `decode_record`. Nothing per frame.
- Any exception inside a draw callback is caught; after 5 the conduit switches itself off and prints one line, so a
  bug can never break the viewport.

## Panel
Header (count, progress, proportion bar, Accept all / Reject all, ‹ › pending navigation) · segmented filter
(All / Pending / Added / Removed / Modified with counts) · list grouped by step ("Step 3 · Move  14:03:10"),
each row: colour dot, summary, object / layer / aspects, state, ✓ / ✕ toggles · footer (status line, undo note,
key hints). Click a row → focus + zoom; click again → clear. Keys: **A** accept, **R** reject, **U** back to pending,
**J/K** or ↓/↑ next/previous pending, **F** zoom again, **Esc** clear. Keys with Ctrl/Cmd/Alt are left to Rhino.
Colours come from `SystemColors` (works in light and dark mode); only the change-type dots use the palette.

## HTML report
Drawing-sheet layout: white axonometric massing on a vellum-grey sheet, hairline edges, soft shadows; Before / After /
Changes toggle; **Replay** steps through the agent session (Δ1…Δn, play button or Space); change list grouped by step
with Accepted / Reverted / Pending chips; click a row or an object → camera flies there and a label appears; hover
tooltips; title block (project, date, session time, reviewed n of m, key). Axonometric ↔ perspective, Fit (F), J/K, 1/2/3.
Reverted changes show the original massing (+ a faint dashed trace of the agent's version in Changes).
Only the file's base name is shown (never a local path). Coordinates are re-centred so georeferenced models render.
three.js r170 comes from `cdn.jsdelivr.net` via an import map; `inline_three=True` embeds it (from
`node_modules/three`, `AGENT_REVIEW_THREE_JS` or `three_path`) for offline files. Without WebGL or network the list
still works and the 3D area explains why.

Screenshots (1600×940 @2x, headless Chromium + SwiftShader): `screenshots/report_diff.png`, `report_before.png`,
`report_after.png`, `report_focus_move.png`, `report_focus_tower.png`, `report_replay_step2.png`,
`report_filter_pending.png`, `report_mobile.png`; the HTML itself: `screenshots/demo_report.html` (three inlined).

## Tests and checks
```
python -m pytest -q ui/tests                     # 84 tests: viewmodel, controller, conduit+panel (recording fakes),
                                                 # conduit+panel on fakerhino + rhino.adapter, report structure
AGENT_REVIEW_BROWSER_TESTS=1 python -m pytest -q ui/tests/test_report.py   # + real render, inline and CDN path
python -m ui.tools.render_report                 # regenerate screenshots (needs playwright + chromium, npm three)
python -m ui.tools.patch_stubs && pyright -p ui  # 0 errors
```
**Why patched stubs:** Rhino-stubs 7.7 / Eto-stubs 2.5 use `@overload` without importing it and omit `@staticmethod`,
so pyright only sees the last overload of every method (false "Arguments missing" on `BoundingBox(min, max)` etc.).
`tools/patch_stubs.py` writes fixed copies to `ui/typings` (git-ignorable). Remaining `pyright: ignore` comments in
`panel.py` are stub defects too: properties named like their enum type (`Orientation`, `Padding`, `Size`,
`SelectionMode`), `Collection.Add` missing, and Rhino.UI.dll (`RhinoEtoApp`, `EtoExtensions`) not being in the stubs.

## Sources (verified, not guessed)
- Python 3 subclassing of .NET types must call `super().__init__()`:
  https://developer.rhino3d.com/guides/rhinopython/python-3-in-rhino ("Subclassing .NET types", DisplayConduit example)
- Conduit stages and `IncludeBoundingBox`: https://developer.rhino3d.com/guides/rhinocommon/display-conduits/ ;
  protected members (`CalculateBoundingBoxZoomExtents`, `PostDrawObjects`, `DrawForeground`):
  https://mcneel.github.io/rhinocommon-api-docs/api/RhinoCommon/html/Methods_T_Rhino_Display_DisplayConduit.htm
- `DrawBrepWires(brep, color, wireDensity)`, "-1 = no internal wires":
  https://mcneel.github.io/rhinocommon-api-docs/api/RhinoCommon/html/M_Rhino_Display_DisplayPipeline_DrawBrepWires_2.htm
- Working Python 3 conduit pattern in Rhino 8 (forum, McNeel staff): https://discourse.mcneel.com/t/rhino-python-display-conduit-issues/209725
- Python 3 subclass of `Eto.Forms.Drawable` with constructor arguments + `super().__init__()`:
  https://discourse.mcneel.com/t/python-eto-forms-drawable-passing-additional-args-to-custom-class/180007
- Modeless forms, `UseRhinoStyle`, prefer `RhinoEtoApp.MainWindowForDocument(doc)` (MainWindow misbehaves on Mac):
  https://developer.rhino3d.com/guides/eto/forms-and-dialogs , https://developer.rhino3d.com/guides/eto/rhino-specific/ ,
  https://developer.rhino3d.com/guides/rhinopython/eto-forms-python
- Every other RhinoCommon / Eto member used (DisplayPipeline.DrawMeshShaded/DrawLines/DrawLineArrow/DrawBoxCorners/
  Draw2dText/Measure2dText/DrawRoundedRectangle/Draw2dRectangle/PushDepthWriting, DisplayMaterial(Color, double),
  Mesh.Vertices.Add/Faces.AddFace/Normals.ComputeNormals, Mesh.CreateFromBrep, MeshingParameters.FastRenderMesh,
  Extrusion.ToBrep(bool), RhinoViewport.Bounds/WorldToClient/ZoomBoundingBox, HostUtils.RunningOnOSX; Eto Form,
  TableLayout/TableRow/TableCell, StackLayout, Scrollable, SegmentedButton, Drawable.Paint, Graphics.FillRectangle/
  FillEllipse/DrawEllipse, MessageBox.Show(parent, text, caption, buttons, type, default), Keys, SystemColors,
  Font(SystemFont, size, decoration), Color(r,g,b,a floats)) is checked against the installed Rhino-stubs 7.7.21140 and
  Eto-stubs 2.5.2 (pyright, patched stubs).

## Must be eyeballed in Rhino (cannot be verified here)
1. Conduit colours with alpha: line alpha + `DisplayMaterial` transparency look right on the default viewport grey and
   in Shaded / Arctic / Rendered modes; the skin offset hides z-fighting at your model scale.
2. Legend/label text: font face "Segoe UI" (Windows) / "Helvetica Neue" (Mac) at 12–14 px; positions use
   `RhinoViewport.Bounds` (client coords) — check on a Retina display that the card sits bottom-left, not off-screen.
3. Eto panel: key presses reach the Form while a ✓/✕ button has focus (Eto key bubbling differs Win/Mac);
   segmented filter look; row height; dark mode contrast; the list does not auto-scroll to the focused row.
4. Re-running the command: old conduit must be disabled before a new one is created (pythonnet keeps instances alive);
   only one panel stays open (`show_review_panel` closes the previous one).
5. `functools.partial` handlers on `Click`/`MouseDown` (pythonnet delegate conversion of non-function callables).
6. Report on the share target: the import-map CDN load (jsdelivr) on the viewer's network; WebGL on old laptops.
