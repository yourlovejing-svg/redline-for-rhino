# urban/ — the design-intent layer

Redline's core tells you **what objects** an agent changed. This package tells you **what that does to the
design**: which stage the change belongs to, which design rules it breaks, and which later-stage elements it leaves
broken or in need of a re-check. Pure Python, standard library only (runs inside Rhino 8's CPython 3.9).

```python
from urban import Preset, compute_intent_review
intent = compute_intent_review(review, baseline, current, Preset.load("greenfield_mixed_use"))
intent.headline()                 # "5 design rules broken, 4 warnings, 25 downstream elements broken and 158 to re-check"
intent.notes["c1"].sentences      # ["GF-3 area 1.61 ha → 0.83 ha (-49%)", "GF-3 narrowest width 35.0 m → 18.0 m"]
intent.notes["c1"].breaks         # R01 "Green finger GF-3 narrows to 18.0 m (minimum 25 m)", R10 open space 17 % < 18 %
intent.notes["c4"].downstream_text  # "24 parcels broken, 40 parcels to re-check, 64 buildings to re-check, 16 blocks to re-check"
```

## How a model carries meaning

Every element that matters gets Rhino **user text** (Properties > Attribute User Text) — the agent, a generator or the
designer writes it; layers `UD::05_OpenSpace`, `UD::07_Parcels`, … work as a fallback.

| key | example | used for |
|---|---|---|
| `ud.id` | `P-1-3a-2` | stable id that survives re-bakes and GUID changes |
| `ud.role` | `parcel`, `green_finger`, `street`, `building`, `riverfront_park`, `flood_zone`, `zone`, `site` | rules |
| `ud.stage` | `S7_parcels` | stage membership (defaults from the role) |
| `ud.class` | `collector`, `employment` | street class, zone kind |
| `ud.landuse` | `residential`, `mixed_use`, `light_industrial`, … | program rules, compatibility |
| `ud.typology`, `ud.floors` | `townhouse`, `3` | gradient, height caps, typology ↔ land use |
| `ud.width` | `20` | street right-of-way (centreline curves) |
| `ud.derived_from` | `B3-2a;ST-C2` | lineage: what this element was generated from |
| `ud.parcel` | `P-1-3a-2` | the parcel a building stands on |

Plan geometry is read from the snapshot Redline already takes (closed curves and hatches → exact outlines,
solids → plan hull + height). No extra Rhino calls.

## Modules

| module | what it does |
|---|---|
| `geom2d.py` | dependency-free plan geometry: distances, overlap area (exact for convex, sampled otherwise), minimum width with pinch point, hulls, oriented boxes, planar street graphs, Dijkstra, Spearman |
| `elements.py` | `Element` / `UrbanModel` from a snapshot; street network |
| `preset.py` | project-type presets (stages as a dependency graph, rules, assumptions) + firm-profile overrides |
| `rules.py` | 13 rule kinds; each result names the offending elements and a plan point to show |
| `metrics.py` | open space, GFA by use, FAR, homes / residents / jobs (indicative), intersection density |
| `semantic.py` | plain-language deltas, parcel split / merge detection, network structure deltas |
| `impact.py` | downstream impact: lineage graph + validity predicates (street through a parcel, lost frontage, building outside its parcel, typology vs land use) |
| `intent.py` | puts it together per change: meaning, rules it breaks or fixes (attributed to the change that caused them), downstream impact, stage summary |
| `ledger.py` | `<model>.udx.json` decision log (decisions with reasons, stage approvals) and the feedback text for the agent's next attempt |

## Presets and firm profiles

`presets/us_phased_master_plan.json`: 13 rules of a phased US master-plan approval in feet and square feet (phase caps,
total floor area, FAR, height bands, flood elevation). `assumptions.code_steps` lists the building-code heights the
Headroom panel watches. Used by the fictional Marsh Yards scenario.

`presets/greenfield_mixed_use.json` — 9 stages (base → analysis → big idea → zones → open space → streets → parcels →
land use → buildings) and 14 rules with sources (LEED v4 ND, ITDP, 3-30-300, the big idea, the firm stance, the
client program). Thresholds are data: a firm profile overrides them without code
(`profiles/example_studio.json`). Point a model at them with document user text `ud.preset` / `ud.firm_profile`.

Attribution of a failure to a change, in order: the change touched an element named in the failure → the failure is
on an element the change broke downstream → the change is within 25 m of the failure point → (district-wide rules)
changes to the roles the rule reads.

## Tests

`python -m pytest -q urban/tests ui/tests/test_intentview.py e2e/test_e2e_district.py` — geometry kernels, every rule
kind on synthetic cases, the s4 district end to end (also through the real plug-in on fakerhino).
