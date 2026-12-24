#! python 3
"""Developer helper: forget cached Redline UI modules so the next Redline loads fresh code.

Run in Rhino:  _-ScriptEditor _R "<repo>/rhino/dev_reload.py"
The active review session (checkpoint, recorded steps, decisions) is kept.
"""
import sys

dropped = [name for name in list(sys.modules) if name == "ui" or name.startswith("ui.")]
for name in dropped:
    del sys.modules[name]
print("Redline: reloaded UI modules ({}). Run Redline again.".format(len(dropped)))
