"""Render the demo HTML report headlessly and save screenshots (dev tool, not shipped to Rhino).

    python -m ui.tools.render_report [--out ui/screenshots] [--cdn]

Uses Playwright + Chromium with SwiftShader WebGL. By default three.js is inlined from node_modules
(the sandbox cannot reach the CDN); with --cdn the CDN URL is kept and requests are served from the
local copy via request interception, which exercises the exact import-map code path.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from ui import report  # noqa: E402
from ui.demo_fixture import urban_block_fixture  # noqa: E402


def _chrome() -> str:
    for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.exists(p):
            return p
    return ""


def render(out_dir: str, cdn: bool = False, shots: bool = True) -> dict:
    from playwright.sync_api import sync_playwright

    fx = urban_block_fixture()
    os.makedirs(out_dir, exist_ok=True)
    html_path = os.path.join(out_dir, "demo_report.html")
    report.export_html(fx["review"], fx["baseline"], fx["current"], html_path, decisions=fx["decisions"],
                       inline_three=not cdn, generated_at="2026-12-20T14:05:00")
    three_local = report._find_three(None)
    result = {"html": html_path, "console": [], "errors": [], "shots": []}
    with sync_playwright() as p:
        kw = {"args": ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]}
        exe = _chrome()
        if exe:
            kw["executable_path"] = exe
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1600, "height": 940}, device_scale_factor=2)
        page.on("console", lambda m: result["console"].append("%s: %s" % (m.type, m.text)))
        page.on("pageerror", lambda e: result["errors"].append(str(e)))
        if cdn:
            def handle(route):
                with open(three_local, "rb") as fh:
                    route.fulfill(status=200, body=fh.read(), headers={"content-type": "text/javascript",
                                                                         "access-control-allow-origin": "*"})
            page.route("https://cdn.jsdelivr.net/**", handle)
        page.goto("file://" + os.path.abspath(html_path))
        page.wait_for_function("window.__review && window.__review.ready", timeout=60000)
        page.wait_for_timeout(600)
        result["errors"] += page.evaluate("window.__review.errors")

        def shot(name: str) -> None:
            if not shots:
                return
            page.wait_for_timeout(250)
            path = os.path.join(out_dir, name)
            page.screenshot(path=path)
            result["shots"].append(path)

        shot("report_diff.png")
        page.click(".modes button[data-mode=before]")
        shot("report_before.png")
        page.click(".modes button[data-mode=after]")
        shot("report_after.png")
        page.click(".modes button[data-mode=diff]")
        page.click(".row[data-id=c4]")
        page.wait_for_timeout(900)
        shot("report_focus_move.png")
        page.click(".row[data-id=c1]")
        page.wait_for_timeout(900)
        shot("report_focus_tower.png")
        page.keyboard.press("Escape")
        page.wait_for_timeout(900)
        page.click("#track .tick >> nth=2")
        shot("report_replay_step2.png")
        page.click(".filters button[data-filter=pending]")
        shot("report_filter_pending.png")
        result["state"] = page.evaluate("JSON.stringify({rows: document.querySelectorAll('.row').length})")
        mob = browser.new_page(viewport={"width": 420, "height": 860}, device_scale_factor=2)
        mob.on("pageerror", lambda e: result["errors"].append("mobile: " + str(e)))
        if cdn:
            mob.route("https://cdn.jsdelivr.net/**", handle)
        mob.goto("file://" + os.path.abspath(html_path))
        mob.wait_for_function("window.__review && window.__review.ready", timeout=60000)
        mob.wait_for_timeout(500)
        if shots:
            mp = os.path.join(out_dir, "report_mobile.png")
            mob.screenshot(path=mp, full_page=True)
            result["shots"].append(mp)
        browser.close()
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "ui", "screenshots"))
    ap.add_argument("--cdn", action="store_true")
    a = ap.parse_args()
    print(json.dumps(render(a.out, cdn=a.cdn), indent=1))
