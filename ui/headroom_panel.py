"""Headroom panel: a slider per limit, the number of homes that fit, and what each limit costs. Thin Eto layer over
ui/headroom_view.HeadroomController; the preview of the added storeys is ui/headroom_conduit."""
from __future__ import annotations

import functools
from typing import Any, Callable, Dict, List

import Eto.Drawing as ed  # type: ignore
import Eto.Forms as ef  # type: ignore

from .headroom_view import HeadroomController
from .panel import Theme, _button, _label, _row_of, _table, _vstack, eto_rgb

PANEL_W = 400
TEXT_W = PANEL_W - 32
GREEN = (27, 149, 92)
RED = (213, 39, 54)
ORANGE = (190, 98, 10)
BAR_H = 26


class _Bars(ef.Drawable):
    """Homes under these limits, and with one limit lifted at a time."""

    def __init__(self, theme: Theme) -> None:
        super().__init__()
        self._theme = theme
        self._bars = []              # type: List[Any]
        self.Height = BAR_H * 5
        self.Paint += self._paint  # pyright: ignore[reportAttributeAccessIssue]

    def set_bars(self, bars: List[Any]) -> None:
        self._bars = bars
        self.Invalidate()

    def _paint(self, sender: Any, e: Any) -> None:
        gr, t = e.Graphics, self._theme
        font, bold = t.font(11), t.font(11, True)
        x0 = 116.0
        w = max(10.0, float(self.Width) - x0 - 62.0)
        top = max([b[1] for b in self._bars] or [0.0]) or 1.0
        for i, (label, homes, current) in enumerate(self._bars):
            y = float(i * BAR_H)
            gr.DrawText(font, t.text if current else t.muted, 0.0, y + 4, label)
            bw = max(1.0, w * homes / top)
            gr.FillRectangle(eto_rgb(GREEN) if current else t.faint, x0, y + 4, bw, 15.0)
            gr.DrawText(bold if current else font, t.text, x0 + bw + 6, y + 4, "{:,.0f}".format(homes))


