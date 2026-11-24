# 07 — thermal expansion across two apps (MultiApps)

The Phase 6 example. It solves example 03's problem as **two MOOSE apps**. The main app
solves heat conduction. A sub-app solves the mechanics, after a transfer has copied the
temperature into it. Decision D17 describes the design.

| | |
|---|---|
| Main app (`case.i`) | `heat_transfer`: steady conduction, `left` = 300 K, `right` = 500 K |
| Sub-app (`mechanics.i`) | `solid_mechanics`: small strain, thermal-expansion eigenstrain driven by an auxiliary `T` |
| MultiApp | `[MultiApps/mechanics]`, a `FullSolveMultiApp` run at `timestep_end`, after the conduction solve |
| Transfer | `[Transfers/temperature_to_mechanics]`, a `MultiAppCopyTransfer` of `T` into the sub-app's `T` |
| Mesh | `GeneratedMesh`, 20 × 4 × 4 hexahedra, identical in both apps (a copy transfer needs that) |
| Supports | `disp_x = 0` on `left`, `disp_y = 0` on `bottom`, `disp_z = 0` on `back` |

## How it is written

`study.json` keeps its usual top-level keys for the main app. It adds a `subapps` object,
and each entry in it is a study of its own, without `name`:

```json
"blocks": {
  "MultiApps": { "mechanics": { "type": "FullSolveMultiApp", "input_files": "mechanics.i", ... } },
  "Transfers": { "temperature_to_mechanics": { "type": "MultiAppCopyTransfer", ... } }
},
"subapps": {
  "mechanics": { "mesh": ..., "physics": [ { "type": "solid_mechanics", ... } ], ... }
}
```

The bridge generates `input/mechanics.i` beside `input/case.i`. It round-trips both files
through the pinned `pyhit` and copies both into the run folder. MOOSE looks for
`input_files` beside the main input, so that's where they have to be. The bridge also
refuses a `[MultiApps]` that runs an input the study doesn't declare, and a declared
sub-app that no `[MultiApps]` runs.

## Running it

```bash
python3 -m moosebridge run tests/examples/07_multiapp_thermal_expansion
```

Measured in the pinned container, 2026-11-24:

```
postprocessors (final step, time = 1):
  T_max  500
  T_min  300

sub-app mechanics0 postprocessors (final step, time = 1):
  disp_x_max    0.00120846
  vonmises_max  3.04262e+07
```

These are the same numbers example 03 gets solving both physics in one input. That's
expected, because a steady one-way coupling is the same problem. So any difference
between the two examples would come from the plumbing, not the physics.

## What the run folder holds

```
case.i                  the main input that was solved
mechanics.i             the sub-app input, beside it
case_out.e  case_out.csv                  the main app's results: T
case_out_mechanics0.e  case_out_mechanics0.csv   the sub-app's results: disp_*, vonmises_stress
moose.log               both apps' output; sub-app lines are prefixed "mechanics0:"
```

MOOSE names a sub-app's output `<main output>_<MultiApp name><instance index>`, which is
why it is `mechanics0`.

## Viewing it in ParaVis

Use *File ▸ Open ParaView File…* and open `case_out_mechanics0.e` for the displacement and
stress, or `case_out.e` for the temperature. Both are steady results, so press the VCR's
**last frame** button first (see `docs/quick-facts.md`, "A Steady run writes TWO time
steps"). The dock doesn't edit sub-apps yet; set them up in `study.json` and run from the
CLI.
