"""Register the Redline* command aliases in Rhino (Rhino.ApplicationSettings.CommandAliasList).

Each alias runs a launcher in rhino/commands/ with the Rhino 8 ScriptEditor command, as documented in
https://developer.rhino3d.com/guides/scripting/advanced-scripteditor-macros/ :
    Redline  ->  ! _-ScriptEditor _R "C:\\...\\agentreview\\rhino\\commands\\Redline.py"
(each launcher starts with the language specifier line "#! python 3").
Alternative runner (``runner="runpythonscript"``, untested): ! _-RunPythonScript "<path>". Not in the official
docs; a community reference table (discourse.mcneel.com/t/216965, Rhino 8.28) shows RunPythonScript using
CPython 3 for .py files that start with "#! python 3".

Also writes ~/.agentreview_root (one line: the install folder) so launchers can find the package even
when ``__file__`` is not defined by the script runner.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

COMMANDS = ("RedlineStart", "Redline", "RedlineAcceptAll", "RedlineRejectAll", "RedlineStop",
            "RedlineExport", "RedlineFeedback", "RedlineApproveStage", "RedlineHeadroom")
# Names used before the plug-in was renamed from "Agent Review" to "Redline for Rhino" (Dec 2026).
OLD_COMMANDS = ("AgentReviewStart", "AgentReview", "AgentAcceptAll", "AgentRejectAll", "AgentReviewStop",
                "AgentReviewExport", "AgentReviewFeedback", "AgentReviewApproveStage", "AgentHeadroom",
                "AgentDistrictDemo")
RUNNERS = {
    "scripteditor": '! _-ScriptEditor _R "{path}"',
    "runpythonscript": '! _-RunPythonScript "{path}"',
}
ROOT_FILE = os.path.join(os.path.expanduser("~"), ".agentreview_root")


def default_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def macros(root: Optional[str] = None, runner: str = "scripteditor") -> List[Tuple[str, str]]:
    root = os.path.abspath(root or default_root())
    if runner not in RUNNERS:
        raise ValueError("runner must be one of {}".format(sorted(RUNNERS)))
    if '"' in root:
        raise ValueError("install path must not contain double quotes: {}".format(root))
    out = []
    for name in COMMANDS:
        path = os.path.join(root, "rhino", "commands", name + ".py")
        out.append((name, RUNNERS[runner].format(path=path)))
    demo = os.path.join(root, "scenarios", "s4_district", "agent_yield_maximiser.py")
    if os.path.isfile(demo):
        # the scripted "yield-maximising agent" of scenario s4: four runs = four review steps
        one = RUNNERS[runner].format(path=demo)[2:]
        out.append(("RedlineDistrictDemo", "! " + " ".join([one] * 4)))
    return out


def write_root_file(root: Optional[str] = None, path: Optional[str] = None) -> str:
    target = path or ROOT_FILE
    with open(target, "w") as fh:
        fh.write(os.path.abspath(root or default_root()) + "\n")
    return target


def remove_old_aliases(aliases) -> List[str]:
    """Delete the pre-rename aliases, but only those whose macro still runs one of this plug-in's own scripts."""
    gone = []
    for name in OLD_COMMANDS:
        if not aliases.IsAlias(name):
            continue
        macro = str(aliases.GetMacro(name) or "").replace("\\", "/")
        ours = "/rhino/commands/{}.py".format(name) in macro or "/scenarios/s4_district/" in macro
        if ours and aliases.Delete(name):
            gone.append(name)
    return gone


def install(root: Optional[str] = None, runner: str = "scripteditor", write_root: bool = True) -> Dict[str, str]:
    """Inside Rhino: add or update the aliases. Returns {alias: "added"|"updated"|"failed"}."""
    import Rhino  # type: ignore
    import Rhino.ApplicationSettings  # type: ignore # noqa: F401
    root = os.path.abspath(root or default_root())
    aliases = Rhino.ApplicationSettings.CommandAliasList
    status: Dict[str, str] = {}
    for name, macro in macros(root, runner):
        if aliases.IsAlias(name):
            status[name] = "updated" if aliases.SetMacro(name, macro) else "failed"
        else:
            status[name] = "added" if aliases.Add(name, macro) else "failed"
    for name in remove_old_aliases(aliases):
        status[name] = "removed (old name)"
    if write_root:
        try:
            write_root_file(root)
        except (IOError, OSError):
            pass
    try:
        import scriptcontext  # type: ignore
        scriptcontext.sticky["agentreview.root"] = root
    except Exception:
        pass
    return status


def uninstall() -> Dict[str, bool]:
    import Rhino  # type: ignore
    import Rhino.ApplicationSettings  # type: ignore # noqa: F401
    aliases = Rhino.ApplicationSettings.CommandAliasList
    return {name: bool(aliases.Delete(name)) for name in COMMANDS + ("RedlineDistrictDemo",) if aliases.IsAlias(name)}


def main(runner: str = "scripteditor") -> None:
    """Entry point when run inside Rhino (rhino/install.py)."""
    import Rhino  # type: ignore
    status = install(runner=runner)
    Rhino.RhinoApp.WriteLine("Redline installed from {}".format(default_root()))
    for name, st in status.items():
        Rhino.RhinoApp.WriteLine("  {:<18} {}".format(name, st))
    Rhino.RhinoApp.WriteLine("Type RedlineStart before the agent works, then Redline.")


def print_macros(runner: str = "scripteditor") -> None:
    """Outside Rhino: print the aliases to paste into Rhino Options > Aliases."""
    for name, macro in macros(runner=runner):
        print("{}\t{}".format(name, macro))
