# Container contract for `runner/docker.py`

Operational facts about the `idaholab/moose` image, established empirically in Phase 0.
Several of them fail *silently* — producing wrong output instead of an error — so they are
recorded here rather than rediscovered.

Image is pinned by digest in [env/VERSIONS.md](../env/VERSIONS.md).

## 1. The entrypoint takes ONE string

```
ENTRYPOINT ["/bin/bash","-l","-c"]
CMD        ["bash","/entrypoint"]
```

`bash -l -c` consumes a **single** argument as the command; any further arguments become
`$0`, `$1`, … — not part of the command.

```bash
# WRONG — runs `ls` with $0=/opt/moose, so it lists / instead
docker run --rm $IMG ls /opt/moose

# WRONG — moose-opt receives NO arguments and prints its usage block
docker run --rm $IMG moose-opt --version

# RIGHT — one string
docker run --rm $IMG 'moose-opt --version'
```

This is the nastiest trap in the image: both wrong forms **exit 0** with plausible-looking
output. `runner/docker.py` must pass the MOOSE command as a single string, or override the
entrypoint (`--entrypoint bash` + `-lc`).

## 2. `source /environment` is required when `--user` is set

`moose-opt` is at `/opt/moose/bin/moose-opt`, put on `PATH` by the image's login-shell
environment. With `--user <uid>:<gid>` for a uid absent from the image's `/etc/passwd`,
that initialisation does not apply and you get:

```
/bin/bash: moose-opt: command not found
```

Prefix the command with `source /environment &&`. The official docs note this file as the
way to obtain the proper environment. Harmless benign noise remains on stderr:

```
id: cannot find name for user ID 1000
```

## 3. Full invocation

```bash
docker run --rm \
  --user 1000:1000 \
  -v /mnt/d/studies:/mnt/d/studies \
  -w /mnt/d/studies/<study> \
  idaholab/moose@sha256:<digest> \
  'source /environment && moose-opt -i case.i'
```

- **`--user`** keeps output owned by the host user, not root.
- **Identical mount paths** (`/mnt/d/studies:/mnt/d/studies`) mean `core/platform.py` needs
  no path translation — a path is valid on both sides.
- Studies must live under `/mnt/d/...` (a Windows drive). Docker Desktop's daemon runs in
  its own WSL VM and **cannot see the `Ubuntu` distro's `/home`**, so a Linux-filesystem
  bind mount simply fails.
- Keep the studies root **free of spaces**. `runner/docker.py` must build argv as a list for
  `subprocess` without `shell=True` — never an interpolated string.

### Stopping a run: kill the container, not the client

`runner/docker.py` adds `--name moosebridge-<study>-<run timestamp>` to every solve, and
`cancel()` runs `docker kill <name>`.

Signalling the `docker` client does **not** stop the solve. The image runs `bash` as PID 1,
and PID 1 ignores SIGTERM. Measured 2026-11-15: after `terminate()` the client hung for the
full 30 s wait, was killed, and the container was still running — while the job was
reported as cancelled. A killed container makes the client exit 137, so the runner records
that the cancel was requested and reports `CANCELLED` rather than a solver failure.

## 4. MOOSE writes output beside the INPUT file, not into the working directory

`-w` sets the working directory but does **not** decide where results land. MOOSE resolves
its output path from the input file's location. Measured in Phase 1:

```bash
# cwd is runs/ts1, input is two levels up
cd /tmp/s/runs/ts1 && moose-opt -i ../../input/case.i
# -> Solve Converged!
# -> runs/ts1/   is EMPTY
# -> input/      gained case_out.e and case_out.csv
```

This is why a run is not simply "solve the canonical input from the run directory". Per
decision **D6**, `runner/docker.py` copies `input/case.i` into `runs/<ts>/` and solves it
there with a *relative* `-i case.i`:

```
<study>/
├── study.json
├── input/case.i          generated, canonical
└── runs/<UTC ts>/
    ├── case.i            the copy that was actually solved
    ├── case_out.e
    ├── case_out.csv
    └── moose.log
```

