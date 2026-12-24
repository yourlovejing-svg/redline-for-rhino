"""Records which objects change, grouped into steps (one step per top-level Rhino command, plus
"agent/script activity" steps for changes made outside any command, e.g. by an MCP server, a script
running via RhinoApp.InvokeOnUiThread, or a Grasshopper bake).

Subscribes (pythonnet ``+=``) to the static RhinoCommon events
    RhinoDoc.AddRhinoObject / DeleteRhinoObject / ReplaceRhinoObject / UndeleteRhinoObject /
    ModifyObjectAttributes, and Rhino.Commands.Command.BeginCommand / EndCommand,
and unsubscribes with ``-=`` using the *same* callables (kept on the instance).

Rules
* A top-level BeginCommand opens a step labelled with CommandEnglishName; nested commands (e.g. _Move
  scripted inside RunPythonScript) stay in the outer step and are listed in its label.
  EndCommand of the top-level command closes it.
* An object event with no command running goes to the open script step if the previous event was at
  most ``idle_gap`` seconds ago, otherwise a new "Agent/script activity" step starts (timestamps only,
  no threads or timers).
* Events of other documents and of grip objects are ignored; empty steps are dropped.
* ``suspended()`` (used by the executor while it applies Accept/Reject) ignores all object events.
* CommandEventArgs are read inside the handler only (RhinoCommon invalidates them afterwards).
* Handlers never raise: RhinoCommon swallows handler exceptions (SafeInvoke), so errors are kept in
  ``self.errors`` for diagnosis instead.
"""
from __future__ import annotations

import contextlib
import datetime
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import Rhino  # type: ignore
import Rhino.Commands  # type: ignore # noqa: F401

from core.model import Step

SCRIPT_STEP_LABEL = "Agent/script activity"
DEFAULT_IDLE_GAP = 1.5
MAX_ERRORS = 50


def _iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="milliseconds")


def _gid(g: Any) -> str:
    return str(g).strip().strip("{}").lower()


class _OpenStep:
    __slots__ = ("label", "source", "started", "ended", "touched", "_seen", "nested", "result")

    def __init__(self, label: str, source: str, started: float):
        self.label = label
        self.source = source
        self.started = started
        self.ended = started
        self.touched: List[str] = []
        self._seen = set()
        self.nested: List[str] = []
        self.result = ""

    def touch(self, oid: str, ts: float) -> None:
        if oid not in self._seen:
            self._seen.add(oid)
            self.touched.append(oid)
        self.ended = max(self.ended, ts)

    def display_label(self) -> str:
        label = self.label
        if self.nested:
            label += " (" + ", ".join(self.nested) + ")"
        if self.result and self.result not in ("Success", "Nothing"):
            label += " [" + self.result.lower() + "]"
        return label


