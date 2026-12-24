"""Implementations of the Redline* commands (the files in rhino/commands/ are thin launchers).

Each function returns a Rhino.Commands.Result and never lets an exception escape: errors are printed
to the Rhino command line with a short traceback so they can be reported.
"""
from __future__ import annotations

import datetime
import os
import re
import traceback
from typing import Any, Callable, Optional

import Rhino  # type: ignore
import Rhino.Commands  # type: ignore # noqa: F401
import Rhino.Input  # type: ignore # noqa: F401
import Rhino.Input.Custom  # type: ignore # noqa: F401

from . import adapter, cli, state
from .controller import ReviewController, get_controller, new_controller, sync_state


def write(msg: str = "") -> None:
    Rhino.RhinoApp.WriteLine(msg)


def _guard(name: str, fn: Callable[[Any], Any]) -> Any:
    try:
        doc = state.active_doc()
        if doc is None:
            write("{}: no active document.".format(name))
            return Rhino.Commands.Result.Failure
        return fn(doc)
    except Exception as ex:
        write("{} failed: {}: {}".format(name, type(ex).__name__, ex))
        for line in traceback.format_exc().splitlines()[-8:]:
            write("  " + line)
        return Rhino.Commands.Result.Failure


def _require(doc: Any, name: str) -> Optional[ReviewController]:
    ctl = get_controller(doc)
    if ctl is None or not ctl.active:
        write("{}: no review in progress. Run RedlineStart before the agent works.".format(name))
        return None
    return ctl


# ------------------------------------------------------------------------------------------- start
def agent_review_start() -> Any:
    def run(doc: Any) -> Any:
        ctl = new_controller(doc, log=write)
        stats = ctl.start(preview=True)
        sync_state(ctl)
        write("Redline: checkpoint of {} objects in {:.1f}s. Recording changes — let the agent work, "
              "then run Redline.".format(stats.get("count", 0), stats.get("seconds", 0.0)))
        for oid, err in (stats.get("errors") or [])[:5]:
            write("  (could not snapshot {}: {})".format(oid, err))
        return Rhino.Commands.Result.Success
    return _guard("RedlineStart", run)


# ------------------------------------------------------------------------------------------ review
def agent_review(use_ui: bool = True) -> Any:
    def run(doc: Any) -> Any:
        ctl = _require(doc, "Redline")
        if ctl is None:
            return Rhino.Commands.Result.Nothing
        ctl.log = write
        rv = ctl.refresh()
        sync_state(ctl)
        stats = adapter.LAST_SNAPSHOT_STATS
        if stats.get("errors"):
            write("Redline: {} object(s) could not be read: {}".format(
                len(stats["errors"]), ", ".join(e[0][:8] for e in stats["errors"][:5])))
        if ctl.recorder is not None and ctl.recorder.errors:
            write("Redline: recorder warnings: " + "; ".join(ctl.recorder.errors[:3]))
        if not rv.changes:
            write("Redline: no changes since the checkpoint ({} objects unchanged).".format(rv.unchanged))
            return Rhino.Commands.Result.Success
        if use_ui and ctl.show_ui():
            sync_state(ctl)
            lines, _ = cli.format_review(ctl)
            write(lines[0] + " — review them in the Redline panel.")
            return Rhino.Commands.Result.Success
        return cli.run_cli(ctl)
    return _guard("Redline", run)


