# Quick facts

Atomic, one-fact-per-section reference. Deliberately terse and repetitive in its wording:
each section is sized to become its own retrievable chunk, so a question about any single
fact returns that fact rather than a document header. Prose lives elsewhere —
[operating-notes.md](operating-notes.md), [decisions.md](decisions.md),
[container-contract.md](container-contract.md), [../env/VERSIONS.md](../env/VERSIONS.md).

## MOOSE image digest

The pinned MOOSE image digest is
`idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452`.
Always run MOOSE by this digest. Never use the `:latest` tag — it moves, and a moved
solver can silently stop matching generated input files.

## MOOSE commit hash

The MOOSE commit the pinned image was compiled from is
`167ee97da204df5e8643695e18b9b28910f0014b`. `moose-opt --version` reports
`snapshot-20-10-27-55473-g167ee97da2`. The image was built 2026-08-13.

## MOOSE image facts

The MOOSE image is 8.05 GB on disk, based on Rocky Linux 8.10 with glibc 2.28, GCC 13.3.1
and OpenMPI. Its Python is 3.14.6 at `/opt/python/bin/python3`. All MOOSE modules are
prebuilt in `/opt/moose`, with `moose-opt` on the PATH — the `combined-opt` equivalent.

## MOOSE container entrypoint trap

The MOOSE image ENTRYPOINT is `["/bin/bash","-l","-c"]`, which consumes exactly ONE string
argument. `docker run IMG moose-opt --version` therefore runs `moose-opt` with no arguments
and prints its usage block while exiting 0. Pass the whole command as a single quoted
string instead: `docker run IMG 'moose-opt --version'`.

## MOOSE container needs `source /environment`

When running the MOOSE container with `--user`, prefix the command with
`source /environment &&`. Without it `moose-opt: command not found`, because the image's
login-shell PATH setup does not apply to a uid absent from its `/etc/passwd`.

## Full MOOSE run command

```bash
docker run --rm --user 1000:1000 \
  -v /mnt/d/studies:/mnt/d/studies -w /mnt/d/studies/<study> \
  idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452 \
  'source /environment && moose-opt -i case.i'
```

## Why pyhit cannot run on the host

`pyhit` is not pure Python. Its `hit.so` links 12 WASP libraries, OpenMPI
(`libmpi.so.40`) and Rocky 8's libstdc++/glibc 2.28, and is built for Python 3.14.6.
SALOME runs Python 3.12, so it could not load even if those native libraries were present.
Therefore `inputgen` uses a pure-Python HIT writer, and round-trip parsing is done inside
the container with the version-matched `pyhit`.

## SALOME version and install path

SALOME 9.16.0, the `native-UB24.04` build, installed at
`~/salome/SALOME-9.16.0-native-UB24.04-SRC` inside the WSL `Ubuntu` distro. 6.8 GB
unpacked. The archive was `SALOME-9.16.0-native-UB24.04-SRC.tar.gz`, 3.57 GB.

## SALOME uses the system Python 3.12

This is a *native* SALOME build: it bundles no Python. Its launcher sets
`PYTHONBIN=/usr/bin/python3` and `PYTHON_VERSION=3.12`, so SALOME runs Ubuntu's system
Python 3.12.3, with numpy and PyQt5 owned by apt. Never pip over them. Ubuntu 24.04
enforces PEP 668, which blocks careless pip anyway.

## SALOME GUI works under WSLg

SALOME's GUI launches under WSLg with the plain `./salome` launcher. The `./mesa_salome`
software-OpenGL fallback is NOT needed. The window title is
`SALOME 9.16.0 - [Study1] (Ubuntu)` and WSLg surfaces it through the `msrdc` process.
`DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-0`.

## SALOME prerequisite list is wrong in two ways

SALOME's own `sat config SALOME-9.16.0-native --check_system` list is both stale and
incomplete. It names `libjsoncpp` and `libtiff5`, which do not exist in Ubuntu 24.04
(use `libjsoncpp25` and `libtiff6`). It omits Boost runtime libraries and
`libqt5x11extras5` from its run-time list — they appear only in its compile-time list —
so following the runtime list alone leaves `import salome` broken.

## libtiff5 warning is a false alarm

`sat` keeps reporting `libtiff5` missing even after installing `libtiff6`. This is a
package-name check, not a linkage check. An `ldd` sweep of SALOME's whole binaries tree
finds zero references to `libtiff.so.5`. The warning is cosmetic; ignore it.

## Use ldd, not sat, to find missing SALOME libraries

The authoritative way to find missing SALOME libraries is an `ldd` sweep over
`BINARIES-UB24.04`, run from inside `./salome shell` so `LD_LIBRARY_PATH` is set,
collecting `not found` entries. This found 28 unresolved libraries; after the gap-fill
install, 17 remain and all are benign.

## SALOME Python module names

In SALOME 9.x the geometry module is `salome.geom.geomBuilder` and the mesh module is
`salome.smesh.smeshBuilder`. `geompy` does NOT exist in 9.x — that is a pre-9.x name.
`MEDLoader` and `medcoupling` both import and carry the Phase 2 MED → Exodus work.
ParaVis is ParaView 6.0.

## The project builds on D:

Standing user directive: this project runs and builds on D:. The repo, the WSL `Ubuntu`
distro rootfs (`D:\wsl\Ubuntu\ext4.vhdx`), the swap file, `D:\studies`, SALOME and this
MemPalace all live on D:. Anything inside the distro's ext4 is physically on D:.

## Docker image store stays on C: by user decision

