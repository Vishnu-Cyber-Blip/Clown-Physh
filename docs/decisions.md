# Decisions

Architectural choices made outside `CLAUDE.md`, with the reasoning, so they are not
silently re-litigated later.

## D1 — MOOSE runs in a container, not a source build

**Date:** 2026-11-04 · **Status:** accepted

`CLAUDE.md` §5.2 treats a source build as the expected route and Docker as the alternative.
On this host the source build is the wrong trade: 15.6 GB of host RAM yields ~10 GB inside
WSL against §8's recommended 16 GB, so `modules/combined` is a 2–4 hour compile that can
die on memory. The installed `idaholab/moose` image ships every module prebuilt with
`moose-opt` on the PATH — the `combined-opt` equivalent §3/§4 assume.

Secondary benefit: the container isolates MOOSE's GCC 13 / OpenMPI / PETSc stack from
SALOME's bundled Python and Qt, which §8 explicitly warns against disturbing.

`runner/docker.py` is the primary runner. `runner/local.py` stays an interface-conforming
stub for a future native MOOSE.

## D2 — inputgen uses a pure-Python HIT writer; round-trip verification runs in the container

**Date:** 2026-11-04 · **Status:** accepted

`CLAUDE.md` §2.3 offers two routes: `pyhit` from `moose/python`, **or** a tested HIT writer
plus Jinja2 templates. The first is not available to us.

`pyhit` is not a pure-Python module. Its `hit.so` links:

- 12 × `/opt/wasp/lib/libwasp*.so.04` (WASP)
- `/opt/openmpi/lib/libmpi.so.40` (OpenMPI)
- Rocky Linux 8 `libstdc++` / glibc 2.28

Confirmed empirically: extracting `hit.so` and importing it under Ubuntu's Python 3.12
fails with `ImportError: libwasphit.so.04: cannot open shared object file`. Supplying that
whole native stack to SALOME's bundled Python is precisely the library collision §8 forbids,
and the extension is built against the container's Python 3.14.6 besides.

**Therefore:**

1. `core/inputgen` writes `.i` files with a **pure-Python HIT writer** + Jinja2 templates.
   No native dependencies, so it imports cleanly inside SALOME's Python (§2.2).
2. §2.3's "every generated file must round-trip-parse" is satisfied by parsing **in the
   container** with the version-matched `pyhit` at
   `/opt/moose/share/moose/python`. This is stronger than host-side parsing: it validates
   against the exact parser the pinned solver uses.

Consequence: `core/inputgen`'s round-trip *tests* require Docker. Acceptable — §2.1 only
forbids a SALOME dependency in core, and the runner needs Docker regardless. Mark those
tests with the `docker` pytest marker declared in `pyproject.toml`.

## D4 — SALOME is the *native* UB24.04 build, so it shares the system Python

**Date:** 2026-11-04 · **Status:** accepted (consequence of the available download)

The archive is `SALOME-9.16.0-native-UB24.04-SRC`. "native" means SALOME links against
distro libraries and **bundles no Python**: its launcher sets `PYTHONBIN=/usr/bin/python3`,
`PYTHON_VERSION=3.12`, `PYTHON_ROOT_DIR=/usr`. Three consequences.

**1. `CLAUDE.md` §8's warning changes shape.** §8 says not to upgrade packages "SALOME
ships itself (numpy, PyQt)". A native build ships neither — they are apt's `python3-numpy`
and `python3-pyqt5`. The operative rule becomes: let apt own them, never pip over them.
Ubuntu 24.04's PEP 668 marker (`/usr/lib/python3.12/EXTERNALLY-MANAGED`) enforces this
anyway.

**2. No pip is needed at all.** `CLAUDE.md` §5.4 suggests
`./salome shell -- python -m pip install meshio jinja2`. Both turned out to be packaged for
24.04 (`python3-meshio` 5.3.5, `python3-jinja2` 3.1.2), so they come from apt alongside the
SALOME prerequisites. This avoids `--break-system-packages` and keeps one package manager
in charge of that interpreter. `pip` isn't even installed.

**3. `moosebridge/core` targets Python 3.12.** That is the interpreter the SALOME plugin
will run under, so it is the floor for core. `pyproject.toml` declares `>=3.9` for CLI/test
use elsewhere, but 3.12 is what matters in the GUI.

