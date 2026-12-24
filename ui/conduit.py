"""Viewport display of a Redline review (Rhino 8/9, CPython 3.9 via pythonnet).

ReviewConduit draws, on top of the normal model display:
  * added    -> green outline + translucent green skin over the real object
  * removed  -> red translucent ghost of the deleted object (from cached geometry; the object is gone)
  * modified -> orange outline + skin over the new object, faint red outline of the old shape, and an arrow
                for pure translations
  * decided  -> accepted changes fade to a faint outline, reverted ones are not drawn (the model is back)
  * focus    -> the focused change is emphasised (thicker, stronger, box corners, a label); others are dimmed
  * a small legend card in the viewport corner ("Redline · 12 changes · 5 pending" + colour keys)

All decisions about *what* to draw come from ui.viewmodel (pure, unit-tested). This module only turns them
into DisplayPipeline calls. Geometry for ghosts is prepared once per (object id, geometry hash) and cached:
preview meshes (record.preview) become Rhino meshes + outline Lines; records without a preview are decoded
with rhino.adapter.decode_record (once). Nothing is decoded per frame.

Python 3 (pythonnet) subclassing pattern verified against
https://developer.rhino3d.com/guides/rhinopython/python-3-in-rhino ("Subclassing .NET types": call
super().__init__()) and the Display Conduits guide; protected virtual methods are overridden by name.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import Rhino  # type: ignore
import Rhino.Display as rd  # type: ignore
import Rhino.Geometry as rg  # type: ignore
import System  # type: ignore
import System.Drawing as sd  # type: ignore
from System.Collections.Generic import List as NetList  # type: ignore

from . import intentview as iv
from . import viewmodel as vm

_get = vm._get

LEGEND_MARGIN = 14
LEGEND_PAD = 10
TEXT_H = 12
TITLE_H = 13


def _font_face() -> str:
    try:
        import Rhino.Runtime  # type: ignore  # noqa: F401  (submodule import makes the attribute available)
        if Rhino.Runtime.HostUtils.RunningOnOSX:  # pyright: ignore[reportAttributeAccessIssue]
            return "Helvetica Neue"
    except Exception:
        pass
    return "Segoe UI"


def color(rgba: Any) -> Any:
    """(r,g,b[,a]) -> System.Drawing.Color"""
    if rgba is None:
        return sd.Color.Transparent
    a = int(rgba[3]) if len(rgba) > 3 else 255
    return sd.Color.FromArgb(a, int(rgba[0]), int(rgba[1]), int(rgba[2]))


def material(rgba: Any) -> Any:
    """Translucent display material. DisplayMaterial(diffuse, transparency) with transparency 0 = opaque."""
    a = (rgba[3] if len(rgba) > 3 else 255) / 255.0
    m = rd.DisplayMaterial(sd.Color.FromArgb(255, int(rgba[0]), int(rgba[1]), int(rgba[2])), max(0.0, min(1.0, 1.0 - a)))
    try:
        m.Emission = sd.Color.FromArgb(255, int(rgba[0]), int(rgba[1]), int(rgba[2]))  # flat, readable tint
    except Exception:
        pass
    return m


def to_bbox(b: Any) -> Any:
    if not b:
        return None
    return rg.BoundingBox(rg.Point3d(b[0][0], b[0][1], b[0][2]), rg.Point3d(b[1][0], b[1][1], b[1][2]))


def mesh_from_preview(preview: Any, offset: float = 0.0) -> Any:
    """Rhino Mesh from {"v":[...],"f":[...]}; optionally pushed out along vertex normals (avoids z-fighting
    when drawn as a skin over the real object)."""
    src = vm.offset_preview(preview, offset) if offset else preview
    v, f = vm.preview_arrays(src)
    if not f:
        return None
    m = rg.Mesh()
    for i in range(0, len(v), 3):
        m.Vertices.Add(v[i], v[i + 1], v[i + 2])
    for i in range(0, len(f), 3):
        m.Faces.AddFace(f[i], f[i + 1], f[i + 2])
    m.Normals.ComputeNormals()
    m.Compact()
    return m


def lines_from_preview(preview: Any) -> Any:
    lst = NetList[rg.Line]()
    for a, b in vm.feature_edges(preview):
        lst.Add(rg.Line(rg.Point3d(a[0], a[1], a[2]), rg.Point3d(b[0], b[1], b[2])))
    return lst


class Ghost(object):
    """Drawable, cached representation of one object state (old or new)."""

    __slots__ = ("mesh", "skin", "lines", "geometry", "bbox")

    def __init__(self) -> None:
        self.mesh = None      # type: Any  # Rhino Mesh (for translucent fill of ghosts)
        self.skin = None      # type: Any  # Rhino Mesh pushed slightly outward (fill over a real object)
        self.lines = None     # type: Any  # List[Line] outline from the preview mesh
        self.geometry = None  # type: Any  # decoded GeometryBase (wires when there is no preview)
        self.bbox = None      # type: Any  # Rhino BoundingBox


def build_ghost(record: Any, decode: Optional[Callable[[Any], Any]] = None, tol: float = 0.001) -> Ghost:
    g = Ghost()
    bb = _get(record, "bbox")
    g.bbox = to_bbox(bb)
    prev = _get(record, "preview")
    if prev and _get(prev, "f"):
        g.mesh = mesh_from_preview(prev)
        diag = 0.0
        if bb:
            diag = sum((bb[1][i] - bb[0][i]) ** 2 for i in range(3)) ** 0.5
        g.skin = mesh_from_preview(prev, offset=max(tol * 2.0, diag * 0.0008, 1e-4))
        g.lines = lines_from_preview(prev)
        return g
    if decode is not None and _get(record, "payload"):
        try:
            res = decode(record)
            geom = res[0] if isinstance(res, (tuple, list)) else res
        except Exception:
            geom = None
        if geom is not None:
            g.geometry = geom
            brep = None
            if isinstance(geom, rg.Extrusion):
                brep = geom.ToBrep(False)  # Extrusion.ToBrep(splitKinkyFaces)
            elif isinstance(geom, rg.Brep):
                brep = geom
            if brep is not None:
                meshes = rg.Mesh.CreateFromBrep(brep, rg.MeshingParameters.FastRenderMesh)
                if meshes:
                    joined = rg.Mesh()
                    for part in meshes:
                        joined.Append(part)
                    g.mesh = joined
            elif isinstance(geom, rg.Mesh):
                g.mesh = geom
            try:
                gb = geom.GetBoundingBox(True)
                if gb.IsValid:
                    g.bbox = gb
            except Exception:
                pass
    return g


def _default_decoder() -> Optional[Callable[[Any], Any]]:
    try:
        from rhino.adapter import decode_record  # type: ignore
        return decode_record
    except Exception:
        return None


class ReviewConduit(rd.DisplayConduit):
    """ReviewConduit(session_getter) — session_getter() returns the active core.ReviewSession (or None)."""

    def __init__(self, session_getter: Callable[[], Any], decode: Optional[Callable[[Any], Any]] = None) -> None:
        super().__init__()  # required for pythonnet subclasses of .NET types (Rhino 8 Python 3 guide)
        self._session_getter = session_getter
        self._decode = decode
        self._decoder_resolved = decode is not None
        self._focus = None  # type: Optional[str]
        self._ghosts = {}  # type: Dict[Tuple[str, str, str], Ghost]
        self._view_key = None  # type: Any
        self._view = None  # type: Optional[vm.ReviewView]
        self._font = _font_face()
        self.show_legend = True
        self.errors = []  # type: List[str]
        self._max_errors = 5

    # ---------------------------------------------------------------- public API
    def enable(self) -> None:
        self.Enabled = True

    def disable(self) -> None:
        self.Enabled = False

    def set_focus(self, change_id: Optional[str]) -> None:
        self._focus = change_id or None
        self._view_key = None

    @property
    def focus(self) -> Optional[str]:
        return self._focus

    def invalidate(self) -> None:
        """Forget cached view (call after decisions/refresh). Geometry cache is keyed by hash and kept."""
        self._view_key = None

    def clear_cache(self) -> None:
        self._ghosts.clear()
        self._view_key = None

    # ---------------------------------------------------------------- internals
    def _session(self) -> Any:
        try:
            return self._session_getter()
        except Exception:
            return None

    def _decoder(self) -> Optional[Callable[[Any], Any]]:
        if not self._decoder_resolved:
            self._decode = _default_decoder()
            self._decoder_resolved = True
        return self._decode

    def current_view(self) -> Optional[vm.ReviewView]:
        s = self._session()
        review = _get(s, "review")
        if s is None or review is None:
            self._view = None
            return None
        dec = _get(s, "decisions") or {}
        key = (id(review), tuple(sorted(dec.items())), self._focus, id(_get(s, "current")), id(_get(s, "baseline")))
        if key != self._view_key or self._view is None:
            self._view = vm.build_view_for_session(s, focus_id=self._focus)
            self._view_key = key
        return self._view

    def _ghost(self, side: str, record: Any, s: Any) -> Optional[Ghost]:
        if record is None:
            return None
        k = (side, str(_get(record, "id")), str(_get(record, "geom_hash") or ""))
        g = self._ghosts.get(k)
        if g is None:
            tol = float(_get(_get(s, "baseline"), "tolerance") or 0.001)
            g = build_ghost(record, self._decoder(), tol)
            self._ghosts[k] = g
        return g

    def _records(self, s: Any, row: vm.ChangeRow) -> Tuple[Any, Any]:
        before = vm._objects(_get(s, "baseline")).get(row.before_id) if row.before_id else None
        after = vm._objects(_get(s, "current")).get(row.after_id) if row.after_id else None
        return before, after

    def _fail(self, where: str, exc: BaseException) -> None:
        self.errors.append("%s: %s" % (where, exc))
        if len(self.errors) >= self._max_errors:
            # Never take the viewport down with us: switch off and say so once.
            try:
                self.Enabled = False
                Rhino.RhinoApp.WriteLine("Redline: viewport overlay turned off after errors (%s)" % exc)
            except Exception:
                pass

    # ---------------------------------------------------------------- DisplayConduit overrides
    def _scene_bbox(self) -> Any:
        view = self.current_view()
        if view is None:
            return None
        boxes = []
        for r in view.all_rows:
            if r.state == vm.STATE_REJECTED:
                continue
            if r.bbox:
                boxes.append(r.bbox)
        b = vm.bbox_union(*boxes)
        return to_bbox(b)

    def CalculateBoundingBox(self, e: Any) -> None:  # noqa: N802 (RhinoCommon name)
        try:
            bb = self._scene_bbox()
            if bb is not None and bb.IsValid:
                e.IncludeBoundingBox(bb)
        except Exception as ex:  # pragma: no cover - defensive
            self._fail("CalculateBoundingBox", ex)

    def CalculateBoundingBoxZoomExtents(self, e: Any) -> None:  # noqa: N802
        self.CalculateBoundingBox(e)

    def PostDrawObjects(self, e: Any) -> None:  # noqa: N802
        try:
            self._draw_changes(e)
            self._draw_intent_outlines(e)
        except Exception as ex:
            self._fail("PostDrawObjects", ex)

    # ---------------------------------------------------------------- design intent (urban/)
    def _markers(self) -> List[iv.Marker]:
        s = self._session()
        intent = _get(s, "intent") if s is not None else None
        if intent is None:
            return []
        return iv.markers(intent, self._focus, _get(s, "decisions") or {})

    def _draw_intent_outlines(self, e: Any) -> None:
        """Downstream elements an accepted change would break (red) or that need a re-check (amber)."""
        d = e.Display
        for m in self._markers():
            if m.kind != "impact" or not m.outline:
                continue
            z = float(m.z or 0.0) + 0.3
            pts = [rg.Point3d(float(x), float(y), z) for x, y in m.outline]
            pts.append(pts[0])
            if m.severity == "error":
                d.DrawPolyline(pts, color(tuple(m.color) + (255,)), 3)
            else:
                d.DrawDottedPolyline(pts, color(tuple(m.color) + (255,)), True)

    def _draw_intent_dots(self, e: Any) -> None:
        """Rule breaks: a coloured dot with the rule id where the problem is (pinch point, overlap, ...)."""
        d = e.Display
        for m in self._markers():
            if m.kind != "break" or not m.point:
                continue
            d.DrawDot(rg.Point3d(float(m.point[0]), float(m.point[1]), float(m.point[2]) + 0.5), m.text,
                      color(tuple(m.color) + (255,)), sd.Color.White)

    def DrawForeground(self, e: Any) -> None:  # noqa: N802
        try:
            view = self.current_view()
            if view is None:
                return
            self._draw_intent_dots(e)
            if self._focus:
                self._draw_callout(e, view)
            if self.show_legend:
                self._draw_legend(e, view)
        except Exception as ex:
            self._fail("DrawForeground", ex)

    # ---------------------------------------------------------------- drawing
    def _draw_changes(self, e: Any) -> None:
        view = self.current_view()
        if view is None:
            return
        s = self._session()
        d = e.Display
        doc = getattr(e, "RhinoDoc", None)
        for row in vm.iter_rows_for_conduit(view):
            before, after = self._records(s, row)
            geom_changed = True
            if before is not None and after is not None:
                geom_changed = (_get(before, "geom_hash") != _get(after, "geom_hash")) or \
                    any(a in ("geometry", "transform") for a in (row.aspects or []))
            st = vm.draw_style(row.type, row.state, vm.focus_relation(row.change_id, self._focus),
                               has_translation=bool(row.translation))
            if not st.visible:
                continue
            # old shape (removed / modified-old)
            if (st.ghost_wire or st.ghost_fill) and before is not None and (row.type == "removed" or geom_changed):
                g = self._ghost("b", before, s)
                if g is not None:
                    self._draw_ghost(d, g, st.ghost_fill, st.ghost_wire, st.ghost_thickness, skin=False)
            # new shape (added / modified-new)
            if (st.new_wire or st.new_fill) and row.after_id:
                g = self._ghost("a", after, s) if after is not None else None
                obj_geom = self._doc_geometry(doc, row.after_id)
                self._draw_new(d, g, obj_geom, st.new_fill, st.new_wire, st.new_thickness)
            if st.show_arrow and row.translation and before is not None and after is not None:
                self._draw_arrow(d, _get(before, "bbox"), _get(after, "bbox"), st.new_wire)
            if st.show_box and row.bbox:
                bb = to_bbox(vm.bbox_pad(row.bbox, 0.04))
                if bb is not None:
                    d.DrawBoxCorners(bb, color(vm._rgba(vm.PALETTE["ink"], 200)), 0.12, 2)

    def _doc_geometry(self, doc: Any, guid: Optional[str]) -> Any:
        if doc is None or not guid:
            return None
        try:
            obj = doc.Objects.FindId(System.Guid(guid))
        except Exception:
            return None
        if obj is None:
            return None
        return obj.Geometry

    def _draw_ghost(self, d: Any, g: Ghost, fill: Any, wire: Any, thickness: int, skin: bool) -> None:
        mesh = g.skin if skin and g.skin is not None else g.mesh
        if fill is not None and mesh is not None:
            d.PushDepthWriting(False)
            try:
                d.DrawMeshShaded(mesh, material(fill))
            finally:
                d.PopDepthWriting()
        if wire is not None:
            c = color(wire)
            if g.lines is not None and g.lines.Count > 0:
                d.DrawLines(g.lines, c, thickness)
            elif g.geometry is not None:
                self._draw_wires(d, g.geometry, c, thickness)
            elif mesh is not None:
                d.DrawMeshWires(mesh, c, thickness)
            elif g.bbox is not None:
                d.DrawBox(g.bbox, c, thickness)

    def _draw_new(self, d: Any, g: Optional[Ghost], obj_geom: Any, fill: Any, wire: Any, thickness: int) -> None:
        if fill is not None and g is not None and (g.skin is not None or g.mesh is not None):
            d.PushDepthWriting(False)
            try:
                d.DrawMeshShaded(g.skin if g.skin is not None else g.mesh, material(fill))
            finally:
                d.PopDepthWriting()
        if wire is None:
            return
        c = color(wire)
        if g is not None and g.lines is not None and g.lines.Count > 0:
            d.DrawLines(g.lines, c, thickness)
        elif obj_geom is not None:
            self._draw_wires(d, obj_geom, c, thickness)
        elif g is not None:
            self._draw_ghost(d, g, None, wire, thickness, skin=False)

    def _draw_wires(self, d: Any, geom: Any, c: Any, thickness: int) -> None:
        if isinstance(geom, rg.Extrusion):
            d.DrawExtrusionWires(geom, c, -1)  # -1: edges only, no isocurves
        elif isinstance(geom, rg.Brep):
            d.DrawBrepWires(geom, c, -1)
        elif isinstance(geom, rg.Curve):
            d.DrawCurve(geom, c, thickness)
        elif isinstance(geom, rg.Mesh):
            d.DrawMeshWires(geom, c, thickness)
        elif isinstance(geom, rg.Point):
            d.DrawPoint(geom.Location, c)
        else:
            try:
                bb = geom.GetBoundingBox(True)
                d.DrawBox(bb, c, thickness)
            except Exception:
                pass

    def _draw_arrow(self, d: Any, bb0: Any, bb1: Any, wire: Any) -> None:
        if not bb0 or not bb1:
            return
        z = max(bb0[1][2], bb1[1][2])
        c0 = vm.bbox_center(bb0)
        c1 = vm.bbox_center(bb1)
        if c0 is None or c1 is None:
            return
        ln = rg.Line(rg.Point3d(c0[0], c0[1], z), rg.Point3d(c1[0], c1[1], z))
        if ln.Length <= 1e-9:
            return
        d.DrawLineArrow(ln, color(wire or vm.PALETTE["modified"]), 2, min(ln.Length * 0.35, 1.5))

    # ---------------------------------------------------------------- 2D overlays
    def _dpi(self, d: Any) -> float:
        """Screen scale (1 at 96 dpi; 2 on Retina). Text heights and the legend layout are multiplied by it so
        the overlay is readable on high-DPI displays (seen tiny and overlapping on a Retina Mac)."""
        try:
            k = float(d.DpiScale)
            return k if 0.5 <= k <= 4.0 else 1.0
        except Exception:
            return 1.0

    def _text_size(self, d: Any, text: str, height: int) -> Tuple[int, int]:
        est_w = int(len(text) * height * 0.58)
        try:
            r = d.Measure2dText(text, rg.Point2d(0, 0), False, 0.0, height, self._font)
            # never trust a measurement smaller than a rough estimate (wrong units on some platforms)
            return max(int(r.Width), est_w), max(int(r.Height), height)
        except Exception:
            return est_w, height

    def _card(self, d: Any, x: float, y: float, w: float, h: float, fill: Any, stroke: Any) -> None:
        """Rounded card with top-left at (x, y) in client pixels."""
        d.DrawRoundedRectangle(sd.PointF(float(x + w / 2.0), float(y + h / 2.0)), float(w), float(h), 6.0,
                               stroke, 1.0, fill)

    def _draw_legend(self, e: Any, view: vm.ReviewView) -> None:
        d = e.Display
        vp = e.Viewport
        k = self._dpi(d)
        pad = LEGEND_PAD * k
        text_h = int(round(TEXT_H * k))
        title_h = int(round(TITLE_H * k))
        bounds = vp.Bounds
        title = vm.legend_title(view.counts)
        items = vm.legend_items(view.counts)
        tw, th = self._text_size(d, title, title_h)
        # key row: [■ Added 2] [■ Removed 1] ...
        key_texts = ["%s %d" % (lbl, n) for (lbl, _c, n) in items]
        key_ws = [self._text_size(d, t, text_h)[0] for t in key_texts]
        sw = int(round(9 * k))
        gap = 14 * k
        row_w = sum(sw + 6 * k + w for w in key_ws) + gap * max(0, len(key_ws) - 1)
        w = max(tw, row_w) + 2 * pad + 2
        h = pad * 2 + th + (8 * k + text_h + 2 if items else 0)
        x = LEGEND_MARGIN * k
        y = bounds.Height - LEGEND_MARGIN * k - h
        self._card(d, x, y, w, h, color(vm.PALETTE["paper"] + (235,)), color(vm.PALETTE["hairline"] + (255,)))
        d.Draw2dText(title, color(vm.PALETTE["ink"]), rg.Point2d(x + pad, y + pad), False, title_h, self._font)
        cx = x + pad
        cy = y + pad + th + 8 * k
        for (lbl, rgb, n), t, tw_i in zip(items, key_texts, key_ws):
            rect = sd.Rectangle(int(cx), int(cy + 2 * k), sw, sw)
            d.Draw2dRectangle(rect, color(rgb), 1, color(tuple(rgb) + (90,)))
            d.Draw2dText(t, color(vm.PALETTE["muted"]), rg.Point2d(cx + sw + 6 * k, cy), False, text_h, self._font)
            cx += sw + 6 * k + tw_i + gap

    def _draw_callout(self, e: Any, view: vm.ReviewView) -> None:
        row = view.row(self._focus)
        if row is None or not row.bbox or row.state == vm.STATE_REJECTED:
            return
        d = e.Display
        k = self._dpi(d)
        pad = LEGEND_PAD * k
        text_h = int(round(TEXT_H * k))
        b = row.bbox
        top = rg.Point3d((b[0][0] + b[1][0]) / 2.0, (b[0][1] + b[1][1]) / 2.0, b[1][2])
        p = e.Viewport.WorldToClient(top)
        text = row.title
        sub = "%s  \u00b7  %s" % (row.object_label, row.state_label)
        if row.badge:
            sub = row.badge
        tw, th = self._text_size(d, text, text_h + 1)
        sw_, sh = self._text_size(d, sub, text_h - 1)
        w = max(tw, sw_) + 2 * pad + 10 * k
        h = th + sh + 2 * 7 * k + 3 * k
        x = p.X - w / 2.0
        y = p.Y - h - 16 * k
        self._card(d, x, y, w, h, color(vm.PALETTE["ink"] + (235,)), color(vm.PALETTE["ink"] + (255,)))
        d.Draw2dRectangle(sd.Rectangle(int(x + pad), int(y + 8 * k), int(3 * k), int(h - 16 * k)), row_color(row), 0,
                          row_color(row))
        sub_color = color(iv.row_badge_color(row.severity) + (255,)) if row.badge else color(vm.PALETTE["faint"])
        d.Draw2dText(text, sd.Color.White, rg.Point2d(x + pad + 10 * k, y + 7 * k), False, text_h + 1, self._font)
        d.Draw2dText(sub, sub_color, rg.Point2d(x + pad + 10 * k, y + 7 * k + th + 3 * k), False, text_h - 1,
                     self._font)


def row_color(row: vm.ChangeRow) -> Any:
    return color(row.color)


# ---------------------------------------------------------------------------------------------- helpers

def zoom_to_change(doc: Any, session: Any, change_id: Optional[str], pad: float = 0.6) -> bool:
    """Zoom the active viewport to a change's before∪after bbox (padded). Returns True if it zoomed."""
    if doc is None or session is None or not change_id:
        return False
    view = vm.build_view_for_session(session)
    row = view.row(change_id)
    if row is None or not row.bbox:
        return False
    bb = to_bbox(vm.bbox_pad(row.bbox, pad, minimum=1.0))
    if bb is None:
        return False
    av = doc.Views.ActiveView
    if av is None:
        return False
    ok = av.ActiveViewport.ZoomBoundingBox(bb)
    doc.Views.Redraw()
    return bool(ok)


_STAMP = time.time()  # for debugging which module instance is live after script re-runs