Docker's 17.4 GB image store remains at `C:\…\Docker\wsl\disk\docker_data.vhdx`. The user
declined moving it on 2026-11-04 — *"safer to not do this right now"*. It is shared
infrastructure holding other projects' images (images from other projects). Do not re-raise unless C: free space drops below about 15 GB.

## Docker disk image location cannot be changed on WSL 2

Docker Desktop's **Disk image location** setting does not apply to the Windows WSL 2
backend — Docker's docs scope it to "Mac, Linux, Windows Hyper-V". Changing `DataFolder`
in `settings-store.json` does not migrate the disk either. The only reliable method is a
directory junction.

## The WSL distro is named Ubuntu

The only real WSL distro is `Ubuntu` (24.04.2 LTS), relocated to `D:\wsl\Ubuntu`.
`Ubuntu-24.04` also appears in the `Lxss` registry key but is a stale entry with no
LocalState and is NOT usable. Always target `Ubuntu`; wiring anything to `Ubuntu-24.04`
fails silently.

## Host hardware

Windows 11 Home Single Language, i5-13420H with 8 physical / 12 logical cores, 15.6 GB
RAM. WSL is capped at 10 GB RAM plus 8 GB swap via `.wslconfig`, with the swap file on D:.
Any build should use `-j` of at most 8, and realistically lower given the RAM cap.
Windows Home has no Hyper-V module, so `Optimize-VHD` is unavailable.

## sudo needs a password but wsl -u root does not

In this WSL distro `sudo` requires a password, so apt cannot run non-interactively through
`sudo`. Use `wsl.exe -d Ubuntu -u root -- bash /tmp/script.sh` instead. This is by design —
the Windows user owns the distro — not a bypass.

## Git Bash rewrites Unix paths

When driving `wsl.exe` or `docker` from Git Bash on Windows, set
`export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'`. Otherwise `/mnt/c/x` becomes
`C:/Program Files/Git/mnt/c/x` and a bare `/` becomes the Git install root.

## Nested shell quoting is unreliable

Passing commands through Windows shell → `wsl.exe` → `bash -c` lets an outer layer expand
`$VAR`, `$?` and `$(...)` before they reach Linux, silently producing wrong output rather
than an error. Write a script to a file, strip CR, and run it by path instead.

## mempalace must be told to scan env/

When mining this project, pass `--include-ignored env`. The miner treats `env/` as a
Python virtualenv directory and skips it by default, which silently omits
`env/VERSIONS.md` — the most important knowledge file in the repo.

## Studies must live under /mnt/d

Studies live under `/mnt/d/studies` and are bind-mounted into the container at the
identical path, so no path translation is needed. A Windows-drive path is also required:
Docker Desktop's daemon runs in its own WSL VM and cannot see the `Ubuntu` distro's
`/home`, so a Linux-filesystem bind mount fails outright.

## /mnt/d is slow for many small files

`/mnt/d` is drvfs. Measured: 12.4 MB in 66 s (~187 KB/s) when writing many small files.
Large sequential writes are fine. Keep anything with many small files on the distro's ext4,
which is physically on D: anyway.

## Test-only MOOSE objects are not in moose-opt

An error like `A 'ADThermalConductivityTest' is not a registered object` means the input
needs MOOSE's test app; `moose-opt` is the production build. Use framework or module
objects only. This is expected, not a broken install.

## MOOSE writes output beside the input file

MOOSE resolves its output path from the **input file's** location, not from the working
directory. Running `moose-opt -i ../../input/case.i` from `runs/ts1` leaves `runs/ts1`
empty and writes `case_out.e` and `case_out.csv` into `input/`. `-w` does not change this.
Therefore `runner/docker.py` copies `input/case.i` into `runs/<ts>/` and solves it there
with a relative `-i case.i` (decision D6).

## SolidMechanics QuasiStatic needs displacements in GlobalParams

`Physics/SolidMechanics/QuasiStatic` requires `displacements` in **two** places at once:
the common `CommonSolidMechanicsAction` and every `QuasiStaticSolidMechanicsPhysics`
subblock. Setting it on only one of the two is a hard error. Putting
`displacements = 'disp_x disp_y disp_z'` in `[GlobalParams]` satisfies both, and is what
`core/physics/solid_mechanics.py` emits.

## pyhit's Node has no find method

`pyhit.load(path)` returns a `Node` with `render()`, `params()`, `children` and
`__getitem__`, but **no** `find`. Searching the tree is `moosetree.find(root, lambda n:
n.name == "X")`. Note `params()` yields `(key, value)` pairs while `items()` yields
nothing useful. `render()` is idempotent: load, render, re-load, render gives identical
text, which is the round-trip assertion `core/inputgen/verify.py` uses.

## pyhit renders path syntax as nested blocks

`[Physics/SolidMechanics/QuasiStatic]` is sugar. `pyhit` parses it and re-renders it as
nested `[Physics]` / `[SolidMechanics]` / `[QuasiStatic]` blocks. The HIT writer therefore
emits nested blocks, so the written and parsed forms are identical and the round-trip
comparison is exact.

## WSL Python already has pytest and jsonschema

Ubuntu 24.04's system Python 3.12.3 — the interpreter SALOME uses — already carries
pytest 7.4.4, jsonschema 4.10.3, numpy 1.26.4, meshio 5.3.5, jinja2 3.1.2, netCDF4 1.6.5
and h5py 3.10.0, all from apt. No virtualenv is needed, and `pip install -e .` is blocked
by PEP 668 anyway. Tests import the package via pytest's `pythonpath = ["."]`, and the CLI
runs as `python3 -m moosebridge`.