This also independently confirms **D2**: the container's `hit.so` is built for Python
3.14.6, so it could not load in SALOME's 3.12 even if its native WASP/OpenMPI dependencies
were satisfied. The pure-Python HIT writer is the right call twice over.

## D3 — studies live under `/mnt/d/studies`, bind-mounted at identical paths

**Date:** 2026-11-04 · **Status:** accepted

Mounting `-v /mnt/d/studies:/mnt/d/studies` makes a path valid both inside and outside the
container, so `core/platform.py` needs no translation layer.

A Windows-drive path is also *required*, not merely convenient: Docker Desktop's daemon runs
in its own WSL VM and cannot see the `Ubuntu` distro's `/home`, so a Linux-filesystem bind
mount fails outright.

Cost: `/mnt/d` is drvfs and slow for many small files (measured: 12.4 MB in 66 s). Accepted;
if solve I/O becomes a bottleneck, stage `runs/<ts>/` on ext4 and copy results out.

## D5 — Phase 1's examples use `GeneratedMesh`; real named groups wait for Phase 2

**Date:** 2026-11-05 · **Status:** accepted

`CLAUDE.md` §6 sets Phase 1's exit criterion as "examples 01–02 run to completion via CLI"
and Phase 2's as the group-preserving MED → Exodus bridge. Taken literally those two are
circular: a Phase 1 example needs a mesh, and the only mesh route in the architecture is
Phase 2's — so Phase 1 could not close until Phase 2 landed, and the phase ordering
collapses.

**Therefore:** both Phase 1 examples build their mesh with MOOSE's built-in `GeneratedMesh`
and attach BCs to its named `left` / `right` / `top` / `bottom` boundaries, exactly as the
already-verified [tests/examples/01_plate_conduction/plate.i](../tests/examples/01_plate_conduction/plate.i)
does. `core/mesh/` stays empty through Phase 1, and §2.4's "SMESH group name == MOOSE
`block`/`boundary` name" contract is tested in Phase 2 against real SMESH groups across 3D
tet, hex and 2D quad.

Consequence: `PhysicsPlugin.required_groups()` is exercised in Phase 1 only against
`GeneratedMesh`'s built-in boundary names. That is enough to prove the validation *path*,
but it is **no evidence** about group preservation — §8's "group loss in mesh conversion",
the project's most likely failure mode, remains entirely Phase 2's to demonstrate. A green
Phase 1 must not be read as retiring that risk.

## D6 — studies stage into the studies root, and the input is copied into each run

**Date:** 2026-11-05 · **Status:** accepted

Two measured facts force this.

**1. MOOSE writes output beside the input file, not into the working directory.** With cwd
`runs/ts1` and `-i ../../input/case.i`, the solve converged but `runs/ts1` stayed empty and
`case_out.e` / `case_out.csv` appeared in `input/`. So §2.6's `runs/<timestamp>/` can only
hold a run's artefacts if the generated input is *copied there* and solved with a relative
`-i case.i`. See [container-contract.md](container-contract.md) §4 for the measurement and
the resulting layout.

**2. The repo path contains spaces** (`D:\Projects\Leap Of Faith\Clown Physh`) while the
container command reaches the image as a single string parsed by `bash -l -c`, where a
space would split it (§1 of the same document). The studies root `/mnt/d/studies` is
space-free; the repo is not, and renaming the user's directories is not on the table.

**Therefore** a study is *defined* anywhere — `tests/examples/` in the repo — but *runs*
under the studies root. `cli.py` copies `study.json` there when the study is outside it, and
a study already inside the root is used in place with no copy at all.

This does not weaken §2.6's "no hidden state elsewhere": the repo copy is the study
**definition** under version control, and the staged folder is the **working** study that
owns `input/`, `runs/` and nothing else. The relationship is one-way and explicit — the CLI
prints `staged study into <path>` whenever it copies — so there is never ambiguity about
which folder a result came from. The alternative, mounting the repo path directly, would
mean carrying spaces through the container command for no gain.

Cost: `study.json` exists in two places for a staged study, and editing the repo copy does
not change a previous run. That is the intended direction — a run in `runs/<ts>/` keeps the
exact input it was solved with, so it stays reproducible after the definition moves on.

## D7 — `convert.py` writes Exodus II itself, because `meshio` cannot write its groups

**Date:** 2026-11-10 · **Status:** accepted

The obvious Phase 2 implementation is `meshio.read(med)` then `meshio.write(exodus)`. It is
also silently wrong, in exactly the way `CLAUDE.md` §8 warns about.

