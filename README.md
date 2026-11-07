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

**Next: Phase 2** — the MED → Exodus mesh bridge, where §2.4's group-name contract gets its
explicit test. Phase 1 deliberately used MOOSE's built-in `GeneratedMesh` so the two phases
stay independent (decision D5).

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