## WSL's docker client is apt's, talking to Docker Desktop

Inside the `Ubuntu` distro `docker` resolves to apt's `/usr/bin/docker` (client 29.1.3),
which shadows Docker Desktop's `/Docker/host/bin/docker` and talks to Desktop's daemon
(server 28.3.0) over `/var/run/docker.sock`. The version mismatch is fine and the pinned
MOOSE image is visible from both sides.

**That only holds while Docker Desktop is running** — see the next fact.

## Two docker daemons compete for the socket after a reboot

The distro also has a **daemon** from apt's `docker.io` package at `/usr/bin/dockerd`, and
its systemd unit is **enabled**, so it starts on boot. Whichever daemon reaches
`/var/run/docker.sock` first wins:

| Who answers | `docker version` server | Images |
|---|---|---|
| Docker Desktop (wanted) | **28.3.0** | the pinned MOOSE image, 8.05 GB |
| apt's `dockerd` (not wanted) | **29.1.3** | **empty** |

Measured 2026-11-13: after a reboot Docker Desktop had not auto-started, apt's daemon owned
the socket, and `docker images` was empty while `docker version` answered perfectly happily.

**The damage:** `platform.docker_available()` only checked that *a* daemon answers, so a run
proceeded and began pulling 8 GB rather than erroring. Fixed —
`platform.pinned_image_available()` now checks the image is present **by digest**, and
`assert_solver_available()` raises with the cause named. The docker-marked tests skip
instead of pulling.

**The fix when it happens:** start Docker Desktop. Confirm with
`docker version --format '{{.Server.Version}}'` — it must say **28.3.0**, not 29.1.3.

## The pinned-image check must come before the round-trip verify

The round-trip verify is itself a `docker run`. Until 2026-11-15 `workflow.submit` verified
first and checked for the pinned image afterwards, so the wrong-daemon case above still
began the 8 GB pull — during verification. `platform.assert_solver_available()` is now
called inside `verify.roundtrip` and `docker.mesh_info`, and before `generate()` in
`submit()`. Anything new that starts a container must call it first.

## Cancelling a run means `docker kill`, not signalling the client

Terminating the `docker` client does not stop MOOSE: the image runs `bash` as PID 1, which
ignores SIGTERM. Measured: the client hung 30 s and the container kept solving. Every solve
is started with `--name moosebridge-<study>-<run ts>` and `DockerRunner.cancel()` kills
that name. To clean up by hand: `docker ps --filter name=moosebridge-` then `docker kill`.

## `smesh.Mesh(obj)` creates a mesh when given geometry

`smeshBuilder.Mesh(obj)` is not a pure wrapper. Given an `SMESH_Mesh` it wraps it; given a
**geometry** object it creates a new, empty mesh on that shape in the study. Measured on
9.16: the mesh list went from `[]` to `['audit_box']`. `hasattr(obj, "GetMeshInfo")` does
not tell them apart either — an SMESH group has it too. Narrow first:
`obj._narrow(SMESH.SMESH_Mesh)` is `None` for anything that is not a mesh. This is what
`group_picker.as_smesh_mesh()` does.

## FINITE strain needs the finite-strain stress material

`strain = FINITE` in `Physics/SolidMechanics/QuasiStatic` with `ComputeLinearElasticStress`
is a hard error in the solver ("only works for small strains"). The pair that works is
`FINITE` + `ComputeFiniteStrainElasticStress`; `solid_mechanics.STRESS_MATERIAL` holds the
mapping.

## One naming rule, defined in `core/study.py`

`NAME_PATTERN` (`^[A-Za-z_][A-Za-z0-9_.-]*$`) is the rule for anything written into the
input as a block name or unquoted value: SMESH group names, and BC, material, postprocessor
and variable names. The schema carries the same string and a test asserts they match.
`left`, `top` and the other GeneratedMesh names are ordinary group names — the earlier
reserved-name rule was removed. `STUDY_NAME_PATTERN` is the rule for a study's folder name;
it forbids a leading dot, so `.` and `..` cannot be study names.

## The dock's "Starting guess" is not a boundary condition

The first tab's temperature field sets `initial_condition`, which a steady solve does not
depend on. A study with that field at 300 K and a single 500 K boundary solves to 500 K
everywhere and shows in ParaVis as a one-colour plate. Every temperature that should hold
in the result is a row on the BCs tab; a gradient needs at least two.

## Thermal expansion needs three things, and two fail quietly

Coupling conduction to solid mechanics in one input needs all of:

```
[Physics/SolidMechanics/QuasiStatic/all]
  eigenstrain_names = thermal_eigenstrain
  temperature = T
[]
[Materials/steel_thermal_expansion]
  type = ComputeThermalExpansionEigenstrain
  temperature = T
  thermal_expansion_coeff = 1.2e-05
  stress_free_temperature = 300.0
  eigenstrain_name = thermal_eigenstrain
[]
```

Measured in the pinned container, 2026-11-15:

- **No `eigenstrain_names`:** the eigenstrain material is ignored with no message. The solve
  converges and every displacement is exactly zero.
- **No `temperature` on the action:** MOOSE warns `Missing coupled variables {T}` and the
  Newton solve stops with `DIVERGED_LINE_SEARCH`.
- **`automatic_eigenstrain_names = true`** instead of the explicit list: diverged, even with
  `temperature` set. Use the explicit list.

`core/physics/thermo_mechanical.py` emits exactly the block above.

## Phase 4 is complete (single-input coupling)

