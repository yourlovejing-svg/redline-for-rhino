#! python 3
# -*- coding: utf-8 -*-
"""RedlineFeedback — Copy what the agent must fix (rejected changes, failing design rules, elements to regenerate).

Launcher for Rhino 8/9 (CPython 3.9). Run with:  _-ScriptEditor _R "<path to this file>"
(rhino/install.py registers the command alias "RedlineFeedback" for you).
"""
import os
import sys


def _agentreview_root():
    """Folder that contains core/, rhino/ and ui/."""
    candidates = []
    try:
        candidates.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    except NameError:  # __file__ may be undefined when the editor runs the script
        pass
    try:
        import scriptcontext  # type: ignore  (exists only inside Rhino)
        candidates.append(scriptcontext.sticky.get("agentreview.root"))
    except Exception:
        pass
    candidates.append(os.environ.get("AGENTREVIEW_ROOT"))
    try:
        with open(os.path.join(os.path.expanduser("~"), ".agentreview_root"), "r") as fh:
            candidates.append(fh.read().strip())
    except (IOError, OSError):
        pass
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "rhino", "commands_impl.py")):
            return c
    raise RuntimeError("Redline: cannot find its install folder - run rhino/install.py once.")


_ROOT = _agentreview_root()
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from rhino import commands_impl  # noqa: E402

commands_impl.agent_review_feedback()
