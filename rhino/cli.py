"""Command-line review (works without the Eto panel): numbered change list + Accept/Reject by number.

    Redline — 7 changes (2 added, 1 removed, 4 modified), 42 unchanged
    Step s1  RunPythonScript (Move)
       1. modified  Moved 3.20 m east (+x)              Tower A · Massing::Towers
       2. added     New extrusion on layer Massing        Extrusion · Massing
    ...
    Redline (7 pending): Accept  Reject  AcceptAll  RejectAll  Pending  List  Done ( type a number to zoom )

Accept / Reject / Pending ask for numbers like ``1,3-5`` (or ``all``). Enter or Done finishes (commits);
Esc leaves the decisions in place for the next Redline run.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

import Rhino  # type: ignore
import Rhino.Commands  # type: ignore # noqa: F401
import Rhino.Input  # type: ignore # noqa: F401
import Rhino.Input.Custom  # type: ignore # noqa: F401

from .controller import ReviewController

OPTIONS = ("Accept", "Reject", "AcceptAll", "RejectAll", "Pending", "List", "Done")
_DECISION_TAG = {"accept": "accepted", "reject": "REVERTED", None: ""}


def write(line: str = "") -> None:
    Rhino.RhinoApp.WriteLine(line)


def parse_numbers(text: str, count: int) -> List[int]:
    """'1,3-5 7' -> [1,3,4,5,7]; 'all' or '*' -> 1..count. Out-of-range numbers raise ValueError."""
    text = (text or "").strip().lower()
    if not text:
        return []
    if text in ("all", "*", "a"):
        return list(range(1, count + 1))
    out: List[int] = []
    for part in text.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = int(a), int(b)
            if lo > hi:
                lo, hi = hi, lo
            rng = list(range(lo, hi + 1))
        else:
            rng = [int(part)]
        for n in rng:
            if n < 1 or n > count:
                raise ValueError("no change number {} (1..{})".format(n, count))
            if n not in out:
                out.append(n)
    return out


def _object_label(ctl: ReviewController, ch: Any) -> str:
    rec = None
    cur, base = ctl.session.current, ctl.session.baseline
    if ch.after_id and cur is not None:
        rec = cur.get(ch.after_id)
    if rec is None and ch.before_id and base is not None:
        rec = base.get(ch.before_id)
    if rec is None:
        return ""
    name = '"{}"'.format(rec.name) if rec.name else rec.kind
    return "{} · {}".format(name, rec.layer) if rec.layer else name


def format_review(ctl: ReviewController) -> Tuple[List[str], List[Any]]:
    """Lines to print and the numbered change list (index 0 = change #1)."""
    rv = ctl.session.review
    lines: List[str] = []
    numbered: List[Any] = []
    if rv is None:
        return ["Redline: nothing to review."], numbered
    c = rv.counts
    total = len(rv.changes)
    head = "Redline — {} change{} ({} added, {} removed, {} modified), {} unchanged".format(
        total, "" if total == 1 else "s", c.get("added", 0), c.get("removed", 0), c.get("modified", 0), rv.unchanged)
    if rv.id_remaps:
        head += " + {} re-created (same geometry, new id)".format(len(rv.id_remaps))
    lines.append(head)
    if not total:
        lines.append("  No changes since the checkpoint.")
        return lines, numbered
    for step, changes in rv.by_step():
        if step is not None:
            lines.append("Step {}  {}".format(step.step_id, step.label or ""))
        else:
            lines.append("Not attributed to a recorded step")
        for ch in changes:
            numbered.append(ch)
            tag = _DECISION_TAG.get(ctl.session.decision(ch.change_id), "")
            label = _object_label(ctl, ch)
            lines.append("  {:>3}. {:<9} {}{}{}".format(
                len(numbered), ch.type, ch.summary or "", ("   " + label) if label else "",
                ("   [" + tag + "]") if tag else ""))
    return lines, numbered


def print_review(ctl: ReviewController) -> List[Any]:
    lines, numbered = format_review(ctl)
    for ln in lines:
        write(ln)
    return numbered


def _report(ctl: ReviewController, result: Dict[str, Any], verb: str, n: int) -> None:
    if result.get("failed"):
        write("Redline: {} {} change(s); {} operation(s) FAILED:".format(verb, n, result["failed"]))
        for r in result.get("results", []):
            if not r.get("ok"):
                write("  {} {} {}: {}".format(r.get("change_id"), r.get("op"), r.get("id"), r.get("error")))
    else:
        write("Redline: {} {} change(s).".format(verb, n))


def _ask_numbers(prompt: str, count: int) -> Optional[List[int]]:
    rc, text = Rhino.Input.RhinoGet.GetString(prompt, False, "")
    if rc != Rhino.Commands.Result.Success:
        return None
    try:
        return parse_numbers(text, count)
    except ValueError as ex:
        write("Redline: {}".format(ex))
        return []


def run_cli(ctl: ReviewController, max_rounds: int = 200) -> Any:
    """Interactive loop. Returns Rhino.Commands.Result."""
    numbered = print_review(ctl)
    if not numbered:
        return Rhino.Commands.Result.Success
    GR = Rhino.Input.GetResult
    for _ in range(max_rounds):
        pending = len(ctl.session.pending())
        go = Rhino.Input.Custom.GetOption()
        go.SetCommandPrompt("Redline ({} pending) - choose an option, or type a change number to zoom".format(
            pending))
        go.AcceptNothing(True)
        go.AcceptNumber(True, False)
        for name in OPTIONS:
            go.AddOption(name)
        res = go.Get()
        if res == GR.Cancel:
            write("Redline: left open — decisions are kept; run Redline to continue.")
            return Rhino.Commands.Result.Cancel
        if res == GR.Nothing:
            break
        if res == GR.Number:
            n = int(round(go.Number()))
            if 1 <= n <= len(numbered):
                ch = numbered[n - 1]
                write("  {}. {} — {}".format(n, ch.type, ch.summary))
                ctl.focus(ch.change_id)
            else:
                write("Redline: no change number {}.".format(n))
            continue
        if res != GR.Option:
            continue
        opt = go.Option()
        name = str(opt.EnglishName) if opt is not None else ""
        if name == "Done":
            break
        if name == "List":
            numbered = print_review(ctl)
            continue
        if name in ("AcceptAll", "RejectAll"):
            value = "accept" if name == "AcceptAll" else "reject"
            n_pending = len(ctl.session.pending())
            result = ctl.decide_all(value)
            _report(ctl, result, "accepted" if value == "accept" else "reverted", n_pending)
            continue
        value_map = {"Accept": "accept", "Reject": "reject", "Pending": None}
        if name in value_map:
            nums = _ask_numbers("Change numbers to {} (e.g. 1,3-5 or all)".format(name.lower()), len(numbered))
            if not nums:
                continue
            ids = [numbered[i - 1].change_id for i in nums]
            result = ctl.decide_many(ids, value_map[name])
            verb = {"Accept": "accepted", "Reject": "reverted", "Pending": "reset"}[name]
            _report(ctl, result, verb, len(ids))
    # finish: commit decided changes so they leave the review
    decided = len(ctl.session.decisions)
    if decided:
        ctl.commit()
        write("Redline: {} decision(s) committed; {} change(s) still pending.".format(
            decided, len(ctl.session.pending())))
    return Rhino.Commands.Result.Success