Phase 4's coupled physics is done as one input solving temperature and displacement
together (decision D13). `python3 -m moosebridge run tests/examples/03_thermal_expansion_bar`
converges with `T_max = 500`, `T_min = 300`, `disp_x_max = 1.2085e-3` m and
`vonmises_max = 3.0426e7` Pa; the Exodus file carries `T`, `disp_x`, `disp_y`, `disp_z`.
372 unit tests and 29 `docker`-marked tests pass. MultiApps coupling is deferred, and the
dock is still heat-only, so example 03 runs from the CLI. Opening the result in ParaVis is
a manual step.

## Every BC must act on a variable some physics solves for

`hit_writer.build` refuses a boundary condition whose `variable` is not in the union of the
plugins' `fields(study)`. Before 2026-11-15 a BC on a mistyped variable was validated by no
plugin, written into the input, and failed only in the solver. `fields()` now takes the
study, because solid mechanics has one displacement per spatial dimension.

## The syntax dump: `moose-opt --json`, as measured

Measured on the pinned image, 2026-11-15:

- **78 MB** of text, about **30 s** to produce. Never produce it per request.
- **Not pure JSON.** Deprecation warnings come first; the payload sits between
  `**START JSON DATA**` and `**END JSON DATA**`.
- Top level `{"blocks": {...}, "global": {...}}`; **103** top-level blocks; `Kernels`
  alone offers 425 object types.
- A node has any of: `actions` (their parameters are the block's own parameters), `types`
  (object types for a block that takes `type =` itself, e.g. `[Mesh]`, `[Executioner]`),
  `star` (the node for *any* named child, e.g. `[Kernels/<x>]`), `subblock_types` (inside a
  `star` node: the object types for that child), `subblocks` (children with fixed names,
  e.g. `[Executioner/TimeStepper]`).
- A parameter has `cpp_type`, `basic_type`, `required`, `default` (absent when none),
  `options` (space-separated string), `description`, `group_name`, `deprecated`,
  `out_of_range_allowed`.

`core/syntax.py` reduces it to those keys and gzips it: **1.3 MB**, read in 0.2 s, cached at
`<studies_root>/.moosebridge/syntax-<digest>.json.gz`. `moosebridge syntax fetch` makes it;
`syntax search <text>` and `syntax show <Block/Path> [Type]` read it.

## The dump marks `type` required where MOOSE defaults it

`[Variables/<name>]` lists `type` as a required parameter, yet a variable block with no
`type` is valid and is what every example writes. Reporting it flagged four of five working
examples when the reader was first run, so `Syntax.check_tree` never reports `type` as
missing. A reminder of why its findings are advice, not errors.

## `moose-opt --check-input` is the gate before every solve

`--check-input` builds the whole problem and stops before solving. `workflow.submit` runs
it on the prepared run folder; a refusal raises `InputRejected` with MOOSE's message (stack
trace cut off) and removes the run folder. `moosebridge check <study>` does the same
without solving; `moosebridge run --no-check` skips it. It is what catches a wrong object
type in verbatim `blocks` — valid HIT, round-trips perfectly, cannot run.

## Fluid flow works through `blocks`, with no plugin

The `channel_flow` template solves steady incompressible flow with one block,
`[Physics/NavierStokes/Flow/<name>]`, plus an `ADGenericFunctorMaterial` under
`[FunctorMaterials]` for `rho` and `mu`. The action creates `vel_x`, `vel_y` and `pressure`
itself (finite volume), so postprocessors on them use `ElementExtremeValue`, not the nodal
one. Converges in 4 nonlinear iterations; `vel_x_max = 1.4573` for a 5 x 1 channel at
Reynolds 100. Boundaries are named in the action (`inlet_boundaries`, `wall_boundaries`,
`outlet_boundaries`), not in the study's `bcs` list.

## Transient conduction needs a density material as well

`HeatConductionTimeDerivative` reads `specific_heat` and `density` material properties.
`HeatConductionMaterial` supplies the first but not the second, so the `transient_heat`
template adds a `GenericConstantMaterial` with `prop_names = density`.

## Finite-strain thermal expansion works

`strain = FINITE` with `ComputeFiniteStrainElasticStress` and the same
`ComputeThermalExpansionEigenstrain` converges on example 03 in three nonlinear iterations
(`disp_x_max = 1.2099e-3`, against `1.2085e-3` for SMALL). `thermo_mechanical` refused it
until it had been measured; it is now allowed.

## Phase 5, engine stage: complete

`study.json` accepts verbatim `blocks`; `core/syntax.py` reads MOOSE's own syntax;
`moose-opt --check-input` gates every solve; `core/templates.py` ships five solved
templates (`moosebridge templates`, `moosebridge new <template> <name>`). 450 unit and 46
`docker`-marked tests pass. The dock half of Phase 5 builds on this.

## The dock is built from the plugins, and has an Advanced tab

Six tabs: Mesh & Physics, Materials, BCs, Solver, Advanced, Run. The physics selector lists
every plugin (`heat_transfer`, `solid_mechanics`, `thermo_mechanical`) plus "None — Advanced
tab only". The Physics and Materials fields are whatever the chosen plugin's `form()`
returns. The BCs tab has a Variable selector (editable) and a Kind selector (Dirichlet /
Neumann); its table has six columns: name, variable, kind, boundary, value, units.

The Advanced tab searches MOOSE's syntax, builds a parameter form for the picked object,
and adds it to the study's `blocks`. "Check input with MOOSE" runs `--check-input` without
solving. "Load template" loads a blocks-only template (`transient_heat`, `channel_flow`).
Verified offscreen under `./salome shell` on 2026-11-15: a transient heat study assembled
block by block was accepted by MOOSE, refused when a type was misspelled, and solved.
Not yet clicked through in the real desktop.

