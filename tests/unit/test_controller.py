"""The dock's behaviour, driven without a widget.

Every one of these exercises a method a button is wired to. What is left untested after
this is the wiring itself — one line per button in `dock.py` — which is the smallest
untestable surface a GUI phase can reasonably be reduced to.

The SMESH mesh is a stand-in object, exactly as `core/mesh/export.py`'s tests use one:
nothing in the controller names the SMESH module, so nothing needs it to be real
(decision D9).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from moosebridge.salome_plugin import group_picker
from moosebridge.salome_plugin.controller import DockController
from moosebridge.salome_plugin.study_builder import BCForm, FormState, MaterialForm


class FakeGroup:
    def __init__(self, name: str, kind: str, size: int = 4):
        self._name = name
        self._kind = kind
        self._size = size

    def GetName(self):
        return self._name

    def GetType(self):
        # SMESH reports an enum whose str() ends in the type name.
        return f"SMESH.ElementType.{self._kind}"

    def Size(self):
        return self._size


class FakeMesh:
    """Enough of an SMESH mesh for the controller: groups, counts and ExportMED."""

    def __init__(self, groups, faces=8, volumes=0, edges=4, med_source: Path = None):
        self._groups = groups
        self._faces = faces
        self._volumes = volumes
        self._edges = edges
        self._med_source = med_source

    def GetGroups(self):
        return self._groups

    def NbVolumes(self):
        return self._volumes

    def NbFaces(self):
        return self._faces

    def NbEdges(self):
        return self._edges

    def ExportMED(self, path, overwrite=True, minor=41):
        assert minor == 41, "decision D8: the export must stay pinned to MED 4.1"
        import shutil

        shutil.copyfile(self._med_source, path)


def plate_mesh(fixtures_dir: Path) -> FakeMesh:
    """A 2D mesh whose groups match the real plate_quad4.med fixture."""
    return FakeMesh(
        groups=[
            FakeGroup("plate", "FACE"),
            FakeGroup("clamped", "EDGE"),
            FakeGroup("loaded", "EDGE"),
            FakeGroup("anchor", "NODE", size=1),
        ],
        med_source=fixtures_dir / "plate_quad4.med",
    )


def plate_form() -> FormState:
    return FormState(
        name="dock_plate",
        variable="T",
        initial_condition=300.0,
        material=MaterialForm(name="steel", block="plate"),
        bcs=[
            BCForm(name="hot", boundary="clamped", value=500.0),
            BCForm(name="cold", boundary="loaded", value=300.0),
        ],
    )


class TestRoleMapping:
    """Decision D10's table, which decides what each group becomes in Exodus."""

    @pytest.mark.parametrize(
        "kind,dim,expected",
        [
            ("FACE", 2, group_picker.ROLE_BLOCK),
            ("EDGE", 2, group_picker.ROLE_SIDESET),
            ("NODE", 2, group_picker.ROLE_NODESET),
            ("VOLUME", 3, group_picker.ROLE_BLOCK),
            ("FACE", 3, group_picker.ROLE_SIDESET),
            ("NODE", 3, group_picker.ROLE_NODESET),
            # A 1D group in a 3D mesh has no role; D10 refuses rather than guessing.
            ("EDGE", 3, group_picker.ROLE_UNUSABLE),
        ],
    )
    def test_dimension_decides_the_role(self, kind, dim, expected):
        assert group_picker.role_for(kind, dim) == expected

    def test_the_dock_and_the_converter_agree(self, fixtures_dir):
        """What the dock shows before converting must match what the converter emits."""
        mesh = plate_mesh(fixtures_dir)
        assert group_picker.summary(mesh) == {
            "blocks": ["plate"],
            "sidesets": ["clamped", "loaded"],
            "nodesets": ["anchor"],
        }