# ---------------------------------------------------------------------------------- accept / reject
def _all(value: str, name: str, confirm: bool) -> Any:
    def run(doc: Any) -> Any:
        ctl = _require(doc, name)
        if ctl is None:
            return Rhino.Commands.Result.Nothing
        ctl.log = write
        ctl.refresh()   # commits earlier decisions, picks up the agent's latest edits
        pending = ctl.session.pending()
        if not pending:
            write("{}: nothing pending.".format(name))
            return Rhino.Commands.Result.Nothing
        if confirm:
            go = Rhino.Input.Custom.GetOption()
            go.SetCommandPrompt("Revert all {} pending agent change(s)? (one Undo restores them)".format(len(pending)))
            go.AddOption("Yes")
            go.AddOption("No")
            go.AcceptNothing(True)
            res = go.Get()
            if res == Rhino.Input.GetResult.Option:
                opt = go.Option()
                if opt is None or str(opt.EnglishName) != "Yes":
                    write("{}: cancelled.".format(name))
                    return Rhino.Commands.Result.Cancel
            elif res != Rhino.Input.GetResult.Nothing:
                write("{}: cancelled.".format(name))
                return Rhino.Commands.Result.Cancel
        result = ctl.decide_all(value)
        n = len(pending)
        if result.get("failed"):
            write("{}: {} operation(s) failed:".format(name, result["failed"]))
            for r in result["results"]:
                if not r["ok"]:
                    write("  {} {}: {}".format(r["change_id"], r["op"], r["error"]))
        ctl.commit()
        sync_state(ctl)
        write("{}: {} {} change(s); {} still pending.".format(
            name, "accepted" if value == "accept" else "reverted", n, len(ctl.session.pending())))
        return Rhino.Commands.Result.Success
    return _guard(name, run)


def agent_accept_all() -> Any:
    return _all("accept", "RedlineAcceptAll", confirm=False)


def agent_reject_all(confirm: bool = True) -> Any:
    return _all("reject", "RedlineRejectAll", confirm=confirm)


# -------------------------------------------------------------------------------------------- stop
def agent_review_stop() -> Any:
    def run(doc: Any) -> Any:
        ctl = get_controller(doc)
        if ctl is None:
            write("RedlineStop: no review in progress.")
            return Rhino.Commands.Result.Nothing
        pending = len(ctl.session.pending()) if ctl.session.review is not None else 0
        problems = ctl.stop()
        state.clear_state(doc)
        msg = "Redline stopped; recording off."
        if pending:
            msg += " {} change(s) were still pending and are kept in the model as they are.".format(pending)
        write(msg)
        for p in problems:
            write("  warning: " + p)
        return Rhino.Commands.Result.Success
    return _guard("RedlineStop", run)


# ------------------------------------------------------------------------------------------ export
def _safe_name(name: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"\.3dm$", "", base, flags=re.I)
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_") or "model"


def default_report_path(doc: Any) -> str:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    fname = "{}-redline-{}.html".format(_safe_name(str(doc.Name or "")), stamp)
    folder = ""
    try:
        if doc.Path:
            folder = os.path.dirname(str(doc.Path))
    except Exception:
        folder = ""
    if not folder or not os.path.isdir(folder):
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        folder = desktop if os.path.isdir(desktop) else os.path.expanduser("~")
    return os.path.join(folder, fname)