## The first syntax search in the dock takes about 30 seconds

`core/syntax.load` fetches MOOSE's syntax from the container the first time it is needed on
a host and caches it under `/mnt/d/studies/.moosebridge/`. In the dock that first fetch
happens on the first Advanced-tab search and blocks the panel while it runs. To avoid it,
run `python3 -m moosebridge syntax fetch` once beforehand. Deleting the cache only costs
another fetch.

## Hiding every grouped parameter hid `solve_type`

MOOSE files parameters under groups. Leaving all grouped ones out of the short form removed
`solve_type` from `[Executioner]` — its group is "Nonlinear Solver". Only groups whose name
contains "advanced", "tag" or "restart" are hidden now (`advanced._RARELY_SET`); "show
every parameter" reveals the rest.

## Searching "Variables" must offer `Variables/*`

A block that takes named children is usually wanted for one of them, and `[Variables/<x>]`
needs no `type`, so it matched no object-type hit. `Syntax.search` therefore adds a
`<Block>/*` result whenever a matching block accepts named children.

## Phase 5 is complete

Engine and dock. Any MOOSE block can be written into a study and run, from the CLI or the
dock's Advanced tab; heat, structural and thermo-mechanical are guided; a new plugin needs
no UI code (asserted by test). 504 unit and 46 `docker`-marked tests pass. Still open: the
GUI click-through in the real desktop, MultiApps (D16), and the audit items listed in
`docs/audit-2026-11-15.md` section 0.

## MOOSE finds a sub-app's input beside the main input

A MultiApp's `input_files` is resolved relative to the **main input file**, not the
working directory. Measured 2026-11-24: run from `/mnt/d/studies` with
`-i _probe/b/main.i`, MOOSE read `_probe/b/subdir/sub.i` for `input_files = subdir/sub.i`.
So the run folder must hold every sub-app input beside `case.i`, and
`DockerRunner.prepare(..., extra_files=...)` copies them there (decision D17).

## A sub-app's output is `<main output>_<MultiApp><index>`

Measured 2026-11-24: a `[MultiApps/thermo]` writes `main_out_thermo0.e` and
`main_out_thermo0.csv` beside `main_out.*`. Index 0 is the first instance. Its log lines
are prefixed `thermo0:` in the same `moose.log`. `find_outputs` keeps these out of
`exodus` and `csv_files` and lists them under `subapp_exodus` / `subapp_csv` by label.

## `--check-input` reaches into sub-apps

`moose-opt -i main.i --check-input` builds every sub-app too. Measured 2026-11-24: it
refused `A 'Difusion' is not a registered object` inside the sub-app, and
`Unable to open file ".../sub.i"` when the sub-app input was missing. So the existing gate
before every solve covers MultiApps studies unchanged.

## Phase 6 (MultiApps) works through `subapps`

`study.json`'s `subapps` holds one study per sub-app, generated as `<name>.i`. The
`[MultiApps]` and `[Transfers]` go in the main study's `blocks`. The bridge refuses the
study unless the inputs `[MultiApps]` runs and the declared sub-apps match exactly.
Example 07 runs from the CLI; the dock doesn't edit sub-apps. 571 unit and 59
`docker`-marked tests pass. D17 has the design.

## Verified smoke test

`tests/examples/01_plate_conduction/plate.i` is a framework-only steady diffusion case
that converges and yields `T_max = 100`, writing `plate_out.e` (Exodus) and
`plate_out.csv`. It is the known-good regression target for Phase 1.

## Phase 0 is complete

Phase 0 is complete and verified: MOOSE runs from the pinned container and SALOME launches
with ParaVis. Phase 1 is the headless core — `study.json` → `.i` → run → results via
`cli.py` — which needs no SALOME and gates all GUI work per `CLAUDE.md` §5.5.

## Phase 1 is complete

Phase 1 is complete: `study.json` → `case.i` → solve → results works headlessly via
`python3 -m moosebridge run <study>`. Both examples meet §6's exit criterion. Example 01
(heat conduction) converges with `T_max = 500`, `T_min = 300`; example 02 (cantilever beam)
converges with `tip_disp_y = -1.7116e-3` m and `vonmises_max = 3.9959e7` Pa.

## Phase 2 is complete

Phase 2 is complete: the MED → Exodus mesh bridge preserves group names, and §2.4's
contract is tested end to end. `core/mesh/` holds `export.py` (SMESH → MED, pinned to MED
4.1), `convert.py` (MED → Exodus via netCDF4) and `elements.py` (type and side tables).
Group names verified in Exodus for 3D tet, 3D hex, 2D quad **and** TET10 — both by reading
the file back and by `moose-opt` reporting them. Example 04 solves on an SMESH mesh with
BCs bound to real group names, giving `T_max = 500` / `T_min = 300`, the same answer as
example 01. 212 unit tests and 24 `docker`-marked integration tests pass. Phase 3 is the
SALOME dock plugin.

## §8's group-loss risk is retired

`CLAUDE.md` §8 names group loss in mesh conversion as the project's most likely failure
mode. As of Phase 2 it is demonstrated against, not assumed: names survive SMESH → MED →
Exodus → MOOSE for TET4, TET10, HEX8 and QUAD4, they land on the geometrically correct
faces, and a BC naming a group the mesh lacks is refused before the solver starts. Two real
silent-loss mechanisms were found and closed on the way — see the MED version and meshio
Exodus-writer facts above.

## Phase 1 physics is steady only

