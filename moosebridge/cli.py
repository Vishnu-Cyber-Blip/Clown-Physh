"""``moosebridge`` command line — the headless path (CLAUDE.md section 3).

Same core as the SALOME plugin will use; nothing here imports salome (section 2.1). This
is the path section 5.5 requires to work before any GUI work begins.

Staging (decision D6): a study is *defined* anywhere — the repo's ``tests/examples/`` for
instance — but it *runs* under the studies root, because that is the only directory
bind-mounted into the container, and because the container command cannot carry a path with
spaces. ``run`` copies the definition there when needed and leaves the original untouched.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .core import physics, platform
from .core.inputgen import hit_writer, verify
from .core.mesh import convert as mesh_convert
from .core.mesh import elements, export as mesh_export
from .core.results import report as report_mod
from .core.runner import docker as docker_runner
from .core.runner.base import JobState
from .core.study import STUDY_FILENAME, Study, StudyError

INPUT_SUBDIR = "input"
RUNS_SUBDIR = "runs"
INPUT_NAME = "case.i"


class CliError(RuntimeError):
    """Something the user can fix; reported without a traceback."""


# -- staging ------------------------------------------------------------------------


def stage(study_dir: Path, studies_root: Path) -> Path:
    """Return the study's location under *studies_root*, copying it there if needed.

    A study already inside the root is used in place — no copy, so there is exactly one
    working folder (section 2.6). One defined outside it is copied in under its own name,
    along with the mesh it names: the studies root is the only directory bind-mounted into
    the container, so a mesh left behind in the repo would be invisible to MOOSE.
    """
    study_dir = Path(study_dir).resolve()
    studies_root = Path(studies_root).resolve()

    try:
        study_dir.relative_to(studies_root)
    except ValueError:
        pass
    else:
        return study_dir

    study = Study.load(study_dir)
    target = studies_root / study.name
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(study_dir / STUDY_FILENAME, target / STUDY_FILENAME)
    _stage_mesh(study, target)
    return platform.assert_runnable_study_path(target, studies_root)


def _stage_mesh(study: Study, target_dir: Path) -> None:
    """Copy a file mesh into the staged study, preserving its relative location."""
    source = study.mesh_file()
    if source is None:
        return
    if not source.is_file():
        raise CliError(
            f"study '{study.name}' names mesh '{study.mesh.get('file')}' but there is no "
            f"file at {source}"
        )

    destination = target_dir / Path(str(study.mesh["file"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    _copy_if_newer(source, destination)

    # An already-converted Exodus travels with its sidecar; without it the group names
    # are unknown on the far side and validation would silently skip.
    if source.suffix.lower() != ".med":
        from .core.mesh.convert import SIDECAR_SUFFIX

        sidecar = source.with_suffix(source.suffix + SIDECAR_SUFFIX)
        if sidecar.is_file():
            _copy_if_newer(sidecar, destination.with_suffix(destination.suffix + SIDECAR_SUFFIX))


def _copy_if_newer(source: Path, destination: Path) -> None:
    """Copy only when needed, so re-running a study does not re-copy (or re-convert) a mesh."""
    if destination.is_file() and destination.stat().st_mtime >= source.stat().st_mtime:
        return
    shutil.copyfile(source, destination)


def new_run_dir(study_dir: Path) -> Path:
    """Create ``runs/<UTC timestamp>/``, unique even for two runs in the same second."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = Path(study_dir) / RUNS_SUBDIR
    candidate = base / stamp
    suffix = 1
    while candidate.exists():
        suffix += 1
        candidate = base / f"{stamp}-{suffix}"
    candidate.mkdir(parents=True)
    return candidate


# -- generation ---------------------------------------------------------------------


def prepare_mesh(study_dir: Path) -> Optional[Path]:
    """Convert the study's mesh to Exodus if it needs it, returning the Exodus path.

    Runs before input generation on purpose: validation checks BC boundary names against
    the mesh's real group names (the section 2.4 contract), and those are read from the
    sidecar the conversion writes. No mesh means nothing to do — a generated-mesh study
    is untouched.
    """
    from .core.mesh.convert import ensure_exodus

    study = Study.load(study_dir)
    source = study.mesh_file()
    if source is None:
        return None
    if not source.is_file():
        raise CliError(
            f"study '{study.name}' names mesh '{study.mesh.get('file')}' but there is no "
            f"file at {source}"
        )
    return ensure_exodus(source, study.mesh_exodus())


def generate(study_dir: Path) -> Path:
    """Write ``input/case.i`` from ``study.json``, returning its path."""
    prepare_mesh(study_dir)
    study = Study.load(study_dir)
    plugins = physics.plugins_for(study.physics)
    target = Path(study_dir) / INPUT_SUBDIR / INPUT_NAME
    hit_writer.write(study, plugins, target, __version__)
    return target


# -- commands -----------------------------------------------------------------------


