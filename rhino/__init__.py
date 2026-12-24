"""Redline for Rhino — RhinoCommon layer (adapter, recorder, executor, state, commands).

Modules here import RhinoCommon (`Rhino`, `System`, `scriptcontext`) and therefore only run inside
Rhino 8/9 (CPython 3.9 via pythonnet) or under the fake RhinoCommon in `fakerhino/` (tests).
This package file itself imports nothing from Rhino so `import rhino` is always safe.
"""
# submodules: adapter, recorder, executor, state, controller, cli, commands_impl, installer
