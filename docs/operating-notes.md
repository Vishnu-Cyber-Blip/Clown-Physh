# Operating notes

Environment facts, tooling traps and working agreements for this project. These are the
details that are easy to rediscover painfully and hard to infer from the code. Companion
to [container-contract.md](container-contract.md) (MOOSE image specifics),
[decisions.md](decisions.md) (why things are the way they are) and
[../env/VERSIONS.md](../env/VERSIONS.md) (pins).

## 1. Where everything lives — the D: rule

**Standing user directive: this project runs and builds on D:.** Audited and true:

| Thing | Location |
|---|---|
| Repo | `D:\Projects\Leap Of Faith\Clown Physh` |
| WSL `Ubuntu` distro rootfs | `D:\wsl\Ubuntu\ext4.vhdx` |
| WSL swap | `D:\wsl\swap.vhdx` (8 GB) |
| Studies / solve output | `D:\studies` |
| SALOME | `~/salome/SALOME-9.16.0-native-UB24.04-SRC` → ext4 → D: |
| MemPalace (this palace) | `D:\mempalace\clown-physh` |

Deliberate exceptions on C:, all small or unavoidable:

- `C:\Users\<user>\.wslconfig` — Windows reads it only from the user profile.
- `C:\…\Docker\wsl\disk\docker_data.vhdx` (17.4 GB) — **parked by user decision**
  (2026-11-04, *"safer to not do this right now"*). It is shared infrastructure holding
  images from other projects and others, not just this project's
  `idaholab/moose`. Revisit only if C: free space drops below ~15 GB.
- `C:\…\Docker\wsl\main\ext4.vhdx` (0.1 GB) — Docker-managed, recreated on reinstall.

Anything *inside* the WSL distro's ext4 is physically on D:, so `~/salome` satisfies the
D: rule without living under `/mnt/d`. Prefer ext4 over `/mnt/d` for anything with many
small files — see §3.

## 2. Host facts

| | |
|---|---|
| OS | Windows 11 Home Single Language 10.0.26300 |
| CPU | i5-13420H — **8 physical** / 12 logical cores |
| RAM | 15.6 GB host; **WSL capped at 10 GB** + 8 GB swap via `.wslconfig` |
| WSL | 2.5.9.0, kernel 6.6.87.2, **WSLg 1.0.66** |
| Distro | `Ubuntu` 24.04.2 LTS — the default, and the **only real one** |
| WSL user | `<user>` uid=1000 gid=1000, member of `docker` |
| Docker Desktop | 4.43.1.198352, daemon 28.3.0, containerd snapshotter on |

**`Ubuntu-24.04` is a stale registry entry with no LocalState** — not a usable distro.
Always target `Ubuntu`. Wiring anything (WSL integration, scripts) to `Ubuntu-24.04`
fails silently.

Windows 11 **Home**: no Hyper-V module, so `Optimize-VHD` is unavailable; VHDXs cannot be
compacted. Directory junctions work without admin; symlinks would need admin.

`-j` for any build is capped at **8** (physical cores) per `CLAUDE.md` §8, and realistically
lower given 10 GB RAM.

## 3. `/mnt/d` is drvfs — slow for many small files

Measured: `moose-opt --copy-inputs heat_transfer` wrote 12.4 MB in **66 s (~187 KB/s)**.
Sequential reads of one large file are fine; it is per-file overhead that hurts.

Consequences:
- Studies still live on `/mnt/d` — required, because Docker Desktop's daemon runs in its
  own WSL VM and **cannot see the `Ubuntu` distro's `/home`**. A Linux-filesystem bind
  mount simply fails. Identical in/out paths also remove the need for translation.
