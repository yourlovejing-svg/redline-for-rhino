"""Keep the active review (ReviewSession + Recorder + UI handles) alive across script runs.

Rhino 8 runs every script command in the same CPython interpreter; ``scriptcontext.sticky`` is "a
dictionary of values that can be reused between execution of scripts" (mcneel/rhinoscriptsyntax,
rhino-8.x, Scripts/scriptcontext.py). We keep one ``AgentReviewState`` per document runtime serial number
under a single sticky key. Objects are duck-typed on purpose: if our modules are reloaded, an instance
created by the old module keeps working (no isinstance checks on our own classes).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import scriptcontext  # type: ignore

STICKY_KEY = "agentreview.state.v1"
ROOT_KEY = "agentreview.root"


class AgentReviewState:
    def __init__(self, doc: Any, session: Any = None, recorder: Any = None):
        self.doc = doc
        self.doc_serial = _serial(doc)
        self.session = session          # core.ReviewSession
        self.recorder = recorder        # rhino.recorder.Recorder
        self.conduit: Any = None        # ui.conduit.ReviewConduit (optional)
        self.panel: Any = None          # ui.panel.ReviewPanel (optional)
        self.focus: Optional[str] = None
        self.last_apply: Optional[Dict[str, Any]] = None
        self.extra: Dict[str, Any] = {}


def _serial(doc: Any) -> int:
    try:
        return int(doc.RuntimeSerialNumber)
    except Exception:
        return 0


def _store() -> Dict[int, Any]:
    sticky = scriptcontext.sticky
    store = sticky.get(STICKY_KEY)
    if not isinstance(store, dict):
        store = {}
        sticky[STICKY_KEY] = store
    return store


def get_state(doc: Any) -> Optional[AgentReviewState]:
    return _store().get(_serial(doc))


def put_state(state: Any) -> Any:
    _store()[state.doc_serial] = state
    return state


def clear_state(doc: Any) -> Optional[Any]:
    return _store().pop(_serial(doc), None)


def all_states() -> Dict[int, Any]:
    return dict(_store())


def active_doc() -> Any:
    """scriptcontext.doc when it is a RhinoDoc (it isn't inside Grasshopper), else RhinoDoc.ActiveDoc."""
    import Rhino  # type: ignore
    d = getattr(scriptcontext, "doc", None)
    if d is not None and isinstance(d, Rhino.RhinoDoc):
        return d
    return Rhino.RhinoDoc.ActiveDoc
