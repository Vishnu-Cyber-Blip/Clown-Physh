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
converges with `tip_disp_y = -1.7116e-3` m and `vonmises_max = 3.9959e7` Pa. 121 unit tests
and 11 `docker`-marked integration tests pass. Phase 2 is the MED → Exodus mesh bridge.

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

## Repo is staged but not committed

The Phase 0 scaffold is staged but deliberately NOT committed; the user declined to commit
when offered. Do not commit without being asked.