`meshio` 5.3.5 reads and writes both formats, but its Exodus writer emits **no sets of any
kind**. `/usr/lib/python3/dist-packages/meshio/exodus/_exodus.py` contains **zero**
occurrences of `side_set`, `node_set`, `ss_names`, `ns_names` or `eb_names`: it declares a
`num_node_sets` dimension from `mesh.point_sets` and then writes neither the set contents
nor any name array. A pass-through would therefore produce a geometrically perfect mesh
with **every group name gone** — §2.4's contract destroyed, by our own converter, with no
error anywhere.

So the halves are split:

- **Read with `meshio`.** It handles MED's HDF5 layout and element decoding. Groups arrive
  in non-standard attributes — `mesh.cell_tags` / `mesh.point_tags` map a family id to its
  group names, per-entity ids come as `cell_data["cell_tags"]` — which its own MED writer
  marks as working "only for med -> med". Enough to reconstruct membership.
- **Write Exodus directly with `netCDF4`.** The name arrays are then ours byte for byte.

`medcoupling` was considered and rejected for this: `import medcoupling` fails outright on
the bare system interpreter and resolves only inside `./salome shell`, so making it
`core`'s dependency would break §2.1's "core must import and run without SALOME". It stays
useful SALOME-side and as a cross-check, not as the converter.

`netCDF4` 1.6.5 is apt-owned and already present, which is the condition §2.2 sets for it.
The Exodus structure written mirrors what libMesh itself produces — separate
`coordx`/`coordy`/`coordz`, `|S1` name matrices of width `len_name`, 1-based connectivity
and 1-based global element ids in sidesets, `file_size = 1` NetCDF3 — learned by dumping a
Phase 1 output rather than from the spec alone.

## D8 — MED export is pinned to MED 4.1, because SALOME's default is unreadable off-SALOME

**Date:** 2026-11-10 · **Status:** accepted

SALOME 9.16's `ExportMED` defaults to `minor=-1`, which writes **MED 6.0.1**. Its string
datatype encoding cannot be read by Ubuntu 24.04's apt-owned libhdf5 1.10.10. Every attempt
to read a group name fails with

```
KeyError: Unable to open object (bad version number for datatype message)
```

on `FAS/<mesh>/{ELEME,NOEUD}/FAM_*/GRO/NOM` — precisely the group names §2.4 makes the
contract, lost at the *first* step of the bridge.

The trap is that it **appears to work**: tested inside `./salome shell`, the names read
fine, because that environment puts SALOME's own newer libhdf5 ahead on
`LD_LIBRARY_PATH`. On the bare interpreter `core` must run on, it does not. Anyone
verifying the export from within SALOME would conclude it was fine.

Measured across the available values: `minor` of -1 and 0..30 all write MED 6.0.1 with
unreadable names; `minor=40` writes MED 4.0.1 and `minor=41` writes MED 4.1.0, both of
which read back correctly. **41 is the newest that works**, so `core/mesh/export.py` pins
`MED_MINOR = 41` and `convert.read_med` recognises the 6.x symptom and says what to do
about it.

Consequence: meshes must be exported *through* `export.py`, not by calling `ExportMED`
directly. Upgrading SALOME, or Ubuntu's libhdf5, is the thing that could retire this pin —
re-measure before changing it.

## D9 — `core/mesh/export.py` is duck-typed and imports nothing from SALOME

**Date:** 2026-11-10 · **Status:** accepted

`CLAUDE.md` §3 places `export.py` under `core/`, while §2.1 says **only**
`moosebridge/salome_plugin` may import `salome`, `GEOM`, `SMESH`, `SalomePyQt` or
`qtsalome`. Read literally, a `core` module that exports an SMESH mesh cannot exist.

It can, because the caller already holds the mesh object: `export_med(mesh, path)` just
calls `mesh.ExportMED(...)` on it. No `import SMESH` is needed — not even a function-local
one, which would satisfy §2.1's letter while breaking its spirit.

Both constraints then hold exactly as written, and the module is unit-testable against a
stand-in object on a bare interpreter, which is where its real value sits: the group-name
rules (length, legal characters, duplicates) are pure logic that the Phase 3 dock can reuse
to reject a bad name while the user still has the mesh open, rather than after a failed
solve.

A unit test asserts no forbidden module has been imported, so a later convenience import
fails the suite.

## D10 — group dimension decides the MOOSE role; out-of-scope elements are refused

