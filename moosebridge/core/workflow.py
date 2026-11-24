"""Study orchestration: stage, convert, generate, verify, submit (CLAUDE.md section 3).

This is the sequence that turns a study folder into a running solve, and it lives in
``core`` because **two** front ends need it: ``cli.py`` and the Phase 3 SALOME dock. It was
originally written inside ``cli.cmd_run``; a dock that re-implemented it would quietly
drift from decision D6's staging rules, which are the kind of thing that is wrong for weeks
before anybody notices (decision D11).

Nothing here imports salome (section 2.1), and nothing here prints: a front end decides how
to report progress. That is why :func:`submit` **returns as soon as the job is running**
rather than waiting for it — the CLI blocks on the returned object in a loop, while the
dock polls the same object from a Qt timer without freezing its event loop.

Staging (decision D6): a study is *defined* anywhere — the repo's ``tests/examples/`` for
instance — but it *runs* under the studies root, because that is the only directory
bind-mounted into the container, and because the container command cannot carry a path with
spaces.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .. import __version__
from . import physics, platform
from .inputgen import hit_writer, verify
from .runner import docker as docker_runner
from .runner.base import JobStatus
from .study import STUDY_FILENAME, Study

INPUT_SUBDIR = "input"
RUNS_SUBDIR = "runs"
INPUT_NAME = "case.i"


class WorkflowError(RuntimeError):
    """Something the user can fix, reported without a traceback."""


# -- staging --------------------------------------------------------------------------


def study_dir_of(path: Path) -> Path:
    """The study *folder* for a path that may be the folder or its ``study.json``.

    ``Study.load`` accepts either, and the CLI's help offers either, so everything that
    then builds paths under the study (``input/``, ``runs/``, the mesh) has to agree on
    which one it holds. Without this, ``gen <study>/study.json`` tried to create
    ``study.json/input/`` (audit R4).
    """
    path = Path(path)
    return path.parent if path.is_file() else path


def stage(study_dir: Path, studies_root: Path) -> Path:
    """Return the study's location under *studies_root*, copying it there if needed.

    A study already inside the root is used in place — no copy, so there is exactly one
    working folder (section 2.6). One defined outside it is copied in under its own name,
    along with the mesh it names: the studies root is the only directory bind-mounted into
    the container, so a mesh left behind in the repo would be invisible to MOOSE.
    """
    study_dir = study_dir_of(study_dir).resolve()
    studies_root = Path(studies_root).resolve()

    try:
        study_dir.relative_to(studies_root)
    except ValueError:
        pass
    else:
        return study_dir

    study = Study.load(study_dir)
    target = studies_root / study.name
    # Checked before anything is created. Checking afterwards let a study named `..`
    # copy its study.json into the *parent* of the studies root and only then be refused.
    target = platform.assert_runnable_study_path(target, studies_root)
    if target == studies_root:
        raise WorkflowError(
            f"study name '{study.name}' resolves to the studies root itself; give the "
            "study a real name."
        )
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(study_dir / STUDY_FILENAME, target / STUDY_FILENAME)
    _stage_mesh(study, target)
    return target


def _stage_mesh(study: Study, target_dir: Path) -> None:
    """Copy a file mesh into the staged study, preserving its relative location."""
    source = study.mesh_file()
    if source is None:
        return
    if not source.is_file():
        raise WorkflowError(
            f"study '{study.name}' names mesh '{study.mesh.get('file')}' but there is no "
            f"file at {source}"
        )

    destination = target_dir / Path(str(study.mesh["file"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    _copy_if_changed(source, destination)

    # An already-converted Exodus travels with its sidecar; without it the group names
    # are unknown on the far side and validation would silently skip.
    if source.suffix.lower() != ".med":
        from .mesh.convert import SIDECAR_SUFFIX

        sidecar = source.with_suffix(source.suffix + SIDECAR_SUFFIX)
        if sidecar.is_file():
            _copy_if_changed(
                sidecar, destination.with_suffix(destination.suffix + SIDECAR_SUFFIX)
            )


def _copy_if_changed(source: Path, destination: Path) -> None:
    """Copy unless the destination already holds the same bytes.

    Content, not mtime (audit R11): a source replaced by a file with an *older* mtime used
    to leave the stale copy in the staged study, which then solved the old mesh silently.
    Skipping an identical copy also keeps the staged file's mtime, so nothing downstream
    sees a change that did not happen.
    """
    from .mesh.convert import file_digest

    if (
        destination.is_file()
        and destination.stat().st_size == source.stat().st_size
        and file_digest(destination) == file_digest(source)
    ):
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


# -- generation -----------------------------------------------------------------------


def prepare_mesh(study_dir: Path) -> Optional[Path]:
    """Convert the study's mesh to Exodus if it needs it, returning the Exodus path.

    Runs before input generation on purpose: validation checks BC boundary names against
    the mesh's real group names (the section 2.4 contract), and those are read from the
    sidecar the conversion writes. No mesh means nothing to do — a generated-mesh study
    is untouched.
    """
    from .mesh.convert import ensure_exodus

    study_dir = study_dir_of(study_dir)
    study = Study.load(study_dir)
    source = study.mesh_file()
    if source is None:
        return None
    if not source.is_file():
        raise WorkflowError(
            f"study '{study.name}' names mesh '{study.mesh.get('file')}' but there is no "
            f"file at {source}"
        )
    return ensure_exodus(source, study.mesh_exodus())


def generate(study_dir: Path) -> Path:
    """Write ``input/case.i`` from ``study.json``, returning its path."""
    study_dir = study_dir_of(study_dir)
    prepare_mesh(study_dir)
    study = Study.load(study_dir)
    plugins = physics.plugins_for(study.physics)
    target = Path(study_dir) / INPUT_SUBDIR / INPUT_NAME
    hit_writer.write(study, plugins, target, __version__)
    return target


def roundtrip_verify(study_dir: Path, input_file: Path, studies_root: Path):
    """Parse the generated input with the pinned solver's own ``pyhit`` (section 2.3, D2)."""
    study = Study.load(study_dir)
    plugins = physics.plugins_for(study.physics)
    tree = hit_writer.build(study, plugins)
    return verify.roundtrip(input_file, expected=tree, studies_root=studies_root)


