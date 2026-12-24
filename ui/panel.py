"""Redline panel: a modeless Eto form listing every change with Accept / Reject.

Thin Eto layer: all behaviour lives in ui/controller.py (PanelController) and all row models / labels in
ui/viewmodel.py. This module renders ``controller.view()`` and forwards clicks and keys.

Layout (top to bottom):
  header   "7 changes" + "4 pending · 2 accepted · 1 reverted", a thin proportion bar, Accept all / Reject all,
           Prev / Next pending
  filters  All · Pending · Added · Removed · Modified (segmented, with counts)
  list     grouped by step ("Step 2 · Move  14:03:10"); each row: colour dot, summary, object · layer,
           state, ✓ / ✕ toggle buttons; click a row to focus + zoom to it in the viewport
  footer   status line ("Reverted Block C4.") and keyboard hint (A accept · R reject · J/K next/prev · Esc)

Decisions apply to the model immediately through the callbacks (the Rhino layer's executor), each as its own undo
record, so the footer says so.

Eto / Rhino APIs used are verified against the Eto stubs (Eto-stubs 2.5) and
https://developer.rhino3d.com/guides/eto/ (Forms and Dialogs, Rhino specific Eto: use
RhinoEtoApp.MainWindowForDocument(doc) as owner on Mac; EtoExtensions.UseRhinoStyle(form)).
Events are subscribed with ``+=`` (pythonnet); the stubs expose them only as add_X/remove_X, hence the
pyright ignores on those lines.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import functools

import Eto.Drawing as ed  # type: ignore
import Eto.Forms as ef  # type: ignore

from . import intentview as iv
from . import viewmodel as vm
from .controller import PanelController

FOOTER_NOTE = "Decisions change the model right away \u2014 each one is a single Undo step."
KEY_HINT = "A accept  \u00b7  R reject  \u00b7  J / K next, previous  \u00b7  Esc clear"
MAX_ROWS = 400
PANEL_W = 420
ROW_TEXT_W = PANEL_W - 16 - 12 - 14 - 2 * 30 - 3 * 8 - 18   # padding, dot, two buttons, spacing, scrollbar
BOX_TEXT_W = PANEL_W - 32 - 18  # Eto stack layouts get sluggish beyond a few hundred rows

_KEYNAMES = {}  # type: Dict[Any, str]


def _keynames() -> Dict[Any, str]:
    if not _KEYNAMES:
        for name, attr in (("a", "A"), ("r", "R"), ("u", "U"), ("j", "J"), ("k", "K"), ("f", "F"),
                           ("up", "Up"), ("down", "Down"), ("escape", "Escape")):
            k = getattr(ef.Keys, attr, None)
            if k is not None:
                _KEYNAMES[k] = name
    return _KEYNAMES


# ------------------------------------------------------------------------------------------------ colours

def eto_rgb(rgb: Any, alpha: float = 1.0) -> Any:
    return ed.Color(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, float(alpha))


def _mix(a: Any, b: Any, t: float) -> Any:
    """Blend two Eto colours (floats 0..1): t=0 -> a, t=1 -> b. Keeps panels right in light and dark mode."""
    return ed.Color(a.R + (b.R - a.R) * t, a.G + (b.G - a.G) * t, a.B + (b.B - a.B) * t, 1.0)


class Theme(object):
    def __init__(self) -> None:
        sc = ed.SystemColors
        self.text = sc.ControlText
        self.bg = sc.ControlBackground
        self.muted = _mix(self.text, self.bg, 0.42)
        self.faint = _mix(self.text, self.bg, 0.62)
        self.hairline = _mix(self.text, self.bg, 0.86)
        self.selected = _mix(sc.Highlight, self.bg, 0.84)
        self.hover = _mix(self.text, self.bg, 0.95)
        self.type = {t: eto_rgb(vm.type_color(t)) for t in vm.CHANGE_TYPES}
        self.accepted = eto_rgb(vm.PALETTE["accepted"])

    @staticmethod
    def font(size: float, bold: bool = False) -> Any:
        try:
            # stubs type the enum as int, hence Any
            sf = ed.SystemFont.Bold if bold else ed.SystemFont.Default  # type: Any
            deco = _none(ed.FontDecoration)
            return ed.Font(sf, size, deco) if deco is not None else ed.Font(sf, size)  # type: ignore
        except Exception:
            return None


# ------------------------------------------------------------------------------------------------ widgets

def _label(text: str, color: Any = None, font: Any = None, wrap: bool = False, width: int = 0) -> Any:
    lb = ef.Label()
    lb.Text = text
    if width:
        # Eto on Mac sizes a wrapping label to its unwrapped text unless it has a width: without this, long text
        # pushes the row's buttons out of the panel (seen live on Rhino 9 for Mac).
        try:
            lb.Width = width
        except Exception:
            pass
    if color is not None:
        lb.TextColor = color
    if font is not None:
        lb.Font = font
    if not wrap:
        try:
            lb.Wrap = _none(ef.WrapMode)
        except Exception:
            pass
    return lb


def _button(text: str, tip: str, handler: Callable[..., Any], width: Optional[int] = None) -> Any:
    b = ef.Button()
    b.Text = text
    b.ToolTip = tip
    if width:
        b.MinimumSize = ed.Size(width, 22)
        b.Width = width
    b.Click += handler  # pyright: ignore[reportAttributeAccessIssue]
    return b


def _none(enum: Any) -> Any:
    """Enum member literally named ``None`` (unreachable as an attribute in Python syntax).

    pythonnet versions differ: some expose it as ``None``, newer ones as ``None_``; as a last resort
    parse it through System.Enum. Returns None (caller skips the setting) if all fail."""
    for name in ("None", "None_"):
        try:
            return getattr(enum, name)
        except Exception:
            pass
    try:
        import System  # type: ignore
        return System.Enum.Parse(enum, "None")  # pyright: ignore
    except Exception:
        return None


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1].rstrip() + "\u2026"


def _cell(control: Any, scale: bool = False) -> Any:
    return ef.TableCell(control, scale)


def _row_of(*cells: Any, scale_height: bool = False) -> Any:
    """TableRow built explicitly (no reliance on pythonnet params-arrays or op_Implicit conversions).
    Each item is a Control, None (spacer) or (control, scale_width)."""
    row = ef.TableRow()
    for c in cells:
        if isinstance(c, tuple):
            row.Cells.Add(_cell(c[0], c[1]))
        else:
            row.Cells.Add(_cell(c, False))
    row.ScaleHeight = scale_height
    return row


def _table(rows: List[Any], padding: Any = None, spacing: Any = None) -> Any:
    tbl = ef.TableLayout()
    if padding is not None:
        tbl.Padding = padding
    if spacing is not None:
        tbl.Spacing = spacing
    for r in rows:
        tbl.Rows.Add(r)
    return tbl


def _hstack(items: List[Any], spacing: int = 6, valign: Any = None) -> Any:
    st = ef.StackLayout()
    st.Orientation = ef.Orientation.Horizontal  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
    st.Spacing = spacing
    st.VerticalContentAlignment = valign if valign is not None else ef.VerticalAlignment.Center  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
    for it in items:
        if isinstance(it, tuple):
            st.Items.Add(ef.StackLayoutItem(it[0], it[1]))
        else:
            st.Items.Add(ef.StackLayoutItem(it, False))
    return st


def _vstack(items: List[Any], spacing: int = 2) -> Any:
    st = ef.StackLayout()
    st.Orientation = ef.Orientation.Vertical  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
    st.Spacing = spacing
    st.HorizontalContentAlignment = ef.HorizontalAlignment.Stretch  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
    for it in items:
        st.Items.Add(ef.StackLayoutItem(it, False))
    return st


class _Dot(ef.Drawable):
    """Small change-type marker: filled dot (pending), soft dot (accepted), hollow ring (reverted)."""

    def __init__(self, color: Any, state: str, size: int = 14) -> None:
        super().__init__()
        self._color = color
        self._state = state
        self.Size = ed.Size(size, size)  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
        self.Paint += self._paint  # pyright: ignore[reportAttributeAccessIssue]

    def _paint(self, sender: Any, e: Any) -> None:
        g = e.Graphics
        d = 8.0
        x = (self.Width - d) / 2.0
        y = (self.Height - d) / 2.0
        if self._state == vm.STATE_REJECTED:
            g.DrawEllipse(ed.Color(self._color, 0.55), x, y, d, d)
        elif self._state == vm.STATE_ACCEPTED:
            g.FillEllipse(ed.Color(self._color, 0.45), x, y, d, d)
        else:
            g.FillEllipse(self._color, x, y, d, d)


class _Bar(ef.Drawable):
    """Thin proportion bar: added / removed / modified."""

    def __init__(self, theme: Theme) -> None:
        super().__init__()
        self._theme = theme
        self._counts = None  # type: Optional[vm.Counts]
        self.Height = 4
        self.Paint += self._paint  # pyright: ignore[reportAttributeAccessIssue]

    def set_counts(self, counts: vm.Counts) -> None:
        self._counts = counts
        self.Invalidate()

    def _paint(self, sender: Any, e: Any) -> None:
        c = self._counts
        g = e.Graphics
        w = float(self.Width)
        if not c or not c.total or w <= 0:
            g.FillRectangle(self._theme.hairline, 0.0, 0.0, w, 4.0)
            return
        x = 0.0
        parts = [(t, getattr(c, t)) for t in vm.CHANGE_TYPES if getattr(c, t)]
        gap = 2.0
        avail = w - gap * (len(parts) - 1)
        for t, n in parts:
            seg = avail * n / float(c.total)
            g.FillRectangle(self._theme.type[t], x, 0.0, seg, 4.0)
            x += seg + gap


# ------------------------------------------------------------------------------------------------ panel

class ReviewPanel(object):
    def __init__(self, controller: PanelController, doc: Any = None, title: str = "Redline") -> None:
        self.controller = controller
        self.theme = Theme()
        self._rows = {}  # type: Dict[str, Any]
        self._building = False
        self.form = ef.Form()
        f = self.form
        f.Title = title
        f.Resizable = True
        f.Minimizable = False
        f.Maximizable = False
        f.ShowInTaskbar = False
        f.ClientSize = ed.Size(PANEL_W, 760)
        f.MinimumSize = ed.Size(340, 360)
        f.Padding = ed.Padding(0)  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
        self._owner(doc)
        self._build()
        f.KeyDown += self._on_key  # pyright: ignore[reportAttributeAccessIssue]
        f.Closed += self._on_closed  # pyright: ignore[reportAttributeAccessIssue]
        self.closed = False
        self.refresh()

    # ---------------------------------------------------------------- setup
    def _owner(self, doc: Any) -> None:
        try:
            import Rhino.UI  # type: ignore
            owner = None
            try:
                owner = (Rhino.UI.RhinoEtoApp.MainWindowForDocument(doc)  # pyright: ignore  (Rhino.UI.dll: not in stubs)
                         if doc is not None else None)
            except Exception:
                owner = None
            if owner is None:
                owner = Rhino.UI.RhinoEtoApp.MainWindow  # pyright: ignore  (Rhino.UI.dll: not in stubs)
            self.form.Owner = owner
            try:
                Rhino.UI.EtoExtensions.UseRhinoStyle(self.form)  # pyright: ignore  (Rhino.UI.dll: not in stubs)
            except Exception:
                pass
        except Exception:
            pass  # outside Rhino (tests) or very old Rhino: unowned form is fine

    def _build(self) -> None:
        t = self.theme
        self.title_lbl = _label("", t.text, t.font(15, True))
        self.progress_lbl = _label("", t.muted, t.font(11))
        self.sub_lbl = _label("", t.muted, t.font(11))
        self.bar = _Bar(t)
        self.accept_all_btn = _button("Accept all", "Keep every pending change", self._accept_all)
        self.reject_all_btn = _button("Reject all", "Revert every pending change in the model", self._reject_all)
        self.prev_btn = _button("\u2039", "Previous pending change (K)", lambda s, e: self._step(-1), 30)
        self.next_btn = _button("\u203a", "Next pending change (J)", lambda s, e: self._step(1), 30)

        top = _table([_row_of((self.title_lbl, True), self.progress_lbl)])
        actions = _table([_row_of(self.accept_all_btn, self.reject_all_btn, (None, True), self.prev_btn,
                                  self.next_btn)], spacing=ed.Size(6, 0))
        head = _table([_row_of((top, True)), _row_of((self.sub_lbl, True)), _row_of((self.bar, True)),
                       _row_of((actions, True))], padding=ed.Padding(16, 14, 16, 10), spacing=ed.Size(0, 7))

        self.filters = ef.SegmentedButton()
        self.filters.SelectionMode = ef.SegmentedSelectionMode.Single  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
        self._filter_items = []  # type: List[Any]
        for name in vm.FILTERS:
            it = ef.ButtonSegmentedItem()
            it.Text = vm.FILTER_LABELS[name]
            self.filters.Items.Add(it)  # pyright: ignore[reportAttributeAccessIssue]  (stub lacks Collection<T>.Add)
            self._filter_items.append(it)
        self.filters.SelectedIndex = 0
        self.filters.SelectedIndexChanged += self._on_filter  # pyright: ignore[reportAttributeAccessIssue]
        fl = _table([_row_of((self.filters, True))], padding=ed.Padding(16, 0, 16, 10))

        # design-intent box (only shown when the model carries ud.* data — see urban/)
        self.intent_list = _vstack([], 3)
        self.intent_panel = ef.Panel()
        self.intent_panel.Padding = ed.Padding(16, 0, 16, 10)  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
        self.intent_panel.Content = self.intent_list
        self.feedback_btn = _button("Copy feedback for agent", "Copy what the agent must fix (rejected changes, failing "
                                    "rules, elements to regenerate) to the clipboard", self._feedback)

        self.list = _vstack([], 0)
        self.scroll = ef.Scrollable()
        _border = _none(ef.BorderType)
        if _border is not None:
            try:
                self.scroll.Border = _border
            except Exception:
                pass
        self.scroll.ExpandContentWidth = True
        self.scroll.Content = self.list

        self.status_lbl = _label("", t.muted, t.font(10.5))
        self.note_lbl = _label(FOOTER_NOTE, t.faint, t.font(10), wrap=True)
        self.keys_lbl = _label(KEY_HINT, t.faint, t.font(10))
        foot = _table([_row_of((self.status_lbl, True)), _row_of((self.note_lbl, True)),
                       _row_of((self.keys_lbl, True))], padding=ed.Padding(16, 8, 16, 12), spacing=ed.Size(0, 3))

        self.root = _table([_row_of((head, True)), _row_of((self.intent_panel, True)), _row_of((fl, True)),
                            _row_of((self._hairline(), True)),
                            _row_of((self.scroll, True), scale_height=True), _row_of((self._hairline(), True)),
                            _row_of((foot, True))])
        self.form.Content = self.root

    def _hairline(self) -> Any:
        p = ef.Panel()
        p.Height = 1
        p.BackgroundColor = self.theme.hairline
        return p

    # ---------------------------------------------------------------- rendering
    def show(self) -> None:
        self.form.Show()

    def close(self) -> None:
        if not self.closed:
            self.form.Close()

    def refresh(self) -> None:
        """Re-render from the session (call after decisions, refresh or undo)."""
        if self._building:
            return
        self._building = True
        try:
            v = self.controller.view()
            self._render_header(v)
            self._render_intent()
            self._render_list(v)
            self.status_lbl.Text = self.controller.status
        finally:
            self._building = False

    def _render_header(self, v: vm.ReviewView) -> None:
        c = v.counts
        self.title_lbl.Text = v.title
        self.progress_lbl.Text = vm.progress_text(c)
        self.sub_lbl.Text = v.subtitle or "Nothing changed since the checkpoint."
        self.bar.set_counts(c)
        self.accept_all_btn.Enabled = c.pending > 0
        blocked = len([r for r in v.all_rows if r.state == vm.STATE_PENDING and r.severity == "error"])
        self.accept_all_btn.Text = "Accept safe" if blocked else "Accept all"
        self.accept_all_btn.ToolTip = ("Keep every pending change that breaks no design rule (%d left for review)"
                                       % blocked) if blocked else "Keep every pending change"
        self.reject_all_btn.Enabled = c.pending > 0
        self.prev_btn.Enabled = self.next_btn.Enabled = c.total > 0
        fc = v.filter_counts()
        for name, it in zip(vm.FILTERS, self._filter_items):
            it.Text = "%s %d" % (vm.FILTER_LABELS[name], fc[name]) if fc[name] or name == "all" else vm.FILTER_LABELS[name]

    PANEL_RULE_LINES = 4
    PANEL_IMPACT_LINES = 2

    def _render_intent(self) -> None:
        """Compact on purpose: the change list below must stay visible. Full detail lives in the Issues filter,
        the row badges and the process book."""
        t = self.theme
        box = iv.intent_box(self.controller.intent(), vm._get(self.controller.session, "decisions") or {})
        items = self.intent_list.Items
        items.Clear()
        self.intent_panel.Visible = box is not None
        if box is None:
            return
        items.Add(ef.StackLayoutItem(_label(box.headline, eto_rgb(box.color), t.font(12, True), wrap=True,
                                            width=BOX_TEXT_W), False))
        shown = box.lines[:self.PANEL_RULE_LINES]
        for line in shown:
            items.Add(ef.StackLayoutItem(_label("%s  %s" % (line.glyph, _clip(line.text, 96)), eto_rgb(line.color),
                                                t.font(10.5), wrap=True, width=BOX_TEXT_W), False))
        hidden = len(box.lines) - len(shown) + (box.more or 0)
        for text in box.impacts[:self.PANEL_IMPACT_LINES]:
            items.Add(ef.StackLayoutItem(_label("\u2193  " + _clip(text, 96), eto_rgb(iv.row_badge_color("recheck")),
                                                t.font(10.5), wrap=True, width=BOX_TEXT_W), False))
        foot = []
        if hidden:
            foot.append(_label("+ %d more \u2014 filter Issues" % hidden, t.muted, t.font(10)))
        if self.controller.on_feedback is not None:
            foot.append(self.feedback_btn)
        if foot:
            items.Add(ef.StackLayoutItem(_table([_row_of(*([(foot[0], True)] + foot[1:]))]), False))

    def _feedback(self, sender: Any, e: Any) -> None:
        self.controller.feedback()
        self._after()

    def _render_list(self, v: vm.ReviewView) -> None:
        t = self.theme
        items = self.list.Items
        self.list.SuspendLayout()
        try:
            items.Clear()
            self._rows = {}
            if not v.rows:
                msg = _label(v.empty_message, t.muted, t.font(11), wrap=True)
                box = ef.Panel()
                box.Padding = ed.Padding(16, 24, 16, 24)  # pyright: ignore[reportAttributeAccessIssue]  (stub defect: property shadows its enum type)
                box.Content = msg
                items.Add(ef.StackLayoutItem(box, False))
                return
            n = 0
            for g in v.groups:
                items.Add(ef.StackLayoutItem(self._group_header(g), False))
                for r in g.rows:
                    if n >= MAX_ROWS:
                        break
                    row = self._row(r)
                    self._rows[r.change_id] = row
                    items.Add(ef.StackLayoutItem(row, False))
                    n += 1
            if n >= MAX_ROWS and len(v.rows) > MAX_ROWS:
                items.Add(ef.StackLayoutItem(_label("  + %d more \u2014 use the filters to narrow down"
                                                    % (len(v.rows) - MAX_ROWS), t.muted, t.font(10.5)), False))
        finally:
            self.list.ResumeLayout()

    def _group_header(self, g: vm.StepGroup) -> Any:
        t = self.theme
        return _table([_row_of((_label(g.header, t.text, t.font(11.5, True)), True),
                                _label(g.time, t.faint, t.font(10.5)))], padding=ed.Padding(16, 14, 16, 4))

    def _row(self, r: vm.ChangeRow) -> Any:
        t = self.theme
        pending = r.state == vm.STATE_PENDING
        # Text wraps so long titles never push the buttons out of the panel (seen on Rhino 9 for Mac);
        # the decision state lives in the grey subtitle line instead of its own column.
        title = _label(r.title, t.text if r.state != vm.STATE_REJECTED else t.muted, t.font(11.5), wrap=True,
                       width=ROW_TEXT_W)
        sub_text = r.subtitle if pending else "%s \u00b7 %s" % (r.state_label, r.subtitle)
        sub = _label(_clip(sub_text, 140), t.accepted if r.state == vm.STATE_ACCEPTED else t.muted, t.font(10), wrap=True,
                     width=ROW_TEXT_W)
        parts = [title, sub]
        if r.badge and r.state != vm.STATE_REJECTED:
            parts.append(_label(r.badge, eto_rgb(iv.row_badge_color(r.severity)), t.font(10, r.severity == "error"),
                                wrap=True, width=ROW_TEXT_W))
        text = _vstack(parts, 1)
        dec = self.controller.decision(r.change_id)
        ok = _button("\u2713", "Accept \u2014 keep this change (A)" if dec != "accept" else "Undo accept (A)",
                     functools.partial(self._decide_evt, r.change_id, "accept"), 30)
        no = _button("\u2715", "Reject \u2014 revert it in the model (R)" if dec != "reject" else "Undo reject (R)",
                     functools.partial(self._decide_evt, r.change_id, "reject"), 30)
        tbl = _table([_row_of(_Dot(t.type.get(r.type, t.muted), r.state), (text, True), ok, no)],
                     padding=ed.Padding(16, 7, 12, 7), spacing=ed.Size(8, 0))
        panel = ef.Panel()
        panel.Content = tbl
        panel.ToolTip = "%s \u2014 %s" % (r.type_label, r.title)
        if r.is_focus:
            panel.BackgroundColor = t.selected
        handler = functools.partial(self._row_evt, r.change_id)
        for c in (panel, tbl, text, title, sub):
            c.MouseDown += handler  # pyright: ignore[reportAttributeAccessIssue]
        return panel

    # ---------------------------------------------------------------- events
    def _after(self) -> None:
        self.refresh()

    def _on_row_click(self, change_id: str) -> None:
        self.controller.toggle_focus(change_id)
        self._after()

    def _decide_evt(self, change_id: str, value: str, sender: Any, e: Any) -> None:
        self._decide(change_id, value)

    def _row_evt(self, change_id: str, sender: Any, e: Any) -> None:
        self._on_row_click(change_id)

    def _decide(self, change_id: str, value: str) -> None:
        self.controller.decide(change_id, value)
        self._after()

    def _accept_all(self, sender: Any, e: Any) -> None:
        self.controller.accept_all()
        self._after()

    def _reject_all(self, sender: Any, e: Any) -> None:
        n = self.controller.view().counts.pending
        if n > 1:
            # (stubs type these enums as plain ints, hence Any)
            buttons = ef.MessageBoxButtons.YesNo  # type: Any
            kind = ef.MessageBoxType.Question  # type: Any
            default = ef.MessageBoxDefaultButton.No  # type: Any
            res = ef.MessageBox.Show(self.form, "Revert all %d pending changes in the model?\n\nYou can undo this "
                                     "with Ctrl+Z / Cmd+Z." % n, "Reject all", buttons, kind, default)
            if res != ef.DialogResult.Yes:
                return
        self.controller.reject_all()
        self._after()

    def _step(self, direction: int) -> None:
        self.controller.step(direction)
        self._after()

    def _on_filter(self, sender: Any, e: Any) -> None:
        if self._building:
            return
        idx = self.filters.SelectedIndex
        if 0 <= idx < len(vm.FILTERS):
            self.controller.set_filter(vm.FILTERS[idx])
            self._after()

    def _on_key(self, sender: Any, e: Any) -> None:
        name = _keynames().get(e.Key)
        if name is None:
            return
        try:
            mods = int(e.Modifiers) != 0
        except Exception:
            mods = False
        if self.controller.handle_key(name, mods):
            e.Handled = True
            self._after()

    def _on_closed(self, sender: Any, e: Any) -> None:
        self.closed = True
        try:
            self.controller.set_focus(None)
        except Exception:
            pass
        global _ACTIVE
        if _ACTIVE is self:
            _ACTIVE = None


_ACTIVE = None  # type: Optional[ReviewPanel]


def show_review_panel(session: Any, on_decide: Callable[..., Any], on_accept_all: Callable[..., Any],
                      on_reject_all: Callable[..., Any], on_focus: Callable[..., Any], doc: Any = None,
                      session_getter: Optional[Callable[[], Any]] = None,
                      on_feedback: Optional[Callable[[], Any]] = None) -> ReviewPanel:
    """Show (or re-show) the review panel. Returns the ReviewPanel; call ``.refresh()`` after the model or
    session changes outside the panel (e.g. after a refresh or Undo). Only one panel is open at a time."""
    global _ACTIVE
    if _ACTIVE is not None and not _ACTIVE.closed:
        try:
            _ACTIVE.close()
        except Exception:
            pass
    ctl = PanelController(session, on_decide, on_accept_all, on_reject_all, on_focus, session_getter=session_getter,
                          on_feedback=on_feedback)
    panel = ReviewPanel(ctl, doc=doc)
    panel.show()
    _ACTIVE = panel
    return panel


def active_panel() -> Optional[ReviewPanel]:
    return _ACTIVE if (_ACTIVE is not None and not _ACTIVE.closed) else None