**Date:** 2026-11-10 · **Status:** accepted

The mapping, with no inference about what a group "means":

| group dimension | Exodus role | name array |
|---|---|---|
| == mesh dim | element block | `eb_names` |
| == mesh dim − 1 | sideset | `ss_names` |
| 0 (nodes) | nodeset | `ns_names` |
| anything else | refused |  |

Unnamed lower-dimensional elements (MED routinely carries edge elements in a 3D mesh) are
ignored; a *named* group at an unusable dimension is an error, because the user meant
something by the name and dropping it loses a contract name silently.

**Element scope**, set with the user: first-order tets, hexes and quads, plus **TET10** —
the quadratic type §8 names explicitly, and SALOME's default for many tet meshes. HEX20,
QUAD8, wedges and pyramids are **refused with an actionable message**, never converted by
guessing a side ordering.

**Sidesets** are the hard part: Exodus stores `(element, local side)` pairs while MED hands
over boundary faces as their own elements. The converter builds a corner-node-set →
(element, side) lookup and resolves each face through it; an unmatched face is an error, so
a wrong side table is noisy rather than invisible. Matching on the *unordered corner set*
makes within-side orientation irrelevant and lets a quadratic type reuse its first-order
table — `meshio` puts corner nodes first, verified against the fixtures.

Three things were derived empirically rather than recalled, and `docs/quick-facts.md`
records them atomically:

1. **Side tables.** HEX8's and QUAD4's were recovered from Exodus files libMesh itself
   wrote in Phase 1, by cross-referencing each sideset's (element, side) pairs against the
   node coordinates and the `GeneratedMesh` name that fixes the physical plane. Both came
   out consistent across every element.
2. **MED is opposite-handed to Exodus in 3D.** Writing MED connectivity through unchanged
   gives inverted elements: `moose-opt` reported `Global mesh volume = -0.04` for a
   1.0 × 0.2 × 0.2 bar. The permutations are `TETRA4 (0,2,1,3)`,
   `HEX8 (0,3,2,1,4,7,6,5)`, `TETRA10 (0,2,1,3,6,5,4,7,9,8)`; 2D quads need none.
3. **TET10 has a silent-wrongness mode.** Swapping only its corners also yields a positive
   volume while leaving every mid-edge node attached to the **wrong edge**. It was caught
   by independently checking that each mid-edge node lies at the midpoint of the corner
   pair its Exodus slot claims. Volume alone would have passed it.

Because of (3), `convert.py` re-checks orientation on every read and refuses a mesh with
non-positive element volumes, so a future wrong table fails loudly instead of inverting.

Finally, `convert()` writes a `mesh.e.groups.json` sidecar listing what it emitted. That
keeps `netCDF4` out of the *validation* path — `physics/base.py` checks BC boundary names
against the mesh's real groups by reading small JSON — and gives a human an answer to "what
names does this mesh offer?", which `moosebridge mesh <study>` prints.

## D11 — orchestration lives in `core/workflow.py`, not in the CLI

**Date:** 2026-11-12 · **Status:** accepted

Through Phases 1 and 2 the sequence a run performs — stage, convert the mesh, generate,
round-trip verify, make `runs/<ts>/`, submit — lived inside `cli.cmd_run`, mixed with
argparse and `print`. That was fine while the CLI was the only front end.

Phase 3 adds a second one. A dock that re-implemented the sequence would hold a **second
copy of decision D6's staging rules**, and D6 is exactly the kind of policy that is wrong
for weeks before anyone notices: a study staged to the wrong place still solves, it just
writes its results somewhere nobody looks, or fails at `docker run` with a message about a
mount rather than about staging.

So the sequence moved to `core/workflow.py`, and `cli.py` became argparse, printing and the
wait loop. `cli.stage`, `cli.generate`, `cli.new_run_dir` and `cli.prepare_mesh` are kept as
re-exports of the moved functions, so existing callers and tests keep resolving.

**`submit()` returns as soon as the job is running** rather than waiting for it. That is the
one real design choice here. The CLI wants to block; a Qt dock must not, because blocking
freezes the event loop and the panel stops repainting mid-solve — including the log it is
supposed to be tailing. Returning a `SubmittedRun` lets the CLI loop on it and the dock poll
it from a `QTimer`, with neither shape imposed on the other.

Core stays SALOME-free (§2.1): `workflow.py` imports nothing the CLI did not already.