class Recorder:
    def __init__(self, doc: Any, idle_gap: float = DEFAULT_IDLE_GAP, clock: Callable[[], float] = time.time):
        self.doc = doc
        self.doc_serial = self._serial(doc)
        self.idle_gap = float(idle_gap)
        self.clock = clock
        self._closed: List[_OpenStep] = []
        self._cmd: Optional[_OpenStep] = None      # open command step
        self._cmd_depth = 0
        self._script: Optional[_OpenStep] = None   # open script step
        self._suspend = 0
        self._running = False
        self._subs: List[str] = []
        self.errors: List[str] = []
        self.event_count = 0
        self.ignored_while_suspended = 0
        # the exact callables we subscribe (needed again for -=)
        self._h_add = self._on_add
        self._h_delete = self._on_delete
        self._h_replace = self._on_replace
        self._h_undelete = self._on_undelete
        self._h_attrs = self._on_attrs
        self._h_begin = self._on_begin_command
        self._h_end = self._on_end_command

    # ------------------------------------------------------------------ lifecycle
    @staticmethod
    def _serial(doc: Any) -> Optional[int]:
        try:
            return int(doc.RuntimeSerialNumber)
        except Exception:
            return None

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Subscribe to the document/command events (idempotent)."""
        if self._running:
            return
        # Literal pythonnet event syntax. The RhinoCommon 7.7 stubs model .NET events as add_X/remove_X
        # methods, so pyright doesn't know these attributes: hence the targeted ignores.
        try:
            Rhino.RhinoDoc.AddRhinoObject += self._h_add  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("AddRhinoObject")
            Rhino.RhinoDoc.DeleteRhinoObject += self._h_delete  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("DeleteRhinoObject")
            Rhino.RhinoDoc.ReplaceRhinoObject += self._h_replace  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("ReplaceRhinoObject")
            Rhino.RhinoDoc.UndeleteRhinoObject += self._h_undelete  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("UndeleteRhinoObject")
            Rhino.RhinoDoc.ModifyObjectAttributes += self._h_attrs  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("ModifyObjectAttributes")
            Rhino.Commands.Command.BeginCommand += self._h_begin  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("BeginCommand")
            Rhino.Commands.Command.EndCommand += self._h_end  # pyright: ignore[reportAttributeAccessIssue]
            self._subs.append("EndCommand")
        except Exception:
            self.stop()
            raise
        self._running = True

    def _unsubscribe(self, name: str) -> None:
        if name == "AddRhinoObject":
            Rhino.RhinoDoc.AddRhinoObject -= self._h_add  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "DeleteRhinoObject":
            Rhino.RhinoDoc.DeleteRhinoObject -= self._h_delete  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "ReplaceRhinoObject":
            Rhino.RhinoDoc.ReplaceRhinoObject -= self._h_replace  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "UndeleteRhinoObject":
            Rhino.RhinoDoc.UndeleteRhinoObject -= self._h_undelete  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "ModifyObjectAttributes":
            Rhino.RhinoDoc.ModifyObjectAttributes -= self._h_attrs  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "BeginCommand":
            Rhino.Commands.Command.BeginCommand -= self._h_begin  # pyright: ignore[reportAttributeAccessIssue]
        elif name == "EndCommand":
            Rhino.Commands.Command.EndCommand -= self._h_end  # pyright: ignore[reportAttributeAccessIssue]

    def stop(self) -> List[str]:
        """Unsubscribe everything. Returns a list of problems (empty when clean). Safe to call twice."""
        problems: List[str] = []
        for name in reversed(self._subs):
            try:
                self._unsubscribe(name)
            except Exception as ex:
                problems.append("{}: {}".format(name, ex))
        self._subs = []
        self._running = False
        self._close_cmd(self.clock())
        self._close_script()
        return problems

    @contextlib.contextmanager
    def suspended(self) -> Iterator["Recorder"]:
        self._suspend += 1
        try:
            yield self
        finally:
            self._suspend -= 1

    @property
    def is_suspended(self) -> bool:
        return self._suspend > 0

    # ------------------------------------------------------------------ steps
    def steps(self) -> List[Step]:
        """All non-empty steps so far (open ones included), numbered s1, s2, ... in start order."""
        now = self.clock()
        if self._script is not None and now - self._script.ended > self.idle_gap:
            self._close_script()
        items = list(self._closed)
        if self._script is not None:
            items.append(self._script)
        if self._cmd is not None:
            items.append(self._cmd)
        items = [s for s in items if s.touched]
        items.sort(key=lambda s: s.started)
        out = []
        for i, s in enumerate(items):
            out.append(Step(step_id="s{}".format(i + 1), label=s.display_label(), started_at=_iso(s.started),
                            ended_at=_iso(s.ended), touched=list(s.touched), source=s.source))
        return out

    def clear(self) -> None:
        """Forget recorded steps (e.g. after a checkpoint); keeps subscriptions."""
        self._closed = []
        self._script = None
        if self._cmd is not None:
            self._cmd = _OpenStep(self._cmd.label, "command", self.clock())

    def touched_ids(self) -> List[str]:
        seen: List[str] = []
        for s in self.steps():
            for t in s.touched:
                if t not in seen:
                    seen.append(t)
        return seen

    # ------------------------------------------------------------------ internals
    def _err(self, where: str, ex: BaseException) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append("{}: {}: {}".format(where, type(ex).__name__, ex))

    def _close_script(self) -> None:
        if self._script is not None:
            if self._script.touched:
                self._closed.append(self._script)
            self._script = None

    def _close_cmd(self, ts: float) -> None:
        if self._cmd is not None:
            self._cmd.ended = max(self._cmd.ended, ts)
            if self._cmd.touched:
                self._closed.append(self._cmd)
            self._cmd = None
        self._cmd_depth = 0

    def _same_doc(self, doc: Any) -> bool:
        if doc is None or self.doc_serial is None:
            return True
        try:
            return int(doc.RuntimeSerialNumber) == self.doc_serial
        except Exception:
            return True

    def _record(self, oid: str) -> None:
        if not self._running:
            return
        if self._suspend:
            self.ignored_while_suspended += 1
            return
        self.event_count += 1
        ts = self.clock()
        if self._cmd is not None:
            self._cmd.touch(oid, ts)
            return
        if self._script is not None and ts - self._script.ended > self.idle_gap:
            self._close_script()
        if self._script is None:
            self._script = _OpenStep(SCRIPT_STEP_LABEL, "event", ts)
        self._script.touch(oid, ts)

    @staticmethod
    def _is_grip(obj: Any) -> bool:
        try:
            return str(obj.ObjectType).rsplit(".", 1)[-1] == "Grip"
        except Exception:
            return False

    def _object_event(self, where: str, e: Any) -> None:
        try:
            obj = e.TheObject
            if obj is not None:
                if self._is_grip(obj):
                    return
                doc = None
                try:
                    doc = obj.Document
                except Exception:
                    doc = None
                if not self._same_doc(doc):
                    return
            self._record(_gid(e.ObjectId))
        except Exception as ex:
            self._err(where, ex)

    # event handlers: signature (sender, e) as pythonnet passes EventHandler<T> arguments
    def _on_add(self, sender: Any, e: Any) -> None:
        self._object_event("AddRhinoObject", e)

    def _on_delete(self, sender: Any, e: Any) -> None:
        self._object_event("DeleteRhinoObject", e)

    def _on_undelete(self, sender: Any, e: Any) -> None:
        self._object_event("UndeleteRhinoObject", e)

    def _on_replace(self, sender: Any, e: Any) -> None:
        try:
            if not self._same_doc(e.Document):
                return
            self._record(_gid(e.ObjectId))
        except Exception as ex:
            self._err("ReplaceRhinoObject", ex)

    def _on_attrs(self, sender: Any, e: Any) -> None:
        try:
            if not self._same_doc(e.Document):
                return
            self._record(_gid(e.RhinoObject.Id))
        except Exception as ex:
            self._err("ModifyObjectAttributes", ex)

    def _on_begin_command(self, sender: Any, e: Any) -> None:
        try:
            if not self._running:
                return
            if not self._same_doc_serial(e):
                return
            name = str(e.CommandEnglishName)
            ts = self.clock()
            if self._cmd_depth == 0 or self._cmd is None:
                self._close_script()
                self._cmd = _OpenStep(name, "command", ts)
                self._cmd_depth = 1
            else:
                self._cmd_depth += 1
                if name not in self._cmd.nested and name != self._cmd.label:
                    self._cmd.nested.append(name)
        except Exception as ex:
            self._err("BeginCommand", ex)

    def _on_end_command(self, sender: Any, e: Any) -> None:
        try:
            if not self._running or self._cmd is None:
                return
            if not self._same_doc_serial(e):
                return
            self._cmd_depth -= 1
            if self._cmd_depth <= 0:
                try:
                    self._cmd.result = str(e.CommandResult).rsplit(".", 1)[-1]
                except Exception:
                    self._cmd.result = ""
                self._close_cmd(self.clock())
        except Exception as ex:
            self._err("EndCommand", ex)

    def _same_doc_serial(self, e: Any) -> bool:
        if self.doc_serial is None:
            return True
        try:
            sn = int(e.DocumentRuntimeSerialNumber)
        except Exception:
            return True
        return sn == 0 or sn == self.doc_serial

    # ------------------------------------------------------------------ persistence of steps only
    def to_dict(self) -> Dict[str, Any]:
        return {"steps": [s.to_dict() for s in self.steps()], "idle_gap": self.idle_gap}
