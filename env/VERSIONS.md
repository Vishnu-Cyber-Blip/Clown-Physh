# Pinned versions

Phase 0 record. Per `CLAUDE.md` §5, every component below is pinned and verified, not
assumed. Update this file whenever any pin changes.

## MOOSE — Docker (installed image)

| Field | Value |
|---|---|
| Image | `idaholab/moose` |
| **Digest (pin on this)** | `sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452` |
| MOOSE commit | `167ee97da204df5e8643695e18b9b28910f0014b` |
| `moose-opt --version` | `snapshot-20-10-27-55473-g167ee97da2` |
| Image build date | 2026-08-13 |
| Size on disk | 8.05 GB |
| Base OS | Rocky Linux 8.10 (glibc 2.28) |
| Compiler / MPI | GCC 13.3.1 / OpenMPI (`libmpi.so.40`) |
| Container Python | 3.14.6 at `/opt/python/bin/python3` |
| Modules | all, incl. `combined` (`/opt/moose/share/`) |

The commit hash is confirmed two independent ways: the image label
`moose-openmpi-x86_64.moose.sha`, and the `g167ee97da2` suffix in `moose-opt --version`.

**Always run by digest, never `:latest`.** `:latest` moves, and a moved solver can silently
stop matching generated input files.

Pull:
```bash
docker pull idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452
```

## Host platform

| Field | Value |
|---|---|
| OS | Windows 11 Home Single Language 10.0.26300 |
| WSL | 2.5.9.0, kernel 6.6.87.2-microsoft-standard-WSL2, WSLg 1.0.66 |
| Distro | `Ubuntu` 24.04.2 LTS (Noble), the **default** distro |
| Distro location | `D:\wsl\Ubuntu\ext4.vhdx` (relocated from C: in Phase 0) |
| WSL memory / swap | 10 GB / 8 GB (`swapFile=D:\wsl\swap.vhdx`) |
| CPU | i5-13420H — 8 physical / 12 logical cores |
| Host RAM | 15.6 GB |
| Docker Desktop | 4.43.1.198352, daemon 28.3.0, containerd snapshotter enabled |
| WSL user | `<user>` uid=1000 gid=1000 |

`Ubuntu-24.04` also appears in the `Lxss` registry key but is an **orphaned entry with no
LocalState** — not a usable distro. The only real one is `Ubuntu`.

## SALOME

Downloaded by hand (the vendor form requires accepting licence terms and passing a
reCAPTCHA, so it cannot be automated — see the note at the end of this section).

| Field | Value |
|---|---|
| Release | **SALOME 9.16.0** (released 2026-07-27) |
| Archive | `SALOME-9.16.0-native-UB24.04-SRC.tar.gz`, 3.57 GB |
| Build flavour | **native** — links against distro libraries, bundles no Python |
| Install path | `~/salome/SALOME-9.16.0-native-UB24.04-SRC` (6.8 GB unpacked) |
| Filesystem | distro ext4 → physically `D:\wsl\Ubuntu\ext4.vhdx` |
| Python | **system `/usr/bin/python3` 3.12.3** — launcher sets `PYTHONBIN=/usr/bin/python3`, `PYTHON_VERSION=3.12`, `PYTHON_ROOT_DIR=/usr` |
| Binaries | `BINARIES-UB24.04/` (95,095 of the archive's 97,173 entries) |
| Launchers | `./salome` (hardware GL) and `./mesa_salome` (software GL fallback) |
| GUI + ParaVis verified | ✅ 2026-11-04 — window `SALOME 9.16.0 - [Study1] (Ubuntu)` under WSLg |
| ParaView (ParaVis) | 6.0 |
| `meshio` / `jinja2` | `python3-meshio` 5.3.5, `python3-jinja2` 3.1.2 — both from apt |

### Verified working

Launched with plain `./salome` — **the MESA fallback was not needed** under WSLg
(`DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-0`). Session loaded SHAPER, SHAPERSTUDY, GEOM,
SMESH, **PARAVIS**, YACS, FIELDS and others, with no errors in the launch log.

Python API, all via `./salome shell -- python3` on Python 3.12.3:

| Module | |
|---|---|
| `salome`, `GEOM`, `SMESH`, `SALOMEDS` | OK |
| `salome.geom.geomBuilder`, `salome.smesh.smeshBuilder` | OK |
| **`MEDLoader`, `medcoupling`** | OK **inside `./salome shell` only** — see the note below |
| `paraview` (6.0) | OK |
| `numpy` 1.26.4, `meshio` 5.3.5, `jinja2` 3.1.2 | OK |

Note `geompy` does **not** exist in SALOME 9.x; it is `salome.geom.geomBuilder`.

**Correction, Phase 2.** This table originally said `medcoupling` "carries Phase 2's
MED → Exodus work". It does not, and the row above is narrowed accordingly: every module
here was tested via `./salome shell -- python3`, which sets `PYTHONPATH` and
`LD_LIBRARY_PATH`. On the plain system interpreter — the one `moosebridge.core` must run on
per `CLAUDE.md` §2.1 — `import medcoupling` fails with `ModuleNotFoundError`. So it could
not be the converter. Phase 2 reads MED with apt's `meshio` and writes Exodus with apt's
`netCDF4`, both of which import bare (decision D7).

The same environment difference hides a second, worse trap: a MED file written with
SALOME's default version *appears* readable inside `./salome shell` and is not readable
outside it, because `salome shell` also puts SALOME's newer libhdf5 first. See D8.

### Prerequisites

This is a **native** build, so it depends on ~91 distro packages. The authoritative list is
SALOME's own, obtained with (note `python3`: `sat`'s shebang wants `python`, which Ubuntu
24.04 does not provide):

