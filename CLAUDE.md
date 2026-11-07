# CLAUDE.md — SALOME ⇄ MOOSE Multiphysics Workbench

## 1. What this project is
A workflow layer that lets a user go from CAD → mesh → physics setup → solve → post-process
without leaving SALOME:

- **SALOME** (GEOM/SHAPER + SMESH) = geometry, meshing, named groups (blocks/surfaces).
- **This project (`moosebridge`)** = physics setup UI, MOOSE input generation, job running, result loading.
- **MOOSE** = solver (runs headless, separate process).
- **ParaVis (ParaView inside SALOME)** = results visualisation (reads MOOSE Exodus output natively).

Coupling is **file + subprocess based**, never linked at C++ level. SALOME and MOOSE stay unmodified.

## 2. Hard constraints (do not violate)
1. **Core is SALOME-agnostic.** `moosebridge/core` must import and run without SALOME (plain Python, CLI, tests). Only `moosebridge/salome_plugin` may import `salome`, `GEOM`, `SMESH`, `SalomePyQt`, `qtsalome`.
2. **Runs inside SALOME's bundled Python.** Keep core deps minimal: stdlib, `numpy`, `meshio`, `h5py`/`netCDF4` only if already present. No pydantic, no heavy frameworks. Use `dataclasses` + a JSON schema.
3. **Never hand-concatenate MOOSE input strings.** Generate `.i` files via `pyhit` (from `moose/python`) or a tested HIT writer + Jinja2 templates; every generated file must round-trip-parse.
4. **Group names are the contract.** SMESH group name == MOOSE `block` / `boundary` name. Mesh conversion must preserve them; a test must assert this for every converter.
5. **MOOSE is Linux-only in practice.** On Windows it runs in WSL2 or Docker. All path handling goes through `core/platform.py` (Windows ⇄ WSL path translation lives in one place).
6. **One study = one folder** (`study.json` + `mesh/` + `input/` + `runs/<timestamp>/`). No hidden state elsewhere.
7. **MOOSE's results are trusted as-is.** Do not build solution verification, analytical comparison or accuracy-checking code. Tests cover only the bridge's own plumbing (mesh conversion, input generation, running, result loading).

## 3. Repository layout
```
salome-moose/
├── CLAUDE.md
├── README.md
├── pyproject.toml
├── env/
│   ├── moose-env.yml            # conda env for MOOSE (miniforge)
│   ├── Dockerfile.moose         # alternative: containerised MOOSE
│   └── install_salome.sh        # downloads/unpacks SALOME binary, sets env
├── moose_app/                   # optional custom MOOSE app (created with stork.sh) when combined-opt isn't enough
├── moosebridge/
│   ├── core/
│   │   ├── study.py             # Study dataclass: materials, physics, BCs, ICs, solver, outputs
│   │   ├── schema/study.schema.json
│   │   ├── physics/             # one plugin per physics, auto-discovered
│   │   │   ├── base.py          # PhysicsPlugin interface: fields(), required_groups(), to_hit(), validate()
│   │   │   ├── heat_transfer.py
│   │   │   ├── solid_mechanics.py
│   │   │   └── thermo_mechanical.py
│   │   ├── mesh/
│   │   │   ├── export.py        # SMESH → MED (called from plugin side)
│   │   │   └── convert.py       # MED → Exodus II, preserving groups as blocks/sidesets/nodesets
│   │   ├── inputgen/
│   │   │   ├── hit_writer.py    # wraps pyhit
│   │   │   └── templates/       # Jinja2 HIT snippets per physics
│   │   ├── runner/
│   │   │   ├── base.py          # Runner interface: submit(), status(), cancel(), logs()
│   │   │   ├── local.py         # subprocess / mpiexec on Linux
│   │   │   ├── wsl.py           # wsl.exe bridge on Windows
│   │   │   └── docker.py
│   │   ├── results/
│   │   │   ├── exodus.py        # locate outputs, read CSV postprocessors
│   │   │   └── report.py        # summary table (max stress, max T, etc.)
│   │   ├── syntax.py            # parses `<moose-app> --json` dump to drive UI forms & validation
│   │   └── platform.py          # paths, executables, WSL detection
│   ├── salome_plugin/
│   │   ├── __init__.py          # registers via salome_pluginsmanager
│   │   ├── dock.py              # Qt dock panel: Physics / Materials / BCs / Solver / Run
│   │   ├── group_picker.py      # lists SMESH groups from active study
│   │   └── paravis_loader.py    # opens Exodus in ParaVis, applies default pipeline
│   └── cli.py                   # `moosebridge run study/` — headless path, same core
├── tests/
│   ├── unit/
│   └── examples/                # demo studies: geometry script → mesh → run → results open
│       ├── 01_plate_conduction/
│       ├── 02_cantilever_beam/
│       └── 03_thermal_expansion_bar/
└── docs/
```

