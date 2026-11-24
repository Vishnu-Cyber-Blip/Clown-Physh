"""Run MOOSE in the pinned container (decision D1: this is the primary runner).

Everything here is shaped by docs/container-contract.md, whose traps fail *silently* —
producing plausible output and exit 0 rather than an error:

1. The image's entrypoint is ``["/bin/bash","-l","-c"]``, which consumes exactly **one**
   argument as the command. Extra arguments become ``$0``, ``$1``, ... So the MOOSE
   command is assembled as a single string and passed as the final argv element.
2. With ``--user <uid>:<gid>`` for a uid absent from the image's ``/etc/passwd``, the
   login shell's PATH setup does not apply and ``moose-opt`` is not found. Every command
   is therefore prefixed with ``source /environment &&``.
3. argv is built as a **list** for ``subprocess`` with no ``shell=True``, ever.

MOOSE writes its output next to the *input file*, not into the working directory. So a run
copies ``case.i`` into ``runs/<ts>/`` and solves it there with a relative ``-i case.i``,
which keeps the run self-contained and keeps absolute paths out of the command string
(decision D6).
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .. import platform as _platform
from .base import JobState, JobStatus, Runner

#: Name the input takes inside a run directory.
RUN_INPUT_NAME = "case.i"

#: Section 7: MOOSE stdout is streamed here for the UI to tail.
LOG_NAME = "moose.log"


class DockerRunnerError(RuntimeError):
    """The job could not be submitted."""


@dataclass
class _Job:
    process: subprocess.Popen
    run_dir: Path
    argv: List[str]
    #: `docker run --name`. Cancelling goes through this, not through the client process.
    container_name: str = ""
    cancelled: bool = False


@dataclass
class InputCheck:
    """Outcome of ``moose-opt --check-input``."""

    ok: bool
    output: str = ""


def container_name_for(run_dir: Path) -> str:
    """A unique, docker-legal container name for one run: ``moosebridge-<study>-<ts>``.

    Docker allows ``[a-zA-Z0-9][a-zA-Z0-9_.-]*``; study names and run timestamps are
    already within that, and anything else is replaced rather than trusted.
    """
    run_dir = Path(run_dir)
    raw = f"moosebridge-{run_dir.parent.parent.name}-{run_dir.name}"
    return "".join(c if (c.isalnum() and c.isascii()) or c in "_.-" else "_" for c in raw)


def moose_command(
    executable: str = "moose-opt",
    input_name: str = RUN_INPUT_NAME,
    ncpus: int = 1,
) -> str:
    """The single command string the entrypoint consumes.

    ``source /environment`` is mandatory under ``--user`` (contract section 2), and the
    whole thing must stay one string (contract section 1).
    """
    if ncpus < 1:
        raise DockerRunnerError(f"ncpus must be >= 1, got {ncpus}")
    solve = f"{executable} -i {input_name}"
    if ncpus > 1:
        # NOTE: multi-rank under `--user` with a uid absent from the image's /etc/passwd
        # is untested on this host. Phase 1 defaults to ncpus=1; this path is wired but
        # unverified, and is documented as such rather than asserted to work.
        solve = f"mpiexec -n {ncpus} {solve}"
    return f"source /environment && {solve}"


def container_argv(
    command: str,
    work_dir: Path,
    studies_root: Path,
    image: str = _platform.MOOSE_IMAGE,
    user: Optional[str] = None,
    name: Optional[str] = None,
) -> List[str]:
    """``docker run`` argv for an arbitrary command in the pinned image.

    The container contract lives here and nowhere else, so anything that needs to run
    inside the image — a solve, a mesh inspection, a parser check — inherits it rather
    than rebuilding it and getting one of the silent traps wrong.

    *name* gives the container a name so it can be stopped with ``docker kill``. Signalling
    the ``docker`` client does not stop it: the image runs ``bash`` as PID 1, which ignores
    SIGTERM, so the client hangs and the solve carries on (measured, audit R2).
    """
    return [
        "docker",
        "run",
        "--rm",
        *(["--name", name] if name else []),
        # Keeps output owned by the host user rather than root (contract section 3).
        "--user",
        user or _platform.container_user(),
        # Identical paths inside and out, so no translation is needed (decision D3).
        "-v",
        f"{studies_root}:{studies_root}",
        "-w",
        str(work_dir),
        image,
        # Exactly one string. Anything more is consumed as $0, $1, ... (contract s.1).
        command,
    ]


def build_argv(
    run_dir: Path,
    studies_root: Path,
    image: str = _platform.MOOSE_IMAGE,
    executable: str = "moose-opt",
    ncpus: int = 1,
    user: Optional[str] = None,
    name: Optional[str] = None,
) -> List[str]:
    """Assemble the full ``docker run`` argv for a solve.

    Separated from :meth:`DockerRunner.submit` so the contract — one trailing command
    string, the ``source /environment`` prefix, identical mount paths — can be asserted by
    a unit test without Docker present.
    """
    return container_argv(
        command=moose_command(executable=executable, ncpus=ncpus),
        work_dir=run_dir,
        studies_root=studies_root,
        image=image,
        user=user,
        name=name,
    )


def mesh_info(mesh_file: Path, studies_root: Path, timeout: float = 300.0) -> str:
    """Ask MOOSE what it sees in a mesh file, returning its mesh-information block.

    This is the authority on whether a converted mesh really carries its group names:
    `convert.py` and a NetCDF reader can only agree with each other, whereas this is
    libMesh's own reading of the file. `--mesh-only` reads the mesh, reports it and
    re-emits it without solving.

    Relative names only, so no host path enters the command string (contract sections 1
    and 3).
    """
    mesh_file = Path(mesh_file)
    work_dir = mesh_file.parent
    _platform.assert_runnable_study_path(work_dir, Path(studies_root))
    # This is a `docker run`; without the pinned image it would start a pull (audit R1).
    _platform.assert_solver_available()

    probe = work_dir / "_mesh_info.i"
    # open(), not Path.write_text(newline=...): that argument needs Python 3.10 and
    # pyproject declares >=3.9 (audit E7).
    with open(probe, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(
            # Minimal but complete: MOOSE needs a variable and a kernel before it will
            # accept an input at all, even with --mesh-only.
            "[Mesh]\n"
            "  type = FileMesh\n"
            f"  file = {mesh_file.name}\n"
            "[]\n"
            "[Variables]\n  [u]\n  []\n[]\n"
            "[Kernels]\n  [d]\n    type = Diffusion\n    variable = u\n  []\n[]\n"
            "[Executioner]\n  type = Steady\n[]\n"
            "[Outputs]\n[]\n"
        )
    argv = container_argv(
        command=f"source /environment && moose-opt -i {probe.name} --mesh-only _mesh_info_out.e",
        work_dir=work_dir,
        studies_root=Path(studies_root),
    )
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode != 0:
            raise DockerRunnerError(
                f"MOOSE could not read {mesh_file.name} (exit {completed.returncode}):\n"
                f"{output.strip()}"
            )
        return output
    finally:
        for path in (probe, work_dir / "_mesh_info_out.e"):
            try:
                path.unlink()
            except OSError:
                pass


class DockerRunner(Runner):
    """Submit MOOSE jobs to the pinned container."""

    def __init__(
        self,
        image: str = _platform.MOOSE_IMAGE,
        studies_root: Optional[Path] = None,
        executable: str = "moose-opt",
    ) -> None:
        self.image = image
        self.studies_root = Path(studies_root) if studies_root else _platform.studies_root()
        self.executable = executable
        self._jobs: Dict[str, _Job] = {}

    # -- Runner interface -----------------------------------------------------------

    def submit(
        self,
        input_file: Path,
        run_dir: Path,
        ncpus: int = 1,
        mesh_file: Optional[Path] = None,
        extra_files: Sequence[Path] = (),
    ) -> str:
        # Built before anything is created, so a bad `ncpus` leaves nothing half-made.
        command = moose_command(executable=self.executable, ncpus=ncpus)
        run_dir = self.prepare(input_file, run_dir, mesh_file, extra_files=extra_files)
        return self._launch(run_dir, command)

    def prepare(
        self,
        input_file: Path,
        run_dir: Path,
        mesh_file: Optional[Path] = None,
        extra_files: Sequence[Path] = (),
    ) -> Path:
        """Put the input (and mesh) into *run_dir* without starting anything.

        Separate from :meth:`submit` so MOOSE's own input check can run against exactly
        the files the solve will use, before the solve is started. Safe to call twice.
        """
        input_file = Path(input_file)
        run_dir = Path(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)

        _platform.assert_runnable_study_path(run_dir, self.studies_root)
        if not input_file.is_file():
            raise DockerRunnerError(f"no input file at {input_file}")

        # MOOSE writes output beside the input, so the input has to live in the run dir.
        staged = run_dir / RUN_INPUT_NAME
        if input_file.resolve() != staged.resolve():
            shutil.copyfile(input_file, staged)

        # A file mesh is referenced from the input by bare filename, so it has to sit
        # beside it. Copying keeps decision D6's property that a run directory is
        # self-describing — the exact mesh that produced those results stays next to them,
        # so the run is still reproducible after the study's mesh is re-exported.
        if mesh_file is not None:
            mesh_file = Path(mesh_file)
            if not mesh_file.is_file():
                raise DockerRunnerError(f"no mesh file at {mesh_file}")
            target = run_dir / mesh_file.name
            if mesh_file.resolve() != target.resolve():
                shutil.copyfile(mesh_file, target)

        # Sub-app inputs and their meshes (decision D17). Measured: MOOSE resolves a
        # MultiApp's `input_files` relative to the main input, so beside it is the only
        # place they can be. Bare names in the run folder, so two files sharing a name
        # would silently overwrite each other — refused instead.
        placed = {RUN_INPUT_NAME: input_file}
        if mesh_file is not None:
            placed[Path(mesh_file).name] = Path(mesh_file)
        for extra in extra_files:
            extra = Path(extra)
            if not extra.is_file():
                raise DockerRunnerError(f"no file at {extra} to stage into the run")
            earlier = placed.get(extra.name)
            if earlier is not None and earlier.resolve() != extra.resolve():
                raise DockerRunnerError(
                    f"two different files would both be staged as '{extra.name}' in the "
                    f"run folder ({earlier} and {extra}); rename one"
                )
            placed[extra.name] = extra
            target = run_dir / extra.name
            if extra.resolve() != target.resolve():
                shutil.copyfile(extra, target)

        return run_dir

    def check_input(self, run_dir: Path, timeout: float = 600.0) -> "InputCheck":
        """Ask MOOSE itself whether the prepared input is acceptable, without solving.

        ``moose-opt --check-input`` builds the whole problem — every object, every
        parameter, every coupling — and stops before the first solve. It is the authority
        the bridge's own checks can only approximate: `core/syntax.py` advises, this
        decides (decision D14). It matters most for verbatim ``blocks``, where the bridge
        has no plugin that understands what was written.
        """
        run_dir = Path(run_dir)
        _platform.assert_runnable_study_path(run_dir, self.studies_root)
        _platform.assert_solver_available(self.image)
        argv = container_argv(
            command=f"source /environment && {self.executable} -i {RUN_INPUT_NAME} --check-input",
            work_dir=run_dir,
            studies_root=self.studies_root,
            image=self.image,
        )
        try:
            completed = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise DockerRunnerError(
                f"MOOSE's input check did not finish within {timeout:g} s"
            ) from exc
        except OSError as exc:
            raise DockerRunnerError(f"could not start docker for the input check: {exc}") from exc
        output = (completed.stdout or "") + (completed.stderr or "")
        return InputCheck(ok=completed.returncode == 0, output=output)

    def _launch(self, run_dir: Path, command: str) -> str:
        """Start *command* in a named container, logging to ``moose.log``.

        Split out of :meth:`submit` so cancellation can be tested against a harmless
        long-running command through exactly the code a solve uses.
        """
        name = container_name_for(run_dir)
        argv = container_argv(
            command=command,
            work_dir=run_dir,
            studies_root=self.studies_root,
            image=self.image,
            name=name,
        )

        log_path = run_dir / LOG_NAME
        log = open(log_path, "wb")
        try:
            process = subprocess.Popen(
                argv,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                cwd=str(run_dir),
            )
        except OSError as exc:
            raise DockerRunnerError(
                f"could not start docker: {exc}. Is the client installed and the daemon "
                "running? (moosebridge.core.platform.docker_available)"
            ) from exc
        finally:
            # The child holds its own descriptor; ours is not needed.
            log.close()

        job_id = run_dir.name
        self._jobs[job_id] = _Job(
            process=process, run_dir=run_dir, argv=argv, container_name=name
        )
        return job_id

    def status(self, job_id: str) -> JobStatus:
        job = self._job(job_id)
        code = job.process.poll()
        if code is None:
            return JobStatus(JobState.RUNNING)
        if job.cancelled:
            # A killed container makes the client exit 137, which would otherwise read as
            # a solver failure. The user asked for this, so say so.
            return JobStatus(JobState.CANCELLED, returncode=code, message="cancelled")
        if code == 0:
            return JobStatus(JobState.FINISHED, returncode=0)
        if code < 0:
            return JobStatus(
                JobState.CANCELLED,
                returncode=code,
                message=f"terminated by signal {-code}",
            )
        return JobStatus(
            JobState.FAILED,
            returncode=code,
            message=f"moose-opt exited {code}; see {job.run_dir / LOG_NAME}",
        )

    def cancel(self, job_id: str) -> None:
        """Stop the solve by killing its *container*, then reap the client.

        Terminating the ``docker`` client is not enough and was measured not to work: the
        client hung for 30 s and the container kept solving afterwards. ``docker kill`` by
        name stops MOOSE itself; the client then exits on its own.
        """
        job = self._job(job_id)
        if job.process.poll() is not None:
            return
        job.cancelled = True
        # Retried briefly: a cancel that arrives right after submit can beat the container
        # into existence, and a kill that finds nothing must not be taken for success.
        for _attempt in range(10):
            if self._kill_container(job.container_name) or job.process.poll() is not None:
                break
            time.sleep(0.5)
        try:
            job.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            job.process.kill()
            job.process.wait()
            self._kill_container(job.container_name)

    @staticmethod
    def _kill_container(name: str) -> bool:
        """``docker kill <name>``; True when a container was actually killed."""
        if not name:
            return False
        try:
            completed = subprocess.run(
                ["docker", "kill", name], capture_output=True, timeout=20, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return completed.returncode == 0

    def logs(self, job_id: str) -> Path:
        return self._job(job_id).run_dir / LOG_NAME

    # -- extras ---------------------------------------------------------------------

    def argv(self, job_id: str) -> List[str]:
        """The exact argv a job was started with, for diagnostics."""
        return list(self._job(job_id).argv)

    def wait(self, job_id: str, timeout: Optional[float] = None) -> JobStatus:
        """Block until the job ends, then report its final status."""
        job = self._job(job_id)
        try:
            job.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return JobStatus(JobState.RUNNING, message="still running at timeout")
        return self.status(job_id)

    def _job(self, job_id: str) -> _Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            known = ", ".join(sorted(self._jobs)) or "<none>"
            raise DockerRunnerError(
                f"unknown job '{job_id}'. Known jobs: {known}"
            ) from None
