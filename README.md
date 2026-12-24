# Redline for Rhino

**See what the AI changed. You decide what stays.**

AI agents can now edit a Rhino model directly. Redline is a plug-in that lists every change they made, checks it against
your project's rules, and lets you accept or reject each one. Fixed rules do the checking and a person makes the call.
There is no AI in the plug-in: no API key, and the checks run on your computer.

![A review of a scripted agent's edits to Marsh Yards, a fictional district](docs/img/marsh_yards_review.png)

## What it does

**Review.** Run `RedlineStart`, let the agent work, run `Redline`.

- Every change in plain language, grouped by the agent's steps, with ghosts in the viewport
- The rules each change breaks, with the measured value and the limit:
  *"Townhouse MY-P1A-2 is 69 ft tall within 60 ft of Alder Street (cap 40 ft)"*
- What it breaks further down the line: move a street, and see which parcels lose their frontage
- Accept or reject one by one. Every reject is a single Undo step and restores the original object, ID included
- `RedlineFeedback` turns what failed into plain text for the agent's next attempt

**Headroom.** Run `RedlineHeadroom` to ask the opposite question: how much more housing do the rules leave room for, and
which one is in the way?

- A slider per limit: heights, phase caps, total floor area, FAR
- Drag one, and the number of homes and a preview in the viewport follow
- It tells you when added floors lift a building over a **building-code height** (high-rise rules, the end of light wood
  framing), and can look for a scheme that avoids it
- *Apply and review* adds the floors in one Undo step and sends them through the review

![The review panel and the Headroom panel](docs/img/panels.png)

*Both panels, captured in Rhino 9 during a test on a real master plan. The model in this repository is fictional.*

## Try it

Needs Rhino 8 or 9. Nothing to compile or install besides the scripts.

1. Clone or download this repository.
2. In Rhino, run `ScriptEditor`, open `rhino/install.py` and press Run. It registers the commands below.
3. Open `scenarios/s6_marsh_yards/before.3dm` and run `RedlineStart`.
4. Give your agent the text in `scenarios/s6_marsh_yards/BRIEF.md`, or run `agent_yield_scripted.py` from the same folder
   three times to play a scripted one.
5. Run `Redline`.

| Command | |
|---|---|
| `RedlineStart` / `RedlineStop` | take a checkpoint and start recording / stop |
| `Redline` | review what changed since the checkpoint |
| `RedlineAcceptAll` / `RedlineRejectAll` | decide everything that is still pending |
| `RedlineFeedback` | copy the feedback for the agent |
| `RedlineHeadroom` | open the Headroom panel |
| `RedlineApproveStage` | record a design stage as approved |
| `RedlineExport` | write the review as an HTML report, with a process book of redlined plans |

The report behind the picture above: [review](docs/examples/marsh_yards-redline.html) and
[process book](docs/examples/marsh_yards-redline-process-book.html). Download them to open them.

## The test cases

**Marsh Yards** (`scenarios/s6_marsh_yards`) is an invented 84-acre rail-yard redevelopment in a US city: four phases, 104
buildings, 5.6 million sf, houses across the street and a creek that floods. Its 13 rules in
`urban/presets/us_phased_master_plan.json` copy the *kind* of limits a negotiated approval sets, not any real project's.
Everything in it is drawn by `scenarios/marsh_yards.py`.

The other scenarios are smaller or metric: a 50-object block (`s1` to `s3`) and an illustrative live-work district
(`s4_district`).

## Your own project

Rules are data. Copy a preset, change the numbers and the sources, and name it in the document user text `ud.preset`.
Elements carry their meaning as Rhino user text (`ud.role`, `ud.landuse`, `ud.phase`...) or by layer.
[urban/README.md](urban/README.md) lists the keys and rule types.

## How it works

```
RedlineStart --> snapshot of every object (geometry hash, layer, name, user text, restore data) + event recorder
agent works
Redline -------> diff: same ID, re-baked copy, delete-and-re-add, or a real change
                 rules: before and after, each failure traced to the change that caused it
                 panel + ghosts; decisions run as single Undo records
RedlineHeadroom -> one integer per building (floors added), solved exactly under the same rules
```

- `core/` the diff engine, `urban/` rules, metrics and the Headroom solver: plain Python, standard library only
- `rhino/` RhinoCommon adapter, recorder and commands; `ui/` panels, viewport drawing, reports
- `fakerhino/`, `e2e/` an in-memory Rhino for tests; `tools/headroom.py` a second solver (SciPy) that checks the first

```
pip install "rhino3dm>=9" shapely pytest
python -m pytest -q
```

## Limits

- The rules here test zoning and framework questions: floor area, height, open space, frontage, flood levels. They do not
  judge design quality, and nothing here checks shadow, wind, traffic or affordability.
- Headroom only adds floors to existing residential footprints. The code heights are a flag, not a code review.
- Raising a cap in the panel is arithmetic. In a real city it is an amendment, with everything that involves.
- Used live in Rhino 9 on a Mac. Rhino 8 and Windows are covered only by tests against a stand-in for Rhino, and so is
  the Marsh Yards model.
- Layers, materials and block definitions are not reviewed yet, only objects.

## Credits

Designed and directed by Lijing Yu, urban designer.

MIT license, see [LICENSE](LICENSE). Rhino is a registered trademark of Robert McNeel & Associates; this is an independent
project. The HTML report loads [three.js](https://threejs.org) (MIT) from a CDN.