Both Phase 1 plugins accept only `[Executioner] type = Steady` and *refuse* anything else
in `validate()` rather than silently emitting a steady kernel set under a transient
executioner. Transient conduction needs `HeatConductionTimeDerivative` plus a density
material; dynamics needs `Physics/SolidMechanics/Dynamic`. Neither is implemented, because
neither has an example to verify it against.

## moosebridge multi-rank MPI is untested

`runner/docker.py` wires `--ncpus > 1` to `mpiexec -n N moose-opt`, but MPI under
`--user <uid>` with a uid absent from the image's `/etc/passwd` has never been run on this
host. Phase 1 defaults to `ncpus = 1`. Treat the multi-rank path as unverified.

## Phases 0 and 1 are committed; Phase 2 is on its own branch

Phases 0 and 1 are committed as a single initial commit on `phase-1-headless-core`, made
2026-11-10 when the user asked for it. Phase 2 continues on `phase-2-mesh-bridge` branched
from it, per `CLAUDE.md` §7. The standing agreement still holds otherwise: do not commit
without being asked.

## SALOME's default MED export cannot be read outside SALOME

SALOME 9.16's `ExportMED` defaults to `minor=-1`, which writes **MED 6.0.1**. Ubuntu
24.04's apt-owned libhdf5 1.10.10 cannot read its string datatypes, so every group name
fails with `KeyError: Unable to open object (bad version number for datatype message)` on
`FAS/<mesh>/{ELEME,NOEUD}/FAM_*/GRO/NOM`. Always export with `minor=41` (MED 4.1.0), which
is what `core/mesh/export.py` pins. `minor=40` (MED 4.0.1) also works; 41 is the newest
that does.

## The MED version trap looks fine from inside salome shell

Testing a MED 6.x file's group names *inside* `./salome shell` succeeds, because that
environment puts SALOME's own newer libhdf5 ahead on `LD_LIBRARY_PATH`. On the bare system
interpreter — the one `moosebridge.core` must run on — the same file fails. Never verify
MED readability from inside `salome shell`.

## meshio cannot write Exodus groups

`meshio`'s Exodus writer emits **no sets at all**: its module contains zero occurrences of
`side_set`, `node_set`, `ss_names`, `ns_names` or `eb_names`. It declares a `num_node_sets`
dimension and then writes neither contents nor names. So `meshio.write` to Exodus would
drop every group name silently. `core/mesh/convert.py` reads MED with meshio but writes
Exodus itself with `netCDF4` (decision D7).

## meshio puts MED groups in non-standard attributes

`meshio`'s MED reader does not use `cell_sets`/`point_sets`. It exposes `mesh.cell_tags`
and `mesh.point_tags` (family id to list of group names) plus per-entity family ids in
`cell_data["cell_tags"]` / `point_data["point_tags"]`. Element families are negative,
node families positive, and family 0 means "no family". Its own MED writer notes these work
"only for med -> med".

## medcoupling does not import on the bare interpreter

`import medcoupling` fails with `ModuleNotFoundError` under plain `/usr/bin/python3`; it
resolves only inside `./salome shell`. So it cannot be a dependency of `moosebridge.core`
without breaking `CLAUDE.md` §2.1. `env/VERSIONS.md` records it as importable, which is
true only in SALOME's environment.

## MED is opposite-handed to Exodus in 3D

Writing MED 3D connectivity into Exodus unchanged produces **inverted elements**:
`moose-opt` reports `Global mesh volume = -0.04` for a 1.0 x 0.2 x 0.2 bar instead of
+0.04. The node permutations are `TETRA4 (0,2,1,3)`, `HEX8 (0,3,2,1,4,7,6,5)` and
`TETRA10 (0,2,1,3,6,5,4,7,9,8)`. 2D quads need no permutation.

## TET10's inversion fix has a silent-wrongness trap

Swapping only a TET10's corner nodes gives a positive volume while leaving every mid-edge
node attached to the **wrong edge** — a quadratic mesh that looks healthy and is wrong. The
mid-edge nodes must be remapped too, which is why the permutation is
`(0,2,1,3,6,5,4,7,9,8)` and not `(0,2,1,3,4,5,6,7,8,9)`. Verify by checking each mid-edge
node lies at the midpoint of the corner pair its Exodus slot claims; volume alone passes
the broken version.

## Exodus side numbering for HEX8 and QUAD4

Derived from Exodus files libMesh itself wrote, as 0-based local corner indices:

```
HEX8    1:(0,1,4,5) 2:(1,2,5,6) 3:(2,3,6,7) 4:(0,3,4,7) 5:(0,1,2,3) 6:(4,5,6,7)
QUAD4   1:(0,1)     2:(1,2)     3:(2,3)     4:(0,3)
TETRA4  1:(0,1,3)   2:(1,2,3)   3:(0,2,3)   4:(0,1,2)
```

Exodus sidesets are `(element, local side)` pairs, **not** lists of face elements. A
quadratic type reuses its first-order table because meshio puts corner nodes first.

## MOOSE accepts `[Mesh] type = FileMesh`

`type = FileMesh` with `file = <name>.e` works in the pinned snapshot with **no deprecation
warning**. The mesh filename is written bare, because `runner/docker.py` copies the mesh
into `runs/<ts>/` beside the input, so no absolute host path enters the generated file or
the container command.

## A user plugin MUST be named `salome_plugins.py` — no other name is ever loaded

SALOME's plugin manager does **not** scan the user directory for files ending in
`_plugins.py`. It builds one exact path and tests for it:

