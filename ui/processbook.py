"""Process book: a one-file HTML "plate" that shows what an agent's edits did to the design, stage by stage.

    write_process_book(review, baseline, current, intent, path, decisions=..., ledger=..., title=...)

Pure Python (std-lib), no JavaScript needed to read it. The plan drawings are SVG generated from the same plan
geometry the intent checks use (urban.elements), drawn in planning-map conventions: land-use colours after the APA
LBCS families, open space green, streets at their real right-of-way width, flood zone hatched. The agent's edits
are marked up like a reviewer's red pen on a print: changed elements outlined, rule breaks circled with the rule
number, broken downstream parcels hatched red, parcels to re-check dashed amber.

Design notes (kept short on purpose):
- one memorable element: the redlined "after" plan; everything else is quiet tables and hairlines;
- condensed titling like a drawing title block, a humanist sans for reading, tabular figures;
- square corners, ruled boxes, no shadows; colour only where it carries meaning.
"""
from __future__ import annotations

import datetime as _dt
import html
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from urban.elements import Element, UrbanModel
from urban.metrics import METRIC_LABELS, fmt_metric

from . import viewmodel as vm

_get = vm._get
esc = html.escape

LANDUSE_FILL = {
    "residential": "#F6DD7A", "senior_housing": "#EFC85F", "mixed_use": "#F0A35E", "office": "#E9A0A3",
    "commercial": "#E07A7A", "retail": "#E58A73", "hotel": "#EDB27A", "lab": "#C3AEE3",
    "light_industrial": "#CDB8E6", "industrial": "#A387CC", "civic": "#93B6E2", "parking": "#CBCDCE",
    "": "#E4E6E3",
}
LANDUSE_LABEL = {"residential": "Residential", "senior_housing": "Senior housing", "mixed_use": "Mixed use",
                 "office": "Office", "commercial": "Commercial", "retail": "Retail", "hotel": "Hotel",
                 "lab": "Lab / R&D", "light_industrial": "Light industry", "industrial": "Industry",
                 "civic": "Civic", "parking": "Parking"}
RED = "#D3263A"
AMBER = "#C98A00"
GREEN = "#1E8F57"
ORANGE = "#E07B14"
INK = "#1F2326"


