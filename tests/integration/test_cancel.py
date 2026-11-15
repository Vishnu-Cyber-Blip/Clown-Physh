"""Cancel, against a real container.

The unit tests assert that `cancel()` issues `docker kill <name>`. This asserts the thing
that actually matters and that was broken: **after cancel, nothing is still running.**

Measured 2026-11-15, before the fix: `cancel()` signalled the `docker` client, which hung
for 30 s because the image runs `bash` as PID 1 and PID 1 ignores SIGTERM; the client was
then killed and the container carried on, while the job was reported as cancelled.

A `sleep` stands in for the solve. It goes through `DockerRunner._launch`, the same code
`submit()` uses, so the argv, the container name and the log handling are the real ones.
"""

from __future__ import annotations

import shutil
import subprocess
import time

import pytest

from moosebridge.core.runner import docker as docker_runner
from moosebridge.core.runner.base import JobState

pytestmark = pytest.mark.docker


def _running(name: str) -> bool:
    listed = subprocess.run(
        ["docker", "ps", "--filter", f"name=^{name}$", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return name in listed.stdout.split()


@pytest.fixture
def run_dir(studies_root):
    study = studies_root / "_test_cancel"
    shutil.rmtree(study, ignore_errors=True)
    target = study / "runs" / "ts1"
    target.mkdir(parents=True)
    try:
        yield target
    finally:
        # Belt and braces: never leave a container behind, whatever the test did.
        subprocess.run(
            ["docker", "kill", docker_runner.container_name_for(target)],
            capture_output=True,
            check=False,
        )
        shutil.rmtree(study, ignore_errors=True)


def test_cancel_stops_the_container_and_reports_cancelled(run_dir, studies_root):
    runner = docker_runner.DockerRunner(studies_root=studies_root)
    job_id = runner._launch(run_dir, "source /environment && sleep 120")
    name = docker_runner.container_name_for(run_dir)

    deadline = time.time() + 60
    while not _running(name) and time.time() < deadline:
        time.sleep(0.5)
    assert _running(name), "the container never started"
    assert runner.status(job_id).state is JobState.RUNNING

    started = time.time()
    runner.cancel(job_id)
    elapsed = time.time() - started

    assert not _running(name), "the container outlived cancel()"
    assert runner.status(job_id).state is JobState.CANCELLED
    assert elapsed < 25, f"cancel took {elapsed:.0f} s; it must not wait out a timeout"


def test_cancel_straight_after_launch_still_stops_it(run_dir, studies_root):
    """The race: cancel can arrive before the container exists."""
    runner = docker_runner.DockerRunner(studies_root=studies_root)
    job_id = runner._launch(run_dir, "source /environment && sleep 120")
    runner.cancel(job_id)

    time.sleep(3)
    assert not _running(docker_runner.container_name_for(run_dir))
    assert runner.status(job_id).state is JobState.CANCELLED