```python
# salome_pluginsmanager.py:146,265
MATCH_ENDING_PATTERN = "_plugins.py"
plugins_file_name = self.name + MATCH_ENDING_PATTERN
plugins_file = os.path.join(directory, plugins_file_name)
if os.path.isfile(plugins_file):          # exact match, no globbing
```

For the general **Tools ▸ Plugins** menu `self.name` is `salome`, so the only file ever
loaded from `~/.config/salome/Plugins` is **`salome_plugins.py`**. Measured 2026-11-13 after
`env/install_plugin.sh` wrote `moosebridge_salome_plugins.py`: the install reported success,
the package imported fine, and the entry simply never appeared in the menu.

**The trap within the trap:** the same module *does* have a loose
`endswith(MATCH_ENDING_PATTERN)` check at line 231 — but that is `analyseFile`, used only
for the `<MODULE>_ROOT_DIR/share/salome/plugins` tree, which is walked recursively. Reading
that line and generalising from it is how the wrong filename gets chosen. The shipped files
confirm the convention: `salome_plugins.py`, `smesh_plugins.py`, `geom_plugins.py`.

**Consequence:** there is exactly **one** general-plugins slot per directory. If something
else already owns it, merge into that file or install elsewhere and set
`SALOME_PLUGINS_PATH`. `env/install_plugin.sh` refuses to overwrite a file it does not
recognise.

**Verify an install by discoverability, not importability.** "The package imports" is true
no matter where the loader was written, so it proves nothing about whether SALOME can see
it. Check the exact filename and directory.

## The SALOME plugin is registered by a loader, not by copying the package

`env/install_plugin.sh` writes `~/.config/salome/Plugins/salome_plugins.py`, which puts the
repo on `sys.path` and calls `moosebridge.salome_plugin.register()`. The package stays in
the repo under version control, so an edit is live at the next SALOME start with no
reinstall. The repo path containing spaces is harmless here — `sys.path` entries are Python
strings. The space rule applies only to the container command.

## A Steady run writes TWO time steps, and ParaView opens at the first

MOOSE's `Steady` executioner writes `t = 0` holding the **initial condition** and `t = 1`
holding the **solved field**. ParaView/ParaVis opens a file at its *first* time step, so a
freshly opened result shows the initial condition — for `initial_condition = 300`, a flat
300 K field with the colour bar pinned at 3.0e+02, which is indistinguishable from a solve
that did nothing.

Measured 2026-11-15 on a converged run whose CSV reported `T_max = 500`: the view showed
~300 until the scene was advanced. `salome_plugin/paravis_loader.py` now calls
`GetAnimationScene().GoToLast()` **and** sets `view.ViewTime` (which of the two actually
drives the displayed field has varied across ParaView versions), before colouring — so the
transfer function is built from the solution rather than the IC. Opening a result by hand
needs the VCR **last frame** button for the same reason.

This is also why `final_values()` reads the **last** CSV row, not the first.

## A HIT block is keyed by name, so duplicate names silently drop entries

`[BCs]`, `[Postprocessors]` and friends are name-keyed, so building them as a Python dict
means a repeated name **overwrites** the earlier entry. The generated file is valid HIT, it
round-trips perfectly against the pinned `pyhit`, and it solves a *different problem* —
nothing downstream can detect it. Two boundary conditions both called `hot` become one.

`hit_writer._bc_blocks` and `_named_list_blocks` now raise `InputGenError` naming both
entries and their boundaries. Found 2026-11-15 while investigating why GUI studies kept
arriving with a single BC; the dock's name field defaulted to `hot` and never reset, so
changing only the boundary and value walked straight into it.

The dock now suggests a name from the chosen boundary (`clamped` → `clamped_bc`), replacing
only a suggestion the user has not edited — so untouched defaults cannot collide.

## One Dirichlet boundary gives a uniform field, and that is not an error

Steady conduction with exactly one Dirichlet boundary and no flux condition is **well
posed** — and its only solution is that value everywhere, so `T_max == T_min`. It converges
in one nonlinear iteration and looks like a successful run.

It bit the first GUI run (2026-11-15): one BC was entered instead of two, validation passed
because one Dirichlet satisfies "not singular", and the answer was correct and useless.

Because it is legal physics it cannot be refused, so `PhysicsPlugin.warnings()` exists
alongside `validate()`: `validate()` answers *can this be solved*, `warnings()` answers *is
this what you meant*, and only the former blocks. `heat_transfer.warnings()` names the
boundary and value rather than giving generic advice.

## The Plugins menu re-scans every time it is opened

`PluginsManager.__init__` wires `self.basemenu.aboutToShow.connect(self.importPlugins)`, so
the plugin files are re-read each time the Tools menu is opened, not only at startup. A
newly installed or renamed loader can therefore appear in a **running** SALOME without a
restart — and equally, a loader that has been edited is re-executed on the next menu open.

## The dock's logic is outside the dock

`salome_plugin/study_builder.py` and `salome_plugin/controller.py` import **nothing** from
SALOME or Qt, despite living under `salome_plugin/`. All the dock's decisions live there so
they can be unit-tested; `dock.py` only reads widgets and calls one controller method per
button. A unit test asserts both modules still import on a bare interpreter. See D12.

## Example 05 is the dock's recorded output

`tests/examples/05_plate_from_dock/study.json` was produced by the same
`study_builder.build_study()` the dock's Save button calls, and a unit test asserts the
builder still produces it byte for byte. Since the widgets cannot be asserted on in CI,
this is the only thing pinning what a GUI-made study contains.

## A GUI study is written straight into the studies root