# ------------------------------------------------------------------------------------------------ geometry
class Frame(object):
    """World metres -> SVG units (y down)."""

    def __init__(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def p(self, x: float, y: float) -> Tuple[float, float]:
        return (x - self.x0, self.y1 - y)

    def view(self, bx0: float, by0: float, bx1: float, by1: float) -> str:
        ax, ay = self.p(bx0, by1)
        return "%.1f %.1f %.1f %.1f" % (ax, ay, bx1 - bx0, by1 - by0)


def _pts(fr: Frame, pts: Sequence[Tuple[float, float]]) -> str:
    return " ".join("%.1f,%.1f" % fr.p(x, y) for x, y in pts)


def _poly(fr: Frame, e: Element, attrs: str) -> str:
    if e.shape == "polygon" and len(e.pts) >= 3:
        return '<polygon points="%s" %s/>' % (_pts(fr, e.pts), attrs)
    if e.shape == "polyline" and len(e.pts) >= 2:
        return '<polyline points="%s" fill="none" %s/>' % (_pts(fr, e.pts), attrs)
    return ""


def plan_svg_group(model: UrbanModel, fr: Frame, gid: str) -> str:
    """One plan as an SVG <g> (defined once, reused by every view through <use>)."""
    out: List[str] = ['<g id="%s">' % gid]
    ns = 'vector-effect="non-scaling-stroke"'
    for e in model.of("flood_zone"):
        out.append(_poly(fr, e, 'fill="url(#flood)" stroke="#7FAAD6" stroke-width="0.8" %s' % ns))
    for e in model.of("river"):
        w = e.width or 40
        out.append(_poly(fr, e, 'stroke="#A8CBEA" stroke-width="%.1f" stroke-linecap="round" '
                                'stroke-linejoin="round"' % w))
    for e in model.of("wetland"):
        out.append(_poly(fr, e, 'fill="#D6E9E4" stroke="#A9CFC4" stroke-width="0.8" %s' % ns))
    for e in model.of("context_street"):
        out.append(_poly(fr, e, 'stroke="#D5D8DA" stroke-width="%.1f"' % (e.width or 12)))
    for e in model.of("highway", "interchange"):
        out.append(_poly(fr, e, 'stroke="#9AA0A5" stroke-width="%.1f" stroke-linecap="butt"' % (e.width or 20)))
    for e in sorted(model.open_spaces(), key=lambda e: -e.area):
        out.append(_poly(fr, e, 'fill="#B5D69A" stroke="#7DA862" stroke-width="0.8" %s' % ns))
    for e in model.parcels():
        out.append(_poly(fr, e, 'fill="%s" stroke="#FFFFFF" stroke-width="0.9" %s'
                         % (LANDUSE_FILL.get(e.landuse, LANDUSE_FILL[""]), ns)))
    streets = [e for e in model.streets() if e.shape == "polyline" and e.cls != "highway"]
    for e in streets:
        out.append(_poly(fr, e, 'stroke="#C9CDCF" stroke-width="%.1f" stroke-linecap="square"' % ((e.width or 12) + 1.6)))
    for e in streets:
        out.append(_poly(fr, e, 'stroke="#FBFBFA" stroke-width="%.1f" stroke-linecap="square"' % (e.width or 12)))
    for e in sorted(model.buildings(), key=lambda b: b.storeys):
        op = min(0.92, 0.45 + 0.022 * e.storeys)
        out.append(_poly(fr, e, 'fill="%s" fill-opacity="%.2f" stroke="none"' % (INK, op)))
    for e in model.of("rail"):
        out.append(_poly(fr, e, 'stroke="#3A5A8C" stroke-width="2.2" stroke-dasharray="10 4" %s' % ns))
    for e in model.of("transit_station"):
        out.append(_poly(fr, e, 'fill="#2F5FA8" stroke="#2F5FA8" stroke-width="1" %s' % ns))
    site = model.site()
    if site is not None:
        out.append(_poly(fr, site, 'fill="none" stroke="%s" stroke-width="1.1" stroke-dasharray="7 3 1.5 3" %s'
                         % (INK, ns)))
    c = model.center()
    if c is not None and model.of("district_center"):
        x, y = fr.p(*c)
        out.append('<g transform="translate(%.1f %.1f)"><circle r="9" fill="none" stroke="%s" stroke-width="1.4" '
                   '%s/><circle r="2.5" fill="%s"/></g>' % (x, y, INK, ns, INK))
    out.append("</g>")
    return "\n".join(x for x in out if x)


def overlay_group(intent: Any, before: UrbanModel, after: UrbanModel, fr: Frame, review: Any,
                  numbers: Dict[str, int], decisions: Dict[str, str]) -> Tuple[str, str]:
    """Redline overlay -> (shapes group, labels group). Labels are kept apart so zoomed crops stay legible."""
    ns = 'vector-effect="non-scaling-stroke"'
    shapes: List[str] = ['<g id="redline">']
    labels: List[str] = ['<g id="redline-labels">']
    for imp in _get(intent, "impacts") or []:
        pts = [(p[0], p[1]) for p in (_get(imp, "pts") or [])]
        if len(pts) < 3:
            continue
        cids = list(_get(imp, "change_ids") or [])
        if cids and all(decisions.get(c) == "reject" for c in cids):
            continue
        if _get(imp, "status") == "invalid":
            shapes.append('<polygon points="%s" fill="url(#broken)" stroke="%s" stroke-width="1.4" %s/>'
                          % (_pts(fr, pts), RED, ns))
        else:
            shapes.append('<polygon points="%s" fill="none" stroke="%s" stroke-width="1" stroke-dasharray="3 2.5" '
                          '%s/>' % (_pts(fr, pts), AMBER, ns))
    for ch in _get(review, "changes") or []:
        cid = _get(ch, "change_id")
        ctype = _get(ch, "type")
        if decisions.get(cid) == "reject":
            # rejected: show where the agent wanted it, in grey, so the plate still tells the whole story
            e = after.by_obj.get(_get(ch, "after_id") or "") or before.by_obj.get(_get(ch, "before_id") or "")
            if e is not None and e.pts:
                shapes.append(_poly(fr, e, 'fill="none" stroke="#8E959A" stroke-width="1.6" stroke-dasharray="4 3" %s'
                                    % ns))
                if cid in numbers:
                    x, y = fr.p(*_tag_point(e))
                    labels.append('<g class="tag rej" transform="translate(%.1f %.1f)"><circle r="17"/>'
                                  '<text y="6.5">%d</text><line x1="-13" y1="13" x2="13" y2="-13"/></g>'
                                  % (x, y, numbers[cid]))
            continue
        eb = before.by_obj.get(_get(ch, "before_id") or "")
        ea = after.by_obj.get(_get(ch, "after_id") or "")
        col = {"added": GREEN, "removed": RED, "modified": ORANGE}.get(ctype, ORANGE)
        if eb is not None and ctype in ("removed", "modified") and eb.pts:
            shapes.append(_poly(fr, eb, 'fill="none" stroke="%s" stroke-width="1.2" stroke-dasharray="5 3" '
                                        'stroke-opacity="0.85" %s' % (RED, ns)))
        if ea is not None and ea.pts:
            if ea.shape == "polyline":
                shapes.append(_poly(fr, ea, 'stroke="%s" stroke-width="2.6" stroke-opacity="0.95" %s' % (col, ns)))
            else:
                shapes.append(_poly(fr, ea, 'fill="none" stroke="%s" stroke-width="2.6" %s' % (col, ns)))
        e = ea or eb
        if e is not None and e.pts and cid in numbers:
            x, y = fr.p(*_tag_point(e))
            labels.append('<g class="tag" transform="translate(%.1f %.1f)"><circle r="17"/><text y="6.5">%d</text></g>'
                          % (x, y, numbers[cid]))
    seen = set()
    labelled: List[Tuple[str, float, float]] = []
    for cid, n in (_get(intent, "notes") or {}).items():
        if decisions.get(cid) == "reject":
            continue
        for b in _get(n, "breaks") or []:
            h = b.get("hint")
            if not h:
                continue
            key = (b.get("rule_id"), round(h[0]), round(h[1]))
            if key in seen:
                continue
            seen.add(key)
            near = any(r == b.get("rule_id") and abs(px - h[0]) < 70 and abs(py - h[1]) < 70
                       for r, px, py in labelled)
            x, y = fr.p(h[0], h[1])
            col = RED if b.get("severity") == "error" else AMBER
            shapes.append('<circle cx="%.1f" cy="%.1f" r="24" fill="none" stroke="%s" stroke-width="2.2" %s/>'
                          % (x, y, col, ns))
            if not near:
                labelled.append((b.get("rule_id"), h[0], h[1]))
                labels.append('<text class="rule" x="%.1f" y="%.1f" fill="%s">%s</text>' % (x + 28, y - 16, col,
                                                                                           esc(b.get("rule_id", ""))))
    shapes.append("</g>")
    labels.append("</g>")
    return "\n".join(s for s in shapes if s), "\n".join(labels)


def _tag_point(e: Element) -> Tuple[float, float]:
    if e.shape == "polyline" and e.pts:
        a, b = e.pts[0], e.pts[-1]
        return (a[0] + 0.12 * (b[0] - a[0]), a[1] + 0.12 * (b[1] - a[1]))
    return e.centroid


def _bounds(pts: Sequence[Tuple[float, float]], pad: float, min_w: float, aspect: float
            ) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    w, h = max(x1 - x0, min_w), max(y1 - y0, min_w / aspect)
    if w / h < aspect:
        w = h * aspect
    else:
        h = w / aspect
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


# ------------------------------------------------------------------------------------------------ page
def write_process_book(review: Any, baseline: Any, current: Any, intent: Any, path: str,
                       decisions: Optional[Dict[str, str]] = None, ledger: Optional[Dict[str, Any]] = None,
                       title: Optional[str] = None, generated_at: Optional[str] = None,
                       review_report: Optional[str] = None, feedback: Optional[str] = None) -> str:
    page = render_process_book(review, baseline, current, intent, decisions, ledger, title, generated_at,
                               review_report, feedback)
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path


def render_process_book(review: Any, baseline: Any, current: Any, intent: Any,
                        decisions: Optional[Dict[str, str]] = None, ledger: Optional[Dict[str, Any]] = None,
                        title: Optional[str] = None, generated_at: Optional[str] = None,
                        review_report: Optional[str] = None, feedback: Optional[str] = None) -> str:
    decisions = dict(decisions or {})
    mb = UrbanModel.from_snapshot(baseline)
    ma = UrbanModel.from_snapshot(current)
    allpts = [p for m in (mb, ma) for e in m.elements.values() if e.role not in ("river", "highway",
                                                                                 "interchange", "flood_zone")
              for p in e.pts]
    site = ma.site() or mb.site()
    if site is not None:
        x0, y0, x1, y1 = site.bounds()
    elif allpts:
        x0, y0 = min(p[0] for p in allpts), min(p[1] for p in allpts)
        x1, y1 = max(p[0] for p in allpts), max(p[1] for p in allpts)
    else:
        x0 = y0 = 0.0
        x1 = y1 = 100.0
    m = max(x1 - x0, y1 - y0) * 0.06
    fr = Frame(x0 - m, y0 - m, x1 + m, y1 + m)

    changes = list(_get(review, "changes") or [])
    ordered = []
    for _step, chs in (review.by_step() if hasattr(review, "by_step") else [(None, changes)]):
        ordered.extend(chs)
    numbers = {(_get(c, "change_id")): i + 1 for i, c in enumerate(ordered)}
    shapes, labels = overlay_group(intent, mb, ma, fr, review, numbers, decisions)
    defs = ('<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>'
            '<pattern id="flood" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            '<rect width="8" height="8" fill="#E3EEF8"/><line x1="0" y1="0" x2="0" y2="8" stroke="#9EC0E3" '
            'stroke-width="1.4"/></pattern>'
            '<pattern id="broken" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(-45)">'
            '<rect width="7" height="7" fill="#D3263A" fill-opacity="0.10"/><line x1="0" y1="0" x2="0" y2="7" '
            'stroke="#D3263A" stroke-width="1.6"/></pattern>'
            + plan_svg_group(mb, fr, "plan-before") + plan_svg_group(ma, fr, "plan-after") + shapes + labels +
            "</defs></svg>")
    vb = "0 0 %.1f %.1f" % (fr.w, fr.h)

    def plate(use: List[str], label: str, sub: str) -> str:
        uses = "".join('<use href="#%s"/>' % u for u in use)
        return ('<figure class="plate"><svg viewBox="%s" role="img" aria-label="%s">%s</svg>'
                '<figcaption><b>%s</b> %s</figcaption></figure>' % (vb, esc(label), uses, esc(label), esc(sub)))

    headline = intent.headline() if hasattr(intent, "headline") else _get(intent, "headline", "")
    proposed = ""
    if decisions:
        from .intentview import intent_box
        box = intent_box(intent, decisions)
        if box is not None:
            proposed = "As the agent proposed it: " + headline[:1].lower() + headline[1:] + "."
            headline = box.headline
    when = generated_at or _dt.datetime.now().strftime("%d %B %Y, %H:%M")
    doc_name = str(_get(current, "doc_name") or _get(baseline, "doc_name") or "model").replace("\\", "/")
    doc_name = doc_name.rsplit("/", 1)[-1]          # never leak a local folder into a shareable page
    pending = sum(1 for c in changes if _get(c, "change_id") not in decisions)
    preset_id = _get(intent, "preset_id", "")

    # ---- plates
    plates = ('<section class="plates">%s%s</section>' % (
        plate(["plan-before"], "Before the agent", "the approved scheme at the checkpoint"),
        plate(["plan-after", "redline", "redline-labels"], "After the agent, redlined",
              "numbers = the agent's changes (grey, struck = you rejected it), circles = design rules broken, "
              "red hatch = parcels broken")))
    legend = _legend(mb, ma)

    # ---- stage chain
    stage_html = ['<ol class="stages">']
    for row in _get(intent, "stages") or []:
        st = row.get("status", "unchanged")
        cls = {"needs attention": "bad", "to re-check": "warn", "changed": "chg"}.get(st, "")
        bits = []
        if row.get("changed"):
            bits.append("%d changed" % row["changed"])
        if row.get("new_failures"):
            bits.append("%d new rule failure%s" % (row["new_failures"], "s" if row["new_failures"] != 1 else ""))
        if row.get("invalid"):
            bits.append("%d broken" % row["invalid"])
        if row.get("recheck"):
            bits.append("%d to re-check" % row["recheck"])
        stage_html.append('<li class="%s"><span class="sn">%s</span><span class="ss">%s</span>%s</li>' % (
            cls, esc(row.get("name", row.get("id"))), esc(st.capitalize()),
            "".join('<span class="sb">%s</span>' % esc(b) for b in bits)))
    stage_html.append("</ol>")

    # ---- change cards
    cards = []
    notes = _get(intent, "notes") or {}
    for ch in ordered:
        cid = _get(ch, "change_id")
        n = notes.get(cid)
        eb = mb.by_obj.get(_get(ch, "before_id") or "")
        ea = ma.by_obj.get(_get(ch, "after_id") or "")
        pts = (eb.pts if eb else []) + (ea.pts if ea else [])
        state = vm.decision_state(decisions, cid)
        crop = ""
        if pts:
            # zoom on the trouble: the first rule break, else the element; never wider than ~380 m
            hints = [b.get("hint") for b in (_get(n, "breaks") or [] if n else []) if b.get("hint")]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if (max(xs) - min(xs)) > 380 or (max(ys) - min(ys)) > 380:
                c = hints[0] if hints else ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
                pts = [(c[0] - 150, c[1] - 100), (c[0] + 150, c[1] + 100)]
            bx = _bounds(pts, 45.0, 220.0, 1.45)
            v = fr.view(*bx)
            crop = ('<div class="crops"><svg viewBox="%s" aria-label="before"><use href="#plan-before"/></svg>'
                    '<svg viewBox="%s" aria-label="after"><use href="#plan-after"/><use href="#redline"/></svg></div>'
                    % (v, v))
        sentences = list(_get(n, "sentences") or []) if n else []
        breaks = list(_get(n, "breaks") or []) if n else []
        lines = "".join("<li>%s</li>" % esc(s) for s in sentences) or "<li>%s</li>" % esc(_get(ch, "summary") or "")
        brk = "".join('<li class="%s"><b>%s</b> %s</li>' % ("err" if b.get("severity") == "error" else "warn",
                                                             esc(b.get("rule_id", "")), esc(b.get("message", "")))
                      for b in breaks)
        down = _get(n, "downstream_text") if n else ""
        stage = vm.STAGE_NAMES.get(_get(n, "stage") or "", "") if n else ""
        verdict = {"accepted": "Accepted", "rejected": "Rejected", "pending": "Not decided yet"}[state]
        cards.append(
            '<article class="change %s"><header><span class="num">%d</span><div><h3>%s</h3><p>%s%s</p></div>'
            '<span class="verdict %s">%s</span></header>%s<ul class="means">%s</ul>%s%s</article>' % (
                "has-err" if any(b.get("severity") == "error" for b in breaks) else "",
                numbers.get(cid, 0), esc(_get(n, "title") if n else (_get(ch, "summary") or cid)),
                esc(stage + " stage, " if stage else ""), esc(_step_label(review, _get(ch, "step_id"))),
                state, verdict, crop, lines,
                ('<ul class="breaks">%s</ul>' % brk) if brk else '<p class="ok">Breaks no design rule.</p>',
                ('<p class="down">Downstream: %s</p>' % esc(down)) if down else ""))

    # ---- rules table
    rule_rows = []
    order = {"newly_failing": 0, "worse": 1, "still_failing": 2, "fixed": 3, "better": 4, "unchanged": 5}
    status_txt = {"newly_failing": "Newly failing", "worse": "Worse", "still_failing": "Still failing",
                  "fixed": "Fixed", "better": "Better", "unchanged": "Passing"}
    for d in sorted(_get(intent, "rule_deltas") or [], key=lambda d: (order.get(_get(d, "kind"), 9),
                                                                         _get(d, "rule_id"))):
        a = _get(d, "after")
        b = _get(d, "before")
        kind = _get(d, "kind")
        if kind == "unchanged" and a is not None and _get(a, "status") == "n/a":
            label, cls = "Not applicable", "na"
        else:
            label, cls = status_txt.get(kind, kind), kind
        rule_rows.append('<tr class="%s"><td class="rid">%s</td><td>%s<small>%s</small></td><td>%s</td><td>%s</td>'
                         '<td>%s</td><td>%s</td><td><span class="st %s">%s</span></td></tr>' % (
                             cls, esc(_get(d, "rule_id")), esc(_get(d, "title")),
                             esc(_get(a, "source", "") if a else ""),
                             esc(vm.STAGE_NAMES.get(str(_get(d, "stage") or ""), str(_get(d, "stage") or ""))),
                             esc(_get(a, "threshold_text", "") if a else ""),
                             esc(_get(b, "value_text", "") if b else ""), esc(_get(a, "value_text", "") if a else ""),
                             cls, label))

    # ---- metrics
    mbv = _get(intent, "metrics_before") or {}
    mav = _get(intent, "metrics_after") or {}
    met_rows = []
    for k in METRIC_LABELS:
        if k not in mbv and k not in mav:
            continue
        bv, av = mbv.get(k, 0.0), mav.get(k, 0.0)
        changed = abs(av - bv) > 1e-9 * max(1.0, abs(bv))
        met_rows.append('<tr class="%s"><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            "chg" if changed else "", esc(METRIC_LABELS[k][0]), esc(fmt_metric(k, bv)), esc(fmt_metric(k, av))))

    # ---- impacts, ledger, feedback
    imp = "".join("<li>%s</li>" % esc(x) for x in (_get(intent, "impact_lines") or []))
    log_rows = []
    for dct in (ledger or {}).get("decisions", [])[-30:]:
        log_rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            esc(dct.get("at", "").replace("T", " ")), esc(dct.get("uid") or dct.get("change_id", "")),
            esc(dct.get("decision", "").capitalize()), esc(dct.get("rationale") or "; ".join(dct.get("meaning") or []))))
    for apr in (ledger or {}).get("approvals", [])[-10:]:
        log_rows.append("<tr><td>%s</td><td>%s</td><td>Stage approved</td><td>%s</td></tr>" % (
            esc(apr.get("at", "").replace("T", " ")), esc(apr.get("stage", "")),
            esc(apr.get("note") or ("%d open failures on record" % len(apr.get("open_failures") or [])))))
    ledger_html = ""
    if log_rows:
        ledger_html = ('<section class="block"><h2>Decision log</h2><table class="t"><thead><tr><th>When</th>'
                       '<th>Element</th><th>Decision</th><th>Why</th></tr></thead><tbody>%s</tbody></table></section>'
                       % "".join(log_rows))
    fb_html = ""
    if feedback:
        fb_html = ('<section class="block"><h2>Feedback sent back to the agent</h2><pre class="fb">%s</pre>'
                   '</section>' % esc(feedback))
    link = ('<a href="%s">Open the 3D change review</a>' % esc(review_report)) if review_report else ""
    rounds_html = _rounds(ledger)
    passing = _is_passing(headline)

    page = _PAGE
    rep = {
        "__TITLE__": esc(title or "Process book"),
        "__DEFS__": defs,
        "__DOC__": esc(doc_name),
        "__PRESET__": esc(preset_id),
        "__WHEN__": esc(when),
        "__COUNT__": str(len(changes)),
        "__PENDING__": ("none decided yet" if pending == len(changes) else "%d not decided" % pending) if pending
        else "all decided",
        "__HEADLINE__": esc(headline),
        "__HCLS__": "pass" if passing else "",
        "__ROUNDS__": rounds_html,
        "__PROPOSED__": ('<p class="was">%s</p>' % esc(proposed)) if proposed else "",
        "__PLATES__": plates + legend,
        "__STAGES__": "".join(stage_html),
        "__CARDS__": "".join(cards),
        "__RULES__": "".join(rule_rows),
        "__METRICS__": "".join(met_rows),
        "__IMPACTS__": ('<ul class="imp">%s</ul>' % imp) if imp else "<p>No downstream elements affected.</p>",
        "__LEDGER__": ledger_html,
        "__FEEDBACK__": fb_html,
        "__LINK__": link,
    }
    for k, v in rep.items():
        page = page.replace(k, v)
    return page