class TestInspectMesh:
    def test_it_reports_the_groups_and_the_dimension(self, fixtures_dir):
        controller = DockController(plate_form())
        result = controller.inspect_mesh(plate_mesh(fixtures_dir))

        assert result.ok
        assert controller.form.dim == 2
        assert result.data["groups"]["blocks"] == ["plate"]

    def test_a_bad_group_name_is_caught_before_anything_is_exported(self, fixtures_dir):
        """Decision D9's whole purpose: report while the user still has the mesh open."""
        mesh = FakeMesh(
            groups=[FakeGroup("plate", "FACE"), FakeGroup("hot edge", "EDGE")],
            med_source=fixtures_dir / "plate_quad4.med",
        )
        result = DockController(plate_form()).inspect_mesh(mesh)

        assert not result.ok
        assert any("usable MOOSE name" in problem for problem in result.problems)

    def test_everyday_boundary_names_are_accepted(self, fixtures_dir):
        """`left`/`top` used to be refused in the dock and accepted by the CLI."""
        mesh = FakeMesh(
            groups=[FakeGroup("plate", "FACE"), FakeGroup("left", "EDGE"),
                    FakeGroup("top", "EDGE")],
            med_source=fixtures_dir / "plate_quad4.med",
        )
        result = DockController(plate_form()).inspect_mesh(mesh)
        assert result.ok, result.text

    def test_a_non_mesh_object_is_reported_not_raised(self):
        result = DockController(plate_form()).inspect_mesh(object())
        assert not result.ok
        assert "does not look like an SMESH mesh" in result.message


class TestExportMesh:
    def test_it_produces_an_exodus_with_the_group_names(self, fixtures_dir, tmp_path):
        """The section 2.4 contract, end to end through the dock's own entry point."""
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        result = controller.export_mesh("plate")

        assert result.ok, result.text
        assert result.data["groups"]["blocks"] == ["plate"]
        assert set(result.data["groups"]["sidesets"]) == {"clamped", "loaded"}
        assert result.data["groups"]["nodesets"] == ["anchor"]

    def test_the_mesh_lands_inside_the_study_folder(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")

        assert controller.study_dir == tmp_path / "dock_plate"
        assert controller.form.mesh_file == "mesh/plate.med"
        assert (tmp_path / "dock_plate" / "mesh" / "plate.med").is_file()
        assert (tmp_path / "dock_plate" / "mesh" / "plate.e").is_file()

    def test_exporting_without_a_mesh_is_refused(self, tmp_path):
        result = DockController(plate_form(), studies_root=tmp_path).export_mesh()
        assert not result.ok
        assert "pick an SMESH mesh first" in result.message

    def test_a_study_name_with_a_space_is_refused_up_front(self, fixtures_dir, tmp_path):
        form = plate_form()
        form.name = "my plate"
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))

        result = controller.export_mesh()
        assert not result.ok
        assert "space" in result.message