def sent_feedback(ctl: Any) -> Optional[str]:
    """Text of '<model>.agent_feedback.md' — the last feedback copied for the agent — or None."""
    try:
        lp = ctl.ledger_path()
    except Exception:
        return None
    fp = lp.replace(".udx.json", ".agent_feedback.md") if lp else ""
    if not fp or not os.path.isfile(fp):
        return None
    try:
        with open(fp, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except (IOError, OSError):
        return None


def agent_review_export(path: Optional[str] = None, open_browser: bool = True) -> Any:
    def run(doc: Any) -> Any:
        ctl = _require(doc, "RedlineExport")
        if ctl is None:
            return Rhino.Commands.Result.Nothing
        if ctl.session.review is None or not ctl.session.decisions:
            ctl.refresh()
        review, baseline, current = ctl.session.review, ctl.session.baseline, ctl.session.current
        decisions, intent = dict(ctl.session.decisions), ctl.intent
        if (review is None or not review.changes) and ctl.archived:
            # everything was decided and committed: report the session the designer just reviewed
            a = ctl.archived
            review, baseline, current, intent = a["review"], a["baseline"], a["current"], a["intent"]
            decisions = dict(a["decisions"])
        try:
            from ui.report import export_html  # type: ignore
        except Exception as ex:
            write("RedlineExport: report module not available ({}).".format(ex))
            return Rhino.Commands.Result.Failure
        out = path or default_report_path(doc)
        fb_text = sent_feedback(ctl)       # what the designer actually sent back (RedlineFeedback / panel)
        if fb_text is None and ctl.intent is not None:
            try:
                from urban import agent_feedback, feedback_text  # type: ignore
                fb_text = feedback_text(agent_feedback(ctl.intent, ctl.get_ledger()))
            except Exception as ex:
                write("RedlineExport: feedback section skipped ({}).".format(ex))
        export_html(review, baseline, current, out,
                    title="Redline — {}".format(_safe_name(str(doc.Name or "model"))),
                    decisions=decisions, intent=intent,
                    ledger=(ctl.ledger.data if ctl.ledger is not None else None), feedback=fb_text)
        if intent is not None:
            from ui.report import process_book_path  # type: ignore
            write("Process book written: {}".format(process_book_path(out)))
        write("Redline report written: {}".format(out))
        if open_browser:
            try:
                import webbrowser
                webbrowser.open("file:///" + os.path.abspath(out).replace("\\", "/").lstrip("/"))
            except Exception:
                pass
        return Rhino.Commands.Result.Success
    return _guard("RedlineExport", run)


# ------------------------------------------------------------------------------- design intent (urban/)
def agent_review_feedback() -> Any:
    """Copy the feedback the agent needs for its next attempt (and save it next to the model)."""
    def run(doc: Any) -> Any:
        ctl = _require(doc, "RedlineFeedback")
        if ctl is None:
            return Rhino.Commands.Result.Nothing
        ctl.log = write
        if ctl.session.decisions:
            ctl.commit()
        if ctl.intent is None:
            ctl.refresh()
        if ctl.intent is None:
            write("RedlineFeedback: this model has no design-intent data (ud.* user text), nothing to send.")
            return Rhino.Commands.Result.Nothing
        out = ctl.feedback()
        for line in out["text"].splitlines():
            write(line)
        write("Copied to the clipboard{} — paste it into the RhinoAI panel or your agent.".format(
            "; saved to " + out["path"] if out.get("path") else ""))
        return Rhino.Commands.Result.Success
    return _guard("RedlineFeedback", run)


def agent_review_approve_stage(stage_id: Optional[str] = None) -> Any:
    """Approve a design stage: records who/when, its metrics and any open rule failures in <model>.udx.json."""
    def run(doc: Any) -> Any:
        ctl = _require(doc, "RedlineApproveStage")
        if ctl is None:
            return Rhino.Commands.Result.Nothing
        ctl.log = write
        if ctl.intent is None:
            ctl.refresh()
        preset = ctl.load_preset()
        stages = [s for s in preset.stages if not s.get("locked")]
        sid = stage_id
        if sid is None:
            go = Rhino.Input.Custom.GetOption()
            go.SetCommandPrompt("Approve which stage")
            names = []
            for st in stages:
                opt = "".join(ch for ch in st["name"].title() if ch.isalnum())[:24] or st["id"]
                names.append((go.AddOption(opt), st["id"]))
            res = go.Get()
            if res != Rhino.Input.GetResult.Option:
                write("RedlineApproveStage: cancelled.")
                return Rhino.Commands.Result.Cancel
            idx = go.OptionIndex()
            sid = next((s for i, s in names if i == idx), None)
        if sid is None:
            return Rhino.Commands.Result.Cancel
        rec = ctl.approve_stage(sid)
        name = preset.stage_name(sid)
        if rec["open_failures"]:
            write("Approved '{}' with {} open rule failure(s) on record:".format(name, len(rec["open_failures"])))
            for f in rec["open_failures"]:
                write("  " + f)
        else:
            write("Approved '{}'. Later changes upstream of it will mark it stale.".format(name))
        if ctl.ledger is not None and ctl.ledger.path:
            write("Decision log: " + ctl.ledger.path)
        return Rhino.Commands.Result.Success
    return _guard("RedlineApproveStage", run)
