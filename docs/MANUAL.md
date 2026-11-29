# Clown Physh user manual

This manual covers how to set Clown Physh up and use it, from your first run to a coupled
study.

It assumes SALOME, Docker and the MOOSE image are already installed. If not, start with the
**[installation guide](INSTALL.md)**.

**Contents**
1. [Get Clown Physh](#1-get-clown-physh)
2. [First run, from the command line](#2-first-run-from-the-command-line)
3. [How a study is organised](#3-how-a-study-is-organised)
4. [Add the dock to SALOME](#4-add-the-dock-to-salome)
5. [A study from start to finish in SALOME](#5-a-study-from-start-to-finish-in-salome)
6. [Templates](#6-templates)
7. [Going beyond the forms: any MOOSE block](#7-going-beyond-the-forms-any-moose-block)
8. [Running in parallel](#8-running-in-parallel)
9. [Looking at results](#9-looking-at-results)
10. [Command reference](#10-command-reference)

---

## 1. Get Clown Physh

Inside your Ubuntu / WSL2 terminal:

```bash
git clone https://github.com/Vishnu-Cyber-Blip/Clown-Physh.git
cd Clown-Physh
python3 -m pytest tests/unit -q      # about 600 tests, ~30 s, no SALOME or Docker needed
```

There is nothing to `pip install`. Clown Physh runs straight from the folder with
`python3 -m moosebridge …`.

**Where studies live.** By default, new studies go under `/mnt/d/studies`. To use another
folder, set:

```bash
export MOOSEBRIDGE_STUDIES_ROOT=~/studies    # add to ~/.bashrc to keep it
```

---

## 2. First run, from the command line

Prove the whole chain before touching the GUI:

```bash
python3 -m moosebridge run tests/examples/01_plate_conduction
```

This command:
1. generates the MOOSE input
2. checks it with MOOSE's own parser and input check
3. solves it in the container
4. prints a summary

The expected result is `T_max = 500`, `T_min = 300`. Each run gets its own folder,
`runs/<timestamp>/`, which holds the input, the log and the results.

To see the summary again later:
```bash
python3 -m moosebridge report tests/examples/01_plate_conduction/runs/<timestamp>
```

---

## 3. How a study is organised

**One study = one folder.** Nothing is stored anywhere else.

```
my_study/
├── study.json          ← the whole set-up: mesh, physics, materials, BCs, solver, outputs
├── mesh/               ← the mesh (MED from SALOME, converted to Exodus automatically)
└── runs/
    └── 20261128T104009Z/
        ├── case.i      ← generated MOOSE input (with a header: tool version, study hash)
        ├── moose.log   ← full solver log
        ├── case_out.e  ← results (Exodus II, opens in ParaVis)
        └── case_out.csv← postprocessor values (forces, maxima, …)
```

A small `study.json`, for steady heat conduction across a plate meshed in SALOME:

```json
{
  "name": "plate",
  "units": "SI",
  "mesh": { "type": "file", "dim": 2, "file": "mesh/plate.med" },
  "physics": [
    { "type": "heat_transfer", "variable": "T", "initial_condition": 300.0,
      "material": "steel", "boundaries": ["clamped", "loaded"] }
  ],
  "materials": [
    { "name": "steel", "block": "plate",
      "thermal_conductivity": { "value": 45.0, "units": "W/(m*K)" },
      "specific_heat":        { "value": 460.0, "units": "J/(kg*K)" },
      "density":              { "value": 7850.0, "units": "kg/m^3" } }
  ],
  "bcs": [
    { "name": "hot",  "type": "dirichlet", "variable": "T", "boundary": "clamped", "value": 500.0, "units": "K" },
    { "name": "cold", "type": "dirichlet", "variable": "T", "boundary": "loaded",  "value": 300.0, "units": "K" }
  ],
  "executioner": { "type": "Steady", "solve_type": "NEWTON" },
  "postprocessors": [
    { "name": "T_max", "type": "NodalExtremeValue", "variable": "T", "value_type": "max" }
  ],
  "outputs": { "exodus": true, "csv": true }
}
```

### The one rule: group names are the contract
The names you give groups in SALOME's mesh module (SMESH) are the names MOOSE sees:
- a **volume group** (or a face group, in 2-D) becomes a MOOSE **block**: `"block": "plate"`
- a **face group** (or an edge group, in 2-D) becomes a MOOSE **boundary**:
  `"boundary": "clamped"`

So name your groups before you export, and use those exact names in the study. To list
what a mesh offers:

```bash
python3 -m moosebridge mesh my_study
```

**Naming tips:** use letters, digits and underscores, with no spaces. Make every boundary
group a group of faces, not of volumes.

---

## 4. Add the dock to SALOME

```bash
bash env/install_plugin.sh
```

This registers a small loader with SALOME's plugin manager. The code stays in the repo, so
after a `git pull` the dock picks up changes the next time SALOME starts.

Start SALOME (`cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC && ./salome`) and open
**Tools → Plugins → "MOOSE Bridge"**. The dock appears at the side of the window.

> If another tool already owns SALOME's plugin file, the script stops rather than
> overwriting it, and tells you how to use `SALOME_PLUGINS_PATH` instead.

---

## 5. A study from start to finish in SALOME

<!-- IMAGE SLOT: docs/images/manual_dock_steps.png — the dock with a mesh selected -->

1. **Geometry.** Build or import your CAD in **GEOM** or **SHAPER** (STEP and IGES import
   both work).
2. **Mesh.** In **SMESH**, mesh the shape. Then create **named groups**:
   - the solid or region: a volume group, e.g. `frame`
   - every surface where you will apply a load, a fixed support, a temperature or a
     flow: a face group, e.g. `fixed`, `seat_load`, `inlet`
3. **New study.** In the dock, click **New study** (or **Load template**) and pick your
   mesh. Then click **Export mesh to the study**. This writes the MED file the bridge can
   read and lists your groups.
4. **Physics.** Choose the physics (heat transfer, solid mechanics, or thermo-mechanical).
   Fill in **Physics settings** and **Properties** (materials per block).
5. **Boundary conditions.** Pick a boundary group, choose the condition, then click
   **Add this boundary condition**. Repeat for each boundary.
6. **Check.** First click **Validate**, which checks names, units and missing pieces. Then
   click **Check input with MOOSE**, which runs MOOSE's own input check in the container
   without solving.
7. **Run.** Click **Run**. Progress (time steps and residuals) comes from the live MOOSE
   log. **Cancel** stops the solve.
8. **Results.** Click **Open results in ParaVis**. ParaVis opens on the last time step with
   a sensible colour map.

**Save study.json** writes the set-up at any point. The resulting study runs from the
command line exactly the same way, so you can build it in the GUI and run it later on a
bigger machine.

---

## 6. Templates

Ready-made studies, each one already solved in the pinned container:

```bash
python3 -m moosebridge templates                       # list them
python3 -m moosebridge new plate_conduction my_plate   # copy one into the studies folder
python3 -m moosebridge run my_plate
```

| Template | What it is |
|---|---|
| `plate_conduction` | Steady heat conduction across a 2-D plate |
| `transient_heat` | Time-dependent heat conduction in a 2-D plate |
| `cantilever_beam` | Static stress in a 3-D cantilever beam |
| `thermal_expansion_bar` | Thermal expansion of a 3-D bar: conduction and elasticity coupled |
| `channel_flow` | Steady incompressible flow in a 2-D channel (Navier–Stokes) |
| `duct_flow` | Steady incompressible flow through a 3-D square duct (Navier–Stokes) |

In the dock, **Load template** does the same thing.

---

## 7. Going beyond the forms: any MOOSE block

The forms cover the common physics, but all of MOOSE is still available.

**In the dock:** open the **Advanced** tab. Then:
1. **Search** MOOSE's syntax, e.g. `IntegralDirectedSurfaceForce`.
2. Fill in its parameters. The form is built from MOOSE's own `--json` syntax dump.
3. Click **Add this block to the study**.

**In `study.json`:** add a `blocks` section. Its nesting mirrors the MOOSE input file:

```json
"blocks": {
  "Physics": { "NavierStokes": { "FlowSegregated": { "flow": {
      "velocity_variable": "vel_x vel_y vel_z",
      "density": 1.204, "dynamic_viscosity": 1.81e-5,
      "inlet_boundaries": "inlet", "momentum_inlet_types": "fixed-velocity",
      "momentum_inlet_functors": "0 0 -27.78"
  } } } }
}
```

To browse the syntax from the terminal:
```bash
python3 -m moosebridge syntax fetch                    # cache MOOSE's syntax dump once
python3 -m moosebridge syntax search surface force
python3 -m moosebridge syntax show Postprocessors IntegralDirectedSurfaceForce
```

**MultiApps:** a study can include sub-app studies. Clown Physh generates and verifies each
sub-app input, stages it beside the main one, and reports its results too. See
`tests/examples/07_multiapp_thermal_expansion` for a worked example.

---

## 8. Running in parallel

```bash
python3 -m moosebridge run my_study --ncpus 4
```

This runs MOOSE under `mpiexec -n 4` inside the container. Guidelines:
- Stay at or below your **physical** core count.
- Leave memory headroom. The WSL limit in `.wslconfig` caps the whole Linux side.
- Big 3-D CFD runs take hours. Start with a coarse mesh and a capped iteration count, check
  that the result is sensible, then refine.

---

## 9. Looking at results

- **The run summary** (`moosebridge report`) shows the postprocessor table and the solve
  time, and flags log warnings.
- **ParaVis** (*Open results in ParaVis*):
  - **Structural results** open coloured by von Mises stress over a ghost of the undeformed
    part. The deformation is scaled up so you can see it; the scale factor is shown on
    screen.
  - **Flow results** have a wind-tunnel view: streamlines from a rake upstream, coloured by
    speed; the body coloured by pressure coefficient (Cp); and mid-plane and wake slices.
  - **Animated smoke:** steady flow has no time steps of its own, so Clown Physh animates
    puffs travelling down the streamlines at the air's real speed (slowed for viewing).
    Press **Play** (▶) in the toolbar; the animation loops.
- **Raw data:** `runs/<ts>/case_out.csv` opens in any spreadsheet. `case_out.e` opens in any
  ParaView.

---

## 10. Command reference

Run `python3 -m moosebridge <command> --help` for every option.

| Command | Does |
|---|---|
| `run <study>` | Generate → verify → MOOSE check → solve. Options: `--ncpus N`, `--dry-run`, `--no-verify`, `--no-check`, `--quiet` |
| `check <study>` | Everything except the solve |
| `gen <study> [--show]` | Write (and print) the generated `case.i` |
| `mesh <study>` | List the mesh's blocks and boundaries |
| `report <run_dir>` | Summarise a finished run |
| `templates` | List the ready-made studies |
| `new <template> <name>` | Create a study from a template |
| `syntax fetch / search / show` | Cache and browse MOOSE's syntax |

`run`, `check`, `new` and `syntax` also accept `--studies-root DIR` instead of the
environment variable.

---

**Something not working?** Run `bash env/session_check.sh` and see the troubleshooting table
in [INSTALL.md](INSTALL.md#troubleshooting). If that doesn't help, please open an issue with
the `moose.log` from the run.
