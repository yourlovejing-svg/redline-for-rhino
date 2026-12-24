#! python 3
# -*- coding: utf-8 -*-
"""Install Redline for Rhino command aliases.

Inside Rhino 8/9:  open this file in the ScriptEditor (command: ScriptEditor) and Run it, or type
    _-ScriptEditor _R "<path to this file>"
It adds the aliases RedlineStart, Redline, RedlineAcceptAll, RedlineRejectAll, RedlineStop,
RedlineExport (Options > Aliases shows them). Re-running updates them (e.g. after moving the folder).

Outside Rhino:  python rhino/install.py [--runpythonscript]   prints the alias macros to paste manually.
"""
import os
import sys

try:
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:  # __file__ not provided by the script runner: ask for the folder
    import Rhino  # noqa: F401
    import Rhino.Input  # noqa: F401
    _rc, _ROOT = Rhino.Input.RhinoGet.GetString("Folder that contains core, rhino and ui", False, "")
    _ROOT = (_ROOT or "").strip().strip('"')
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from rhino import installer  # noqa: E402

_RUNNER = "runpythonscript" if "--runpythonscript" in sys.argv else "scripteditor"

try:
    import Rhino  # noqa: F401  (only importable inside Rhino)
    _IN_RHINO = not getattr(sys.modules.get("Rhino"), "__fakerhino__", False)
except ImportError:
    _IN_RHINO = False

if _IN_RHINO:
    installer.main(_RUNNER)
elif __name__ == "__main__":
    installer.print_macros(_RUNNER)