## D12 — the dock's logic lives outside the dock

**Date:** 2026-11-12 · **Status:** accepted

`CLAUDE.md` §6 makes Phase 3's exit criterion *"example 01 done fully from the GUI"* — a
criterion no test can assert. Every previous phase could be closed by running something;
this one is closed by a person clicking.

Taken naively that means Phase 3's code is untested code. The response is to make the
untestable part as small as possible:

| Module | Imports | Tested by |
|---|---|---|
| `salome_plugin/study_builder.py` | nothing from SALOME or Qt | `tests/unit/test_study_builder.py` |
| `salome_plugin/controller.py` | nothing from SALOME or Qt | `tests/unit/test_controller.py` |
| `salome_plugin/group_picker.py` | SMESH, lazily | its pure logic (`role_for`, `summary`) is unit-tested against a stand-in mesh |
| `salome_plugin/dock.py` | `qtsalome`, `SalomePyQt` | nothing — by design |
| `salome_plugin/paravis_loader.py` | `pvsimple`/`paraview.simple` | nothing — ParaVis only exists in a session |

`dock.py` reads widgets into a `FormState` and calls one controller method per button. What
is left unverifiable is therefore "is this button connected to that method", and not any
decision about what a study contains, which names are legal, or when a run may start.

Two consequences worth stating:

- **`study_builder` and `controller` sit under `salome_plugin/` but import no SALOME.**
  That looks like a §2.1 violation and is the opposite of one: §2.1 constrains `core`, and
  these modules are stricter than they need to be, on purpose. A unit test asserts it, so a
  later convenience import fails the suite.
- **The dock never re-implements a rule.** Validation is `plugin.validate()`, group-name
  rules are `export.validate_group_names()` (D9), boundary lists come from the converter's
  sidecar. The GUI's job is to collect input and render answers, not to have opinions.

`tests/examples/05_plate_from_dock/study.json` is the dock's own output, recorded, with a
test asserting the builder still produces it — the one thing pinning what the GUI writes.

## D13 — Phase 4 couples physics in a single input, through a composite plugin

**Date:** 2026-11-15 · **Status:** accepted

`CLAUDE.md` §6 names Phase 4 "Coupled physics (thermo-mechanical, MultiApps)". There are two
ways to couple conduction to elasticity in MOOSE, and only one is built.

**Built: one input, both physics.** Temperature and displacement are variables of the same
nonlinear system, linked by a thermal-expansion eigenstrain. This fits the pipeline that
already exists without touching it — one `case.i` is generated, round-trip verified against
the pinned `pyhit`, copied into `runs/<ts>/` and solved. Chosen with the user for that
reason: nothing about staging (D6), verification (D2) or the runner changes, so nothing
that already works is put at risk.

**Deferred: MultiApps.** A thermal sub-app feeding a mechanical main app needs a *second*
input file, and every stage would have to learn about it: `hit_writer` to emit two trees,
`verify` to round-trip both, `runner/docker.py` to copy both into the run directory, and
`results` to tell their outputs apart. It buys nothing for a one-way steady coupling. It
becomes worth it for physics with very different time scales — which needs transient
support first.

**The plugin is a composite, not a third implementation.** `physics/thermo_mechanical.py`
builds a `HeatTransfer` and a `SolidMechanics` from its own settings and merges what they
emit with the existing `hit_writer.merge_mappings`, adding only the coupling. Validation
and warnings are the two plugins' own, run in turn. So a fix to either physics reaches the
coupled case without being made twice, and a third copy of "what a conduction input looks
like" never exists to drift.

The cost is one small hook in `SolidMechanics.to_hit`: it reads optional
`eigenstrain_names` and `temperature` settings. They are opt-in, and a test asserts example
02's input is unchanged without them.

**Three things were measured in the pinned container rather than recalled**, and
`docs/quick-facts.md` records them. Two fail quietly:

1. Without `eigenstrain_names` on the `QuasiStatic` action, the eigenstrain material is
   **ignored with no message**. The solve converges; every displacement is zero.
2. Without `temperature = T` on the action, MOOSE warns `Missing coupled variables {T}`
   and the Newton solve stops with `DIVERGED_LINE_SEARCH`.
3. `automatic_eigenstrain_names = true` in place of the explicit list diverged even with
   `temperature` set, so the explicit list is what is emitted.

Because of (1), example 03's regression pin includes `disp_x_max`: a lost coupling shows up
there as exactly `0` while every other check stays green.

