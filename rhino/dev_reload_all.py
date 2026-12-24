#! python 3
"""Drop every Redline module from this Rhino session's Python and re-register the command aliases,
so an updated copy of the plug-in loads without restarting Rhino."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for name in list(sys.modules):
    if name.split(".")[0] in ("core", "rhino", "ui", "urban", "scenarios", "e2e"):
        del sys.modules[name]
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
try:
    import scriptcontext as sc  # type: ignore
    for k in [k for k in list(sc.sticky.keys()) if str(k).startswith("agentreview.s4")]:
        del sc.sticky[k]
except Exception:
    pass
from rhino import installer  # noqa: E402
installer.main()
import Rhino  # type: ignore  # noqa: E402
Rhino.RhinoApp.WriteLine("Redline modules reloaded from " + ROOT)
