"""`core/workflow.py` — the sequence both front ends run (decision D11).

These cover the parts that need no container. The container half is already covered by
tests/integration/test_examples.py, which drives the same code through the CLI.
"""

from __future__ import annotations

import json

import pytest

from moosebridge.core import workflow
from moosebridge.core.study import Study


#: The smallest study.json the schema accepts: name, mesh, physics, executioner.
MINIMAL = {
    "name": "plate",
    "mesh": {"type": "generated", "dim": 2},
    "physics": [{"type": "heat_transfer"}],
    "executioner": {"type": "Steady"},
}


def _write_minimal(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "study.json").write_text(json.dumps(MINIMAL), encoding="utf-8")
    return directory


class TestStage:
    def test_a_study_already_inside_the_root_is_used_in_place(self, tmp_path):
        """Section 2.6: no second copy, so there is exactly one working folder."""
        root = tmp_path / "studies"
        study_dir = _write_minimal(root / "plate")

        assert workflow.stage(study_dir, root) == study_dir.resolve()

    def test_a_study_outside_the_root_is_copied_in(self, tmp_path):
        root = tmp_path / "studies"
        root.mkdir()
        outside = _write_minimal(tmp_path / "repo" / "plate")

        staged = workflow.stage(outside, root)
        assert staged == (root / "plate").resolve()
        assert (staged / "study.json").is_file()
        assert (outside / "study.json").is_file(), "the definition must be left untouched"

    def test_a_file_mesh_travels_with_the_study(self, examples_dir, tmp_path):
        """The studies root is the only directory the container can see (D3)."""
        root = tmp_path / "studies"
        root.mkdir()

        staged = workflow.stage(examples_dir / "04_plate_from_smesh", root)
        assert (staged / "mesh" / "plate.med").is_file()


class TestStagingComparesContentNotTime:
    """Audit R11: a replaced mesh with an older mtime used to leave the stale copy."""

    def test_different_bytes_with_an_older_mtime_are_copied(self, tmp_path):
        import os

        source = tmp_path / "source.med"
        destination = tmp_path / "staged.med"
        destination.write_bytes(b"old mesh")
        source.write_bytes(b"new mesh!")
        older = destination.stat().st_mtime - 3600
        os.utime(source, (older, older))

        workflow._copy_if_changed(source, destination)
        assert destination.read_bytes() == b"new mesh!"

    def test_identical_bytes_are_not_copied_again(self, tmp_path):
        import os

        source = tmp_path / "source.med"
        destination = tmp_path / "staged.med"
        source.write_bytes(b"same mesh")
        destination.write_bytes(b"same mesh")
        os.utime(destination, (1000.0, 1000.0))

        workflow._copy_if_changed(source, destination)
        assert destination.stat().st_mtime == 1000.0


class TestStageNeverWritesOutsideTheRoot:
    def test_the_target_is_checked_before_anything_is_created(self, tmp_path, monkeypatch):
        """A study named `..` used to have its study.json copied into the parent of the
        studies root, and only then be refused. The schema now rejects the name; this
        asserts stage() is safe even if the schema check is bypassed."""
        from moosebridge.core import platform, study as study_mod

        root = tmp_path / "deep" / "root"
        root.mkdir(parents=True)
        source = tmp_path / "src"
        source.mkdir()
        (source / "study.json").write_text(json.dumps(dict(MINIMAL, name="..")), encoding="utf-8")
        monkeypatch.setattr(study_mod, "validate_against_schema", lambda raw: None)

        with pytest.raises(platform.PlatformError, match="outside the studies root"):
            workflow.stage(source, root)
        assert not (root.parent / "study.json").exists()


class TestNewRunDir:
    def test_two_runs_get_separate_directories(self, tmp_path):
        first = workflow.new_run_dir(tmp_path)
        second = workflow.new_run_dir(tmp_path)
        assert first != second
        assert first.parent == tmp_path / "runs"

    def test_the_name_is_a_utc_timestamp(self, tmp_path):
        assert workflow.new_run_dir(tmp_path).name.endswith("Z")


class TestPrepareMesh:
    def test_a_generated_mesh_study_has_nothing_to_convert(self, examples_dir):
        assert workflow.prepare_mesh(examples_dir / "01_plate_conduction") is None

    def test_a_med_mesh_is_converted_to_exodus(self, smesh_study_dir):
        exodus = workflow.prepare_mesh(smesh_study_dir)
        assert exodus is not None
        assert exodus.suffix == ".e"
        assert exodus.is_file()

    def test_a_missing_mesh_file_is_reported_with_its_path(self, smesh_study_dir):
        (smesh_study_dir / "mesh" / "plate.med").unlink()
        with pytest.raises(workflow.WorkflowError, match="there is no file at"):
            workflow.prepare_mesh(smesh_study_dir)