ROUND_METRICS = ("gfa_m2", "residential_gfa_m2", "dwellings", "gross_far", "max_height_m")


def _is_passing(headline: str) -> bool:
    h = (headline or "").lower()
    return ("no design rule broken" in h) or (h.startswith("all ") and h.endswith("pass"))


def _rounds(ledger: Optional[Dict[str, Any]]) -> str:
    """Each Redline run on record (ledger 'reviews'): result, rules failing, headline numbers.

    Shows how a design got to its final state when the agent revised its own edit after feedback; one run
    is no history, so it renders nothing then."""
    runs = [r for r in (ledger or {}).get("reviews", []) if isinstance(r, dict)]
    if len(runs) < 2:
        return ""
    keys = [k for k in ROUND_METRICS if any(k in (r.get("metrics") or {}) for r in runs)]
    head = "".join("<th>%s</th>" % esc(METRIC_LABELS[k][0]) for k in keys if k in METRIC_LABELS)
    rows = []
    for i, r in enumerate(runs[-12:], 1):
        failing = r.get("failing") or []
        ok = not failing
        cells = "".join("<td>%s</td>" % esc(fmt_metric(k, float((r.get("metrics") or {}).get(k, 0.0))))
                        for k in keys if k in METRIC_LABELS)
        rows.append('<tr class="%s"><td class="rid">%d</td><td>%s</td><td>%s</td><td>%s</td>%s</tr>' % (
            "" if ok else "bad", i, esc(str(r.get("at", "")).replace("T", " ")[:16]),
            '<span class="st %s">%s</span>' % ("fixed" if ok else "still_failing", esc(r.get("headline", ""))),
            esc(", ".join(failing) if failing else "none"), cells))
    return ('<section class="block"><h2>Review rounds</h2><table class="t rounds"><thead><tr><th>Run</th>'
            '<th>When</th><th>Result</th><th>Rules failing</th>%s</tr></thead><tbody>%s</tbody></table>'
            '<p class="down">Every Redline run is kept in the decision log. Between runs the agent got the '
            'feedback below and revised its own edit.</p></section>' % (head, "".join(rows)))


