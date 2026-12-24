# core/ — the diff engine behind Redline for Rhino

Pure Python. It uses only the standard library and runs on Python 3.9+, which is Rhino 8's CPython. It does not import
Rhino. It compares two **snapshots** of a Rhino document, a baseline (the checkpoint) and the current state, and
returns a **review**: a list of human-readable changes. A designer can accept or reject each change. It also turns those
decisions into document operations and a new baseline.

```
core/
  model.py     ObjectRecord, Snapshot, Step, Change, Review (dataclasses, to_dict/from_dict, JSON)
  diff.py      compute_review(): 4-stage matching, change classification, summaries, greedy pairing
  geometry.py  tolerant comparisons, shape-signature equality/bucketing, preview-mesh rigid-motion tests, phrasing
  plan.py      plan_ops(), advance_baseline()
  session.py   ReviewSession (checkpoint / refresh / decide / plan / commit / JSON)
  tests/       pytest suite (synthetic snapshots, no Rhino)
```

Run the tests from the repository root with `python -m pytest -q core/tests`. To check the syntax floor, run
`vermin -t=3.9- --no-tips core/`. vermin reports a minimum of 3.8, and the suite also passes on a real CPython 3.9.25.

## Inputs

An `ObjectRecord` is produced by the Rhino adapter (`rhino/adapter.py`). The engine reads only these fields:

| field | used for |
|---|---|
| `id` | stage 1 (same object) |
| `kind`, `geom_hash` | stage 2 (byte-identical geometry) |
| `attr_hash`, `layer`, `name`, `attrs` | attribute aspects. If `attr_hash` is empty, it is computed from layer + name + attrs |
| `shape_sig` | stage 3 (same shape elsewhere): a translation-invariant fingerprint (topology counts, sorted bbox dims, area, volume, length) |
| `bbox` | moves, sizes, pairing cost (bbox centre distance) |
| `preview` (optional) | vertex-level proof of translation, rotation or mirroring |

`payload` is opaque to the engine. It is only handed back inside `restore`/`replace` ops.

## Matching: four stages

Let `B` be the baseline objects and `A` the current objects.

1. **Same id.** For each id present in both, compare geometry and attributes (see Classification). Objects with no
   difference above tolerance count as `unchanged`.
2. **Identical geometry under a new id.** Rhino gives re-created objects new ids. This happens with a Grasshopper
   re-bake, or when an agent deletes and re-adds an object. The engine buckets the leftover removed and added objects
   by `(kind, geom_hash)`:
   - Equal `attr_hash`: the pair goes into `id_remaps`. **This is not a change**: the user sees nothing, and a reject
     has nothing to revert.
   - Different attributes: a `modified` change with `rematched=True` and only attribute aspects. Inside a bucket, exact
     attribute matches pair first. The rest pair greedily by an attribute-difference cost.
3. **Same shape elsewhere.** The leftovers are bucketed by `(kind, coarse key of shape_sig)`. In the coarse key,
   integers and strings are kept exactly, `dims` are quantised into cells of 50·tol, and other floats are dropped.
   Inside a bucket, objects are clustered by the tolerant `sig_equal`, and each cluster is paired greedily by the
   smallest bbox-centre distance. Each pair is then classified like stage 1:
   - a rigid shift gives "Moved …";
   - a rotation proven by the vertices gives "Rotated …";
   - no motion and equal attributes means a noisy re-creation, which goes into `id_remaps`.

   A **fallback pass** catches pairs whose dims straddle a cell boundary. It indexes the leftovers under every
   half-cell-shifted grid (2^len(dims) ≤ 16 keys per object), checks candidates with `sig_equal`, and pairs them
   greedily. Two signatures that are equal within tolerance always share at least one of these keys; a test checks
   this. The grid offset (0.37 cell) keeps cell boundaries off "round" dimensions, because dims are multiples of tol.
4. **Everything else** is `added` or `removed`.

All pairing is **deterministic**. Inputs are sorted by id, and ties are broken by `(distance², removed id, added id)`.
It never uses an object twice. A randomised invariant test checks that every baseline and current object is accounted
for exactly once.

### Greedy nearest pairing at scale

