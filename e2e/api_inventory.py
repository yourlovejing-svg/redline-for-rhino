"""API inventory for the audit (dev tool): every RhinoCommon / Eto / System name used by rhino/ and ui/.

    python -m e2e.api_inventory [paths...]   -> markdown table on stdout

For each PascalCase attribute access (RhinoCommon/Eto members are PascalCase; our Python is snake_case) and each
fully-resolved module chain (``Rhino.Geometry.Transform.Translation`` from ``import Rhino.Geometry as G`` +
``G.Transform.Translation``) it reports:
  * where it is used (file:line, first occurrence + count)
  * whether the name exists in the installed Rhino-stubs 7.7 / Eto-stubs (any class) -> "stub" / "stub(class.member)"
  * names NOT in the stubs: either Rhino 8+ API, System/.NET, pythonnet, fake-only - or a hallucinated API. Those are the
    ones the audit verifies by hand against developer.rhino3d.com.
"""
from __future__ import annotations

import ast
import os
import re
import sys
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = None
for p in sys.path:
    if os.path.isdir(os.path.join(p, "Rhino-stubs")):
        SITE = p
        break

ROOTS = ("Rhino", "Eto", "System", "scriptcontext", "rhinoscriptsyntax", "Grasshopper")


def _stub_index():
    """{member_name: set('Module.Class')} and {qualified 'Module.Class.member'} from the .pyi files."""
    members, qual = {}, set()
    if SITE is None:
        return members, qual
    for pkg in ("Rhino-stubs", "Eto-stubs"):
        base = os.path.join(SITE, pkg)
        modroot = pkg.split("-")[0]
        for dp, _, fs in os.walk(base):
            for f in fs:
                if not f.endswith(".pyi"):
                    continue
                rel = os.path.relpath(os.path.join(dp, f), base)
                mod = ".".join([modroot] + [x for x in rel[:-4].split(os.sep) if x != "__init__"])
                qual.add(mod)
                for seg in mod.split(".")[1:]:
                    members.setdefault(seg, set()).add("(module)")
                cls = None
                with open(os.path.join(dp, f), encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        m = re.match(r"class (\w+)", line)
                        if m:
                            cls = m.group(1)
                            members.setdefault(cls, set()).add(mod)
                            qual.add(mod + "." + cls)
                            continue
                        m = (re.match(r"\s+def (\w+)\(", line) or re.match(r"\s+(\w+)\s*:", line)
                             or re.match(r"\s+(\w+)\s*=", line))
                        if m and cls:
                            members.setdefault(m.group(1), set()).add(mod + "." + cls)
                            qual.add(mod + "." + cls + "." + m.group(1))
    return members, qual


def _files(paths):
    for base in paths:
        if os.path.isfile(base):
            yield base
            continue
        for dp, dns, fs in os.walk(base):
            dns[:] = [d for d in dns if d not in ("tests", "__pycache__", "typings")]
            for f in fs:
                if f.endswith(".py"):
                    yield os.path.join(dp, f)


def _chain(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return list(reversed(parts))
    return None


def inventory(paths):
    uses = OrderedDict()   # name -> [locations]
    chains = OrderedDict()
    for path in _files(paths):
        src = open(path, encoding="utf-8").read()
        try:
            tree = ast.parse(src)
        except SyntaxError as e:  # pragma: no cover
            print("SYNTAX ERROR", path, e, file=sys.stderr)
            continue
        alias = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.split(".")[0] in ROOTS:
                        alias[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] in ROOTS:
                for a in n.names:
                    alias[a.asname or a.name] = n.module + "." + a.name
        rel = os.path.relpath(path, ROOT)
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute):
                if n.attr[:1].isupper() and not n.attr.isupper():
                    uses.setdefault(n.attr, []).append("%s:%d" % (rel, n.lineno))
                c = _chain(n)
                if c and c[0] in alias:
                    full = ".".join([alias[c[0]]] + c[1:])
                    chains.setdefault(full, []).append("%s:%d" % (rel, n.lineno))
    return uses, chains


def main(argv):
    paths = [os.path.join(ROOT, p) for p in (argv or ["rhino", "ui"])]
    members, qual = _stub_index()
    uses, chains = inventory(paths)
    # keep only maximal chains
    keys = list(chains)
    maximal = [k for k in keys if not any(o != k and o.startswith(k + ".") for o in keys)]
    print("## Fully-resolved module chains (%d)\n" % len(maximal))
    print("| chain | in 7.7 stubs | first use | uses |\n|---|---|---|---|")
    for k in sorted(maximal):
        parts = k.split(".")
        found = any(".".join(parts[:i]) in qual for i in range(len(parts), 1, -1) if i == len(parts))
        print("| `%s` | %s | %s | %d |" % (k, "yes" if found else "**no**", chains[k][0], len(chains[k])))
    print("\n## PascalCase member names (%d)\n" % len(uses))
    print("| name | in 7.7/Eto stubs (classes) | first use | uses |\n|---|---|---|---|")
    for name in sorted(uses):
        where = sorted(members.get(name, []))
        s = ", ".join(w.split(".")[-1] for w in where[:4]) + (" …" if len(where) > 4 else "")
        print("| `%s` | %s | %s | %d |" % (name, s if where else "**not in stubs**", uses[name][0], len(uses[name])))


if __name__ == "__main__":
    main(sys.argv[1:])
