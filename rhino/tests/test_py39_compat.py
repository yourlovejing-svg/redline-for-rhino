"""Rhino 8 ships CPython 3.9: rhino/ and fakerhino/ must not need anything newer (checked with vermin)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("vermin") is None, reason="vermin not installed")
def test_vermin_min_version_is_39_or_lower():
    targets = [os.path.join(ROOT, "rhino"), os.path.join(ROOT, "fakerhino")]
    out = subprocess.run(["vermin", "-t=3.9-", "--no-tips", "--eval-annotations", "--violations"] + targets,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr


def test_launchers_compile_as_python39_syntax():
    # compile() with the running interpreter is a weaker check; vermin above is the real one
    for name in os.listdir(os.path.join(ROOT, "rhino", "commands")):
        if name.endswith(".py"):
            path = os.path.join(ROOT, "rhino", "commands", name)
            compile(open(path, encoding="utf-8").read(), path, "exec")
    assert sys.version_info >= (3, 9)