`greedy_nearest()` computes the exact **global greedy** matching: take the closest free pair, remove both objects, and
repeat. That is the same result as sorting every edge. Above 4,096 candidate pairs it does not build all n² edges:

- It builds a uniform 3D grid over the added objects' centres. The cell size is about the volume per point. "Flat"
  axes are dropped, so a city plan becomes a 2D grid.
- Each removed object gets its exact k = 8 nearest free neighbours. The search walks Chebyshev shells of grid cells and
  stops once the k-th distance is below the shell radius.
- A heap holds, for each removed object, its best still-free candidate. Popping the minimum gives the global greedy
  choice. When an object's candidates are all taken, its kNN is recomputed among the remaining objects.

Taken objects only ever leave the set. So an object's first free candidate is always its true nearest free neighbour,
and the result is identical to brute force; property tests check this on random and degenerate inputs. Cost is about
O(n log n) for typical layouts.

## Classification of a pair (before `b`, after `a`)

Geometry gets at most one aspect: `geometry` or `transform`.

| condition | result |
|---|---|
| `geom_hash` equal | no geometric change |
| different `kind` | `geometry`: "Changed curve → brep" |
| `shape_sig` equal and bbox extents equal within tol | rigid shift `d` = mean displacement of the bbox corners. If every axis of `d` is within tol, it is **float noise**, so unchanged. Otherwise `transform` with `translation=d`: "Moved 3.20 m east (+x), 1.00 m up". If the preview vertices are available and contradict a pure shift (for example an in-place 180° rotation or a mirror), it is `transform` with no translation, and the summary comes from the rotation test |
| `shape_sig` equal, extents different | `transform`: rotation. With previews: "Rotated 90° counter-clockwise in plan; center moved …". Without previews: "Rotated in plan (footprint 10 × 20 m → 20 × 10 m)" |
| `shape_sig` different, but the preview vertices prove a rigid motion about a vertical axis | `transform`: "Rotated 15° counter-clockwise in plan". This is needed because `dims` are sorted *axis-aligned* extents, which change under any rotation that isn't a multiple of 90° |
| otherwise | `geometry`. The summary is "Height 24.0 → 30.4 m" if only the z extent changed, "Scaled ×1.25" if the scale is uniform, "X extent 10.0 → 12.0 m" if one axis changed, "Size a × b × c → …" otherwise, or "Geometry edited (volume 1,000 → 900 m³)" if the bbox is the same |

When there is no `shape_sig` at all, the engine only claims a move if the preview vertices confirm it. Otherwise it
reports "Geometry changed (bounding box moved …)".

**Rotation test (`plan_rotation`).** The engine takes corresponding preview vertices, up to 2,000 samples. It checks
that z is a pure shift. Then it solves the 2D orthogonal Procrustes problem in closed form,
θ = atan2(Σ p×q, Σ p·q) on centred coordinates, and accepts θ only if every vertex fits within 2·tol. It also tries the
mirrored configuration, which gives "Mirrored in plan". Positive angles are counter-clockwise in Rhino's Top view.

**Tolerance.** `tol` is taken from the argument, then `current.tolerance`, then `baseline.tolerance`, then 1e-3.
Non-positive values are ignored. Shape-signature numbers are compared with tolerances that depend on the key:

- lengths and dims: 1.5·tol, since dims are "rounded to tol" and neighbours can differ by one quantum;
- areas: max(tol², 1e-5 relative);
- volumes: max(tol³, 1e-5 relative);
- integers (topology counts): exactly.

**Attributes** are compared only when `attr_hash` differs. Each difference becomes an aspect:

| aspect | example summary |
|---|---|
| `layer` | "Layer Massing → Retail" |
| `name` | 'Renamed "A" → "B"', 'Named "Tower"' |
| `color` | `color` + `color_source`: "Color by layer → #ff8c00" |
| `user_strings` | 'User text program: "office" → "retail"' or "User text: +far, -zone" |
| `attributes` | everything else: "Hidden", "Locked", "Material -1 → 3" |

If the hash differs but no visible field does, the change is reported as "Attributes changed".