def _step_label(review: Any, step_id: Optional[str]) -> str:
    for s in _get(review, "steps") or []:
        if _get(s, "step_id") == step_id:
            return "agent step \u201c%s\u201d" % vm.pretty_step_label(_get(s, "label"))
    return "agent edit"


def _legend(mb: Optional[UrbanModel] = None, ma: Optional[UrbanModel] = None) -> str:
    items = []
    uses: List[str] = []
    for m in (mb, ma):
        for p in (m.parcels() if m is not None else []):
            if p.landuse and p.landuse not in uses:
                uses.append(p.landuse)
    order = list(LANDUSE_LABEL)
    for k in sorted(uses, key=lambda u: order.index(u) if u in order else 99) or \
            ["residential", "mixed_use", "office", "light_industrial", "industrial"]:
        items.append('<li><i style="background:%s"></i>%s</li>' % (LANDUSE_FILL.get(k, LANDUSE_FILL[""]),
                                                                  esc(LANDUSE_LABEL.get(k, k.replace("_", " ")))))
    items.append('<li><i style="background:#B5D69A"></i>Public open space</li>')
    flood = (mb.of("flood_zone") if mb is not None else [])
    if flood or mb is None:
        fname = flood[0].name if flood and flood[0].name else "100-year flood zone"
        fname = fname.split("(")[0].strip() or fname
        items.append('<li><i class="flood"></i>%s</li>' % esc(fname))
    if mb is not None and mb.of("transit_station"):
        items.append('<li><i style="background:#2F5FA8"></i>Transit station</li>')
    items.append('<li><i style="background:%s;opacity:.75"></i>Buildings (darker = taller)</li>' % INK)
    items.append('<li><i class="ln" style="border-color:%s"></i>Changed by the agent</li>' % ORANGE)
    items.append('<li><i class="ln" style="border-color:%s"></i>Added by the agent</li>' % GREEN)
    items.append('<li><i class="circ"></i>Design rule broken</li>')
    items.append('<li><i class="broken"></i>Parcel broken downstream</li>')
    items.append('<li><i class="ln dash" style="border-color:%s"></i>To re-check downstream</li>' % AMBER)
    return '<ul class="legend">%s</ul>' % "".join(items)


