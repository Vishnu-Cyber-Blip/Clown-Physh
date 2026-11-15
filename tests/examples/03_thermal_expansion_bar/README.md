# 03 — thermal expansion of a bar

The Phase 4 example: **two physics in one solve**. A steel bar, 1.0 × 0.1 × 0.1 m, is held
at 300 K on its left end and 500 K on its right. Heat conduction gives the temperature
field; thermal expansion turns that temperature into strain; the bar grows.

| | |
|---|---|
| Physics | `thermo_mechanical` — steady conduction + quasi-static small-strain elasticity |
| Coupling | thermal-expansion eigenstrain, in a single MOOSE input (decision D13) |
| Mesh | `GeneratedMesh`, 20 × 4 × 4 hexahedra (as examples 01–02, decision D5) |
| Temperature | `left` = 300 K, `right` = 500 K, stress-free at 300 K |
| Supports | `disp_x = 0` on `left`, `disp_y = 0` on `bottom`, `disp_z = 0` on `back` |

The supports stop the bar from drifting without stopping it from growing.

## Running it

```bash
python3 -m moosebridge run tests/examples/03_thermal_expansion_bar
```

Measured in the pinned container:

```
T_max         500
T_min         300
disp_x_max    0.00120846
vonmises_max  3.04262e+07
```

`disp_x_max` is the number to look at. If it reads exactly `0`, the coupling has been lost:
MOOSE ignores the expansion material without any message when the mechanics action does not
name it (`eigenstrain_names`), and the solve still converges.

## Looking at it in ParaVis

Open `runs/<timestamp>/case_out.e` from `/mnt/d/studies/03_thermal_expansion_bar/` in
ParaVis and press the **last frame** button — a steady run stores the initial state first
and the solution second. The file carries `T`, `disp_x`, `disp_y`, `disp_z` and
`vonmises_stress`; colour by `T` for the gradient, or apply *Warp By Vector* on the
displacements (scale by a few hundred) to see the bar lengthen.

## What `study.json` adds over examples 01 and 02

- one `physics` entry of type `thermo_mechanical`, with `stress_free_temperature`;
- one material carrying both sets of properties plus `thermal_expansion_coefficient`;
- boundary conditions on `T` **and** on the displacements, side by side.
