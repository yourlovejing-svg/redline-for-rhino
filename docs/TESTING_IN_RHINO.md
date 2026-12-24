# Testing Redline in Rhino — 15-minute checklist

Everything below has been tested *outside* Rhino (pure-Python core, a fake RhinoCommon, pyright against RhinoCommon
stubs, and an independent `.3dm` path; see the README). This checklist covers what only a real Rhino can prove.
Tick the boxes; anything that fails, note the step number + the command-line output and send it back.

Needs: Rhino 8 (SR 8.x, Windows or Mac) or Rhino 9 WIP. ~15 minutes. No internet needed except for the HTML report's
three.js (loaded from cdn.jsdelivr.net when the report is opened in a browser).

---

## 0. Install (2 min)

1. Put the repo folder somewhere **without** cloud-sync weirdness if possible (e.g. `C:\dev\agentreview`,
   `~/dev/agentreview`). Spaces in the path are OK.
2. In Rhino: `ScriptEditor` → File → Open → `rhino/install.py` → Run (F5).
   Expect: a message listing the aliases it created (`RedlineStart`, `Redline`, `RedlineAcceptAll`,
   `RedlineRejectAll`, `RedlineStop`, `RedlineExport`).
   - [ ] 0.1 install.py ran without error
   - [ ] 0.2 typing `Redl` on the command line autocompletes the aliases
3. Each alias runs `_-ScriptEditor _R "<repo>/rhino/commands/<Name>.py"` (official Rhino 8 macro syntax; the scripts
   start with the `#! python 3` language specifier).

## 1. Scenario 1 — "densify block 7" (the demo) (6 min)

1. File → Open `scenarios/s1_tower_proposal/before.3dm` (Open, not Import — the scenario relies on object GUIDs).
   - [ ] 1.1 50 objects, layers Context / Massing::Base / Massing::Towers / Streets / Open Space, units = meters
2. `RedlineStart`
   - [ ] 1.2 command line: *"Redline: checkpoint of 50 objects in N s. Recording changes …"* (note N)
3. Run the simulated agent **one step per command**, so each agent step becomes its own review step. Type this once:
   `_-ScriptEditor _R "<repo>/scenarios/s1_tower_proposal/simulate_agent_stepwise.py"`
   then recall it with **↑ + Enter** five more times (or paste the line from `stepwise_macro.txt` after replacing
   `<repo>`). Each run prints *"Simulated agent: step k of 6 done"*; the 6th prints the EXPECTED summary.
   - [ ] 1.3 six runs, no Python error. (Running `simulate_agent_in_rhino.py` instead does all 6 steps in ONE command —
         also fine, but then the review shows a single step "Script editor (Move, Delete, Rotate)".)
   - If a run stops with *"Rhino did not run '_Move' synchronously"*: reopen before.3dm, start again from step 2, and set
     `USE_RHINO_COMMANDS = False` at the top of the script (then the moves are done via RhinoCommon). Note it in the report.
4. `Redline`
   - [ ] 1.4 the Redline panel opens (it may open *behind* the ScriptEditor window — check); header **11 changes:
         3 added · 1 removed · 7 modified**
   - [ ] 1.5 changes grouped in **6 steps** (labels like "Script editor", "… (Move)", "… (Delete)", "… (Rotate)")
   - [ ] 1.6 summaries: "Moved 4.00 m east (+x)", "Moved 3.50 m south (-y)", "Height 18.0 → 33.0 m",
         "Layer Massing::Base → Massing::Towers", "Color by layer → #ff8c00", 'Renamed "Tower 1" → "Tower 1 (existing)"',
         "Rotated 15° counter-clockwise in plan"
   - [ ] 1.7 viewport ghosts: towers green, building C red ghost, D/E orange with faint red old position
   - [ ] 1.8 **no** change listed for Building A, Building B or the terrain (the agent touched them with float noise)
   - [ ] 1.9 clicking a row (or J/K) zooms to / highlights that object while the panel stays responsive
5. In the panel, click ✕ (Reject) on **Tower T3** (140 m, across the east street) and on **Deleted Building C**.
   - [ ] 1.10 T3 disappears immediately; Building C reappears in place
   - [ ] 1.11 `SelId` → paste `d1ad388a-d5a1-5bbf-b69e-a230e3ce1aec` selects Building C (**original GUID kept**)
   - [ ] 1.12 Ctrl+Z once → Building C is gone again (each reject is its own undo step); Ctrl+Y → it is back
6. Click **Accept all**.
   - [ ] 1.13 every row shows a decision; ghosts of accepted changes fade
   - [ ] 1.14 run `Redline` again → *"no changes since the checkpoint"* (accepted changes moved into the baseline)
7. `RedlineExport` → the HTML opens in your browser.
   - [ ] 1.15 3D view loads (needs internet for three.js), Before / After / Changes toggle works, T3 shows as a dashed
         "reverted" trace, and only the file name (not your folder path) appears
