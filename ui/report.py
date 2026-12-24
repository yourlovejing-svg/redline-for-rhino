"""Self-contained HTML review report (pure Python, standard library only).

``export_html(review, baseline, current, path, title=None)`` writes ONE html file: all review data inlined as
JSON, three.js loaded from cdn.jsdelivr.net through an import map (or inlined with ``inline_three=True`` for
offline use / tests). The page shows the model as a white axonometric massing model with the diff colours
(added green, removed red ghost, modified orange + faint red ghost of the old shape), a Before / After /
Changes toggle, a step-by-step replay of the agent session, the change list grouped by step (click to fly to
the object), counts and decision status, and a drawing-sheet title block.

Python 3.9 compatible.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html
import json
import os
import re
from typing import Any, Dict, List, Optional

from . import viewmodel as vm

THREE_VERSION = "0.170.0"
THREE_CDN = "https://cdn.jsdelivr.net/npm/three@%s/build/three.module.min.js" % THREE_VERSION

_get = vm._get  # attribute-or-key access


# ------------------------------------------------------------------------------------------------ data

def _mesh_key(record: Any) -> Optional[str]:
    prev = _get(record, "preview")
    if not prev or not _get(prev, "v") or not _get(prev, "f"):
        return None
    gh = _get(record, "geom_hash")
    if gh:
        return "g" + str(gh)[:16]
    raw = json.dumps([_get(prev, "v"), _get(prev, "f")])
    return "h" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _round_list(vals: List[float], origin: List[float]) -> List[float]:
    out = []
    for i, x in enumerate(vals):
        r = round(float(x) - origin[i % 3], 3)
        out.append(int(r) if r == int(r) else r)
    return out


def _scene_bbox(records: List[Any]) -> Optional[List[List[float]]]:
    return vm.bbox_union(*[_get(r, "bbox") for r in records])


def build_report_data(review: Any, baseline: Any, current: Any, decisions: Optional[Dict[str, Any]] = None,
                      title: Optional[str] = None, generated_at: Optional[str] = None) -> Dict[str, Any]:
    """Everything the page needs, JSON-serialisable. Coordinates are shifted by ``origin`` (scene centre on
    XY, min Z) so georeferenced models keep float precision in WebGL."""
    if decisions is None:
        decisions = {}
    before_objs = vm._objects(baseline)
    after_objs = vm._objects(current)
    view = vm.build_view(review, decisions, baseline=baseline, current=current)

    all_recs = list(before_objs.values()) + list(after_objs.values())
    sb = _scene_bbox(all_recs) or [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]
    origin = [round((sb[0][0] + sb[1][0]) / 2.0, 3), round((sb[0][1] + sb[1][1]) / 2.0, 3), round(sb[0][2], 3)]

    meshes: Dict[str, Dict[str, Any]] = {}

    def obj_entry(rec: Any) -> Dict[str, Any]:
        key = _mesh_key(rec)
        if key and key not in meshes:
            prev = _get(rec, "preview")
            v, f = vm.preview_arrays(prev)
            meshes[key] = {"v": _round_list(v, origin), "f": f}
        bb = _get(rec, "bbox")
        sbb = None
        if bb:
            sbb = [[round(bb[0][i] - origin[i], 3) for i in range(3)], [round(bb[1][i] - origin[i], 3) for i in range(3)]]
        return {"id": _get(rec, "id"), "name": vm.object_label(rec), "layer": _get(rec, "layer") or "",
                "kind": _get(rec, "kind") or "", "mesh": key, "bbox": sbb}

    changed_before, changed_after = set(), set()
    for ch in _get(review, "changes") or []:
        if _get(ch, "before_id"):
            changed_before.add(_get(ch, "before_id"))
        if _get(ch, "after_id"):
            changed_after.add(_get(ch, "after_id"))

    before_out = {}
    after_out = {}
    context = []
    for oid, rec in sorted(after_objs.items()):
        if oid in changed_after:
            after_out[oid] = obj_entry(rec)
        elif oid not in changed_before:
            context.append(obj_entry(rec))
    for oid, rec in sorted(before_objs.items()):
        if oid in changed_before:
            before_out[oid] = obj_entry(rec)

    def shift_bb(bb: Any) -> Any:
        if not bb:
            return None
        return [[round(bb[0][i] - origin[i], 3) for i in range(3)], [round(bb[1][i] - origin[i], 3) for i in range(3)]]

    groups = []
    changes = []
    for gi, g in enumerate(view.groups):
        ids = []
        for r in g.rows:
            ids.append(r.change_id)
            changes.append({
                "id": r.change_id, "type": r.type, "typeLabel": r.type_label, "title": r.title,
                "object": r.object_label, "layer": (r.layer or "").replace("::", " / "),
                "aspects": [vm.ASPECT_LABELS.get(a, a) for a in (r.aspects or [])],
                "state": r.state, "stateLabel": r.state_label, "before": r.before_id, "after": r.after_id,
                "step": gi, "bbox": shift_bb(r.bbox), "translation": r.translation,
            })
        groups.append({"id": g.step_id, "n": g.index if g.step_id != vm.NO_STEP_ID else None,
                       "label": g.label, "raw": g.raw_label, "time": g.time, "duration": g.duration,
                       "total": g.total, "pending": g.pending, "changes": ids})

    c = view.counts
    # never leak local paths (C:\\Users\\<name>\\... or /Users/<name>/...) into a report meant to be shared
    doc_name = re.split(r"[\\/]", str(_get(current, "doc_name") or _get(baseline, "doc_name") or ""))[-1] or "Untitled"
    doc_title = doc_name[:-4] if doc_name.lower().endswith(".3dm") else doc_name
    gen = generated_at or _dt.datetime.now().replace(microsecond=0).isoformat()
    date_src = _get(current, "taken_at") or gen
    return {
        "version": 1,
        "title": title or ("Redline \u2014 %s \u2014 %s" % (doc_title, vm.format_date(date_src) or date_src)),
        "doc": doc_title, "docFile": doc_name, "headline": title or doc_title,
        "date": vm.format_date(date_src), "time": vm.format_clock(date_src),
        "baselineTime": vm.format_clock(_get(baseline, "taken_at")),
        "generatedAt": gen,
        "units": _get(current, "units") or _get(baseline, "units") or "",
        "origin": origin,
        "counts": c.to_dict(),
        "unchanged": _get(review, "unchanged"),
        "palette": {k: vm.hex_color(v) for k, v in vm.PALETTE.items()},
        "groups": groups, "changes": changes,
        "before": before_out, "after": after_out, "context": context, "meshes": meshes,
    }


# ------------------------------------------------------------------------------------------------ html

def _find_three(three_path: Optional[str]) -> str:
    cands = []
    if three_path:
        cands.append(three_path)
    env = os.environ.get("AGENT_REVIEW_THREE_JS")
    if env:
        cands.append(env)
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (here, os.path.dirname(here), os.getcwd(), "/tmp/threejs"):
        cands.append(os.path.join(base, "node_modules", "three", "build", "three.module.min.js"))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    raise FileNotFoundError("three.module.min.js not found (npm install three, or pass three_path=...)")


def _json_for_script(obj: Any) -> str:
    s = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return s.replace("</", "<\\/").replace("<!--", "<\\!--").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_html(data: Dict[str, Any], inline_three: bool = False, three_path: Optional[str] = None) -> str:
    if inline_three:
        with open(_find_three(three_path), "r", encoding="utf-8") as fh:
            src = fh.read()
        if "</script" in src.lower():
            src = src.replace("</script", "<\\/script").replace("</SCRIPT", "<\\/SCRIPT")
        three_block = '<script type="text/plain" id="three-src">%s</script>' % src
    else:
        three_block = '<script type="importmap">{"imports":{"three":"%s"}}</script>' % THREE_CDN
    out = _TEMPLATE
    out = out.replace("__TITLE__", html.escape(data["title"]))
    out = out.replace("__THREE__", three_block)
    out = out.replace("__DATA__", _json_for_script(data))
    return out


def process_book_path(path: str) -> str:
    root, ext = os.path.splitext(path)
    return root + "-process-book" + (ext or ".html")


def export_html(review: Any, baseline: Any, current: Any, path: str, title: Optional[str] = None,
                decisions: Optional[Dict[str, Any]] = None, inline_three: bool = False,
                three_path: Optional[str] = None, generated_at: Optional[str] = None,
                intent: Any = None, ledger: Optional[Dict[str, Any]] = None,
                feedback: Optional[str] = None) -> str:
    """Write the report and return its path.

    decisions: change_id -> "accept"|"reject" (shown as Accepted / Reverted; omitted = all pending).
    inline_three: embed three.js (from node_modules or three_path) so the file works offline.
    intent: an urban.IntentReview — also writes "<name>-process-book.html" (2D plans, rules, stages) next to it.
    """
    data = build_report_data(review, baseline, current, decisions=decisions, title=title, generated_at=generated_at)
    if intent is not None and (_get(intent, "elements_before") or _get(intent, "elements_after")):
        from .processbook import write_process_book
        book = process_book_path(path)
        write_process_book(review, baseline, current, intent, book, decisions=decisions, ledger=ledger,
                           title=(title or "Redline") + " \u2014 process book", generated_at=generated_at,
                           review_report=os.path.basename(path), feedback=feedback)
        data["process_book"] = os.path.basename(book)
        data["headline_intent"] = intent.headline() if hasattr(intent, "headline") else _get(intent, "headline", "")
    doc = render_html(data, inline_three=inline_three, three_path=three_path)
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return path


# The page. Tokens: __TITLE__, __THREE__, __DATA__ (plain str.replace; no % formatting).
_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Redline for Rhino">
<title>__TITLE__</title>
<style>
:root{
  --sheet:#EEF0EE; --sheet-2:#E6E9E7; --paper:#FFFFFF; --ink:#1E2124; --ink-2:#5B6168; --ink-3:#8D939A;
  --rule:#DADDDB; --rule-strong:#B9BEBC;
  --add:#22A060; --rem:#DC4444; --mod:#E88C1C;
  --add-wash:#E6F4EC; --rem-wash:#FBEAEA; --mod-wash:#FCF0DF;
  --sel:#1E2124;
  --sans:"Helvetica Neue",Helvetica,"Inter",Arial,sans-serif;
  --side:392px;
}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--sheet);color:var(--ink);font-family:var(--sans);
  font-size:13px;line-height:1.45;-webkit-font-smoothing:antialiased;font-feature-settings:"tnum" 1}
button{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.app{display:grid;grid-template-columns:1fr var(--side);height:100vh;min-height:520px}
/* ---------------------------------------------------------------- stage */
.stage{position:relative;overflow:hidden;background:
  radial-gradient(120% 90% at 40% 35%, #F6F7F6 0%, var(--sheet) 60%, var(--sheet-2) 100%)}
#gl{position:absolute;inset:0;display:block;width:100%;height:100%;cursor:grab;touch-action:none}
#gl.dragging{cursor:grabbing}
.sheet-frame{position:absolute;inset:14px;border:1px solid var(--rule-strong);pointer-events:none}
.doc{position:absolute;left:34px;top:30px;pointer-events:none;max-width:52%}
.doc h1{margin:0;font-size:26px;line-height:1.1;font-weight:500;letter-spacing:-.01em}
.doc p{margin:6px 0 0;color:var(--ink-2);font-size:13px}
.doc p span+span::before{content:"";display:inline-block;width:3px;height:3px;border-radius:2px;background:var(--ink-3);
  margin:0 8px 2px}
.modes{position:absolute;top:30px;right:34px;display:flex;background:var(--paper);border:1px solid var(--rule-strong);
  border-radius:3px;padding:2px}
.modes button{border:0;background:none;padding:6px 14px;border-radius:2px;cursor:pointer;color:var(--ink-2);font-size:12.5px}
.modes button[aria-pressed="true"]{background:var(--ink);color:#fff}
.modes button:not([aria-pressed="true"]):hover{color:var(--ink)}
.tools{position:absolute;right:34px;top:72px;display:flex;flex-direction:column;gap:6px}
.tools button{width:32px;height:32px;border:1px solid var(--rule-strong);background:var(--paper);border-radius:3px;cursor:pointer;
  display:grid;place-items:center;color:var(--ink-2);font-size:11px}
.tools button:hover{color:var(--ink);border-color:var(--ink-3)}
.tools button[aria-pressed="true"]{color:var(--ink);border-color:var(--ink)}
/* replay */
.replay{position:absolute;left:34px;bottom:30px;display:flex;align-items:center;gap:14px;background:var(--paper);
  border:1px solid var(--rule-strong);border-radius:3px;padding:10px 16px 10px 10px;max-width:calc(100% - 420px)}
.play{width:30px;height:30px;border-radius:50%;border:1px solid var(--ink);background:var(--paper);cursor:pointer;
  display:grid;place-items:center;flex:none}
.play:hover{background:var(--ink);color:#fff}
.play svg{display:block}
.track{position:relative;display:flex;align-items:center;gap:0;min-width:0}
.track .seg{height:1px;width:28px;background:var(--rule-strong)}
.track .seg.on{background:var(--ink)}
.tick{position:relative;border:0;background:none;padding:6px 2px;cursor:pointer;display:grid;place-items:center}
.tick svg{display:block}
.tick .tri{fill:var(--paper);stroke:var(--ink-3)}
.tick.on .tri{fill:var(--ink);stroke:var(--ink)}
.tick .num{font-size:8px;font-weight:600;fill:var(--ink-3)}
.tick.on .num{fill:#fff}
.tick.base .dot{fill:var(--paper);stroke:var(--ink-3)}
.tick.base.on .dot{fill:var(--ink);stroke:var(--ink)}
.replay .cap{font-size:12px;color:var(--ink-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:120px}
.replay .cap b{color:var(--ink);font-weight:500;margin-right:8px}
.replay .cap em{font-style:normal;color:var(--ink-3);margin-left:8px}
/* title block — the signature element */
.titleblock{position:absolute;right:34px;bottom:30px;background:var(--paper);border:1px solid var(--ink);
  display:grid;grid-template-columns:auto auto;font-size:11px;min-width:300px}
.titleblock>div{padding:6px 10px 7px;border-top:1px solid var(--rule-strong);min-width:0}
.titleblock>div:nth-child(odd){border-right:1px solid var(--rule-strong)}
.titleblock .wide{grid-column:1 / -1;border-right:0 !important}
.titleblock>div:first-child{border-top:0}
.titleblock label{display:block;color:var(--ink-3);font-size:9.5px;letter-spacing:.02em}
.titleblock .v{display:block;color:var(--ink);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.titleblock .big{font-size:15px;font-weight:500}
.keys{display:flex;gap:12px;align-items:center}
.key{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.sw{width:10px;height:10px;border-radius:1px;display:inline-block;border:1.5px solid}
.sw.add{background:var(--add-wash);border-color:var(--add)}
.sw.rem{background:var(--rem-wash);border-color:var(--rem);border-style:dashed}
.sw.mod{background:var(--mod-wash);border-color:var(--mod)}
/* callout + tooltip */
.callout{position:absolute;transform:translate(-50%,calc(-100% - 26px));background:var(--ink);color:#fff;padding:6px 10px;
  border-radius:3px;font-size:12px;white-space:nowrap;pointer-events:none;opacity:0;transition:opacity .15s}
.callout::after{content:"";position:absolute;left:50%;bottom:-5px;margin-left:-5px;border:5px solid transparent;
  border-bottom:0;border-top-color:var(--ink)}
.callout.show{opacity:1}
.callout small{display:block;color:#B8BEC4;font-size:10.5px}
.tip{position:absolute;pointer-events:none;background:var(--paper);border:1px solid var(--rule-strong);border-radius:3px;
  padding:6px 9px;font-size:11.5px;color:var(--ink);white-space:nowrap;opacity:0;transform:translate(12px,12px)}
.tip.show{opacity:1}
.tip small{display:block;color:var(--ink-2)}
.notice{position:absolute;inset:0;display:none;place-items:center;color:var(--ink-2);font-size:13px;text-align:center;padding:40px}
.notice.show{display:grid}
/* ---------------------------------------------------------------- side */
.side{background:var(--paper);border-left:1px solid var(--rule-strong);display:flex;flex-direction:column;min-height:0}
.side header{padding:26px 24px 16px;border-bottom:1px solid var(--rule)}
.side h2{margin:0;font-size:15px;font-weight:500}
.summary{display:flex;align-items:baseline;justify-content:space-between;margin-top:14px}
.summary .n{font-size:40px;line-height:1;font-weight:300;letter-spacing:-.02em}
.summary .n small{font-size:13px;color:var(--ink-2);font-weight:400;letter-spacing:0;margin-left:6px}
.summary .status{font-size:12px;color:var(--ink-2);text-align:right}
.bar{display:flex;height:4px;margin-top:14px;gap:2px}
.bar i{display:block;height:100%}
.bar .add{background:var(--add)} .bar .rem{background:var(--rem)} .bar .mod{background:var(--mod)}
.split{display:flex;gap:16px;margin-top:8px;font-size:12px;color:var(--ink-2)}
.split b{color:var(--ink);font-weight:500;margin-right:3px}
.pb{display:block;margin-top:14px;padding:8px 10px;border:1px solid var(--rem);color:var(--ink);text-decoration:none;font-size:12px}
.pb b{display:block;color:var(--rem);font-weight:600;font-size:11.5px}
.pb:hover{background:var(--rem-wash)}
.filters{display:flex;gap:2px;padding:12px 18px;border-bottom:1px solid var(--rule);flex-wrap:wrap}
.filters button{border:1px solid transparent;background:none;border-radius:3px;padding:3px 7px;cursor:pointer;color:var(--ink-2);font-size:12px}
.filters button:hover{color:var(--ink)}
.filters button[aria-pressed="true"]{border-color:var(--ink);color:var(--ink)}
.filters button span{color:var(--ink-3);margin-left:3px}
.list{overflow:auto;flex:1;min-height:0;padding-bottom:24px}
.step{padding:0}
.step h3{display:flex;align-items:center;gap:10px;margin:0;padding:18px 24px 8px;font-size:12.5px;font-weight:500}
.step h3 .t{margin-left:auto;color:var(--ink-3);font-weight:400;font-size:11.5px}
.delta{flex:none}
.delta .tri{fill:none;stroke:var(--ink);stroke-width:1.2}
.delta .num{font-size:9px;font-weight:700;fill:var(--ink)}
.row{position:relative;display:grid;grid-template-columns:18px 1fr auto;gap:2px 10px;align-items:start;width:100%;text-align:left;
  border:0;background:none;padding:9px 24px 9px 24px;cursor:pointer;border-top:1px solid transparent;border-bottom:1px solid transparent}
.row:hover{background:#F6F7F6}
.row[aria-current="true"]{background:#F1F3F2;border-color:var(--rule)}
.row[aria-current="true"]::before{content:"";position:absolute;left:0;top:-1px;bottom:-1px;width:3px;background:var(--ink)}
.mark{width:14px;height:14px;margin-top:2px;border-radius:2px;border:1.5px solid;display:grid;place-items:center;font-size:11px;
  line-height:1;font-weight:600}
.mark.added{border-color:var(--add);color:var(--add);background:var(--add-wash)}
.mark.removed{border-color:var(--rem);color:var(--rem);background:var(--rem-wash);border-style:dashed}
.mark.modified{border-color:var(--mod);color:var(--mod);background:var(--mod-wash)}
.row .title{font-size:13px;color:var(--ink);min-width:0}
.row .sub{grid-column:2;font-size:11.5px;color:var(--ink-2);min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .sub span+span::before{content:"/";color:var(--ink-3);margin:0 6px}
.chip{grid-row:1 / span 2;grid-column:3;align-self:center;font-size:11px;padding:2px 7px;border-radius:10px;white-space:nowrap}
.chip.pending{color:var(--ink-2);border:1px solid var(--rule-strong)}
.chip.accepted{color:#fff;background:var(--ink)}
.chip.rejected{color:var(--ink-2);background:var(--sheet);text-decoration:line-through;text-decoration-color:var(--ink-3)}
.row.rejected .title{color:var(--ink-2)}
.empty{padding:40px 24px;color:var(--ink-2)}
.side footer{border-top:1px solid var(--rule);padding:12px 24px;font-size:11px;color:var(--ink-3);display:flex;justify-content:space-between;gap:12px}
kbd{font-family:var(--sans);font-size:10px;border:1px solid var(--rule-strong);border-bottom-width:2px;border-radius:3px;padding:0 4px;color:var(--ink-2)}
@media (max-width:980px){
  .app{grid-template-columns:1fr;grid-template-rows:62vh auto;height:auto}
  .side{border-left:0;border-top:1px solid var(--rule-strong)}
  .titleblock{display:none}.replay{max-width:calc(100% - 68px)}
  .doc{max-width:calc(100% - 68px)}.doc h1{font-size:20px}
  .modes{top:auto;bottom:96px;right:auto;left:34px}.tools{top:30px}.doc{max-width:calc(100% - 120px)}
}
@media (max-width:560px){.replay .cap{display:none}.track .seg{width:16px}}
@media (prefers-reduced-motion:reduce){.callout,.tip{transition:none}}
</style>
__THREE__
<script type="application/json" id="review-data">__DATA__</script>
</head>
<body>
<div class="app">
  <main class="stage" id="stage">
    <canvas id="gl" aria-label="3D view of the model with changes highlighted"></canvas>
    <div class="sheet-frame"></div>
    <div class="doc"><h1 id="doc-title"></h1><p id="doc-meta"></p></div>
    <div class="modes" role="group" aria-label="View">
      <button data-mode="before" aria-pressed="false" title="Model before the agent (1)">Before</button>
      <button data-mode="after" aria-pressed="false" title="Model after the agent (2)">After</button>
      <button data-mode="diff" aria-pressed="true" title="Changes highlighted (3)">Changes</button>
    </div>
    <div class="tools">
      <button id="fit" title="Fit all (F)" aria-label="Fit all"><svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M1 5V1h4M9 1h4v4M13 9v4H9M5 13H1V9"/></svg></button>
      <button id="proj" title="Perspective / axonometric (P)" aria-pressed="false" aria-label="Toggle perspective">3D</button>
    </div>
    <div class="replay" id="replay">
      <button class="play" id="play" aria-label="Replay the agent session"><svg width="10" height="12" viewBox="0 0 10 12"><path d="M1 1l8 5-8 5z" fill="currentColor"/></svg></button>
      <div class="track" id="track"></div>
      <div class="cap" id="cap"></div>
    </div>
    <div class="titleblock" id="tb"></div>
    <div class="callout" id="callout"></div>
    <div class="tip" id="tip"></div>
    <div class="notice" id="notice"></div>
  </main>
  <aside class="side">
    <header>
      <h2>Agent changes</h2>
      <div class="summary"><div class="n" id="n-total"></div><div class="status" id="status"></div></div>
      <div class="bar" id="bar"></div>
      <div class="split" id="split"></div>
    </header>
    <nav class="filters" id="filters" aria-label="Filter changes"></nav>
    <div class="list" id="list" role="list"></div>
    <footer><span>Redline for Rhino</span><span><kbd>J</kbd> <kbd>K</kbd> next / previous &nbsp; <kbd>1</kbd><kbd>2</kbd><kbd>3</kbd> view</span></footer>
  </aside>
</div>
<script type="module">
const D = JSON.parse(document.getElementById('review-data').textContent);
window.__review = {ready:false, errors:[], data:D};
const $ = (s, r=document) => r.querySelector(s);
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const P = D.palette;
const byId = Object.fromEntries(D.changes.map(c => [c.id, c]));
const nSteps = D.groups.filter(g => g.n != null).length;
const state = {mode:'diff', upto:D.groups.length, focus:null, filter:'all', persp:false};
const plural = (n, w) => n + ' ' + w + (n === 1 ? '' : 's');

/* ------------------------------------------------------------------ static chrome */
function deltaSVG(n, size=20){
  return `<svg class="delta" width="${size}" height="${size}" viewBox="0 0 20 20" aria-hidden="true"><path class="tri" d="M10 1.5 19 17.5H1Z"/><text class="num" x="10" y="15.2" text-anchor="middle">${n}</text></svg>`;
}
function chrome(){
  $('#doc-title').textContent = D.headline || D.doc;
  if (D.process_book){
    const a = el('a', 'pb'); a.href = D.process_book;
    a.append(el('b', null, 'Design intent'), el('span', null, D.headline_intent || 'Open the process book'));
    document.querySelector('.side header').appendChild(a);
  }
  const meta = $('#doc-meta');
  const parts = [D.date, plural(D.counts.total, 'change'), plural(nSteps, 'step')];
  if (D.units) parts.push(D.units.toLowerCase());
  for (const p of parts) meta.appendChild(el('span', null, p));
  const c = D.counts;
  $('#n-total').innerHTML = '';
  $('#n-total').append(document.createTextNode(String(c.total)), el('small', null, c.total === 1 ? 'change' : 'changes'));
  $('#status').innerHTML = c.pending === 0 && c.total ? 'All reviewed' :
    `${c.pending} pending<br>${c.accepted} accepted, ${c.rejected} reverted`;
  const bar = $('#bar'); bar.innerHTML = '';
  for (const [t, k] of [['added','add'],['removed','rem'],['modified','mod']]) {
    if (c[t]) { const i = el('i', k); i.style.flex = c[t]; i.title = c[t] + ' ' + t; bar.appendChild(i); }
  }
  const split = $('#split'); split.innerHTML = '';
  for (const t of ['added','removed','modified']) { const s = el('span'); s.append(el('b', null, c[t]), document.createTextNode(t)); split.appendChild(s); }
  const f = $('#filters'); f.innerHTML = '';
  const fc = {all:c.total, pending:c.pending, added:c.added, removed:c.removed, modified:c.modified};
  for (const [k, lbl] of [['all','All'],['pending','Pending'],['added','Added'],['removed','Removed'],['modified','Modified']]) {
    const b = el('button', null, lbl); b.dataset.filter = k; b.setAttribute('aria-pressed', String(state.filter === k));
    b.appendChild(el('span', null, fc[k])); b.onclick = () => { state.filter = k; chrome(); renderList(); }; f.appendChild(b);
  }
  const tb = $('#tb');
  tb.innerHTML = `
    <div class="wide"><label>Project</label><span class="v big"></span></div>
    <div><label>Drawing</label><span class="v">Redline</span></div>
    <div><label>Date</label><span class="v">${D.date || ''}</span></div>
    <div><label>Session</label><span class="v">${D.baselineTime || ''}${D.baselineTime && D.time ? ' to ' : ''}${D.time || ''}</span></div>
    <div><label>Reviewed</label><span class="v">${c.total - c.pending} of ${c.total}</span></div>
    <div class="wide"><label>Key</label><span class="v keys">
      <span class="key"><i class="sw add"></i>Added ${c.added}</span>
      <span class="key"><i class="sw rem"></i>Removed ${c.removed}</span>
      <span class="key"><i class="sw mod"></i>Modified ${c.modified}</span></span></div>`;
  tb.querySelector('.big').textContent = D.docFile || D.doc;
}

function passes(ch){
  const f = state.filter;
  return f === 'all' || (f === 'pending' ? ch.state === 'pending' : ch.type === f);
}
function renderList(){
  const list = $('#list'); list.innerHTML = '';
  let any = false;
  D.groups.forEach((g, gi) => {
    const rows = g.changes.map(id => byId[id]).filter(passes);
    if (!rows.length) return;
    any = true;
    const sec = el('section', 'step');
    const h = el('h3');
    h.innerHTML = (g.n != null ? deltaSVG(g.n) : '') + '<span class="l"></span><span class="t"></span>';
    h.querySelector('.l').textContent = g.label;
    h.querySelector('.t').textContent = g.time;
    sec.appendChild(h);
    for (const ch of rows) {
      const b = el('button', 'row ' + ch.state);
      b.dataset.id = ch.id; b.setAttribute('role', 'listitem');
      if (state.focus === ch.id) b.setAttribute('aria-current', 'true');
      const m = el('span', 'mark ' + ch.type, ch.type === 'added' ? '+' : ch.type === 'removed' ? '\u2212' : '');
      if (ch.type === 'modified') m.innerHTML = '<svg width="6" height="6"><circle cx="3" cy="3" r="2.4" fill="currentColor"/></svg>';
      const t = el('span', 'title', ch.title);
      const s = el('span', 'sub');
      s.appendChild(el('span', null, ch.object));
      if (ch.layer) s.appendChild(el('span', null, ch.layer));
      const chip = el('span', 'chip ' + ch.state, ch.stateLabel);
      b.append(m, t, chip, s);
      b.onclick = () => focusChange(state.focus === ch.id ? null : ch.id, true);
      sec.appendChild(b);
    }
    list.appendChild(sec);
  });
  if (!any) list.appendChild(el('div', 'empty', D.counts.total ? 'No changes match this filter.' : 'The agent made no changes since the checkpoint.'));
}

function renderReplay(){
  const tr = $('#track'); tr.innerHTML = '';
  const base = el('button', 'tick base' + (state.upto >= 0 ? ' on' : ''));
  base.innerHTML = '<svg width="12" height="12" viewBox="0 0 12 12"><circle class="dot" cx="6" cy="6" r="4.2" stroke-width="1.2"/></svg>';
  base.title = 'Checkpoint ' + (D.baselineTime || ''); base.onclick = () => setUpto(0);
  tr.appendChild(base);
  D.groups.forEach((g, i) => {
    tr.appendChild(el('span', 'seg' + (i < state.upto ? ' on' : '')));
    const t = el('button', 'tick' + (i < state.upto ? ' on' : ''));
    t.innerHTML = `<svg width="18" height="17" viewBox="0 0 18 17"><path class="tri" d="M9 1.2 16.8 15.4H1.2Z" stroke-width="1.2"/><text class="num" x="9" y="13" text-anchor="middle">${g.n ?? '\u2022'}</text></svg>`;
    t.title = (g.n != null ? 'Step ' + g.n + ': ' : '') + g.label; t.onclick = () => setUpto(i + 1);
    tr.appendChild(t);
  });
  const cap = $('#cap'); cap.innerHTML = '';
  if (state.upto === 0) { cap.append(el('b', null, 'Checkpoint'), el('span', null, 'model before the agent')); }
  else {
    const g = D.groups[state.upto - 1];
    cap.append(el('b', null, (g.n != null ? 'Step ' + g.n + ' of ' + nSteps : g.label)), el('span', null, g.n != null ? g.label : ''), el('em', null, plural(g.total, 'change')));
  }
}

chrome(); renderList(); renderReplay();
document.querySelectorAll('.modes button').forEach(b => b.onclick = () => setMode(b.dataset.mode));

/* ------------------------------------------------------------------ 3D */
let THREE, R = null; const FIT = 1.14;
async function loadThree(){
  const inl = document.getElementById('three-src');
  if (inl) { const url = URL.createObjectURL(new Blob([inl.textContent], {type:'text/javascript'})); return await import(url); }
  return await import('three');
}

function setMode(m){ state.mode = m; document.querySelectorAll('.modes button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === m)));
  $('#replay').style.visibility = m === 'before' ? 'hidden' : 'visible'; applyVisibility(); }
function setUpto(k){ state.upto = Math.max(0, Math.min(D.groups.length, k)); renderReplay(); applyVisibility(); }

function focusChange(id, fly){
  state.focus = id;
  document.querySelectorAll('.row').forEach(r => r.toggleAttribute('aria-current', r.dataset.id === id));
  if (id) { const row = document.querySelector(`.row[data-id="${id}"]`); if (row) row.scrollIntoView({block:'nearest'}); }
  if (id && state.upto <= byId[id].step && state.mode !== 'before') setUpto(D.groups.length);
  applyVisibility();
  if (R && fly) { if (id && byId[id].bbox) R.flyTo(byId[id].bbox, 2.6); else if (!id) R.flyTo(R.sceneBox, FIT); }
}

function applyVisibility(){ if (R) R.update(); }

async function init3D(){
  try { THREE = await loadThree(); }
  catch (e) { const n = $('#notice'); n.textContent = '3D preview needs three.js from cdn.jsdelivr.net. The change list still works offline.'; n.classList.add('show'); window.__review.errors.push(String(e)); window.__review.ready = true; return; }
  THREE.Object3D.DEFAULT_UP.set(0, 0, 1);
  const canvas = $('#gl'), stage = $('#stage');
  let renderer;
  try { renderer = new THREE.WebGLRenderer({canvas, antialias:true, alpha:true, preserveDrawingBuffer:true}); }
  catch (e) { const n = $('#notice'); n.textContent = 'This browser could not start WebGL, so the 3D view is off. The change list still works.'; n.classList.add('show'); window.__review.errors.push(String(e)); window.__review.ready = true; return; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0xC9CCCA, 2.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.55);
  scene.add(sun, sun.target);

  const col = h => new THREE.Color(h);
  const C = {add:col(P.added), rem:col(P.removed), mod:col(P.modified), ink:col('#1E2124')};
  const wash = (c, k) => c.clone().lerp(new THREE.Color(0xffffff), k);
  const geoCache = new Map();
  function geom(key){
    if (!key) return null;
    if (geoCache.has(key)) return geoCache.get(key);
    const m = D.meshes[key]; if (!m) return null;
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(m.v, 3));
    g.setIndex(m.f); g.computeBoundingBox(); g.computeBoundingSphere();
    const edges = new THREE.EdgesGeometry(g, 24);
    const rec = {g, edges}; geoCache.set(key, rec); return rec;
  }
  function boxGeom(bb){
    const s = [bb[1][0]-bb[0][0], bb[1][1]-bb[0][1], bb[1][2]-bb[0][2]].map(x => Math.max(x, 0.01));
    const g = new THREE.BoxGeometry(s[0], s[1], s[2]); g.translate((bb[0][0]+bb[1][0])/2, (bb[0][1]+bb[1][1])/2, (bb[0][2]+bb[1][2])/2);
    return {g, edges:new THREE.EdgesGeometry(g)};
  }
  const solidMat = (c, extra={}) => new THREE.MeshLambertMaterial(Object.assign({color:c, flatShading:true,
    polygonOffset:true, polygonOffsetFactor:1, polygonOffsetUnits:1, transparent:true, opacity:1}, extra));
  const lineMat = (c, o=1) => new THREE.LineBasicMaterial({color:c, transparent:true, opacity:o});
  const dashMat = (c, o=1, size=1.2) => new THREE.LineDashedMaterial({color:c, transparent:true, opacity:o, dashSize:size, gapSize:size*0.8});

  // shared context material (dimmed when something is focused)
  const ctxSolid = solidMat(0xffffff), ctxLine = lineMat(0x4A4F55, 0.55);
  const pickables = [];
  function makeObj(entry, solid, line, opts={}){
    const rec = entry.mesh ? geom(entry.mesh) : (entry.bbox ? boxGeom(entry.bbox) : null);
    if (!rec) return null;
    const grp = new THREE.Group();
    if (solid) { const m = new THREE.Mesh(rec.g, solid); m.castShadow = opts.shadow !== false; m.userData = opts.user || {}; grp.add(m); pickables.push(m); grp.userData.solid = m; }
    if (line) { const l = new THREE.LineSegments(rec.edges, line); if (line.isLineDashedMaterial) l.computeLineDistances(); grp.add(l); grp.userData.line = l; }
    scene.add(grp); return grp;
  }
  for (const e of D.context) makeObj(e, ctxSolid, ctxLine, {user:{ctx:e}});

  // per change: up to four visual states
  const vis = {};
  for (const ch of D.changes) {
    const b = ch.before ? D.before[ch.before] : null, a = ch.after ? D.after[ch.after] : null;
    const tint = ch.type === 'added' ? C.add : C.mod;
    const v = vis[ch.id] = {};
    if (b) {
      v.beforePlain = makeObj(b, solidMat(0xffffff), lineMat(0x4A4F55, 0.55), {user:{ch, side:'before'}});
      v.ghost = ch.type === 'removed'
        ? makeObj(b, solidMat(wash(C.rem, 0.35), {opacity:0.16, depthWrite:false}), dashMat(C.rem, 0.95), {shadow:false, user:{ch, side:'before'}})
        : makeObj(b, null, dashMat(C.rem, 0.55));
    }
    if (a) {
      v.afterPlain = makeObj(a, solidMat(0xffffff), lineMat(0x4A4F55, 0.55), {user:{ch, side:'after'}});
      v.afterHi = makeObj(a, solidMat(wash(tint, 0.74), {emissive:wash(tint, 0.6).multiplyScalar(0.22)}), lineMat(tint, 1), {user:{ch, side:'after'}});
      // reverted agent version: a faint dashed trace, so the view shows the model as it is after the decisions
      if (ch.state === 'rejected') v.revertedTrace = makeObj(a, null, dashMat(new THREE.Color(0x8D939A), 0.7, 0.9));
    }
    if (ch.translation && b && a && b.bbox && a.bbox) {
      const z = Math.max(b.bbox[1][2], a.bbox[1][2]) + 2;
      const p0 = new THREE.Vector3((b.bbox[0][0]+b.bbox[1][0])/2, (b.bbox[0][1]+b.bbox[1][1])/2, z);
      const p1 = new THREE.Vector3((a.bbox[0][0]+a.bbox[1][0])/2, (a.bbox[0][1]+a.bbox[1][1])/2, z);
      const len = p0.distanceTo(p1);
      if (len > 1e-6) v.arrow = makeArrow(p0, p1, len);
    }
  }

  function makeArrow(p0, p1, len){
    const r = Math.max(0.12, Math.min(0.6, len * 0.035)), hl = Math.min(len * 0.45, r * 7), hr = r * 2.8;
    const mat = new THREE.MeshBasicMaterial({color:C.mod, transparent:true, opacity:1, depthTest:false});
    const g = new THREE.Group();
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(r, r, Math.max(len - hl, 0.001), 12), mat);
    shaft.position.y = (len - hl) / 2;
    const head = new THREE.Mesh(new THREE.ConeGeometry(hr, hl, 20), mat); head.position.y = len - hl / 2;
    const tail = new THREE.Mesh(new THREE.SphereGeometry(r * 1.8, 16, 8), mat);
    g.add(shaft, head, tail); g.renderOrder = 10; g.traverse(o => o.renderOrder = 10);
    g.position.copy(p0); g.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), p1.clone().sub(p0).normalize());
    scene.add(g); return g;
  }

  // scene bounds, ground, grid, sun
  const box = new THREE.Box3();
  scene.traverse(o => { if (o.isMesh) { o.geometry.computeBoundingBox(); box.union(o.geometry.boundingBox); } });
  if (box.isEmpty()) box.set(new THREE.Vector3(-10,-10,0), new THREE.Vector3(10,10,10));
  const ctr = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
  const rad = Math.max(size.x, size.y, size.z, 1) * 0.75;
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(rad*8, rad*8), new THREE.ShadowMaterial({opacity:0.11}));
  ground.position.set(ctr.x, ctr.y, box.min.z - 0.02); ground.receiveShadow = true; scene.add(ground);
  const nice = x => { const p = Math.pow(10, Math.floor(Math.log10(x))); const m = x/p; return (m < 2 ? 1 : m < 5 ? 2 : 5) * p; };
  const cell = nice(rad / 8), gsize = Math.ceil(rad*3 / cell) * cell;
  const grid = new THREE.GridHelper(gsize, Math.round(gsize / cell), 0xC4C8C6, 0xD5D8D6);
  grid.rotation.x = Math.PI / 2; grid.position.set(Math.round(ctr.x/cell)*cell, Math.round(ctr.y/cell)*cell, box.min.z - 0.05);
  grid.material.transparent = true; grid.material.opacity = 0.7; scene.add(grid);
  sun.position.set(ctr.x - rad*0.9, ctr.y - rad*1.4, box.min.z + rad*2.2); sun.target.position.copy(ctr);
  sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, {left:-rad*1.6, right:rad*1.6, top:rad*1.6, bottom:-rad*1.6, near:0.1, far:rad*8});
  sun.shadow.camera.updateProjectionMatrix(); sun.shadow.bias = -0.0004;

  // cameras + minimal orbit controller (Z up). view = {target, az, el, size(world units visible vertically)}
  const ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, -rad*20, rad*20);
  const persp = new THREE.PerspectiveCamera(32, 1, rad*0.01, rad*60);
  const view = {target:ctr.clone(), az:-2.25, el:0.58, size:1};
  const cam = () => state.persp ? persp : ortho;
  function sizeFor(bb, pad){
    const w = bb[1][0]-bb[0][0], d = bb[1][1]-bb[0][1], h = bb[1][2]-bb[0][2];
    const aspect = canvas.clientWidth / Math.max(canvas.clientHeight, 1);
    const diag = Math.hypot(w, d);
    const vert = Math.max(h * Math.cos(view.el) + diag * Math.sin(view.el), diag / aspect);
    return Math.max(vert * pad, 4);
  }
  function applyView(){
    const c = cam(), w = canvas.clientWidth, h = Math.max(canvas.clientHeight, 1), aspect = w / h;
    const dir = new THREE.Vector3(Math.cos(view.el)*Math.cos(view.az), Math.cos(view.el)*Math.sin(view.az), Math.sin(view.el));
    if (state.persp) {
      const dist = view.size / (2 * Math.tan(THREE.MathUtils.degToRad(persp.fov/2)));
      persp.aspect = aspect; persp.position.copy(view.target).addScaledVector(dir, dist);
      persp.near = Math.max(dist * 0.01, 0.01); persp.far = dist + rad * 20;
    } else {
      ortho.left = -view.size*aspect/2; ortho.right = view.size*aspect/2; ortho.top = view.size/2; ortho.bottom = -view.size/2;
      ortho.position.copy(view.target).addScaledVector(dir, rad*6);
    }
    c.up.set(0,0,1); c.lookAt(view.target); c.updateProjectionMatrix(); invalidate();
  }
  const sceneBox = [[box.min.x, box.min.y, box.min.z], [box.max.x, box.max.y, box.max.z]];
  let anim = null;
  function flyTo(bb, pad=2.4){
    const t0 = performance.now(), from = {t:view.target.clone(), s:view.size};
    const to = {t:new THREE.Vector3((bb[0][0]+bb[1][0])/2, (bb[0][1]+bb[1][1])/2, (bb[0][2]+bb[1][2])/2), s:Math.max(sizeFor(bb, pad), rad * 1.25)};
    if (bb === sceneBox) { // leave room for the title, replay bar and title block: nudge the model up a little
      const c = cam(); c.updateMatrixWorld(); to.t.addScaledVector(new THREE.Vector3().setFromMatrixColumn(c.matrixWorld, 1), -to.s * 0.05); }
    const dur = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 650;
    anim = now => { const k = dur ? Math.min(1, (now - t0)/dur) : 1, e = k < .5 ? 4*k*k*k : 1 - Math.pow(-2*k + 2, 3)/2;
      view.target.lerpVectors(from.t, to.t, e); view.size = from.s + (to.s - from.s)*e; applyView(); if (k >= 1) anim = null; };
    invalidate();
  }
  // pointer
  let drag = null; const ptr = new THREE.Vector2(), ray = new THREE.Raycaster();
  canvas.addEventListener('pointerdown', e => { canvas.setPointerCapture(e.pointerId); drag = {x:e.clientX, y:e.clientY, b:e.button, sh:e.shiftKey, moved:0}; canvas.classList.add('dragging'); });
  canvas.addEventListener('pointerup', e => { canvas.classList.remove('dragging');
    if (drag && drag.moved < 4 && drag.b === 0) { const hit = pick(e); focusChange(hit && hit.ch ? (state.focus === hit.ch.id ? null : hit.ch.id) : null, !!(hit && hit.ch)); }
    drag = null; });
  canvas.addEventListener('pointermove', e => {
    if (!drag) { hover(e); return; }
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY; drag.moved += Math.abs(dx) + Math.abs(dy);
    anim = null;
    if (drag.b === 2 || drag.b === 1 || drag.sh) {
      const c = cam(), k = view.size / canvas.clientHeight;
      const right = new THREE.Vector3().setFromMatrixColumn(c.matrixWorld, 0), up = new THREE.Vector3().setFromMatrixColumn(c.matrixWorld, 1);
      view.target.addScaledVector(right, -dx*k).addScaledVector(up, dy*k);
    } else { view.az -= dx * 0.006; view.el = Math.max(0.06, Math.min(1.52, view.el + dy * 0.006)); }
    applyView();
  });
  canvas.addEventListener('contextmenu', e => e.preventDefault());
  canvas.addEventListener('wheel', e => { e.preventDefault(); anim = null; view.size = Math.max(2, Math.min(rad*12, view.size * Math.exp(e.deltaY * 0.0012))); applyView(); }, {passive:false});
  canvas.addEventListener('pointerleave', () => $('#tip').classList.remove('show'));
  function pick(e){
    const r = canvas.getBoundingClientRect(); ptr.set((e.clientX - r.left)/r.width*2 - 1, -(e.clientY - r.top)/r.height*2 + 1);
    ray.setFromCamera(ptr, cam());
    const hits = ray.intersectObjects(pickables.filter(m => m.parent.visible), false);
    return hits.length ? hits[0].object.userData : null;
  }
  function hover(e){
    const tip = $('#tip'), u = pick(e);
    if (!u || (!u.ch && !u.ctx)) { tip.classList.remove('show'); canvas.style.cursor = ''; return; }
    tip.innerHTML = '';
    if (u.ch) { tip.append(el('span', null, u.ch.title), el('small', null, u.ch.object + (u.ch.layer ? '  /  ' + u.ch.layer : ''))); canvas.style.cursor = 'pointer'; }
    else { tip.append(el('span', null, u.ctx.name), el('small', null, (u.ctx.layer || '').replace(/::/g, ' / ') + '  unchanged')); canvas.style.cursor = ''; }
    const r = stage.getBoundingClientRect(); tip.style.left = (e.clientX - r.left) + 'px'; tip.style.top = (e.clientY - r.top) + 'px'; tip.classList.add('show');
  }
  // keyboard
  window.addEventListener('keydown', e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === '1') setMode('before'); else if (k === '2') setMode('after'); else if (k === '3') setMode('diff');
    else if (k === 'f') { if (state.focus && byId[state.focus].bbox) flyTo(byId[state.focus].bbox, 2.6); else flyTo(sceneBox, FIT); }
    else if (k === 'p') toggleProj();
    else if (k === 'escape') focusChange(null, true);
    else if (k === 'j' || k === 'k' || k === 'arrowdown' || k === 'arrowup') {
      const ids = [...document.querySelectorAll('.row')].map(r => r.dataset.id); if (!ids.length) return;
      const i = ids.indexOf(state.focus), d = (k === 'j' || k === 'arrowdown') ? 1 : -1;
      focusChange(ids[i < 0 ? (d > 0 ? 0 : ids.length - 1) : (i + d + ids.length) % ids.length], true); e.preventDefault();
    } else if (k === ' ') { e.preventDefault(); replay(); }
  });
  function toggleProj(){ state.persp = !state.persp; $('#proj').setAttribute('aria-pressed', String(state.persp)); $('#proj').textContent = state.persp ? 'Axo' : '3D'; applyView(); }
  $('#proj').onclick = toggleProj; $('#fit').onclick = () => flyTo(sceneBox, FIT);

  // visibility per mode / replay position / focus
  // Dimming keeps solids opaque (no see-through stacking): fills fade toward white, lines lose opacity.
  const WHITE = new THREE.Color(0xffffff);
  function dim(grp, k){ if (!grp) return; grp.traverse(o => { const m = o.material; if (!m || m === ctxSolid || m === ctxLine) return;
      const u = m.userData; if (u.op == null) { u.op = m.opacity; u.col = m.color.clone(); }
      if (o.isMesh && u.op >= 1) { m.color.copy(u.col).lerp(WHITE, 1 - k); }
      else m.opacity = u.op * (o.isMesh ? k : Math.max(k, 0.25)); }); }
  function update(){
    const f = state.focus, dimK = f ? 0.25 : 1;
    ctxLine.opacity = f ? 0.2 : 0.55;
    for (const ch of D.changes) {
      const v = vis[ch.id], reached = state.mode !== 'before' && ch.step < state.upto;
      const rejected = ch.state === 'rejected';
      // a reverted change is not part of the model any more: show the original, plus a faint trace in Changes
      const applied = reached && !rejected;
      const showHi = state.mode === 'diff' || state.mode === 'after';
      const on = (g, b) => { if (g) g.visible = !!b; };
      on(v.revertedTrace, reached && rejected && state.mode === 'diff');
      on(v.beforePlain, !applied);
      on(v.afterPlain, applied && !showHi);
      on(v.afterHi, applied && showHi);
      on(v.ghost, applied && state.mode === 'diff');
      if (v.arrow) v.arrow.visible = applied && state.mode === 'diff' && (!f || f === ch.id);
      const k = f && f !== ch.id ? dimK : 1;
      for (const g of [v.beforePlain, v.afterPlain, v.afterHi, v.ghost, v.revertedTrace]) dim(g, k);
    }
    invalidate();
  }

  // render loop (on demand)
  let dirty = true; function invalidate(){ dirty = true; }
  function frame(now){
    if (anim) anim(now);
    if (dirty) { dirty = false; renderer.render(scene, cam()); placeCallout(); }
    requestAnimationFrame(frame);
  }
  function placeCallout(){
    const co = $('#callout'), id = state.focus, ch = id && byId[id];
    if (!ch || !ch.bbox || state.mode === 'before') { co.classList.remove('show'); return; }
    const b = ch.bbox, p = new THREE.Vector3((b[0][0]+b[1][0])/2, (b[0][1]+b[1][1])/2, b[1][2]).project(cam());
    co.innerHTML = ''; co.append(document.createTextNode(ch.title), el('small', null, ch.object + '  ' + ch.stateLabel.toLowerCase()));
    co.style.left = ((p.x + 1)/2 * canvas.clientWidth) + 'px'; co.style.top = ((1 - p.y)/2 * canvas.clientHeight) + 'px';
    co.classList.add('show');
  }
  function resize(){ renderer.setSize(canvas.clientWidth, canvas.clientHeight, false); applyView(); }
  new ResizeObserver(resize).observe(canvas);
  R = {flyTo, update, sceneBox, view, invalidate};
  resize(); flyTo(sceneBox, FIT); anim(performance.now() + 1e5); update();
  requestAnimationFrame(frame);
  window.__review.ready = true;
}

let playing = null;
function replay(){
  if (playing) { clearInterval(playing); playing = null; return; }
  if (state.mode === 'before') setMode('diff');
  focusChange(null, false); setUpto(0);
  playing = setInterval(() => { if (state.upto >= D.groups.length) { clearInterval(playing); playing = null; return; } setUpto(state.upto + 1); }, 900);
}
$('#play').onclick = replay;
window.addEventListener('error', e => window.__review.errors.push(String(e.message)));
init3D().catch(e => { window.__review.errors.push(String(e && e.stack || e)); window.__review.ready = true; });
</script>
</body>
</html>
"""