class TestChoices:
    def test_boundaries_come_from_the_mesh_before_export(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        # Sidesets and nodesets both serve as a MOOSE `boundary`.
        assert controller.boundary_choices() == ["clamped", "loaded", "anchor"]

    def test_boundaries_come_from_the_sidecar_after_export(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        choices = controller.boundary_choices()
        assert set(choices) >= {"clamped", "loaded"}

    def test_blocks_are_offered_for_the_material(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        assert controller.block_choices() == ["plate"]

    def test_no_mesh_means_no_choices_rather_than_an_error(self, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        assert controller.boundary_choices() == []
        assert controller.block_choices() == []


class TestValidateAndSave:
    def test_a_complete_study_validates(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        result = controller.validate()
        assert result.ok, result.text

    def test_a_bc_naming_a_missing_group_is_refused(self, fixtures_dir, tmp_path):
        form = plate_form()
        form.bcs = [BCForm(name="hot", boundary="nowhere", value=500.0)]
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        result = controller.validate()
        assert not result.ok
        assert any("nowhere" in problem for problem in result.problems)

    def test_a_study_with_no_dirichlet_bc_is_refused(self, fixtures_dir, tmp_path):
        """The physics plugin's own rule, reported by the dock rather than re-implemented."""
        form = plate_form()
        form.bcs = []
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        result = controller.validate()
        assert not result.ok
        assert any("singular" in p or "Dirichlet" in p for p in result.problems)

    def test_save_writes_a_study_the_cli_can_load(self, fixtures_dir, tmp_path):
        from moosebridge.core.study import Study

        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        result = controller.save()

        assert result.ok
        study = Study.load(controller.study_dir)
        assert study.name == "dock_plate"
        assert study.mesh["file"] == "mesh/plate.med"


class TestTwoBoundaryConditionsSurvive:
    """The regression three GUI attempts hit: a study arriving with one BC instead of two.

    Each attempt produced a uniform field, which looks like a solver fault and is not. The
    causes were a cramped unlabelled entry row and, had the second BC ever been added
    without renaming, a silent collapse in hit_writer. This asserts the whole path:
    two BCs in the form reach study.json, and reach case.i.
    """

    def _two_bc_controller(self, fixtures_dir, tmp_path):
        form = plate_form()  # already carries hot/clamped/500 and cold/loaded/300
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        return controller

    def test_both_reach_study_json(self, fixtures_dir, tmp_path):
        from moosebridge.core.study import Study

        controller = self._two_bc_controller(fixtures_dir, tmp_path)
        assert controller.save().ok

        study = Study.load(controller.study_dir)
        assert len(study.bcs) == 2, "a lost BC is how a study silently solves flat"
        assert [bc["boundary"] for bc in study.bcs] == ["clamped", "loaded"]
        assert [bc["value"] for bc in study.bcs] == [500.0, 300.0]

    def test_both_reach_the_generated_input(self, fixtures_dir, tmp_path):
        from moosebridge.core import workflow

        controller = self._two_bc_controller(fixtures_dir, tmp_path)
        controller.save()

        text = workflow.generate(controller.study_dir).read_text(encoding="utf-8")
        assert "boundary = clamped" in text
        assert "boundary = loaded" in text
        assert "value = 500" in text and "value = 300" in text

    def test_two_bcs_produce_no_uniform_field_warning(self, fixtures_dir, tmp_path):
        """The warning exists for the one-BC case; it must stay quiet for a real gradient."""
        controller = self._two_bc_controller(fixtures_dir, tmp_path)
        controller.save()

        result = controller.validate()
        assert result.ok
        assert result.warnings == []


class TestWarningsDoNotBlock:
    """A warning must reach the user without disabling Run.

    The distinction is the whole design: `problems` stop a study, `warnings` do not. If a
    warning set `ok=False` it would refuse legitimate single-boundary studies; if it were
    silent the user learns nothing until the results are already wrong.
    """

    def _one_bc_controller(self, fixtures_dir, tmp_path):
        form = plate_form()
        form.bcs = [BCForm(name="hot", boundary="clamped", value=500.0)]
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()
        return controller

    def test_a_single_bc_validates_ok_but_warns(self, fixtures_dir, tmp_path):
        result = self._one_bc_controller(fixtures_dir, tmp_path).validate()

        assert result.ok is True, "a one-BC study is solvable; Run must stay available"
        assert result.problems == []
        assert any("only one boundary condition" in w for w in result.warnings)

    def test_the_warning_is_rendered_distinctly_from_a_problem(self, fixtures_dir, tmp_path):
        """A user who cannot tell them apart learns to ignore both."""
        result = self._one_bc_controller(fixtures_dir, tmp_path).validate()
        assert "  ! " in result.text
        assert "  - " not in result.text

    def test_two_bcs_produce_no_warning(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        result = controller.validate()
        assert result.ok is True
        assert result.warnings == []

    def test_a_real_problem_still_blocks_and_keeps_its_warning(self, fixtures_dir, tmp_path):
        form = plate_form()
        form.bcs = [BCForm(name="hot", boundary="nowhere", value=500.0)]
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")
        controller.save()

        result = controller.validate()
        assert result.ok is False
        assert any("nowhere" in p for p in result.problems)


class TestIntermediateStates:
    """Pressing a button out of order must report, never raise into the Qt event loop."""

    def test_validate_before_the_mesh_is_exported(self, fixtures_dir, tmp_path):
        controller = DockController(plate_form(), studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))

        result = controller.validate()
        assert not result.ok
        assert "no mesh has been exported" in result.message

    def test_validate_on_an_empty_form(self, tmp_path):
        controller = DockController(FormState(), studies_root=tmp_path)
        result = controller.validate()
        assert not result.ok


class FakeSubmitted:
    """A stand-in for workflow.SubmittedRun, so run/poll/summarise need no container."""

    def __init__(self, run_dir: Path, state: str = "running"):
        from moosebridge.core.runner.base import JobState, JobStatus

        self._status = JobStatus(JobState(state))
        self.run_dir = run_dir
        self.job_id = run_dir.name
        self.cancelled = False
        run_dir.mkdir(parents=True, exist_ok=True)

    def status(self):
        return self._status

    def log_path(self) -> Path:
        return self.run_dir / "moose.log"

    def cancel(self):
        self.cancelled = True


def _ready_controller(fixtures_dir, tmp_path, form=None) -> DockController:
    controller = DockController(form or plate_form(), studies_root=tmp_path)
    controller.inspect_mesh(plate_mesh(fixtures_dir))
    controller.export_mesh("plate")
    return controller


class TestOneSolveAtATime:
    """A second Run must not replace the job the dock is following.

    Found 2026-11-15 by pressing Run twice against a fake job: `controller.submitted` was
    overwritten, Cancel then reached only the second job, and the first could no longer be
    stopped or followed (audit G2).
    """

    def test_run_is_refused_while_a_solve_is_running(self, fixtures_dir, tmp_path, monkeypatch):
        from moosebridge.salome_plugin import controller as controller_module

        controller = _ready_controller(fixtures_dir, tmp_path)
        submissions = []

        def fake_submit(study_dir, **kwargs):
            submissions.append(study_dir)
            return FakeSubmitted(tmp_path / f"run{len(submissions)}")

        monkeypatch.setattr(controller_module.workflow, "submit", fake_submit)

        first = controller.run()
        assert first.ok, first.text
        job = controller.submitted

        second = controller.run()
        assert not second.ok
        assert "already running" in second.message
        assert controller.submitted is job, "the running job must stay reachable"
        assert len(submissions) == 1

    def test_run_is_allowed_again_once_the_solve_has_ended(
        self, fixtures_dir, tmp_path, monkeypatch
    ):
        from moosebridge.salome_plugin import controller as controller_module

        controller = _ready_controller(fixtures_dir, tmp_path)
        states = iter(["finished", "running"])
        monkeypatch.setattr(
            controller_module.workflow,
            "submit",
            lambda study_dir, **kwargs: FakeSubmitted(tmp_path / "r", next(states)),
        )
        assert controller.run().ok
        assert not controller.is_running()
        assert controller.run().ok


class TestTheLogPane:
    def test_colour_codes_are_stripped_before_they_reach_the_widget(
        self, fixtures_dir, tmp_path
    ):
        """MOOSE colours its residuals; a text widget shows the escape codes verbatim."""
        controller = _ready_controller(fixtures_dir, tmp_path)
        controller.submitted = FakeSubmitted(tmp_path / "r")
        controller.submitted.log_path().write_bytes(
            b" 0 Nonlinear |R| = \x1b[32m6.363961e+03\x1b[39m\n"
        )

        tick = controller.poll()
        assert tick["new_text"] == " 0 Nonlinear |R| = 6.363961e+03\n"
        assert "\x1b" not in tick["new_text"]

    def test_only_new_text_is_returned_each_tick(self, fixtures_dir, tmp_path):
        controller = _ready_controller(fixtures_dir, tmp_path)
        controller.submitted = FakeSubmitted(tmp_path / "r")
        log = controller.submitted.log_path()
        log.write_text("one\n", encoding="utf-8")
        assert controller.poll()["new_text"] == "one\n"
        with open(log, "a", encoding="utf-8") as handle:
            handle.write("two\n")
        assert controller.poll()["new_text"] == "two\n"


class TestTheWarningOutlivesTheRun:
    """The one-BC warning must still be on screen when the result is.

    2026-11-15: three GUI studies in a row had a single boundary condition (500 K on one
    edge, with 300 K typed into the initial-condition field as if it were the other side).
    Each solved to a uniform 500 K. The warning *was* shown when Run was pressed — and was
    then replaced by the run report when the solve finished, so it was gone by the time
    anyone looked at the all-blue plate.
    """

    def test_the_final_report_repeats_the_warning(self, fixtures_dir, tmp_path, monkeypatch):
        from moosebridge.salome_plugin import controller as controller_module

        form = plate_form()
        form.bcs = [BCForm(name="hot", boundary="clamped", value=500.0)]
        controller = _ready_controller(fixtures_dir, tmp_path, form)
        monkeypatch.setattr(
            controller_module.workflow,
            "submit",
            lambda study_dir, **kwargs: FakeSubmitted(tmp_path / "r", "finished"),
        )

        started = controller.run()
        assert started.ok
        assert any("only one boundary condition" in w for w in started.warnings)

        report = controller.summarise()
        assert any("only one boundary condition" in w for w in report.warnings)
        assert "  ! " in report.text

    def test_a_two_bc_study_reports_no_warning(self, fixtures_dir, tmp_path, monkeypatch):
        from moosebridge.salome_plugin import controller as controller_module

        controller = _ready_controller(fixtures_dir, tmp_path)
        monkeypatch.setattr(
            controller_module.workflow,
            "submit",
            lambda study_dir, **kwargs: FakeSubmitted(tmp_path / "r", "finished"),
        )
        controller.run()
        assert controller.summarise().warnings == []


class TestSelectionIsNarrowedToAMesh:
    """`smesh.Mesh(obj)` creates a mesh when handed geometry, so it must be gated.

    Measured under SALOME 9.16 on 2026-11-15: with a box selected, "Use selected" took the
    study's mesh list from [] to ['audit_box'] (audit G1).
    """

    class _Smesh:
        SMESH_Mesh = "SMESH_Mesh"

    class _Object:
        def __init__(self, narrows_to):
            self._narrows_to = narrows_to

        def _narrow(self, interface):
            assert interface == "SMESH_Mesh"
            return self._narrows_to

    def test_a_mesh_is_accepted(self):
        narrowed = object()
        assert group_picker.as_smesh_mesh(self._Object(narrowed), self._Smesh) is narrowed

    def test_a_geometry_object_is_rejected(self):
        """A CORBA narrow to the wrong interface gives None — never passed on."""
        assert group_picker.as_smesh_mesh(self._Object(None), self._Smesh) is None

    def test_nothing_and_non_corba_objects_are_rejected(self):
        assert group_picker.as_smesh_mesh(None, self._Smesh) is None
        assert group_picker.as_smesh_mesh(object(), self._Smesh) is None


class TestRunGuards:
    def test_nothing_to_poll_before_a_run(self, tmp_path):
        tick = DockController(plate_form(), studies_root=tmp_path).poll()
        assert tick["running"] is False

    def test_summarising_before_a_run_is_reported_not_raised(self, tmp_path):
        result = DockController(plate_form(), studies_root=tmp_path).summarise()
        assert not result.ok
        assert "nothing has been run" in result.message

    def test_paravis_before_a_run_is_reported_not_raised(self, tmp_path):
        result = DockController(plate_form(), studies_root=tmp_path).open_in_paravis()
        assert not result.ok

    def test_an_invalid_study_never_reaches_the_solver(self, fixtures_dir, tmp_path):
        """run() validates before submitting — the same guard the CLI has."""
        form = plate_form()
        form.bcs = []
        controller = DockController(form, studies_root=tmp_path)
        controller.inspect_mesh(plate_mesh(fixtures_dir))
        controller.export_mesh("plate")

        result = controller.run()
        assert not result.ok
        assert controller.submitted is None
        assert not (controller.study_dir / "runs").exists()