_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Redline for Rhino">
<title>__TITLE__</title>
<style>
:root{--paper:#FBFBF9;--sheet:#ECEEEA;--ink:#1F2326;--ink2:#555C61;--ink3:#8E959A;--rule:#D6DAD6;--red:#D3263A;
  --amber:#C98A00;--green:#1E8F57;
  --cond:"Avenir Next Condensed","Roboto Condensed","Arial Narrow","Helvetica Neue",sans-serif;
  --sans:"Avenir Next","Segoe UI","Helvetica Neue",Arial,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--sheet);color:var(--ink);font:14px/1.5 var(--sans);font-feature-settings:"tnum" 1;
  -webkit-font-smoothing:antialiased}
.sheet{max-width:1320px;margin:24px auto;background:var(--paper);border:1px solid #B9BFBB;padding:36px 40px 48px}
header.top{display:grid;grid-template-columns:1fr auto;gap:24px;align-items:end;border-bottom:2px solid var(--ink);
  padding-bottom:18px}
header.top h1{font:600 44px/1.02 var(--cond);letter-spacing:-.01em;margin:0;max-width:16ch}
header.top .head{font-size:17px;margin:10px 0 0;max-width:60ch;color:var(--red)}
header.top .head.pass{color:var(--green)}
.tb{display:grid;grid-template-columns:auto auto;border:1px solid var(--ink);font-size:12px;min-width:330px}
.tb div{padding:5px 10px 6px;border-bottom:1px solid var(--rule)}
.tb div:nth-child(odd){border-right:1px solid var(--rule)}
.tb div:nth-last-child(-n+2){border-bottom:0}
.tb label{display:block;color:var(--ink3);font-size:10.5px}
.tb span{font-weight:500}
.plates{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:26px}
.plate{margin:0}
.plate svg{display:block;width:100%;height:auto;background:#FFFFFF;border:1px solid var(--rule)}
.plate figcaption{font-size:12.5px;color:var(--ink2);margin-top:6px}
.plate figcaption b{font:600 16px var(--cond);color:var(--ink);margin-right:8px}
.tag circle{fill:var(--ink)}
.tag text{fill:#fff;font:700 19px var(--sans);text-anchor:middle}
.tag.rej circle{fill:#fff;stroke:#8E959A;stroke-width:2px}.tag.rej text{fill:#8E959A}
.tag.rej line{stroke:#8E959A;stroke-width:2.5px}
header.top .was{font-size:13px;color:var(--ink2);margin:4px 0 0}
text.rule{font:700 24px var(--cond);paint-order:stroke;stroke:#fff;stroke-width:5px}
.legend{list-style:none;margin:12px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12px;color:var(--ink2)}
.legend i{display:inline-block;width:14px;height:10px;margin-right:6px;vertical-align:-1px;border:1px solid rgba(0,0,0,.08)}
.legend i.flood{background:repeating-linear-gradient(45deg,#E3EEF8 0 3px,#9EC0E3 3px 4.5px)}
.legend i.broken{background:repeating-linear-gradient(-45deg,#F7E1E4 0 3px,#D3263A 3px 4.5px);border-color:var(--red)}
.legend i.ln{height:0;border:0;border-top:2.6px solid;width:16px;vertical-align:3px}
.legend i.ln.dash{border-top-style:dashed;border-top-width:1.6px}
.legend i.circ{width:12px;height:12px;border-radius:50%;border:2px solid var(--red);background:none}
h2{font:600 24px/1.15 var(--cond);margin:0 0 14px}
.block{margin-top:40px}
.stages{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(9,1fr);border:1px solid var(--ink)}
.stages li{padding:10px 10px 12px;border-right:1px solid var(--rule);min-height:96px;position:relative}
.stages li:last-child{border-right:0}
.stages li::before{content:"";position:absolute;left:0;right:0;top:0;height:5px;background:var(--rule)}
.stages li.chg::before{background:#E07B14}.stages li.warn::before{background:var(--amber)}
.stages li.bad::before{background:var(--red)}
.stages .sn{display:block;font:600 14px/1.2 var(--cond);margin-top:4px}
.stages .ss{display:block;font-size:11.5px;color:var(--ink3);margin-bottom:4px}
.stages .bad .ss{color:var(--red)}.stages .warn .ss{color:var(--amber)}
.stages .sb{display:block;font-size:11.5px;color:var(--ink2)}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:0;border-top:1px solid var(--ink)}
.change{padding:16px 18px 18px 0;border-bottom:1px solid var(--rule)}
.cards .change:nth-child(odd){padding-right:22px;border-right:1px solid var(--rule)}
.cards .change:nth-child(even){padding-left:22px}
.change header{display:grid;grid-template-columns:auto 1fr auto;gap:12px;align-items:start}
.change .num{display:grid;place-items:center;width:26px;height:26px;border-radius:50%;background:var(--ink);color:#fff;
  font-weight:700;font-size:13px}
.change h3{margin:1px 0 0;font:600 17px/1.2 var(--cond)}
.change header p{margin:2px 0 0;font-size:12px;color:var(--ink3)}
.verdict{font-size:11.5px;padding:2px 8px;border:1px solid var(--rule);white-space:nowrap}
.verdict.accepted{background:var(--ink);color:#fff;border-color:var(--ink)}
.verdict.rejected{text-decoration:line-through;color:var(--ink3)}
.crops{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:12px 0 8px}
.crops svg{width:100%;height:auto;background:#fff;border:1px solid var(--rule);display:block}
ul.means,ul.breaks,ul.imp{margin:6px 0 0;padding-left:18px}
ul.means li{font-size:13.5px}
ul.breaks{list-style:none;padding:0}
ul.breaks li{font-size:13px;padding:3px 0 3px 10px;border-left:3px solid var(--amber);margin-top:4px}
ul.breaks li.err{border-left-color:var(--red)}
ul.breaks b{font:700 12.5px var(--cond);margin-right:6px}
ul.breaks li.err b{color:var(--red)} ul.breaks li.warn b{color:var(--amber)}
.ok{color:var(--green);font-size:13px;margin:6px 0 0}
.down{font-size:12.5px;color:var(--ink2);margin:8px 0 0}
table.t{width:100%;border-collapse:collapse;font-size:13px}
.t th{text-align:left;font:600 13px var(--cond);color:var(--ink2);border-bottom:1.5px solid var(--ink);padding:6px 10px 6px 0}
.t td{border-bottom:1px solid var(--rule);padding:7px 10px 7px 0;vertical-align:top}
.t td small{display:block;color:var(--ink3);font-size:11.5px}
.t .rid{font:700 13px var(--cond);width:46px}
.st{font-size:11.5px;padding:1px 7px;border:1px solid var(--rule);white-space:nowrap}
.st.newly_failing,.st.worse{background:var(--red);border-color:var(--red);color:#fff}
.st.still_failing{border-color:var(--red);color:var(--red)}
.st.fixed,.st.better{border-color:var(--green);color:var(--green)}
.st.unchanged,.st.na{color:var(--ink3)}
tr.unchanged td,tr.na td{color:var(--ink2)}
.two{display:grid;grid-template-columns:1.1fr .9fr;gap:40px}
.metrics td:nth-child(n+2){text-align:right;white-space:nowrap}
.metrics th:nth-child(n+2){text-align:right}
.metrics tr.chg td{font-weight:600}
pre.fb{white-space:pre-wrap;font:12.5px/1.5 "SF Mono",Menlo,Consolas,monospace;background:#F2F3F0;border:1px solid var(--rule);
  padding:14px 16px;margin:0;max-height:420px;overflow:auto}
footer.f{margin-top:36px;border-top:1px solid var(--rule);padding-top:10px;font-size:12px;color:var(--ink3);
  display:flex;justify-content:space-between;gap:16px}
footer.f a{color:var(--ink)}
@media (max-width:900px){.sheet{padding:20px;margin:0}.plates,.two{grid-template-columns:1fr}
  header.top{grid-template-columns:1fr}.stages{grid-template-columns:repeat(3,1fr)}
  .cards .change:nth-child(n){padding:16px 0;border-right:0}}
@media print{body{background:#fff}.sheet{border:0;margin:0;max-width:none}}
</style></head><body>
__DEFS__
<div class="sheet">
<header class="top">
  <div><h1>What the agent did to the design</h1><p class="head __HCLS__">__HEADLINE__</p>__PROPOSED__</div>
  <div class="tb">
    <div><label>Model</label><span>__DOC__</span></div><div><label>Preset</label><span>__PRESET__</span></div>
    <div><label>Agent changes</label><span>__COUNT__, __PENDING__</span></div><div><label>Printed</label><span>__WHEN__</span></div>
  </div>
</header>
__PLATES__
__ROUNDS__
<section class="block"><h2>Stage by stage</h2>__STAGES__</section>
<section class="block"><h2>Each change, and what it breaks</h2><div class="cards">__CARDS__</div></section>
<section class="block"><h2>Design rules</h2>
<table class="t"><thead><tr><th>Rule</th><th>What it protects</th><th>Stage</th><th>Target</th><th>Before</th><th>After</th><th>Status</th></tr></thead>
<tbody>__RULES__</tbody></table></section>
<section class="block two"><div><h2>District numbers</h2><table class="t metrics"><thead><tr><th>Measure</th><th>Before</th><th>After</th></tr></thead><tbody>__METRICS__</tbody></table>
<p class="down">Homes, residents and jobs are indicative: floor area divided by the preset's assumptions.</p></div>
<div><h2>Downstream</h2>__IMPACTS__</div></section>
__LEDGER__
__FEEDBACK__
<footer class="f"><span>Redline for Rhino, design-intent layer. Thresholds come from the preset and the firm profile; every one can be overridden with a logged reason.</span><span>__LINK__</span></footer>
</div></body></html>
"""