class InputRejected(WorkflowError):
    """MOOSE's own input check refused the generated input."""


def assert_input_accepted(runner: docker_runner.DockerRunner, run_dir: Path) -> None:
    """Run ``moose-opt --check-input`` on a prepared run folder; raise if MOOSE refuses.

    The round-trip verify proves the file *parses* and says what the writer meant. This
    proves MOOSE can *build the problem* from it: every object type exists, every required
    parameter is there, every coupled variable resolves. For a study with verbatim
    ``blocks`` it is the only check that understands what was written (decision D14).
    """
    from .results.report import error_excerpt, strip_ansi

    result = runner.check_input(run_dir)
    if result.ok:
        return
    text = strip_ansi(result.output)
    message = error_excerpt(text, lines=12) or "\n".join(text.strip().splitlines()[-12:])
    raise InputRejected(f"MOOSE refused the input before solving:\n{message}")


def check(
    study_dir: Path,
    studies_root: Optional[Path] = None,
    verify_input: bool = True,
) -> Path:
    """Stage, generate, verify and run MOOSE's input check — everything short of solving.

    Returns the generated input. Leaves no run folder behind: the check runs in a scratch
    folder inside the study that is removed afterwards.
    """
    studies_root = Path(studies_root) if studies_root else platform.studies_root()
    if not studies_root.is_dir():
        raise WorkflowError(
            f"studies root does not exist: {studies_root}\n"
            f"Create it, or set {platform.STUDIES_ROOT_ENV}."
        )
    staged_dir = stage(study_dir, studies_root)
    platform.assert_runnable_study_path(staged_dir, studies_root)
    platform.assert_solver_available()

    input_file = generate(staged_dir)
    if verify_input:
        roundtrip_verify(staged_dir, input_file, studies_root)

    runner = docker_runner.DockerRunner(studies_root=studies_root)
    scratch = staged_dir / "_check"
    shutil.rmtree(scratch, ignore_errors=True)
    try:
        runner.prepare(input_file, scratch, Study.load(staged_dir).mesh_exodus())
        assert_input_accepted(runner, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return input_file


# -- submission -----------------------------------------------------------------------


@dataclass
class SubmittedRun:
    """A job that is already running, plus everything needed to follow it.

    Deliberately returned rather than waited on: the CLI loops until
    :meth:`status` settles, the dock polls it from a ``QTimer``. Neither blocks the other's
    design.
    """

    runner: docker_runner.DockerRunner
    job_id: str
    run_dir: Path
    input_file: Path
    study_dir: Path

    def status(self) -> JobStatus:
        return self.runner.status(self.job_id)

    def log_path(self) -> Path:
        """``runs/<ts>/moose.log``, tailable while the solve runs (section 7)."""
        return self.runner.logs(self.job_id)

    def cancel(self) -> None:
        self.runner.cancel(self.job_id)


def submit(
    study_dir: Path,
    studies_root: Optional[Path] = None,
    ncpus: int = 1,
    verify_input: bool = True,
    runner: Optional[docker_runner.DockerRunner] = None,
    check_input: bool = True,
) -> SubmittedRun:
    """Stage, convert, generate, verify and start solving. Returns once MOOSE is running.

    Every step before the solver is one that can fail cheaply and be fixed by the user, so
    they all happen here, in order, before a container is ever started.
    """
    studies_root = Path(studies_root) if studies_root else platform.studies_root()
    if not studies_root.is_dir():
        raise WorkflowError(
            f"studies root does not exist: {studies_root}\n"
            f"Create it, or set {platform.STUDIES_ROOT_ENV}."
        )

    staged_dir = stage(study_dir, studies_root)
    platform.assert_runnable_study_path(staged_dir, studies_root)

    # Checks the daemon answers *and* holds the pinned image. A daemon without it would
    # silently start an 8 GB pull instead of solving — see platform.pinned_image_available.
    # It has to come before the round-trip verify, which is itself a `docker run`.
    platform.assert_solver_available()

    input_file = generate(staged_dir)
    if verify_input:
        roundtrip_verify(staged_dir, input_file, studies_root)

    runner = runner or docker_runner.DockerRunner(studies_root=studies_root)
    mesh_file = Study.load(staged_dir).mesh_exodus()
    run_dir = new_run_dir(staged_dir)
    try:
        runner.prepare(input_file, run_dir, mesh_file)
        if check_input:
            assert_input_accepted(runner, run_dir)
    except Exception:
        # Nothing was solved here, so the folder would only be an empty entry among the
        # real runs — confusing later, and wrong under "one run = one folder of results".
        shutil.rmtree(run_dir, ignore_errors=True)
        raise

    job_id = runner.submit(input_file, run_dir, ncpus=ncpus, mesh_file=mesh_file)
    return SubmittedRun(
        runner=runner,
        job_id=job_id,
        run_dir=run_dir,
        input_file=input_file,
        study_dir=staged_dir,
    )
