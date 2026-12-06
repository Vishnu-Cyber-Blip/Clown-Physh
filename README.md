<h1 align="center">Clown Physh</h1>

<p align="center">
  <b>The free, open-source bridge between SALOME and MOOSE.</b><br>
  CAD → mesh → physics → solve → results, in one desktop, for the cost of nothing.
</p>

<p align="center">
  <img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-green">
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="SALOME 9.16" src="https://img.shields.io/badge/SALOME-9.16-orange">
  <img alt="MOOSE pinned container" src="https://img.shields.io/badge/MOOSE-pinned%20container-red">
  <img alt="Platform: Linux / WSL2" src="https://img.shields.io/badge/platform-Linux%20%7C%20WSL2-lightgrey">
</p>

<!-- IMAGE SLOT: hero
     Suggested: the wind-tunnel smoke animation, or a SALOME window with the dock open.
     Save as docs/images/hero.gif (or .png) and replace the line below. -->
<p align="center"><img src="docs/images/hero.gif" alt="Clown Physh: a bike frame in a virtual wind tunnel, inside SALOME" width="85%"></p>

---

## Why Clown Physh?

Professional simulation work usually means a **commercial multiphysics suite**: one program
that takes you from CAD to mesh to solver to colourful results. These suites are excellent,
but they are licensed per seat, often per module, and every year.

The open-source world already has world-class pieces:

- **[SALOME](https://www.salome-platform.org/)** (CEA / EDF): CAD, meshing and ParaView-based
  post-processing.
- **[MOOSE](https://mooseframework.inl.gov/)** (Idaho National Laboratory): a massively
  parallel multiphysics solver for heat, solid mechanics, fluids, coupled physics and more.

What they lacked was a way to **talk to each other.** You meshed in SALOME, exported by hand,
wrote MOOSE input files in a text editor, ran them in a terminal, and dragged the results
back.

**Clown Physh is that missing link.** It is a dock inside SALOME, plus a command-line tool,
that turns your named mesh groups and a few form fields into a verified MOOSE input. It
runs the solver, then opens the results in ParaVis. SALOME and MOOSE stay **unmodified**:
the two are joined through files and processes, never patched.

> **Free as in freedom, free as in cost.** MIT licensed. No seats, no dongles, no licence
> server.

---

## See it work

<!-- IMAGE SLOTS: replace each placeholder with an image from your own runs.
     The expected file names are listed in docs/images/README.md. -->

| | |
|:---:|:---:|
| <img src="docs/images/mesh_groups.png" alt="SALOME mesh with named groups" width="100%"><br>**Mesh in SALOME, with named groups**<br>*Group names become MOOSE blocks and boundaries, untouched.* | <img src="docs/images/dock.png" alt="The Clown Physh dock in SALOME" width="100%"><br>**Set up the physics in the dock**<br>*Pick groups, choose physics, then Run.* |
| <img width="800" height="500" alt="frame_stress_three_quarter" src="https://github.com/user-attachments/assets/329c0daf-3f5c-4a9b-b0e4-30f9f5eade47" /><br>**Structural: bike frame under seat load**<br>*Von Mises stress with exaggerated deformation, in ParaVis.* | <img src="docs/images/wind_tunnel.gif" alt="Animated smoke flowing past a bike frame" width="100%"><br>**CFD: the same frame in a wind tunnel**<br>*k-ε turbulence at 100 km/h; smoke puffs at the air's own speed.* |
| <img src="docs/images/frame_cp.png" alt="Pressure coefficient on the bike frame" width="100%"><br>**Surface pressure (Cp)**<br>*Stagnation in red, suction in blue.* | <img src="docs/images/thermal_expansion.png" alt="Coupled thermo-mechanical result" width="100%"><br>**Coupled physics**<br>*Heat conduction driving thermal expansion.* |

---

## Features

- **Your mesh, your names.** SMESH group names become MOOSE `block` and `boundary` names
  exactly. Tests check this for TET4, TET10, HEX8 and QUAD4 meshes, read back by MOOSE
  itself.
- **Physics plugins.** Heat transfer, solid mechanics and coupled thermo-mechanics come
  ready-made. A new physics is one Python file, picked up automatically, and its form is
  built for you.
- **All of MOOSE when you need it.** The *Advanced* tab and the `blocks` section of
  `study.json` accept any MOOSE block or object. Forms and checks come from MOOSE's own
  syntax dump, so they match the solver you are running.
- **Templates library.** Ready-made studies, each one solved: plate conduction, cantilever
  beam, thermal-expansion bar, transient heat, channel flow and duct flow.
- **MultiApps.** Sub-app inputs are generated, verified, staged and reported, just like the
  main app.
- **Inputs that are verified before they run.** Every generated `.i` file is round-tripped
  through MOOSE's own `pyhit` parser, then MOOSE's input check, before the solve starts.
- **Reproducible solver.** MOOSE runs in a Docker container pinned by digest. MPI runs in
  parallel with `--ncpus N`.
- **Results in ParaVis, automatically.** Stress views with deformation, and wind-tunnel
  flow views: streamlines, surface pressure, wake planes, and **animated smoke**.
- **One study = one folder.** `study.json` + `mesh/` + `runs/<timestamp>/`. Nothing hidden,
  everything diffable.
- **Scriptable.** Everything the dock does, the `moosebridge` CLI does too, so it runs on a
  server with no GUI.

---

## How it works

```
 GEOM / SHAPER ──► SMESH (mesh + named groups) ──► MED
                                                     │  Clown Physh: convert, groups preserved
                                                     ▼
 dock / study.json ──► generate case.i ──► verify (pyhit + MOOSE check)
                                                     │
                                                     ▼
                      MOOSE in Docker (MPI) ──► out.e + CSV ──► ParaVis + run report
```

The core (`moosebridge/core`) is plain Python and imports nothing from SALOME, so it is
tested on its own. Only `moosebridge/salome_plugin` touches SALOME.

---

## Quick start

```bash
# 1. Install SALOME 9.16 + Docker + the pinned MOOSE image  → docs/INSTALL.md
# 2. Get Clown Physh
git clone https://github.com/Vishnu-Cyber-Blip/Clown-Physh.git
cd Clown-Physh
# 3. Prove the chain works, headless
python3 -m moosebridge run tests/examples/01_plate_conduction
# 4. Add the dock to SALOME  (Tools > Plugins > "MOOSE Bridge")
bash env/install_plugin.sh
```

📘 **[Installation guide: MOOSE + SALOME](docs/INSTALL.md)**
📗 **[User manual: setting up and using Clown Physh](docs/MANUAL.md)**
⚠️ **[Safety notes](SAFETY.md)**

---

## Clown Physh vs a paid suite

| | Typical commercial suite | Clown Physh |
|---|---|---|
| Cost | Per-seat, per-module, yearly | **Free (MIT)** |
| Source code | Closed | **Open: read it, change it, ship it** |
| Solver | Vendor's own | **MOOSE**, used across research labs and industry |
| Parallel runs | Often an extra licence | **MPI included** |
| Your data | Proprietary formats | **Open formats:** MED, Exodus II, CSV, JSON |
| Polish and support | Vendor support, a long-established GUI | Community project; still young |
| Platform | Windows / Linux | Linux, or Windows through WSL2 |
| Verification and validation | Vendor-certified for some uses | **Your responsibility** (see [SAFETY.md](SAFETY.md)) |

Clown Physh does not pretend to be a finished commercial product. It is a free, open
foundation that already handles real structural, thermal, coupled and CFD studies, and that
anyone can extend.

---

## Project status

| Phase | Delivered |
|---|---|
| 0 | Environment pinned: SALOME 9.16, MOOSE container by digest |
| 1 | Headless core: `study.json` → `.i` → run → results |
| 2 | Mesh bridge: MED → Exodus II with group names preserved |
| 3 | SALOME dock: set up, run and load results without leaving SALOME |
| 4 | Coupled physics: thermo-mechanical |
| 5 | Syntax-driven forms, validation, templates library |
| 6 | MultiApps: sub-app inputs generated, verified and reported |

600+ unit tests, plus integration tests against the pinned MOOSE container. The full build
log is in [docs/project-status.md](docs/project-status.md); design decisions are in
[docs/decisions.md](docs/decisions.md).

---

## Contributing

Issues and pull requests are welcome. Good first contributions:
- a new physics plugin (`moosebridge/core/physics/`)
- a new template (`moosebridge/templates/`)
- a better ParaVis view

Run the unit tests (`python3 -m pytest tests/unit`) before opening a PR. Read
[CLAUDE.md](CLAUDE.md) for the hard rules, for example: the core never imports SALOME, and
MOOSE inputs are never built by string concatenation.

## Licence

[MIT](LICENSE). Clown Physh only *calls* SALOME and MOOSE; it does not include or link to
them. Each keeps its own licence.

## Acknowledgements

- **MOOSE**: Idaho National Laboratory, LGPL-2.1.
- **SALOME**: CEA, EDF and OPEN CASCADE, LGPL.
- **ParaView**: Kitware, BSD.
- **meshio**, **Jinja2**, **netCDF4** and **NumPy**, each under its own licence.

Clown Physh is an independent project, not affiliated with or endorsed by any of them.