**Scope.** Steady, small strain, one material. `FINITE` strain is refused by the composite
as unverified. The dock is still heat-only; example 03 runs from the CLI.

## D14 — verbatim `blocks` reach all of MOOSE; the syntax dump advises, MOOSE decides

**Date:** 2026-11-15 · **Status:** accepted

Through Phase 4 a physics existed in the bridge only if someone had written a plugin for
it. That cannot scale to "everything MOOSE offers": the pinned image has 103 top-level
blocks and 425 kernel types alone.

**`study.json` gains an optional top-level `blocks`**: a nested mapping in MOOSE's own
vocabulary, the same shape `executioner` always had — a mapping is a block, anything else a
parameter. `hit_writer.build` merges it after the plugins with the existing
`merge_mappings`, so it can *extend* what a plugin emitted (one more kernel) but cannot
silently *redefine* it; a clash is refused. `physics` may be empty when `blocks` carries
the whole problem. A study is therefore plugins only, plugins plus blocks, or blocks only.
Nothing downstream changed: `block_from_mapping` already rendered arbitrary nesting and the
round-trip check already compared it.

This is how fluids arrived without a fluids plugin: the `channel_flow` template is one
`[Physics/NavierStokes/Flow]` block and a functor material.

**Two checks now look at such a study, with different authority.**

| | `core/syntax.py` | `moose-opt --check-input` |
|---|---|---|
| Knows | syntax: blocks, types, parameters, options | everything: it builds the problem |
| Cost | instant, no container | a container start, a few seconds |
| Verdict | **advice** — never blocks | **decides** — a refusal stops the run |
| Used for | forms, search, flagging a slip while typing | the gate before every solve |

The dump cannot know that a kernel needs a material property another block must supply, so
treating its findings as errors would refuse valid studies. Treating them as advice costs
nothing, because MOOSE's own check runs before every solve (`workflow.submit`, and
`moosebridge check` without solving) and is the judge. A refused input leaves no run
folder behind.

One consequence was accepted knowingly: the "every BC acts on a variable some physics
solves for" check (audit R7) stands down when `blocks` is present. An action there can
create variables the bridge cannot see — the Navier–Stokes block creates `vel_x` — so
refusing would be a false alarm, and MOOSE's check covers the case.

**The dump is fetched once per image digest and cached** under
`<studies_root>/.moosebridge/` — the one directory the container can write to (D3). It is a
cache in the strict sense: deleting it costs a 30-second regeneration, and the digest in
the filename means a moved pin can never read a stale syntax. Its format was measured, not
recalled; `docs/quick-facts.md` records it.

## D16 — MultiApps comes after Phase 5

**Date:** 2026-11-15 · **Status:** accepted (deferred work)

Decided with the user, twice: at Phase 4 (D13) and again at the start of Phase 5. Recorded
here so the reason and the shape of the work are not re-derived.

It needs the pipeline to carry **more than one input file** per study: `study.json` to hold
named sub-app inputs, `hit_writer` to emit each, `verify` to round-trip each,
`runner/docker.prepare` to copy each into the run folder (MOOSE resolves a sub-app's input
relative to the main one), and `results` to tell their outputs apart. `[MultiApps]` and
`[Transfers]` themselves already fit in `blocks`.

It was put after Phase 5 because it mainly pays off for physics with different time scales,
and transient solves only became reachable in Phase 5.

## D17 — MultiApps: sub-apps are studies, MultiApps and Transfers stay verbatim

**Date:** 2026-11-24 · **Status:** accepted (Phase 6, the work D16 deferred)

**The shape.** `study.json` gains an optional `subapps` object. Each key is a sub-app's
name, which is also the stem of its generated input `<name>.i`. Each value is a study
without `name` or `subapps`, with the same keys, schema and plugins as any study. The
`[MultiApps]` and `[Transfers]` blocks that run the sub-apps and move fields between them
go in the main study's verbatim `blocks` (D14), in MOOSE's own vocabulary. The bridge
invents no second vocabulary for coupling, so any MultiApp or Transfer type MOOSE offers is
reachable.

**Three things were measured in the pinned container rather than recalled:**

1. MOOSE resolves a MultiApp's `input_files` relative to the **main input file**, not the
   working directory. A run from `/mnt/d/studies` still found `subdir/sub.i` next to its
   main input.
