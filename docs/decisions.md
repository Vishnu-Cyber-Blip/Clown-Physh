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
