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
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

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


def build_argv(
    run_dir: Path,
    studies_root: Path,
    image: str = _platform.MOOSE_IMAGE,
    executable: str = "moose-opt",
    ncpus: int = 1,
    user: Optional[str] = None,
) -> List[str]:
    """Assemble the full ``docker run`` argv.

    Separated from :meth:`DockerRunner.submit` so the contract — one trailing command
    string, the ``source /environment`` prefix, identical mount paths — can be asserted by
    a unit test without Docker present.
    """
    return [
        "docker",
        "run",
        "--rm",
        # Keeps output owned by the host user rather than root (contract section 3).
        "--user",
        user or _platform.container_user(),
        # Identical paths inside and out, so no translation is needed (decision D3).
        "-v",
        f"{studies_root}:{studies_root}",
        "-w",
        str(run_dir),
        image,
        # Exactly one string. Anything more is consumed as $0, $1, ... (contract s.1).
        moose_command(executable=executable, ncpus=ncpus),
    ]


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

    def submit(self, input_file: Path, run_dir: Path, ncpus: int = 1) -> str:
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

        argv = build_argv(
            run_dir=run_dir,
            studies_root=self.studies_root,
            image=self.image,
            executable=self.executable,
            ncpus=ncpus,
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
            log.close()
            raise DockerRunnerError(
                f"could not start docker: {exc}. Is the client installed and the daemon "
                "running? (moosebridge.core.platform.docker_available)"
            ) from exc
        finally:
            # The child holds its own descriptor; ours is not needed.
            log.close()

        job_id = run_dir.name
        self._jobs[job_id] = _Job(process=process, run_dir=run_dir, argv=argv)
        return job_id

    def status(self, job_id: str) -> JobStatus:
        job = self._job(job_id)
        code = job.process.poll()
        if code is None:
            return JobStatus(JobState.RUNNING)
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
        job = self._job(job_id)
        if job.process.poll() is None:
            job.process.terminate()
            try:
                job.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                job.process.kill()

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