```bash
cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
python3 -Wignore ./sat/sat config SALOME-9.16.0-native --check_system
```

Only the **run time** list is needed; the **compile time** list is deliberately skipped
since we use the prebuilt binaries and never rebuild SALOME. Captured and installed by
[env/install_prereqs.sh](install_prereqs.sh). On a fresh distro **0 of 89** were already
present.

Two packages `sat` names do not exist in Ubuntu 24.04 and are mapped to successors:

| `sat` says | Ubuntu 24.04 has |
|---|---|
| `libjsoncpp` | `libjsoncpp25` 1.9.5 |
| `libtiff5` | `libtiff6` 4.5.1 |

`sat` keeps reporting `libtiff5` missing even after this. That report is a **package-name
check, not a linkage check** — an `ldd` sweep of the whole binaries tree finds **zero**
references to `libtiff.so.5`. `libtiff6` satisfies everything; the warning is cosmetic.

### `sat`'s runtime list is incomplete — trust `ldd` instead

Following the runtime list alone leaves SALOME broken: `import salome` fails with
`libboost_filesystem.so.1.83.0: cannot open shared object file`. Boost appears **only** in
`sat`'s *compile time* list (as `libboost-all-dev`), as does `libqt5x11extras5-dev`, whose
runtime library the GUI needs.

The authoritative check is an `ldd` sweep over `BINARIES-UB24.04`, run from **inside**
`./salome shell` so `LD_LIBRARY_PATH` is set:

```bash
find "$B" -type f \( -name '*.so' -o -name '*.so.*' \) \
  | while read -r f; do ldd "$f" 2>/dev/null | awk '/not found/ {print $1}'; done \
  | sort -u
```

That found 28 unresolved libraries; installing the gap-fill set in `install_prereqs.sh`
brought it to 17. The remaining 17 are benign and need no action:

| Remaining | Why it is fine |
|---|---|
| 9 × SALOME `*Test.so`, `libruntime_echo.so` | SALOME's own test artifacts, not shipped in the binary package |
| `libElectromagnetismRotationHelper.so` | module helper, not shipped |
| `libcoi_device.so.0`, `libintlc.so.5`, `libze_loader.so.1` | Intel Xeon Phi offload / Intel compiler runtime / Level Zero GPU — irrelevant here |
| `libmpi.so.12` | a different MPI ABI; this host has OpenMPI's `libmpi.so.40` |
| `libAfterBase.so.0`, `libAfterImage.so.0` | AfterImage, not packaged for 24.04 |
| `libomp.so` | unversioned dev symlink; `libomp5-18` provides the versioned runtime |

### §8 reinterpreted for a native build

`CLAUDE.md` §8 warns against upgrading packages "SALOME ships itself (numpy, PyQt)". A
native build ships **neither** — it uses the system Python 3.12 with apt's `python3-numpy`
and `python3-pyqt5`. The rule therefore becomes: **let apt own numpy and PyQt5; never pip
over them.** Ubuntu 24.04 enforces PEP 668 (`/usr/lib/python3.12/EXTERNALLY-MANAGED`)
anyway, which would block a careless `pip install` — and both bridge dependencies turned
out to be packaged, so no pip is involved at all.

### Re-downloading

salome-platform.org serves binaries only through a form
(`https://www.salome-platform.org/?page_id=2430`) requiring acceptance of the terms of use,
submission of details to EDF/CEA under GDPR, and a reCAPTCHA. Select
`SALOME` / `9.16.0` / `Ubuntu 24`. The old SourceForge `salomebinaries` mirror is dead
(last upload 2013). Then:

```bash
env/install_salome.sh /mnt/c/Users/<user>/Downloads/SALOME-9.16.0-native-UB24.04-SRC.tar.gz
sudo env/install_prereqs.sh
```

Unpack to the distro's ext4 (the script's default `~/salome`), **not** `/mnt/d` — SALOME is
~95k small files and drvfs is slow; ext4 inside the distro is on D: regardless.

## Verified in Phase 0

- `docker` callable from inside `Ubuntu` (server 28.3.0) via default-distro WSL integration.
- A framework-only steady diffusion solve converges in-container and writes
  `plate_out.e` (Exodus/NetCDF, 49 KB) + `plate_out.csv` (`T_max = 100`) to a bind-mounted
  path, owned by `<user>` rather than root. See [docs/container-contract.md](../docs/container-contract.md).
