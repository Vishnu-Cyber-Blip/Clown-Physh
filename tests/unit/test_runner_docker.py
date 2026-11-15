"""The Docker runner's argv, which is where the container contract is enforced.

Every assertion here guards a trap from docs/container-contract.md that fails *silently* —
exit 0 with plausible output rather than an error. These are exactly the mistakes a future
edit is most likely to reintroduce, so they are pinned by test rather than by comment.

No Docker needed: ``build_argv`` and ``moose_command`` are pure.
"""

from __future__ import annotations

from pathlib import PurePosixPath

import pytest

from moosebridge.core import platform
from moosebridge.core.runner import docker as dr
from moosebridge.core.runner.base import JobState


class TestSolverAvailability:
    """A daemon answering is NOT the same as the pinned solver being usable.

    Found on 2026-11-13: after a reboot, Docker Desktop had not started and the distro's
    apt `docker.io` daemon (systemd-enabled) had taken /var/run/docker.sock with an empty
    image store. `docker_available()` returned True, so a run began pulling 8 GB instead
    of failing. Exactly CLAUDE.md section 8's failure mode — plausible behaviour, no error.
    """

    def test_a_daemon_without_the_pinned_image_is_refused(self, monkeypatch):
        monkeypatch.setattr(platform, "docker_available", lambda: True)
        monkeypatch.setattr(platform, "pinned_image_available", lambda image=None: False)

        with pytest.raises(platform.PlatformError) as excinfo:
            platform.assert_solver_available()

        message = str(excinfo.value)
        assert "does not have the pinned image" in message
        # The message must name the cause, or the next person re-debugs it from scratch.
        assert "Docker Desktop" in message
        assert "8 GB" in message

    def test_no_daemon_at_all_gets_a_different_message(self, monkeypatch):
        """Two failures, two fixes, two messages — not one vague one."""
        monkeypatch.setattr(platform, "docker_available", lambda: False)

        with pytest.raises(platform.PlatformError, match="no usable docker client"):
            platform.assert_solver_available()

    def test_both_present_passes(self, monkeypatch):
        monkeypatch.setattr(platform, "docker_available", lambda: True)
        monkeypatch.setattr(platform, "pinned_image_available", lambda image=None: True)
        platform.assert_solver_available()  # must not raise

    def test_the_image_check_matches_by_digest(self, monkeypatch):
        """env/VERSIONS.md: always pin by digest. A same-named moved image must not pass."""
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv

            class Result:
                returncode = 0
                stdout = b"sha256:abc"

            return Result()

        monkeypatch.setattr(platform.shutil, "which", lambda _: "/usr/bin/docker")
        monkeypatch.setattr(platform.subprocess, "run", fake_run)

        assert platform.pinned_image_available() is True
        assert "image" in seen["argv"] and "inspect" in seen["argv"]
        assert platform.MOOSE_IMAGE in seen["argv"]
        assert "@sha256:" in platform.MOOSE_IMAGE


class TestMooseCommand:
    def test_is_a_single_string(self):
        # Contract section 1: the entrypoint is ["/bin/bash","-l","-c"], which consumes
        # exactly ONE argument. Anything else becomes $0, $1, ...
        assert isinstance(dr.moose_command(), str)

    def test_sources_the_environment(self):
        # Contract section 2: without this, `moose-opt: command not found` under --user.
        assert dr.moose_command().startswith("source /environment && ")

    def test_solves_the_relative_input_name(self):
        # MOOSE writes output beside the input, so the input lives in the run dir and is
        # named relatively — which also keeps absolute paths out of the command string.
        assert dr.moose_command().endswith("moose-opt -i case.i")

    def test_single_rank_does_not_invoke_mpi(self):
        assert "mpiexec" not in dr.moose_command(ncpus=1)

    def test_multi_rank_prefixes_mpiexec(self):
        assert "mpiexec -n 4 moose-opt -i case.i" in dr.moose_command(ncpus=4)

    def test_zero_ranks_raises(self):
        with pytest.raises(dr.DockerRunnerError, match="ncpus must be >= 1"):
            dr.moose_command(ncpus=0)


class TestBuildArgv:
    def _argv(self, **kwargs):
        return dr.build_argv(
            run_dir=PurePosixPath("/mnt/d/studies/demo/runs/ts1"),
            studies_root=PurePosixPath("/mnt/d/studies"),
            user="1000:1000",
            **kwargs,
        )

    def test_is_a_list_not_a_string(self):
        # Contract section 3: argv is built as a list for subprocess, never interpolated
        # into a shell string, and never with shell=True.
        argv = self._argv()
        assert isinstance(argv, list)
        assert all(isinstance(item, str) for item in argv)

    def test_exactly_one_trailing_command_string(self):
        argv = self._argv()
        assert argv[-1] == dr.moose_command()
        # The image is the second-to-last element; nothing may follow the command.
        assert argv[-2] == platform.MOOSE_IMAGE

    def test_pins_the_image_by_digest(self):
        # ":latest" moves, and a moved solver can silently stop matching generated input.
        assert "@sha256:" in self._argv()[-2]

    def test_mount_paths_are_identical_on_both_sides(self):
        # Decision D3: identical paths are what make core/platform.py translation-free.
        argv = self._argv()
        mount = argv[argv.index("-v") + 1]
        source, _, destination = mount.partition(":")
        assert source == destination == "/mnt/d/studies"

    def test_sets_the_host_user(self):
        argv = self._argv()
        assert argv[argv.index("--user") + 1] == "1000:1000"

    def test_workdir_is_the_run_directory(self):
        argv = self._argv()
        assert argv[argv.index("-w") + 1] == "/mnt/d/studies/demo/runs/ts1"

    def test_container_is_removed_after_the_run(self):
        assert "--rm" in self._argv()

    def test_ncpus_reaches_the_command(self):
        assert "mpiexec -n 2" in self._argv(ncpus=2)[-1]