## 4. Data flow
```
GEOM/SHAPER  →  SMESH (mesh + named groups)  →  export MED
      →  convert.py → mesh.e (Exodus, groups preserved)
      →  study.json (from dock UI)  →  inputgen → case.i
      →  runner → MOOSE (combined-opt or custom app) → out.e + *.csv
      →  ParaVis (fields)  +  report.py (tables)
```

## 5. Install order (Claude Code: do these in sequence, verify each before moving on)
**Default platform:** Ubuntu 24.04 (native or WSL2 with WSLg). Everything in one Linux env avoids cross-OS bridging. Windows-native SALOME + WSL MOOSE is the fallback (`runner/wsl.py`).

1. **System prereqs**: `build-essential git curl` and a working MPI-capable shell.
2. **MOOSE**: follow the *current* official install page (mooseframework.inl.gov → Getting Started). Expected route: Miniforge → `moose-dev` conda env → clone `idaholab/moose` → build `modules/combined` → `./run_tests -j N`. Record the MOOSE commit hash in `env/VERSIONS.md`. Docker (`idaholab/moose` images) is the alternative.
3. **SALOME 9.16.0** (or newer) Linux binary from salome-platform.org. Launch once with `./salome` to confirm GUI + ParaVis open. Record version.
4. **Bridge deps into SALOME's Python**: `./salome shell -- python -m pip install meshio jinja2` (check `pyhit` importability by adding `moose/python` to `PYTHONPATH`).
5. **Smoke test**: `tests/examples/01_plate_conduction` must run to completion headless via `cli.py` before any GUI work.

Do not guess install commands from memory: check the official docs for the current version, and stop and report if a step fails rather than improvising workarounds that modify system packages.

## 6. Build phases
| Phase | Deliverable | Exit criterion |
|---|---|---|
| 0 | Env installed, versions pinned | MOOSE tests pass; SALOME launches |
| 1 | Core headless: study.json → .i → run → results | Examples 01–02 run to completion via CLI |
| 2 | Mesh bridge MED → Exodus | Group names verified in Exodus for 3D tet, hex, 2D quad |
| 3 | SALOME dock plugin (setup + run + load in ParaVis) | Example 01 done fully from GUI |
| 4 | Coupled physics (thermo-mechanical, MultiApps) | Example 03 runs and results open in ParaVis |
| 5 | `--json` syntax-driven forms, validation, templates library | New physics addable without UI code |

## 7. Conventions
- Python ≥ the version bundled with SALOME; type hints; `ruff` + `pytest`.
- SI units throughout; units stored explicitly in `study.json`.
- Every generated `.i` carries a header comment: tool version, study hash, timestamp.
- Logs: MOOSE stdout streamed to `runs/<ts>/moose.log`; UI tails it, parses `Time Step` and nonlinear residual lines for progress.
- Commits small; each phase on its own branch.

## 8. Known risks (check these first when something breaks)
- **Group loss in mesh conversion** (most likely failure). Test it explicitly.
- Element type mapping (quadratic tets TET10, wedges, pyramids) between MED and Exodus.
- SALOME's Python/Qt version pins: do not upgrade packages inside SALOME's env that it ships itself (numpy, PyQt).
- MOOSE build time/RAM: build with `-j` ≤ physical cores; 16 GB RAM recommended.
- WSL path translation and file locking when SALOME is on Windows.