2. A sub-app instance writes `<main output>_<MultiApp><index>.e` and `.csv` beside the main
   input, e.g. `case_out_mechanics0.e`.
3. `moose-opt --check-input` on the main input builds the sub-apps too. It refused a
   misspelled object type in the sub-app, and a missing sub-app input.

**What each stage does with them.** `generate` writes `input/<name>.i` beside `case.i` and
deletes inputs of sub-apps since removed. `stage` and `prepare_mesh` handle every
sub-app's file mesh. `roundtrip_verify` checks every generated file (§2.3 says *every*).
`DockerRunner.prepare` copies the sub-app inputs and their meshes into the run folder by
bare name, because of (1). `results` splits sub-app outputs from the main result, because
of (2). The `--check-input` gate needed no change, because of (3).

**One check the bridge adds.** `hit_writer.build` refuses the study when the inputs
`[MultiApps]` runs and the sub-apps the study declares are not the same set. Either
mismatch would otherwise show up only at solve time as a missing file, or never: a
declared sub-app nobody runs is silently ignored.

**Bare names everywhere in the run folder**, so two *different* files sharing a name are
refused rather than overwritten, both for meshes (`workflow`) and for staged files (the
runner).

**Out of scope for now:** sub-apps of sub-apps; sub-app input files written by hand
rather than generated; editing sub-apps from the dock. A `[MultiApps]` block can be added
from the dock's Advanced tab, but the sub-app itself has to be written in `study.json`.

**The evidence.** Example 07 splits example 03's bar across two apps, with conduction in
the main app and mechanics in a sub-app fed `T`. It gives `disp_x_max = 1.2084644e-3` and
`vonmises_max = 3.0426151e7`, the same values as example 03's single input. A steady
one-way coupling is the same problem, so any difference would be the plumbing's.

## D15 — plugins describe their own forms; the dock renders them

**Date:** 2026-11-15 · **Status:** accepted

`CLAUDE.md` §6 sets Phase 5's exit criterion as *"new physics addable without UI code"*.
Through Phase 4 the dock was hard-wired to heat conduction: a "Temperature variable" field,
three thermal properties as spin boxes, every boundary value in kelvin. Solid mechanics and
the coupled physics existed in `core` and could not be reached from the GUI.

**A plugin now says what it needs, as data.** `PhysicsPlugin.form()` returns a list of
`FormField`s — key, label, kind, default, units, and whether the value belongs in the
physics entry or on the material. Alongside it: `variables_for(dim)` (what a BC may act
on), `bc_units(variable, kind)` and `default_postprocessors(dim)`.

`salome_plugin/study_builder.py` assembles a study from that description and nothing else;
`dock.py` fills its physics selector from `physics.iter_plugin_classes()` and builds the
Physics and Materials forms from `form()`. No file under `salome_plugin/` names a physics
— a unit test scans for it. So dropping a plugin into `core/physics/` is the whole change.

**The criterion is a test.** `tests/unit/test_plugin_forms.py::TestANewPhysicsNeedsNoUiCode`
defines a physics inside the test, and asserts it appears in the dock's selector, gets a
form, offers its variable to the BCs tab, and yields a study that generates a valid input.

Three things that shaped it:

- **Text fields, not spin boxes**, for numbers. One widget has to hold both `2.1e11` Pa
  and `1.2e-05` 1/K. The text is turned into a number by `FormField.cast`, and a bad entry
  is reported by the field's label through the same path as every other problem.
- **The coupled form is built from its halves**, as its HIT is (D13): a field added to
  heat or to solid mechanics appears in thermo-mechanical without being added twice.
- **Example 05 still has to come out byte for byte.** `FormState` kept its named
  attributes; a new `values` dictionary takes precedence, and a named attribute is
  honoured only when it differs from its own default. The existing test was not touched.

**The Advanced tab is the other half.** Plugins cover physics someone has written
validation for; `salome_plugin/advanced.py` covers the rest by editing the study's
verbatim `blocks` (D14) with forms generated from MOOSE's syntax dump. Parameters whose
type is a boundary, a block or a variable are offered from the mesh's groups and the
study's variables — §2.4's contract, carried into the generic editor. An `[Executioner]`
added there *replaces* the Solver tab's, since merging two that disagree about `type`
would be refused; that is how a transient solve is set up from the dock.

As with D12, none of that logic is in `dock.py`. What stays unverifiable without a person
at the desktop is, again, only whether a widget is wired to its method.
