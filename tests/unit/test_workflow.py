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
