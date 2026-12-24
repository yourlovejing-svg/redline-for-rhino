"""Export + headlessly render the HTML review report for a scenario via the INDEPENDENT .3dm path
(rhino3dm -> e2e/snapshot3dm.py -> core.compute_review -> ui.report.export_html).

    python -m e2e.render_scenario_report [s1_tower_proposal] [--out docs/img]

Writes <out>/<scenario>_report.html and <scenario>_report.png. Applies the scenario's demo decisions
(reject the bad tower, accept the rest) so the report shows the state a designer would share.
Dev tool (needs playwright + chromium); not shipped to Rhino.
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import core  # noqa: E402
from e2e.expect import SCEN, check_review, load_expected, load_session  # noqa: E402
from e2e.snapshot3dm import snapshot_3dm, steps_from_session  # noqa: E402
from ui import report  # noqa: E402


def build(name):
    d = os.path.join(SCEN, name)
    session = load_session(name)
    b = snapshot_3dm(os.path.join(d, "before.3dm"))
    a = snapshot_3dm(os.path.join(d, "after.3dm"))
    steps = steps_from_session(session)
    r = core.compute_review(b, a, steps=steps)
    exp = load_expected(name)
    ids_b = dict(session["baseline_ids"])
    ids_a = dict(ids_b)
    ids_a.update(session["added_ids_in_after_3dm"])
    _, _, matched = check_review(r, exp, ids_b, ids_a, steps=steps, before=b, after=a)
    rej = set(exp.get("demo_decisions", {}).get("reject", []))
    decisions = dict((c.change_id, "reject" if ref in rej else "accept") for ref, c in matched.items())
    return r, b, a, decisions


def render(name, out):
    from playwright.sync_api import sync_playwright
    r, b, a, decisions = build(name)
    os.makedirs(out, exist_ok=True)
    html_path = os.path.join(out, name + "_report.html")
    report.export_html(r, b, a, html_path, title="Block 7 - agent review (%s)" % name, decisions=decisions,
                       inline_three=True)
    png = os.path.join(out, name + "_report.png")
    errors = []
    with sync_playwright() as p:
        kw = {"args": ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]}
        for exe in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
            if os.path.exists(exe):
                kw["executable_path"] = exe
                break
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1600, "height": 940}, device_scale_factor=1)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("file://" + os.path.abspath(html_path))
        page.wait_for_function("window.__review && window.__review.ready", timeout=60000)
        page.wait_for_timeout(800)
        errors += page.evaluate("window.__review.errors")
        page.screenshot(path=png)
        browser.close()
    return html_path, png, errors


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("name", nargs="?", default="s1_tower_proposal")
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "img"))
    ns = ap.parse_args()
    print(render(ns.name, ns.out))
