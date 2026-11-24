"""Runner interface (CLAUDE.md section 3).

A Runner executes a generated MOOSE input file and exposes job state. Implementations:
``docker.py`` (primary on this host), ``local.py``, ``wsl.py``.

Core must stay SALOME-agnostic (section 2.1): nothing here may import salome/GEOM/SMESH.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional, Sequence


class JobState(Enum):
    PENDING = "pending"
    RUNNING = "running"
    FINISHED = "finished"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class JobStatus:
    state: JobState
    returncode: Optional[int] = None
    message: str = ""


class Runner(abc.ABC):
    """Submit a MOOSE job and track it.

    One study = one folder (section 2.6); a run writes into ``runs/<timestamp>/`` with
    MOOSE stdout streamed to ``moose.log`` (section 7).
    """

    @abc.abstractmethod
    def submit(
        self,
        input_file: Path,
        run_dir: Path,
        ncpus: int = 1,
        mesh_file: Optional[Path] = None,
        extra_files: Sequence[Path] = (),
    ) -> str:
        """Start a job; return an opaque job id.

        *mesh_file*, when given, is staged into the run directory beside the input. A
        ``FileMesh`` input refers to its mesh by bare filename so that no absolute host
        path enters the container command (decision D6).

        *extra_files* are staged beside it the same way: sub-app inputs and the meshes they
        read (decision D17). MOOSE resolves a sub-app's ``input_files`` relative to the
        main input, so they must sit next to it.
        """

    @abc.abstractmethod
    def status(self, job_id: str) -> JobStatus:
        """Current state of a submitted job."""

    @abc.abstractmethod
    def cancel(self, job_id: str) -> None:
        """Request termination; idempotent."""

    @abc.abstractmethod
    def logs(self, job_id: str) -> Path:
        """Path to the job's ``moose.log``, tailable while running."""
