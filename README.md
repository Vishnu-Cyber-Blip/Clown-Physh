# moosebridge — SALOME ⇄ MOOSE multiphysics workbench

A workflow layer for going CAD → mesh → physics setup → solve → post-process without
leaving SALOME. SALOME and MOOSE stay unmodified; coupling is files + subprocesses only.

See [CLAUDE.md](CLAUDE.md) for the architecture, hard constraints and build phases.

## Status

**Phase 0 — complete.** Exit criterion per `CLAUDE.md` §6 ("MOOSE runs; SALOME launches")
is met.

| Component | State |
|---|---|
| WSL2 Ubuntu 24.04 on D:, 10 GB RAM + 8 GB swap | ✅ done |
| Docker Desktop + WSL integration | ✅ done |
| MOOSE container, digest-pinned, solve verified | ✅ done |
| SALOME 9.16.0 native install | ✅ done |
| SALOME GUI + ParaVis under WSLg | ✅ verified |
| Bridge deps (numpy / meshio / jinja2) | ✅ done |
| Repo scaffold | ✅ done |

Pins, host facts and the full verification record: [env/VERSIONS.md](env/VERSIONS.md).

**Phase 1 — complete.** Exit criterion per §6 ("examples 01–02 run to completion via CLI")
is met.

| Component | State |
|---|---|
| `study.json` model + JSON schema | ✅ done |
| Pure-Python HIT writer + Jinja2 templates (D2) | ✅ done |
| Round-trip verified by the pinned `pyhit`, in-container | ✅ done |
| `heat_transfer` and `solid_mechanics` plugins, auto-discovered | ✅ done |
| `runner/docker.py` (primary runner per D1) | ✅ done |
| Results: locate Exodus, read postprocessor CSV, report | ✅ done |
| `cli.py` headless path | ✅ done |
| 121 unit tests + 11 `docker`-marked integration tests | ✅ passing |

```bash
python3 -m moosebridge run tests/examples/01_plate_conduction
python3 -m moosebridge run tests/examples/02_cantilever_beam
```

Example 01 converges with `T_max = 500`, `T_min = 300`; example 02 with
`tip_disp_y = -1.7116e-3` m and `vonmises_max = 3.9959e7` Pa.

Phase 1 is steady-state only, and `--ncpus > 1` is wired but unverified — see
[docs/quick-facts.md](docs/quick-facts.md).