class TestGenerate:
    def test_it_writes_the_input_under_the_study(self, examples_dir, tmp_path):
        import shutil

        study_dir = tmp_path / "01_plate_conduction"
        shutil.copytree(examples_dir / "01_plate_conduction", study_dir)
        for leftover in study_dir.glob("input/*"):
            leftover.unlink()

        target = workflow.generate(study_dir)
        assert target == study_dir / "input" / "case.i"
        assert "[Mesh]" in target.read_text(encoding="utf-8")

    def test_the_header_carries_the_study_hash(self, examples_dir, tmp_path):
        """Section 7: every generated .i carries tool version, study hash and timestamp."""
        import shutil

        study_dir = tmp_path / "01_plate_conduction"
        shutil.copytree(examples_dir / "01_plate_conduction", study_dir)

        text = workflow.generate(study_dir).read_text(encoding="utf-8")
        assert Study.load(study_dir).study_hash() in text


class TestSubmitGuards:
    def test_a_missing_studies_root_is_reported_before_anything_else(self, tmp_path):
        with pytest.raises(workflow.WorkflowError, match="studies root does not exist"):
            workflow.submit(tmp_path / "study", studies_root=tmp_path / "nope")


class TestSolverGuardComesFirst:
    """The pinned-image guard must run before anything starts a container.

    The round-trip verify is itself a `docker run`. With the guard after it, a daemon
    without the pinned image began the 8 GB pull during verification — the exact failure
    the guard was written to prevent (found 2026-11-15, audit R1).
    """

    def test_verify_is_never_reached_when_the_image_is_missing(self, tmp_path, monkeypatch):
        from moosebridge.core import platform
        from moosebridge.core.inputgen import verify

        root = tmp_path / "studies"
        _write_minimal(root / "plate")
        reached = []
        monkeypatch.setattr(platform, "docker_available", lambda: True)
        monkeypatch.setattr(platform, "pinned_image_available", lambda image=None: False)
        monkeypatch.setattr(
            workflow, "roundtrip_verify", lambda *a, **k: reached.append("verify")
        )
        monkeypatch.setattr(workflow, "generate", lambda *a, **k: reached.append("generate"))

        with pytest.raises(platform.PlatformError, match="pinned image"):
            workflow.submit(root / "plate", studies_root=root)
        assert reached == []

    def test_roundtrip_itself_refuses_without_the_image(self, tmp_path, monkeypatch):
        """Guarded at the source too, so `--dry-run` and any future caller are covered."""
        from moosebridge.core import platform
        from moosebridge.core.inputgen import verify

        ran = []
        monkeypatch.setattr(platform, "docker_available", lambda: True)
        monkeypatch.setattr(platform, "pinned_image_available", lambda image=None: False)
        monkeypatch.setattr(verify.subprocess, "run", lambda *a, **k: ran.append(a))

        input_file = tmp_path / "case.i"
        input_file.write_text("[Mesh]\n[]\n", encoding="utf-8")
        with pytest.raises(platform.PlatformError, match="pinned image"):
            verify.roundtrip(input_file, studies_root=tmp_path)
        assert ran == []