class TestCancellation:
    """Cancel must stop the *container*; signalling the docker client does not.

    Measured 2026-11-15 with this runner's own argv: after `terminate()` the client hung
    for 30 s and the container was still running afterwards, while the job was reported as
    cancelled (audit R2). A named container and `docker kill` is the fix.
    """

    def test_a_named_container_puts_the_name_in_argv(self):
        argv = dr.container_argv(
            "true", PurePosixPath("/mnt/d/studies/s/runs/ts1"), PurePosixPath("/mnt/d/studies"),
            user="1000:1000", name="moosebridge-s-ts1",
        )
        assert argv[argv.index("--name") + 1] == "moosebridge-s-ts1"
        # The contract is unchanged: image then exactly one command string, last.
        assert argv[-2] == platform.MOOSE_IMAGE
        assert argv[-1] == "true"

    def test_no_name_means_no_flag(self):
        argv = dr.container_argv(
            "true", PurePosixPath("/mnt/d/studies/s"), PurePosixPath("/mnt/d/studies"),
            user="1000:1000",
        )
        assert "--name" not in argv

    def test_the_name_is_unique_per_run_and_docker_legal(self):
        import re

        a = dr.container_name_for(PurePosixPath("/mnt/d/studies/plate/runs/20261115T065850Z"))
        b = dr.container_name_for(PurePosixPath("/mnt/d/studies/plate/runs/20261115T065851Z"))
        assert a == "moosebridge-plate-20261115T065850Z"
        assert a != b
        assert re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", a)

    def _runner_with_fake_job(self, tmp_path, monkeypatch, exit_code):
        class FakeProcess:
            def __init__(self):
                self.code = None
                self.killed = False

            def poll(self):
                return self.code

            def wait(self, timeout=None):
                return self.code

            def kill(self):
                self.killed = True

        process = FakeProcess()
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            process.code = exit_code  # killing the container makes the client exit

            class Done:
                returncode = 0

            return Done()

        monkeypatch.setattr(dr.subprocess, "run", fake_run)
        runner = dr.DockerRunner(studies_root=tmp_path)
        runner._jobs["ts1"] = dr._Job(
            process=process, run_dir=tmp_path, argv=[], container_name="moosebridge-s-ts1"
        )
        return runner, process, calls

    def test_cancel_kills_the_container_by_name(self, tmp_path, monkeypatch):
        runner, _process, calls = self._runner_with_fake_job(tmp_path, monkeypatch, 137)
        runner.cancel("ts1")
        assert calls == [["docker", "kill", "moosebridge-s-ts1"]]

    def test_a_cancelled_job_is_reported_as_cancelled_not_failed(self, tmp_path, monkeypatch):
        """A killed container exits 137, which would otherwise read as a solver failure."""
        runner, _process, _calls = self._runner_with_fake_job(tmp_path, monkeypatch, 137)
        runner.cancel("ts1")
        assert runner.status("ts1").state is JobState.CANCELLED

    def test_cancelling_a_finished_job_does_nothing(self, tmp_path, monkeypatch):
        runner, process, calls = self._runner_with_fake_job(tmp_path, monkeypatch, 0)
        process.code = 0
        runner.cancel("ts1")
        assert calls == []
        assert runner.status("ts1").state is JobState.FINISHED


class TestSubmitGuards:
    def test_run_dir_outside_the_studies_root_is_refused(self, tmp_path):
        runner = dr.DockerRunner(studies_root=tmp_path / "root")
        (tmp_path / "root").mkdir()
        outside = tmp_path / "elsewhere" / "ts1"
        with pytest.raises(platform.PlatformError, match="outside the studies root"):
            runner.submit(tmp_path / "case.i", outside)

    def test_path_with_a_space_is_refused(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        runner = dr.DockerRunner(studies_root=root)
        with pytest.raises(platform.PlatformError, match="contains a space"):
            runner.submit(tmp_path / "case.i", root / "has space" / "ts1")

    def test_missing_input_is_refused(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        runner = dr.DockerRunner(studies_root=root)
        with pytest.raises(dr.DockerRunnerError, match="no input file"):
            runner.submit(tmp_path / "absent.i", root / "ts1")

    def test_unknown_job_id_lists_known_jobs(self, tmp_path):
        runner = dr.DockerRunner(studies_root=tmp_path)
        with pytest.raises(dr.DockerRunnerError, match="unknown job"):
            runner.status("nope")


class TestLocalRunnerStub:
    def test_refuses_clearly_rather_than_falling_back(self, tmp_path):
        from moosebridge.core.runner.local import LocalRunner

        with pytest.raises(NotImplementedError, match="D1"):
            LocalRunner().submit(tmp_path / "case.i", tmp_path)
