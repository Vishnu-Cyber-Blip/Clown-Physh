"""Sub-app inputs for MOOSE's MultiApps (decision D17), without a container.

The container half — that MOOSE finds the sub-app input beside the main one, solves it,
and that `--check-input` reaches into it — is tests/integration/test_examples.py on
example 07. These cover the bridge's own plumbing: what study.json may say, what is
generated, what is staged into the run folder, and how the outputs are told apart.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from moosebridge.core import multiapps, physics, study as study_mod, workflow
from moosebridge.core.inputgen import hit_writer
from moosebridge.core.results import exodus, report
from moosebridge.core.runner import docker as dr
from moosebridge.core.study import Study, StudyError

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "07_multiapp_thermal_expansion"


def _raw():
    return json.loads((EXAMPLE / "study.json").read_text(encoding="utf-8"))


def _study(raw=None, directory=None) -> Study:
    raw = raw or _raw()
    study_mod.validate_against_schema(raw)
    study = Study(**raw)
    study.directory = directory
    return study


def _write(tmp_path, raw=None) -> Path:
    folder = tmp_path / "study"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "study.json").write_text(json.dumps(raw or _raw()), encoding="utf-8")
    return folder


class TestTheStudyModel:
    def test_example_07_loads(self):
        study = Study.load(EXAMPLE)
        names = [name for name, _sub in study.subapp_studies()]
        assert names == ["mechanics"]

    def test_a_subapp_is_a_study_in_the_same_folder(self):
        study = Study.load(EXAMPLE)
        _name, sub = study.subapp_studies()[0]
        assert sub.name == "mechanics"
        assert sub.directory == study.directory
        assert sub.units == study.units
        assert sub.physics[0]["type"] == "solid_mechanics"

    def test_a_study_without_subapps_hashes_as_before(self):
        raw = {k: v for k, v in _raw().items() if k not in ("subapps", "blocks")}
        assert "subapps" not in Study(**raw).to_dict()

    def test_the_pattern_matches_the_schema(self):
        schema = json.loads(study_mod.SCHEMA_PATH.read_text(encoding="utf-8"))
        rule = schema["properties"]["subapps"]["propertyNames"]
        assert rule["pattern"] == study_mod.SUBAPP_NAME_PATTERN
        assert rule["not"]["const"] == study_mod.MAIN_INPUT_STEM

    @pytest.mark.parametrize("bad", ["case", "has.dot", "has space", "1st"])
    def test_bad_subapp_names_are_refused_by_the_schema(self, bad):
        raw = _raw()
        raw["subapps"] = {bad: raw["subapps"]["mechanics"]}
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)

    def test_a_subapp_may_not_carry_a_name_or_subapps(self):
        raw = _raw()
        raw["subapps"]["mechanics"]["name"] = "x"
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)
        with pytest.raises(StudyError, match="may not set"):
            Study(**raw).subapp_studies()

    def test_a_subapp_needs_equations(self):
        raw = _raw()
        body = raw["subapps"]["mechanics"]
        body["physics"] = []
        body.pop("blocks")
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)


class TestReferencesMatchDeclarations:
    def test_example_07_is_consistent(self):
        assert multiapps.problems(_study()) == []

    def test_a_multiapp_running_an_undeclared_input_is_refused(self):
        raw = _raw()
        raw["blocks"]["MultiApps"]["mechanics"]["input_files"] = "mechanic.i"
        issues = multiapps.problems(_study(raw))
        assert any("declares no sub-app 'mechanic'" in issue for issue in issues)
        assert any("no [MultiApps] block runs it" in issue for issue in issues)

    def test_a_declared_subapp_nobody_runs_is_refused(self):
        raw = _raw()
        raw["subapps"]["spare"] = copy.deepcopy(raw["subapps"]["mechanics"])
        issues = multiapps.problems(_study(raw))
        assert issues == [
            "sub-app 'spare' is declared but no [MultiApps] block runs it. Set "
            "input_files = spare.i on the MultiApp that should, or remove it."
        ]

    def test_a_path_in_input_files_is_refused(self):
        raw = _raw()
        raw["blocks"]["MultiApps"]["mechanics"]["input_files"] = "sub/mechanics.i"
        assert any("bare file name" in issue for issue in multiapps.problems(_study(raw)))

    def test_input_files_may_be_a_list_or_a_spaced_string(self):
        raw = _raw()
        raw["subapps"]["other"] = copy.deepcopy(raw["subapps"]["mechanics"])
        raw["blocks"]["MultiApps"]["mechanics"]["input_files"] = ["mechanics.i", "other.i"]
        assert multiapps.problems(_study(raw)) == []
        raw["blocks"]["MultiApps"]["mechanics"]["input_files"] = "mechanics.i other.i"
        assert multiapps.problems(_study(raw)) == []

    def test_the_writer_refuses_an_inconsistent_study(self):
        raw = _raw()
        raw["blocks"]["MultiApps"]["mechanics"]["input_files"] = "nothing.i"
        study = _study(raw)
        with pytest.raises(hit_writer.InputGenError, match="do not match its \\[MultiApps\\]"):
            hit_writer.build(study, physics.plugins_for(study.physics))

    def test_a_study_without_multiapps_is_untouched(self):
        raw = {k: v for k, v in _raw().items() if k not in ("subapps", "blocks")}
        assert multiapps.problems(_study(raw)) == []


class TestGeneration:
    def test_each_subapp_gets_its_own_input_beside_case_i(self, tmp_path):
        folder = _write(tmp_path)
        main = workflow.generate(folder)
        assert main.name == "case.i"
        sub = main.with_name("mechanics.i")
        assert sub.is_file()
        text = sub.read_text(encoding="utf-8")
        assert "eigenstrain_names" in text and "ComputeThermalExpansionEigenstrain" in text
        assert "study:      mechanics" in text, "every generated file carries the header"
        assert "input_files = mechanics.i" in main.read_text(encoding="utf-8")

    def test_a_removed_subapp_leaves_no_stale_input(self, tmp_path):
        folder = _write(tmp_path)
        stale = folder / "input" / "old_sub.i"
        stale.parent.mkdir(parents=True)
        stale.write_text("[Mesh]\n[]\n", encoding="utf-8")
        workflow.generate(folder)
        assert not stale.exists()

    def test_run_files_lists_the_subapp_inputs(self, tmp_path):
        folder = _write(tmp_path)
        workflow.generate(folder)
        assert workflow.run_files(folder) == [folder / "input" / "mechanics.i"]

    def test_two_different_meshes_with_one_name_are_refused(self, tmp_path):
        import shutil

        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        raw = _raw()
        folder = _write(tmp_path, raw)
        (folder / "mesh").mkdir()
        (folder / "other").mkdir()
        shutil.copyfile(fixtures / "bar_hex8.med", folder / "mesh" / "bar.med")
        shutil.copyfile(fixtures / "bar_tet4.med", folder / "other" / "bar.med")
        raw["mesh"] = {"type": "file", "file": "mesh/bar.med", "dim": 3}
        raw["subapps"]["mechanics"]["mesh"] = {"type": "file", "file": "other/bar.med", "dim": 3}
        (folder / "study.json").write_text(json.dumps(raw), encoding="utf-8")
        with pytest.raises(workflow.WorkflowError, match="both called 'bar.e'"):
            workflow.prepare_mesh(folder)


class TestStagingIntoTheRunFolder:
    def test_extra_files_are_copied_beside_the_input(self, tmp_path):
        root = tmp_path / "root"
        source = root / "study" / "input"
        source.mkdir(parents=True)
        (source / "case.i").write_text("main", encoding="utf-8")
        (source / "mechanics.i").write_text("sub", encoding="utf-8")

        runner = dr.DockerRunner(studies_root=root)
        run_dir = runner.prepare(
            source / "case.i", root / "study" / "runs" / "ts", extra_files=[source / "mechanics.i"]
        )
        assert (run_dir / "mechanics.i").read_text(encoding="utf-8") == "sub"

    def test_two_files_with_one_name_are_refused(self, tmp_path):
        root = tmp_path / "root"
        (root / "a").mkdir(parents=True)
        (root / "b").mkdir()
        (root / "a" / "case.i").write_text("main", encoding="utf-8")
        (root / "a" / "x.i").write_text("one", encoding="utf-8")
        (root / "b" / "x.i").write_text("two", encoding="utf-8")

        runner = dr.DockerRunner(studies_root=root)
        with pytest.raises(dr.DockerRunnerError, match="both be staged as 'x.i'"):
            runner.prepare(
                root / "a" / "case.i", root / "runs" / "ts",
                extra_files=[root / "a" / "x.i", root / "b" / "x.i"],
            )

    def test_a_missing_extra_file_is_reported(self, tmp_path):
        root = tmp_path / "root"
        (root / "a").mkdir(parents=True)
        (root / "a" / "case.i").write_text("main", encoding="utf-8")
        runner = dr.DockerRunner(studies_root=root)
        with pytest.raises(dr.DockerRunnerError, match="no file at"):
            runner.prepare(root / "a" / "case.i", root / "runs" / "ts",
                           extra_files=[root / "a" / "absent.i"])


class TestOutputsAreToldApart:
    """Measured: a sub-app instance writes `<main>_out_<multiapp><index>.*` (D17)."""

    @staticmethod
    def _run_dir(tmp_path):
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        for name in ("case.i", "mechanics.i", "case_out.e", "case_out_mechanics0.e"):
            (run_dir / name).write_bytes(b"")
        (run_dir / "case_out.csv").write_text("time,T_max\n0,0\n1,500\n", encoding="utf-8")
        (run_dir / "case_out_mechanics0.csv").write_text(
            "time,disp_x_max\n0,0\n1,0.0012\n", encoding="utf-8"
        )
        return run_dir

    def test_the_main_result_is_not_a_subapp_file(self, tmp_path):
        found = exodus.find_outputs(self._run_dir(tmp_path))
        assert found.exodus.name == "case_out.e"
        assert [p.name for p in found.csv_files] == ["case_out.csv"]
        assert found.subapp_exodus["mechanics0"].name == "case_out_mechanics0.e"
        assert found.subapp_csv["mechanics0"].name == "case_out_mechanics0.csv"

    def test_the_report_carries_both(self, tmp_path):
        summary = report.summarise(self._run_dir(tmp_path))
        assert summary.postprocessors["T_max"] == 500.0
        assert summary.subapp_postprocessors == {"mechanics0": {"time": 1.0, "disp_x_max": 0.0012}}
        text = report.format_report(summary)
        assert "sub-app mechanics0 postprocessors" in text
        assert "case_out_mechanics0.e  (sub-app mechanics0)" in text

    def test_a_run_without_subapps_reports_none(self, tmp_path):
        run_dir = tmp_path / "plain"
        run_dir.mkdir()
        (run_dir / "case_out.e").write_bytes(b"")
        found = exodus.find_outputs(run_dir)
        assert found.subapp_exodus == {} and found.subapp_csv == {}