class TestMooseChecksTheInputBeforeSolving:
    """`moose-opt --check-input` runs on the prepared run folder before the solve starts.

    The fake runner stands in for the container; tests/integration covers the real one.
    """

    class FakeRunner:
        def __init__(self, accept: bool, output: str = ""):
            from moosebridge.core.runner.docker import InputCheck

            self._result = InputCheck(ok=accept, output=output)
            self.calls = []

        def prepare(self, input_file, run_dir, mesh_file=None, extra_files=()):
            self.calls.append("prepare")
            return run_dir

        def check_input(self, run_dir):
            self.calls.append("check_input")
            return self._result

        def submit(self, input_file, run_dir, ncpus=1, mesh_file=None, extra_files=()):
            self.calls.append("submit")
            return run_dir.name

    def _study(self, tmp_path, monkeypatch):
        from moosebridge.core import platform

        root = tmp_path / "studies"
        _write_minimal(root / "plate")
        monkeypatch.setattr(platform, "assert_solver_available", lambda image=None: None)
        monkeypatch.setattr(workflow, "generate", lambda d: root / "plate" / "input" / "case.i")
        return root

    def test_an_accepted_input_is_solved(self, tmp_path, monkeypatch):
        root = self._study(tmp_path, monkeypatch)
        runner = self.FakeRunner(accept=True)
        submitted = workflow.submit(root / "plate", studies_root=root, verify_input=False, runner=runner)
        assert runner.calls == ["prepare", "check_input", "submit"]
        assert submitted.run_dir.is_dir()

    def test_a_refused_input_is_never_solved_and_leaves_no_run_folder(self, tmp_path, monkeypatch):
        root = self._study(tmp_path, monkeypatch)
        output = (
            "\x1b[31m*** ERROR ***\x1b[39m\n"
            "case.i:12.5: A 'Difusion' is not a registered object.\n\n"
            "Stack frames: 13\n0: libMesh::print_trace(std::ostream&)\n"
        )
        runner = self.FakeRunner(accept=False, output=output)

        with pytest.raises(workflow.InputRejected) as excinfo:
            workflow.submit(root / "plate", studies_root=root, verify_input=False, runner=runner)

        message = str(excinfo.value)
        assert "MOOSE refused the input before solving" in message
        assert "'Difusion' is not a registered object" in message
        assert "Stack frames" not in message and "\x1b" not in message
        assert "submit" not in runner.calls
        assert list((root / "plate" / "runs").iterdir()) == []

    def test_the_check_can_be_skipped(self, tmp_path, monkeypatch):
        root = self._study(tmp_path, monkeypatch)
        runner = self.FakeRunner(accept=False)
        workflow.submit(
            root / "plate", studies_root=root, verify_input=False, runner=runner, check_input=False
        )
        assert runner.calls == ["prepare", "submit"]


class TestStudyJsonPath:
    """The CLI's help offers "a path to study.json"; it has to work (audit R4)."""

    def test_study_dir_of_accepts_the_folder_or_the_file(self, tmp_path):
        study_dir = _write_minimal(tmp_path / "plate")
        assert workflow.study_dir_of(study_dir) == study_dir
        assert workflow.study_dir_of(study_dir / "study.json") == study_dir

    def test_stage_accepts_the_file(self, tmp_path):
        root = tmp_path / "studies"
        root.mkdir()
        outside = _write_minimal(tmp_path / "repo" / "plate")
        assert workflow.stage(outside / "study.json", root) == (root / "plate").resolve()

    def test_gen_through_the_cli_accepts_the_file(self, examples_dir, tmp_path, capsys):
        import shutil

        from moosebridge import cli

        study_dir = tmp_path / "01_plate_conduction"
        shutil.copytree(examples_dir / "01_plate_conduction", study_dir)
        assert cli.main(["gen", str(study_dir / "study.json")]) == 0
        assert (study_dir / "input" / "case.i").is_file()


class TestCliReportsErrorsAsMessages:
    """Mistakes in the input must come back as `error: ...` and an exit code (audit R5)."""

    def test_an_unknown_physics_type(self, tmp_path, capsys):
        from moosebridge import cli

        raw = dict(MINIMAL, physics=[{"type": "navier_stokes"}])
        study_dir = tmp_path / "plate"
        study_dir.mkdir()
        (study_dir / "study.json").write_text(json.dumps(raw), encoding="utf-8")

        assert cli.main(["gen", str(study_dir)]) == 2
        assert "no physics plugin named 'navier_stokes'" in capsys.readouterr().err

    def test_report_on_a_missing_run_directory(self, tmp_path, capsys):
        from moosebridge import cli

        assert cli.main(["report", str(tmp_path / "absent")]) == 2
        assert "no run directory" in capsys.readouterr().err

    def test_zero_ranks_is_refused_while_parsing(self, tmp_path):
        """Before staging, so no empty runs/<ts>/ is left behind."""
        from moosebridge import cli

        with pytest.raises(SystemExit) as excinfo:
            cli.main(["run", str(tmp_path), "--ncpus", "0"])
        assert excinfo.value.code == 2


class TestCliReExports:
    def test_the_cli_still_exposes_the_moved_helpers(self):
        """They moved to core; the CLI's names must keep resolving (decision D11)."""
        from moosebridge import cli

        assert cli.stage is workflow.stage
        assert cli.generate is workflow.generate
        assert cli.new_run_dir is workflow.new_run_dir
        assert cli.prepare_mesh is workflow.prepare_mesh

    def test_workflow_imports_no_salome(self):
        import sys

        forbidden = {"salome", "GEOM", "SMESH", "SalomePyQt", "qtsalome"}
        assert not forbidden & set(sys.modules)