class HeadroomPanel(object):
    def __init__(self, controller: HeadroomController, on_apply: Callable[[], Any], on_closed: Callable[[], Any],
                 doc: Any = None) -> None:
        self.controller = controller
        self.on_apply, self.on_closed = on_apply, on_closed
        self.theme = Theme()
        self.closed = False
        self._setting = False
        self.sliders = {}            # type: Dict[str, Any]
        self.values = {}             # type: Dict[str, Any]
        self.form = ef.Form()
        f = self.form
        f.Title = "Housing headroom"
        f.Resizable = True
        f.Minimizable = False
        f.Maximizable = False
        f.ShowInTaskbar = False
        f.ClientSize = ed.Size(PANEL_W, 822 if self.controller.h.steps else 700)
        f.MinimumSize = ed.Size(340, 480)
        self._owner(doc)
        self._build()
        f.Closed += self._closed  # pyright: ignore[reportAttributeAccessIssue]
        self.refresh()

    def _owner(self, doc: Any) -> None:
        try:
            import Rhino.UI  # type: ignore
            owner = Rhino.UI.RhinoEtoApp.MainWindowForDocument(doc) if doc is not None else None  # pyright: ignore
            self.form.Owner = owner if owner is not None else Rhino.UI.RhinoEtoApp.MainWindow  # pyright: ignore
            Rhino.UI.EtoExtensions.UseRhinoStyle(self.form)  # pyright: ignore
        except Exception:
            pass                     # tests, or a Rhino without the document lookup: an unowned form works

    def _build(self) -> None:
        t = self.theme
        self.head_lbl = _label("", eto_rgb(GREEN), t.font(30, True))
        self.sub_lbl = _label("", t.muted, t.font(12), wrap=True, width=TEXT_W)
        self.warn_lbl = _label("", eto_rgb(RED), t.font(11), wrap=True, width=TEXT_W)
        rows = [_row_of((self.head_lbl, True)), _row_of((self.sub_lbl, True)), _row_of((self.warn_lbl, True))]
        for s in self.controller.specs:
            val = _label("", t.text, t.font(11.5, True))
            sl = ef.Slider()
            sl.MinValue, sl.MaxValue = s.lo, s.hi
            sl.Value = s.start
            sl.TickFrequency = 0
            sl.ValueChanged += functools.partial(self._moved, s.key)  # pyright: ignore[reportAttributeAccessIssue]
            self.sliders[s.key], self.values[s.key] = sl, val
            rows.append(_row_of((_vstack([_table([_row_of((_label(s.label, t.text, t.font(11.5)), True), val)]), sl],
                                         1), True)))
        self.bars = _Bars(t)
        rows += [_row_of((_label("Homes, with one limit lifted at a time", t.text, t.font(11.5, True)), True)),
                 _row_of((self.bars, True))]
        self.steps_box = None        # type: Any
        if self.controller.h.steps:
            self.steps_lbl = _label("", t.text, t.font(11), wrap=True, width=TEXT_W)
            self.steps_box = ef.CheckBox()
            self.steps_box.Text = "Keep every building under its next code step"
            self.steps_box.Font = t.font(11)
            self.steps_box.Checked = False
            self.steps_box.CheckedChanged += self._steps  # pyright: ignore[reportAttributeAccessIssue]
            rows += [_row_of((_label("Building-code steps", t.text, t.font(11.5, True)), True)),
                     _row_of((self.steps_lbl, True)), _row_of((self.steps_box, True))]
        self.why_lbl = _label("", t.muted, t.font(11), wrap=True, width=TEXT_W)
        rows.append(_row_of((self.why_lbl, True)))
        self.reset_btn = _button("Reset limits", "Back to the limits in the rule preset", self._reset)
        self.apply_btn = _button("Apply and review", "Add these storeys to the model (one Undo step) and open "
                                 "Redline", self._apply)
        rows.append(_row_of((_table([_row_of(self.reset_btn, (None, True), self.apply_btn)]), True)))
        self.status_lbl = _label("Adds storeys on existing housing only. Green volumes are a preview; orange ones go over a code step."
                                 if self.controller.h.steps else
                                 "Adds storeys on existing housing only. The green volumes are a preview.", t.faint,
                                 t.font(10), wrap=True, width=TEXT_W)
        rows.append(_row_of((self.status_lbl, True)))
        rows.append(_row_of(None, scale_height=True))
        self.form.Content = _table(rows, padding=ed.Padding(16, 14, 16, 12), spacing=ed.Size(0, 9))

    # ---------------------------------------------------------------- events
    def _moved(self, key: str, sender: Any, e: Any) -> None:
        if not self._setting and self.controller.set(key, int(self.sliders[key].Value)):
            self.refresh()

    def _steps(self, sender: Any, e: Any) -> None:
        if not self._setting and self.controller.set_keep_steps(bool(self.steps_box.Checked)):
            self.refresh()

    def _reset(self, sender: Any, e: Any) -> None:
        self.controller.reset()
        self._setting = True         # moving the handles back must not recompute five times
        try:
            for s in self.controller.specs:
                self.sliders[s.key].Value = s.start
            if self.steps_box is not None:
                self.steps_box.Checked = False
        finally:
            self._setting = False
        self.refresh()

    def _apply(self, sender: Any, e: Any) -> None:
        try:
            self.on_apply()
        except Exception as ex:
            self.status_lbl.Text = "Could not apply: {}".format(ex)

    def _closed(self, sender: Any, e: Any) -> None:
        self.closed = True
        self.on_closed()

    # ---------------------------------------------------------------- rendering
    def refresh(self) -> None:
        c, v = self.controller, self.controller.view
        self.head_lbl.Text = v.headline
        self.sub_lbl.Text = v.sub
        self.warn_lbl.Text = "\n".join(v.warnings)
        self.warn_lbl.Visible = bool(v.warnings)
        for s in c.specs:
            self.values[s.key].Text = s.text(c.values[s.key])
        self.bars.set_bars(v.bars)
        if self.steps_box is not None:
            self.steps_lbl.Text = "\n".join(v.steps)
            self.steps_lbl.TextColor = eto_rgb(ORANGE) if v.crosses else self.theme.muted
        self.why_lbl.Text = "\n".join(v.reasons)
        self.apply_btn.Enabled = bool(c.result.floors)

    def show(self) -> None:
        self.form.Show()

    def close(self) -> None:
        if not self.closed:
            self.form.Close()
