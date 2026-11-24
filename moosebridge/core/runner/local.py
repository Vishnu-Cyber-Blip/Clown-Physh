"""Native MOOSE runner — deliberately a stub.

Decision D1 made the container the primary runner on this host: 15.6 GB of host RAM
yields ~10 GB inside WSL against section 8's recommended 16 GB, so building
``modules/combined`` from source is a 2-4 hour compile that can die on memory, and the
pinned image ships every module prebuilt.

This file exists so the Runner interface has a second implementation to conform to, and so
a future native build has an obvious home. It is not a fallback: failing clearly beats
silently doing something different from what the container would do.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from .base import JobStatus, Runner

_MESSAGE = (
    "local (native) MOOSE execution is not implemented. Decision D1 makes the pinned "
    "container the primary runner on this host; use moosebridge.core.runner.docker."
)


class LocalRunner(Runner):
    """Interface-conforming placeholder for a native ``moose-opt`` on PATH."""

    def submit(
        self,
        input_file: Path,
        run_dir: Path,
        ncpus: int = 1,
        mesh_file: Optional[Path] = None,
        extra_files: Sequence[Path] = (),
    ) -> str:
        raise NotImplementedError(_MESSAGE)

    def status(self, job_id: str) -> JobStatus:
        raise NotImplementedError(_MESSAGE)

    def cancel(self, job_id: str) -> None:
        raise NotImplementedError(_MESSAGE)

    def logs(self, job_id: str) -> Path:
        raise NotImplementedError(_MESSAGE)