- Everything else with many small files (SALOME's ~95k files, builds) goes on ext4.
- If solve I/O ever dominates, stage `runs/<ts>/` on ext4 and copy results out.

## 4. Driving WSL from a Windows shell — two traps

**Git Bash rewrites Unix-looking paths.** `/mnt/c/x` becomes
`C:/Program Files/Git/mnt/c/x`; a bare `/` becomes the Git install root. Always:

```bash
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
```

**Nested quoting through Windows shell → `wsl.exe` → `bash -c` is unreliable.** `$VAR`,
`$?` and `$(...)` get expanded by an outer layer before reaching Linux, silently producing
wrong results rather than errors. Symptoms seen: `echo PATH=$PATH` printing the *Windows*
PATH; `$?` always reporting 0.

Reliable pattern — write a script file, strip CR, run it by path:

```bash
wsl.exe -d Ubuntu -- bash -c "tr -d '\r' < /mnt/c/path/to/script.sh > /tmp/s.sh; bash /tmp/s.sh"
```

Line endings matter: the repo forces LF via `.gitattributes`, but files written by Windows
tools may still carry CRLF, which breaks shell scripts and MOOSE's HIT parser.

## 5. Privilege: `sudo` needs a password, `wsl -u root` does not

`sudo -n true` fails in this distro — there is no passwordless sudo, so apt cannot run
non-interactively through `sudo`. But WSL grants root directly:

```bash
wsl.exe -d Ubuntu -u root -- bash /tmp/script.sh
```

This is by design (the Windows user owns the distro), not a bypass. It is how
`env/install_prereqs.sh` was run.

## 6. Verification commands that are known-good

```bash
# MOOSE end-to-end (expect "Solve Converged!" and T_max = 100)
docker run --rm --user 1000:1000 \
  -v /mnt/d/studies:/mnt/d/studies -w /mnt/d/studies/smoke \
  idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452 \
  'source /environment && moose-opt -i plate.i'

# SALOME Python API, headless
cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
./salome shell -- python3 -c "import salome, GEOM, SMESH, MEDLoader, medcoupling; print('ok')"

# SALOME GUI (WSLg). Window title: "SALOME 9.16.0 - [Study1] (Ubuntu)"
./salome
```

The GUI launches on the **normal** `./salome` path under WSLg; the `./mesa_salome`
software-GL fallback was **not** needed. `DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-0`.

To confirm the GUI from a script, poll Windows for a window whose title matches `SALOME`
— WSLg surfaces it through the `msrdc` process.

## 7. Working agreements with the user

- **Build on D:** (§1). Raised unprompted and enforced; treat as standing.
- **Don't commit unless asked.** Phases 0–5 are committed, one branch per phase, each
  only because the user asked; a request covers that request, not the default.
- **Docker store move: declined.** Do not re-raise below the C: < 15 GB trigger.
- Prefers being asked before shared infrastructure is touched — the Docker store holds
  three other projects.
- Will stop work rather than accept risk ("safer to not do this right now"); offer the
  parked option rather than pressing.

## 8. Project memory palace

This project has its **own** MemPalace, separate from the user's main palace (which holds
~2,000 drawers for `rps`, `engine-geo`, `simforge` and others).

| | |
|---|---|
| Palace | `D:\mempalace\clown-physh` |
| Wing | `clown_physh` |
| Rooms | `environment`, `documentation`, `moosebridge` (+ `testing`, `general` reserved) |
| Room config | `mempalace.yaml` in the repo root (gitignored) |
| MCP server | `mempalace-clownphysh`, registered **local** to this project |

Keep it current after meaningful doc changes:

```bash
mempalace --palace 'D:\mempalace\clown-physh' mine 'D:\Projects\Leap Of Faith\Clown Physh' \
    --wing clown_physh --agent claude --include-ignored env
```

Mining is incremental — unchanged files are skipped, so this is cheap to re-run.

Three things that bite:

- **`--include-ignored env` is mandatory.** The miner treats `env/` as a Python virtualenv
  and skips it, silently omitting `env/VERSIONS.md`, the most important file in the repo.
- **Changing room definitions requires a rebuild.** Re-mining after editing
  `mempalace.yaml` leaves already-filed drawers in their old rooms. Delete the palace
  directory and mine again.
- **Chunking is size-based, not heading-based.** `docs/quick-facts.md` is written one fact
  per short section to aid recall, but chunk boundaries still fall mid-section. Search
  reliably returns the right *file*; read it for the exact fact rather than trusting the
  snippet.

Check health with
`mempalace --palace 'D:\mempalace\clown-physh' repair-status` (divergence should be 0);
`mempalace --palace ... repair` rebuilds the vector index if it drifts.

## 9. Things that look broken but are not

| Symptom | Reality |
|---|---|
| `sat` reports `libtiff5` missing after install | Package-name check, not linkage. An `ldd` sweep finds **zero** references to `libtiff.so.5`; `libtiff6` satisfies everything. |
| 17 unresolved libs in the `ldd` sweep | Benign: SALOME's own unshipped `*Test.so`, Intel-only libs (`libcoi_device`, `libintlc`, `libze_loader`), a foreign MPI ABI (`libmpi.so.12`), AfterImage. |
| `A 'ADThermalConductivityTest' is not a registered object` | That input needs MOOSE's **test** app; `moose-opt` is the production build. Use framework/module objects. |
| `docker run IMG moose-opt --version` prints usage | Entrypoint is `bash -l -c`, which takes ONE string. See container-contract.md §1. |
| `import geompy` fails | Pre-9.x name. SALOME 9.x uses `salome.geom.geomBuilder`. |
| `pgrep -c -f SALOME_Session_Server` returns 1 after shutdown | The check command's own command line matches the pattern. |