**Phase 2 — complete.** Exit criterion per §6 ("group names verified in Exodus for 3D tet,
hex, 2D quad") is met, and §8's group-loss risk is retired.

| Component | State |
|---|---|
| `core/mesh/export.py` — SMESH → MED, pinned to MED 4.1 (D8) | ✅ done |
| `core/mesh/convert.py` — MED → Exodus via `netCDF4` (D7) | ✅ done |
| `core/mesh/elements.py` — type and side tables, derived empirically | ✅ done |
| Group names verified for TET4, TET10, HEX8, QUAD4 | ✅ done |
| Verified by `moose-opt` reading them back, not just by our own reader | ✅ done |
| `mesh.type = "file"` wired through schema, inputgen, validation, staging | ✅ done |
| BC boundary names validated against the mesh's real groups | ✅ done |
| Example 04 solves on an SMESH mesh with real group names | ✅ done |
| 212 unit tests + 24 `docker`-marked integration tests | ✅ passing |

```bash
# what group names does a mesh actually offer?
python3 -m moosebridge mesh tests/examples/04_plate_from_smesh

python3 -m moosebridge run tests/examples/04_plate_from_smesh
```

Example 04 is example 01's physics on a mesh that came from SMESH, with every BC bound to a
real group name — and it gives the same `T_max = 500` / `T_min = 300`.

Two ways the contract could have been lost silently were found and closed: SALOME's default
MED export is unreadable outside SALOME, and `meshio`'s Exodus writer emits no groups at
all. Both are recorded in [docs/decisions.md](docs/decisions.md) (D7, D8).

**Phase 3 — built; the GUI click-through is the one open item.** The SALOME dock plugin: example 01 done entirely from the GUI.

| Component | State |
|---|---|
| `core/workflow.py` — one orchestration shared by CLI and dock (D11) | ✅ done |
| `salome_plugin/study_builder.py` — form logic, no SALOME, no Qt (D12) | ✅ done |
| `salome_plugin/controller.py` — every button's behaviour, headlessly drivable | ✅ done |
| `salome_plugin/group_picker.py` — SMESH meshes, groups and their Exodus roles | ✅ verified in SALOME |
| `salome_plugin/dock.py` — six tabs: Mesh & Physics / Materials / BCs / Solver / Advanced / Run (Advanced added in Phase 5) | ✅ builds under real Qt |
| `salome_plugin/paravis_loader.py` — open the result in ParaVis | ✅ `pvsimple` confirmed to resolve |
| `env/install_plugin.sh` — registration via `salome_pluginsmanager` | ✅ entry confirmed in Tools ▸ Plugins |
| `env/session_check.sh` — post-reboot readiness, 6 checks | ✅ 6/6 |
| Example 05 — the dock's recorded output, asserted on | ✅ solves: `T_max = 500`, `T_min = 300` |
| Tests | see the Phase 4 table below for the current count |
| Audit of 2026-11-15 — [docs/audit-2026-11-15.md](docs/audit-2026-11-15.md) | 16 of 53 findings fixed; the rest are listed there |
| Exit criterion: example 01 set up and solved **by clicking** | ⏳ needs a human at the GUI |

Four bugs were found by running inside SALOME that no amount of bare-interpreter testing
would have caught — `qtsalome` has no `QtWidgets` submodule, `smeshBuilder` has no
`GetMeshes()`, `salome_pluginsmanager` imports without a GUI but cannot register, and a user
plugin **must** be named `salome_plugins.py` or it is silently never loaded. All four are
fixed, and each is recorded atomically in [docs/quick-facts.md](docs/quick-facts.md).

The last one is the one to learn from: the installer verified that the *package imported*
and reported success, which is true no matter where the loader is written. Importability is
not discoverability. It now checks the filename and directory SALOME actually looks in.

```bash
env/install_plugin.sh          # once; then Tools > Plugins > "MOOSE Bridge"
python3 -m moosebridge run tests/examples/05_plate_from_dock   # the same study, headless
```

The dock holds no logic of its own — see [docs/decisions.md](docs/decisions.md) D12. Every
button is one call into `controller.py`, which imports neither SALOME nor Qt and is
unit-tested like any other module. That keeps the part no test can reach down to the wiring
between a widget and a method.

**Phase 4 — complete for single-input coupling.** Exit criterion per §6 ("example 03 runs
and results open in ParaVis"): the run is verified; opening it in ParaVis is a manual step.

| Component | State |
|---|---|
| `core/physics/thermo_mechanical.py` — composite of the two existing plugins (D13) | ✅ done |
| Thermal-expansion coupling, syntax measured in the pinned container | ✅ done |
| Example 03 — bar, 300 K to 500 K, free to expand | ✅ solves: `disp_x_max = 1.2085e-3` m |
| Every BC checked against the variables the physics solve for | ✅ done |
| Tests | see the Phase 5 table below for the current count |
| MultiApps coupling | ✅ Phase 6 — see D17 |
| Thermo-mechanical in the dock | ⏳ not started — the dock is heat-only |

```bash
python3 -m moosebridge run tests/examples/03_thermal_expansion_bar
```

Two parts of the coupling fail without an error when left out — the solve converges with
zero displacement, or diverges with only a warning. Both are recorded in
[docs/quick-facts.md](docs/quick-facts.md).

**Phase 5 — complete.** Exit criterion per §6, "new physics addable without UI code", is
asserted by a test. The new dock has not yet been clicked through in the real desktop.

| Component | State |
|---|---|
| Verbatim `blocks` in `study.json` — any MOOSE block, with or without a plugin (D14) | ✅ done |
| `core/syntax.py` — MOOSE's own syntax dump, cached per image digest | ✅ done |
| `moose-opt --check-input` before every solve; `moosebridge check` | ✅ done |
| `core/templates.py` — five templates, each solved in the container | ✅ done |
| Transient solve (`transient_heat`) and fluid flow (`channel_flow`) | ✅ solve |
| Finite-strain thermal expansion | ✅ enabled after a container test |
| 600 tests (544 unit + 56 docker integration), after audit fixes M1, R11, G4, G6 | ✅ passing |
| Example 06 — one SALOME test block on which all five kinds of simulation solve; viewing guide in its README | ✅ solves |
| Dock: physics selector and forms built from the plugins (D15) | ✅ done, checked offscreen |
| Dock: Advanced tab — any MOOSE block, forms from MOOSE's syntax | ✅ done, checked offscreen |
| Click-through of the new dock in the real SALOME desktop | ⏳ needs a human at the GUI |
| MultiApps | ✅ Phase 6, below |

```bash
python3 -m moosebridge templates                       # what is on offer
python3 -m moosebridge new channel_flow my_flow        # a fluid-flow study, ready to run
python3 -m moosebridge check /mnt/d/studies/my_flow    # MOOSE's verdict, without solving
python3 -m moosebridge run   /mnt/d/studies/my_flow
python3 -m moosebridge syntax search eigenstrain       # find any MOOSE object
python3 -m moosebridge syntax show BCs/x DirichletBC   # ...and its parameters
```

Anything MOOSE offers can now be written into a study's `blocks` and run. What a plugin
adds on top is validation that understands the physics, and a guided form.

**Phase 6 — MultiApps.** Built on branch `phase-6-multiapps`. Exit criterion ("example 07
runs with its sub-app's results reported") is met.

| Component | State |
|---|---|
| `subapps` in `study.json`: one study per sub-app, generated as `<name>.i` (D17) | ✅ done |
| `[MultiApps]` / `[Transfers]` written verbatim in `blocks`; declared and referenced sub-apps must match | ✅ done |
| Every sub-app input round-tripped by the pinned `pyhit`; `--check-input` reaches into sub-apps | ✅ done |
| Sub-app inputs and meshes staged beside `case.i`; same-name clashes refused | ✅ done |
| Sub-app outputs told apart from the main result and reported | ✅ done |
| Example 07: example 03's bar split into conduction + a mechanics sub-app | ✅ solves: same numbers as example 03 |
| 630 tests (571 unit + 59 docker integration) | ✅ passing |
| Editing sub-apps from the dock | ⏳ not started — CLI only |

```bash
python3 -m moosebridge run tests/examples/07_multiapp_thermal_expansion
```

MOOSE looks for a sub-app's input beside the main input and names its outputs
`case_out_<MultiApp><index>.*`. Both were measured, not assumed, and recorded in
[docs/quick-facts.md](docs/quick-facts.md).

## Platform

Everything Linux-side runs in the WSL2 `Ubuntu` distro (relocated to `D:\wsl\Ubuntu`).
MOOSE runs from the pinned `idaholab/moose` container rather than a source build — on this
host (15.6 GB RAM) the `modules/combined` compile is the one step likely to fail on memory,
and the installed image ships every module prebuilt.

Studies live under `/mnt/d/studies/` and are bind-mounted at the **same path** inside the
container, so no path translation is needed.

## Running the solver

Read [docs/container-contract.md](docs/container-contract.md) first — the image's entrypoint
is `bash -l -c`, which takes a *single* command string, and the two wrong forms exit 0 with
misleading output rather than erroring.

```bash
docker run --rm --user 1000:1000 \
  -v /mnt/d/studies:/mnt/d/studies \
  -w /mnt/d/studies/smoke \
  idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452 \
  'source /environment && moose-opt -i plate.i'
```

## Layout

See `CLAUDE.md` §3. Key split: `moosebridge/core/` must import and run **without** SALOME;
only `moosebridge/salome_plugin/` may import `salome`, `GEOM`, `SMESH`, `SalomePyQt`.