8. Optional: reopen before.3dm, `RedlineStart`, run the stepwise script 6×, `RedlineRejectAll` → answer Yes.
   - [ ] 1.16 model back to the checkpoint; **one** Ctrl+Z brings all 11 agent changes back

## 2. Scenario 2 — Grasshopper re-bake + bollards (3 min)

1. Open `scenarios/s2_grasshopper_rebake/before.3dm` → `RedlineStart` →
   `_-ScriptEditor _R "<repo>/scenarios/s2_grasshopper_rebake/simulate_agent_in_rhino.py"` → `Redline`
   - [ ] 2.1 **3 modified** (bollards, shown as moved ~30 m north, marked re-matched), **0 added / 0 removed**
   - [ ] 2.2 the 5 re-baked trees are **not** listed as changes (at most mentioned as re-created / same geometry)
2. Reject one bollard move.
   - [ ] 2.3 the new bollard disappears and the old one is back at y = 27 with its **original** GUID

## 3. Scenario 3 — noise only (1 min)

1. Open `scenarios/s3_noise_only/before.3dm` → `RedlineStart` → run its `simulate_agent_in_rhino.py` → `Redline`
   - [ ] 3.1 **0 changes** ("No changes" / everything unchanged), even though every building was touched

## 4. Real agent (4 min) — the part that matters for the demo

Pick whichever you have:

**A. An MCP client via Rhino MCP**
1. Make sure the Rhino MCP plug-in is running in Rhino and your MCP client is connected (its own instructions).
2. Open `scenarios/s1_tower_proposal/before.3dm` → `RedlineStart`.
3. Prompt the agent: *"In this Rhino model, add two towers on layer Massing::Towers in block 7, raise Building F by
   15 m, and move Building D 4 m east. Use Python scripts or Rhino commands, whatever you prefer."*
4. `Redline`
   - [ ] 4.1 every edit the agent made appears; nothing it didn't make appears
   - [ ] 4.2 steps are labeled by how the agent did it (e.g. its script runs or `_Move`)
   - [ ] 4.3 reject one, accept the rest; Ctrl+Z / Ctrl+Y behave as in 1.12

**B. RhinoAI panel (Rhino 9 WIP)** — same prompt, same checks 4.1–4.3. Note how RhinoAI's edits appear as steps
(command names, script runs, or "unknown" source); this tells us how to label them.

## 5. Robustness spot checks (optional, 2 min)

- [ ] 5.1 Run `Redline` twice in a row: second run does not duplicate ghosts or panels
- [ ] 5.1b Dark mode (Options → Appearance): panel text readable
- [ ] 5.2 Close the panel, run `Redline` again: panel comes back with the same decisions
- [ ] 5.3 `RedlineStop`: ghosts disappear, no more events recorded (Python errors in the command line = fail)
- [ ] 5.4 Open a *different* file while a review is active, then come back: no crash, review states which document it belongs to
- [ ] 5.5 Units: set the model to millimeters, repeat scenario 3 — still 0 changes

## What to send back
- The ticked list, the command-line history (`CommandHistory` → copy) and a screenshot of the panel after step 1.4.
- Any Python traceback in full.

## 6. Scenario 4 — Manila-region district, design-intent review (6 min)

The plug-in now knows what the objects *mean*. This scenario is a 65 ha live-work district drawn stage by stage
(base, big idea, zones, open space, streets, parcels, land use, buildings) with `ud.*` user text on all 382 objects.

1. Re-run `rhino/install.py` once (adds `RedlineFeedback`, `RedlineApproveStage`, `RedlineDistrictDemo`).
2. Open `scenarios/s4_district/before.3dm`. Run `RedlineStart`.
3. Run `RedlineDistrictDemo` (the scripted "yield-maximising" agent: 4 steps — narrows green finger GF-3, adds two
   riverside towers, moves Collector 2 by 12 m, rezones three parcels to heavy industry).
4. Run `Redline`. Expect in the panel:
   - a **Design intent** box: "5 design rules broken, 4 warnings, 25 downstream elements broken and 158 to re-check";
     ✕ R01 Green finger GF-3 narrows to 18.0 m (minimum 25 m), ✕ R03 … R05 … R11, ! R09 R10 R13 R14;
   - each row shows its meaning ("GF-3 narrowest width 35.0 m → 18.0 m") and its consequence in red / amber;
   - the button reads **Accept safe**; the filter **Issues 7**.
   - Viewport: red dots with the rule number at each problem (the pinch, the towers, the parcels without frontage),
     broken parcels outlined red. Click the Collector 2 row: its 24 broken parcels red, the ones to re-check dashed amber.
5. Click **Accept safe** → 3 changes kept, 4 left. Reject the four (✕). Run `Redline` → no changes left.
6. `RedlineFeedback` → text in the command line and on the clipboard; paste it into RhinoAI.
7. `RedlineApproveStage` → pick *OpenSpaceStructure*. `RedlineExport` → the 3D report **and**
   `…-process-book.html` (before / after plans redlined, stage by stage, every change with its consequences).

Report: screenshots of the panel with the intent box, the viewport with rule dots, and the process book.
