"""Generate fixed copies of McNeel's Rhino-stubs / Eto-stubs for pyright.

The published stubs (pythonstubs, Rhino-stubs 7.7 / Eto-stubs 2.5) use ``@overload`` without importing it and
spell generic arrays as ``Set(T)``. Pyright then treats overloads as redefinitions (only the *last* signature
survives) and reports false "Arguments missing" errors on e.g. ``BoundingBox(min, max)``.

    python -m ui.tools.patch_stubs <out_dir>      # default: <repo>/ui/typings

writes ``<out_dir>/Rhino``, ``<out_dir>/Eto``, ... with ``from typing import overload, Any`` added and
``Set(T)`` rewritten to ``Iterable[T]``. Point pyright at it with ``"stubPath": "typings"``.
"""
from __future__ import annotations

import os
import re
import sys
import sysconfig

PKGS = ("Rhino-stubs", "Eto-stubs", "Grasshopper-stubs", "GH_IO-stubs", "GH_Util-stubs")
_SET = re.compile(r"\bSet\(([^()]*)\)")


def _site_packages() -> str:
    return sysconfig.get_paths()["purelib"]


_DEF = re.compile(r"^(    )def (\w+)\((.*?)\)\s*->\s*(.*?):\s*\.\.\.\s*$")


def patch_text(text: str) -> str:
    """Add the missing typing imports, Set(T) -> Iterable[T], @staticmethod on self-less methods and
    turn self-less @property (static .NET properties) into class attributes."""
    head = "from typing import overload, Any, Iterable, Tuple, List  # added by ui/tools/patch_stubs.py\n"
    text = _SET.sub(r"Iterable[\1]", text)
    out = []
    for line in text.split("\n"):
        m = _DEF.match(line)
        if m and not m.group(3).startswith(("self", "cls")):
            if out and out[-1].strip() == "@property":
                out[-1] = "%s%s: %s" % (m.group(1), m.group(2), m.group(4))
                continue
            out.append(m.group(1) + "@staticmethod")
        out.append(line)
    return head + "\n".join(out)


def main(out: str) -> int:
    sp = _site_packages()
    n = 0
    for pkg in PKGS:
        src = os.path.join(sp, pkg)
        if not os.path.isdir(src):
            continue
        dst_root = os.path.join(out, pkg[: -len("-stubs")])
        for dirpath, _dirs, files in os.walk(src):
            rel = os.path.relpath(dirpath, src)
            dst = os.path.normpath(os.path.join(dst_root, rel))
            os.makedirs(dst, exist_ok=True)
            for f in files:
                if not f.endswith(".pyi"):
                    continue
                with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                    txt = fh.read()
                with open(os.path.join(dst, f), "w", encoding="utf-8") as fh:
                    fh.write(patch_text(txt))
                n += 1
    print("patched %d stub files into %s" % (n, out))
    return 0


if __name__ == "__main__":
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "ui", "typings")))