The dock creates `<studies_root>/<study name>/` and exports its mesh into that folder's
`mesh/` subdirectory, so `workflow.stage()` is a no-op for it. A study name with a space or
a path separator is refused while the user is still typing it, rather than at `docker run`.

## ParaVis opens a result with File ▸ Open ParaView File…

SALOME's plain **File ▸ Open…** opens saved SALOME *studies* and asks for an `.hdf` file;
it cannot open a MOOSE result. With the ParaVis module active, the File menu gains
**Open ParaView File…** (label read from `PARAVIS/share/salome/resources/paravis/
PARAVIS_msg_en.qm` in this 9.16 install), which opens `case_out.e` with the Exodus II
reader. The path is the WSL one, `/mnt/d/studies/...`, because SALOME runs inside the
distro. Found 2026-11-22 when the first manual attempt asked for `.hdf`.

## ParaVis is reached as `pvsimple` inside SALOME

**`pvsimple` is the name that resolves.** Measured inside `./salome shell` on this install,
2026-11-13: `import pvsimple` succeeds. `salome_plugin/paravis_loader.py` tries it first and
keeps `paraview.simple` as a fallback for a standalone ParaView.

## `smeshBuilder` has no study-wide mesh enumerator

`smesh.GetMeshes()` **does not exist** — calling it raises
`AttributeError: 'smeshBuilder' object has no attribute 'GetMeshes'`. `GetMeshNames()` does
exist but **takes an argument**, so it is not the enumerator its name suggests. To list the
meshes in a study, walk the tree:

```python
component = salome.myStudy.FindComponent("SMESH")
iterator = salome.myStudy.NewChildIterator(component)
# children include the Hypotheses and Algorithms folders as well as meshes
```

Filter entries by `hasattr(obj, "GetMeshInfo")` — verified to admit meshes and reject both
folders — then wrap with `smesh.Mesh(obj)` to get something carrying `ExportMED` and
`GetGroups`. This is what `salome_plugin/group_picker.meshes_in_study()` does.

## `qtsalome` is a flat module, not a package

The whole of `qtsalome.py` is `QT_SALOME_VERSION=5` plus `from PyQt5.Qt import *` wrapped in
a bare `try/except: pass`. Two consequences:

1. **There are no `QtCore` / `QtGui` / `QtWidgets` submodules.** `from qtsalome import
   QtWidgets` fails with ImportError. Every Qt class is a flat attribute:
   `qtsalome.QDockWidget`, `qtsalome.QTimer`, `qtsalome.Qt.RightDockWidgetArea`.
2. **A failed PyQt5 import is swallowed**, leaving an importable but *empty* module. So
   check for a class you need (`hasattr(qtsalome, "QDockWidget")`) rather than trusting
   that the import succeeded — `salome_plugin/dock.py` does this in `_qt()`.

## `salome_pluginsmanager` imports without a GUI but cannot register

Inside `./salome shell` the module imports fine, yet its module-level
`current_plugins_manager` is `None` — only the desktop builds that singleton. `AddFunction`
then raises `AttributeError: 'NoneType' object has no attribute 'AddFunction'`. So a
`register()` that guards only `ImportError` still raises in a GUI-less session, which would
take the whole Plugins menu down. `salome_plugin/__init__.py` catches both.

## Converted meshes carry a group-name sidecar

`core/mesh/convert.py` writes `<mesh>.e.groups.json` listing the blocks, sidesets and
nodesets it emitted. Validation reads that rather than opening the Exodus file, which keeps
`netCDF4` out of the validation path. `python3 -m moosebridge mesh <study>` prints it — the
way to find out what group names a mesh offers before writing BCs against them.

## A converted mesh is current only if its sidecar says so

The sidecar also records `source_sha256` (the MED it was made from) and `converter`
(`convert.CONVERTER_VERSION`). `ensure_exodus` reconverts when either differs. Comparing
mtimes, as it did until 2026-11-24, kept a stale Exodus when a MED was replaced by a file
with an older mtime, and never let a converter fix reach a mesh converted before it (audit
R11). **Bump `CONVERTER_VERSION` whenever a change to `convert.py` or `elements.py` would
convert the same MED differently.** A sidecar with no provenance is reconverted once.

## A 2D mesh may lie in any coordinate plane

`convert._coordinates` drops whichever coordinate is constant, not only z. The two that
remain become MOOSE's x and y in their original order: in an **XZ** plate, SALOME's z is
MOOSE's `y`, so `disp_y` there is SALOME's z-displacement. A plate that is tilted, with no
constant coordinate, is refused. Clockwise 2D elements, which SALOME writes for a reversed
face, are re-wound on read rather than refused as "inverted". Measured 2026-11-24: an XZ
plate and a mirrored XY plate both reach MOOSE with volume +0.2 and both sidesets (audit
M1).

## The dock prepares a run off the GUI thread

`DockController(background=True)`, which the dock uses, hands `workflow.submit` (staging,
conversion, round-trip verify, `--check-input`) to a worker thread and collects it in
`poll()`. Cancel runs `docker kill` on a thread too, and a Cancel pressed during preparation
stops the job the moment it starts. Export deliberately stays on the GUI thread, because
`ExportMED` is a call on the live SMESH object. Headless callers and the tests keep the
synchronous default (audit G4).

## A study's name is fixed once its folder exists

After the mesh is exported the study's folder exists and is named after the study, so the
dock locks the name field and `controller.save()` refuses a mismatching name. **New study**
forgets the folder (the form and the picked mesh are kept) so the next export makes a new
one. Before 2026-11-24 a rename wrote `study.json` with the new name into the old folder
(audit G6).