Two things fall out of it, both wanted:

- Every run is **self-describing** — the exact input that produced those results sits next
  to them, so a run stays reproducible even after `study.json` changes.
- No absolute path enters the container command string, which is what keeps section 3's
  space-free requirement easy to honour.

**Sub-apps follow the same rule (decision D17).** A MultiApp's `input_files` is resolved
relative to the main input, so each sub-app input is copied in beside `case.i`, and its
outputs come back as `case_out_<MultiApp><index>.e` / `.csv` in the same folder:

```
runs/<UTC ts>/
├── case.i  mechanics.i
├── case_out.e  case_out.csv
└── case_out_mechanics0.e  case_out_mechanics0.csv
```

The alternative — setting `Outputs/file_base` to an absolute path inside the run directory
— was rejected: it bakes a host path into the generated input, so the file stops being
portable and stops matching its own study hash's meaning.

## 5. `pyhit` cannot be used on the host

The image ships a working `pyhit` plus a compiled `hit.so` at
`/opt/moose/share/moose/python/`, importable under the container's Python 3.14.6.
It is **not** portable to SALOME's Python:

```
hit.so → 12 × /opt/wasp/lib/libwasp*.so.04
       → /opt/openmpi/lib/libmpi.so.40
       → Rocky 8 libstdc++ / glibc 2.28
```

So `hit` is the tip of a native stack (WASP + OpenMPI + Rocky 8 runtime), not a pure-Python
module. Transplanting it into SALOME's bundled environment is precisely the library
collision `CLAUDE.md` §8 warns against. Confirmed empirically: copying `hit.so` out and
importing it under Ubuntu's Python 3.12 fails with
`ImportError: libwasphit.so.04: cannot open shared object file`.

**Consequence for `inputgen`** — take `CLAUDE.md` §2.3's second route:

- Generate `.i` with a **pure-Python HIT writer** + Jinja2 templates (no native deps, safe
  inside SALOME's Python).
- Satisfy §2.3's "must round-trip-parse" by parsing **in the container** with the
  version-matched `pyhit`. This is stronger than host-side parsing: it validates against
  the exact parser the pinned solver uses.

Round-trip check:

```bash
docker run --rm --user 1000:1000 -v /mnt/d/studies:/mnt/d/studies \
  idaholab/moose@sha256:<digest> \
  'source /environment && python3 -c "
import sys; sys.path.insert(0,\"/opt/moose/share/moose/python\")
import pyhit; pyhit.load(\"/mnt/d/studies/<study>/case.i\")"'
```

## 6. Performance note — drvfs

`/mnt/d` is drvfs, markedly slower than the distro's ext4. Measured in Phase 0:
`--copy-inputs heat_transfer` moved 12.4 MB in 66 s (~187 KB/s) — worst case, many small
files. Single large Exodus writes fare better. Accepted as the price of identical paths and
of Docker Desktop being able to resolve the mount. If solve I/O becomes a bottleneck, stage
`runs/<ts>/` on ext4 and copy results out afterwards.

## 7. Test-only objects are not in `moose-opt`

Inputs under `moose/<module>/` copied via `--copy-inputs` may reference objects registered
only in MOOSE's **test** app, e.g.:

```
*** ERROR *** A 'ADThermalConductivityTest' is not a registered object.
```

That is expected, not a broken install. Smoke tests should use framework/module objects
only — see [tests/examples/01_plate_conduction](../tests/examples/01_plate_conduction).

## 8. Driving this from Git Bash on Windows

Git Bash rewrites Unix-looking paths: `/mnt/c/x` becomes
`C:/Program Files/Git/mnt/c/x`, and a bare `/` becomes the Git install root. When invoking
`wsl.exe`/`docker` from Git Bash, set:

```bash
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
```

Irrelevant to `runner/docker.py` itself (it runs under Python inside WSL), but it affects
anyone driving these commands from a Windows shell.