**Units** in summaries come from `snapshot.units`. "Meters", "UnitSystem.Millimeters" and "ft" are all understood. The
precision adapts to the size: 3.20 / 24.0 / 140 / 1,500.

## Steps and ordering

`step_id` is the **last** step whose `touched` list contains `after_id`. If none does, it is the last step containing
`before_id`. Otherwise it is `None`. Changes are sorted by:

1. step order, with no-step changes last;
2. type: added, modified, removed;
3. layer, then name, then id.

They are then numbered c1…cN. `Review.unchanged` **excludes** `id_remaps`.

## Decisions → operations → new baseline

`plan_ops(review, decisions, baseline, current=None)` emits ops only for **rejected** changes:

| change | op(s) |
|---|---|
| added | `{"op":"delete","id":after_id}` |
| removed | `{"op":"restore","record":before}`: re-add with the original id |
| modified, same id | `{"op":"replace","id":after_id,"record":before}` |
| modified, `rematched` | `delete` after_id **and** `restore` before. So the original id comes back, together with any references to it |

Every op carries its `change_id`, so one change can produce two ops. Ops are sorted deletes → replaces → restores,
which is stable in change order. If `current` is given, deleting or replacing an object that is already gone is skipped.

`advance_baseline(baseline, current, review, decisions)` builds the new baseline:

- accepted changes take the current record;
- rejected and undecided changes keep the baseline record;
- unchanged objects are refreshed from `current`;
- id remaps are re-keyed to the new id.

After the executor applies the ops, diffing the new baseline against the document shows exactly the undecided changes.
A randomised test checks this for a mix of decisions.

## ReviewSession

```python
s = ReviewSession(); s.checkpoint(snapshot)          # RedlineStart
s.refresh(snapshot, steps)                           # Redline
s.decide("c3", "reject"); s.decide_all("accept", step_id="s2"); s.pending()
ops = s.plan(); apply_ops(doc, ops)                  # executor: one undo record
s.commit(snapshot_after_apply)                       # decided changes leave the review
text = s.to_json(); s = ReviewSession.from_json(text)
```

Decisions are stored by `change_id`, as the contract requires. On `refresh()` they are carried over by a **stable key**:
`type|before_id|after_id|after geom_hash|after attr_hash`.

- If change ids are re-numbered (for example, a new step adds changes earlier in the list), the decision still applies
  to its change.
- If a change disappears, its decision is dropped.
- If the agent edits an object *again*, its after-state hash changes. A decision taken on the earlier state is dropped,
  so the new state has to be reviewed again.

## Performance

These timings are for `compute_review` on 20,000 objects (`tests/test_performance.py`). The changes in that test are:

- 3,000 modified, including 2,000 identical windows deleted and re-created 0.3 m higher under new ids (all stage-3
  greedy pairs);
- 2,000 re-bakes;
- 500 added and 500 removed.

| interpreter | `compute_review` | refresh + accept all + commit |
|---|---|---|
| CPython 3.13 | ~0.2 s | ~0.25 s |
| CPython 3.9.25 (Rhino 8's version) | ~0.3 s | ~0.35 s |

The run was on a shared 2-core sandbox. Pairing 5,000 identical, scattered, re-created columns takes about 0.3–0.4 s.
Cyclic GC is paused during `compute_review`, because large snapshots holding preview meshes otherwise make GC passes
dominate.

## Known limitations

- Rotation and mirror detection needs preview meshes whose vertices **correspond** (same count and order) before and
  after. Without them, rotations by angles that aren't multiples of 90° are reported as size changes (`geometry`).
  Rotations about non-vertical axes are reported as `transform` "Rotated / reoriented" (shape signature equal) or as
  `geometry`.
- Stage 3 pairs by distance only. If an agent deletes N identical objects and creates N identical ones far away, they
  are shown as moves, which is correct as a net effect. Rejecting them restores the originals.
- A real edit that preserves `shape_sig` and the bbox can't be told apart from float noise when previews are missing or
  were re-meshed with a different vertex count. The adapter's `geom_hash` should therefore be computed from geometry
  that is not rounded too coarsely.
- Stage 2 pairs objects with the same `geom_hash` that sit at the same position. Several coincident duplicates pair
  deterministically by id, which is an arbitrary but stable choice.