def cmd_gen(args: argparse.Namespace) -> int:
    study_dir = Path(args.study).resolve()
    input_file = generate(study_dir)
    print(f"wrote {input_file}")
    if args.show:
        print()
        print(input_file.read_text(encoding="utf-8"), end="")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    studies_root = Path(args.studies_root) if args.studies_root else platform.studies_root()
    if not studies_root.is_dir():
        raise CliError(
            f"studies root does not exist: {studies_root}\n"
            f"Create it, or set {platform.STUDIES_ROOT_ENV}."
        )

    staged_dir = stage(Path(args.study), studies_root)
    platform.assert_runnable_study_path(staged_dir, studies_root)
    if staged_dir != Path(args.study).resolve():
        print(f"staged study into {staged_dir}")

    input_file = generate(staged_dir)
    print(f"generated {input_file.relative_to(staged_dir)}")

    if not args.no_verify:
        study = Study.load(staged_dir)
        plugins = physics.plugins_for(study.physics)
        tree = hit_writer.build(study, plugins)
        result = verify.roundtrip(input_file, expected=tree, studies_root=studies_root)
        print(f"round-trip verified against the pinned pyhit (stable={result.stable})")

    if args.dry_run:
        print("--dry-run: not solving")
        return 0

    if not platform.docker_available():
        raise CliError(
            "no usable docker client. Decision D1 makes the container the primary "
            "runner; check that Docker Desktop is running and WSL integration is on."
        )

    run_dir = new_run_dir(staged_dir)
    runner = docker_runner.DockerRunner(studies_root=studies_root)
    job_id = runner.submit(
        input_file,
        run_dir,
        ncpus=args.ncpus,
        mesh_file=Study.load(staged_dir).mesh_exodus(),
    )
    print(f"solving in {run_dir.name} (job {job_id})")

    status = _follow(runner, job_id, quiet=args.quiet)

    summary = report_mod.summarise(run_dir)
    print()
    print(report_mod.format_report(summary))

    if status.state is not JobState.FINISHED or not summary.ok:
        print()
        print(f"see {runner.logs(job_id)}", file=sys.stderr)
        return 1
    return 0


def cmd_mesh(args: argparse.Namespace) -> int:
    """Convert a study's mesh and print the group names it offers.

    Worth having as its own command: section 2.4 makes group names the contract, and this
    is how a user checks what names a mesh actually carries before writing BCs against
    them — rather than finding out from a failed solve.
    """
    from .core.mesh.convert import group_names

    study_dir = Path(args.study).resolve()
    exodus = prepare_mesh(study_dir)
    if exodus is None:
        study = Study.load(study_dir)
        print(
            f"study '{study.name}' uses a {study.dim}D GeneratedMesh, so there is no mesh "
            f"to convert.\nboundaries: "
            f"{', '.join(study.available_boundaries() or ())}"
        )
        return 0

    print(f"mesh: {exodus}")
    names = group_names(exodus)
    for role in ("blocks", "sidesets", "nodesets"):
        listed = ", ".join(n for n in names[role] if n) or "<none>"
        print(f"  {role:9} {listed}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    summary = report_mod.summarise(Path(args.run))
    print(report_mod.format_report(summary))
    return 0 if summary.ok else 1


def _follow(runner: docker_runner.DockerRunner, job_id: str, quiet: bool):
    """Wait for the job, echoing new log lines as section 7 describes."""
    log_path = runner.logs(job_id)
    position = 0
    while True:
        status = runner.status(job_id)
        if not quiet and log_path.is_file():
            position = _echo_new(log_path, position)
        if status.state is not JobState.RUNNING:
            if not quiet and log_path.is_file():
                _echo_new(log_path, position)
            return status
        time.sleep(0.4)


def _echo_new(log_path: Path, position: int) -> int:
    """Print whatever has been appended since *position*, returning the new position."""
    with open(log_path, "rb") as handle:
        handle.seek(position)
        chunk = handle.read()
        position = handle.tell()
    if chunk:
        sys.stdout.write(chunk.decode("utf-8", errors="replace"))
        sys.stdout.flush()
    return position


# -- entry point --------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moosebridge",
        description="SALOME to MOOSE bridge: study.json -> .i -> solve -> results.",
    )
    parser.add_argument("--version", action="version", version=f"moosebridge {__version__}")
    subs = parser.add_subparsers(dest="command", required=True)

    gen = subs.add_parser("gen", help="generate input/case.i from study.json")
    gen.add_argument("study", help="study folder, or a path to study.json")
    gen.add_argument("--show", action="store_true", help="print the generated input")
    gen.set_defaults(func=cmd_gen)

    run = subs.add_parser("run", help="generate, verify and solve a study")
    run.add_argument("study", help="study folder, or a path to study.json")
    run.add_argument("--ncpus", type=int, default=1, help="MPI ranks (default 1; >1 is untested)")
    run.add_argument("--studies-root", help=f"override ${platform.STUDIES_ROOT_ENV}")
    run.add_argument("--dry-run", action="store_true", help="generate and verify, do not solve")
    run.add_argument("--no-verify", action="store_true", help="skip the pyhit round-trip")
    run.add_argument("--quiet", action="store_true", help="do not echo the MOOSE log")
    run.set_defaults(func=cmd_run)

    mesh = subs.add_parser(
        "mesh", help="convert the study's mesh and list the group names it offers"
    )
    mesh.add_argument("study", help="study folder, or a path to study.json")
    mesh.set_defaults(func=cmd_mesh)

    rep = subs.add_parser("report", help="summarise an existing runs/<ts>/ directory")
    rep.add_argument("run", help="path to a run directory")
    rep.set_defaults(func=cmd_report)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except (CliError, StudyError, platform.PlatformError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (mesh_convert.ConversionError, mesh_export.MeshExportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except elements.UnsupportedElementError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except (hit_writer.InputGenError, verify.VerificationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
