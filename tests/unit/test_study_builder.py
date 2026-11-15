"""The dock's form logic, tested without SALOME and without Qt.

This is the point of `salome_plugin/study_builder.py` existing as its own module: section 6
makes Phase 3's exit criterion a *GUI* run, which no test can assert on, so everything the
GUI decides is pushed down here where it can be.
"""

from __future__ import annotations

import json

import pytest

from moosebridge.core.study import Study
from moosebridge.salome_plugin import study_builder
from moosebridge.salome_plugin.study_builder import (
    BCForm,
    FormState,
    MaterialForm,
    StudyBuildError,
)


def plate_form() -> FormState:
    """The form state that reproduces example 01's physics on an SMESH mesh.

    Example 04's study.json is the reference: same physics, same material, same BC values,
    the mesh coming from SMESH with real group names. If the dock produces this, the GUI
    path and the CLI path agree.
    """
    return FormState(
        name="05_plate_from_dock",
        dim=2,
        mesh_file="mesh/plate.med",
        variable="T",
        initial_condition=300.0,
        material=MaterialForm(
            name="steel",
            block="plate",
            thermal_conductivity=45.0,
            specific_heat=460.0,
            density=7850.0,
        ),
        bcs=[
            BCForm(name="hot", boundary="clamped", value=500.0),
            BCForm(name="cold", boundary="loaded", value=300.0),
        ],
    )


class TestBuildStudy:
    def test_it_builds_a_loadable_study(self, tmp_path):
        path = study_builder.write_study(plate_form(), tmp_path)
        assert path.name == "study.json"

        # The real assertion: it survives the schema and the loader the CLI uses.
        study = Study.load(tmp_path)
        assert study.name == "05_plate_from_dock"
        assert study.mesh_type == "file"
        assert study.dim == 2

    def test_units_are_explicit_on_every_material_property(self):
        study = study_builder.build_study(plate_form())
        material = study.materials[0]
        for prop, units in (
            ("thermal_conductivity", "W/(m*K)"),
            ("specific_heat", "J/(kg*K)"),
            ("density", "kg/m^3"),
        ):
            assert material[prop]["units"] == units, "section 7 wants units in study.json"

    def test_bc_boundaries_are_carried_through_unchanged(self):
        """Section 2.4: the user's group name is the contract, not something we rename."""
        study = study_builder.build_study(plate_form())
        assert [bc["boundary"] for bc in study.bcs] == ["clamped", "loaded"]
        assert study.boundaries() == ["clamped", "loaded"]

    def test_the_material_block_is_the_smesh_group_name(self):
        study = study_builder.build_study(plate_form())
        assert study.materials[0]["block"] == "plate"

    def test_postprocessors_follow_the_variable_name(self):
        form = plate_form()
        form.variable = "temp"
        study = study_builder.build_study(form)
        assert {pp["name"] for pp in study.postprocessors} == {"temp_max", "temp_min"}
        assert all(pp["variable"] == "temp" for pp in study.postprocessors)

    def test_postprocessors_can_be_turned_off(self):
        form = plate_form()
        form.postprocessors = False
        assert study_builder.build_study(form).postprocessors == []

    def test_the_executioner_is_steady(self):
        """heat_transfer refuses anything else, so the dock must not offer anything else."""
        assert study_builder.build_study(plate_form()).executioner["type"] == "Steady"

    def test_a_study_without_a_mesh_is_refused_with_a_reason(self):
        form = plate_form()
        form.mesh_file = None
        with pytest.raises(StudyBuildError, match="no mesh has been exported"):
            study_builder.build_study(form)

    def test_an_unnamed_study_is_refused(self):
        form = plate_form()
        form.name = "   "
        with pytest.raises(StudyBuildError, match="needs a name"):
            study_builder.build_study(form)


class TestTheRecordedExample:
    """Example 05 is the dock's own output, recorded. This is what pins it.

    The widgets cannot be asserted on in CI, so the study the builder produces is the only
    place the GUI's product is held to a contract. A changed default that silently alters
    every GUI-made study fails here instead of on someone's next solve.
    """

    def test_the_builder_still_produces_the_recorded_study(self, examples_dir):
        recorded = json.loads(
            (examples_dir / "05_plate_from_dock" / "study.json").read_text(encoding="utf-8")
        )
        assert study_builder.build_study(plate_form()).to_dict() == recorded

    def test_the_recorded_study_is_the_physics_of_example_01(self, examples_dir):
        """Same problem, three routes to it — the mesh and setup path change, not the physics."""
        dock = Study.load(examples_dir / "05_plate_from_dock")
        smesh = Study.load(examples_dir / "04_plate_from_smesh")

        assert dock.physics[0]["type"] == smesh.physics[0]["type"] == "heat_transfer"
        assert dock.executioner["type"] == smesh.executioner["type"] == "Steady"
        assert {bc["value"] for bc in dock.bcs} == {500.0, 300.0}
        assert {bc["value"] for bc in smesh.bcs} == {500.0, 300.0}
        assert [bc["boundary"] for bc in dock.bcs] == [bc["boundary"] for bc in smesh.bcs]


class TestProblems:
    def test_a_well_posed_study_has_no_problems(self, smesh_study):
        """Against the real example-04 mesh, with its groups converted."""
        assert study_builder.problems(smesh_study) == []

    def test_a_bc_on_a_missing_boundary_is_reported(self, smesh_study_dir):
        raw = json.loads((smesh_study_dir / "study.json").read_text(encoding="utf-8"))
        raw["bcs"][0]["boundary"] = "not_a_group"
        (smesh_study_dir / "study.json").write_text(json.dumps(raw), encoding="utf-8")

        from moosebridge.core.mesh.convert import ensure_exodus

        study = Study.load(smesh_study_dir)
        ensure_exodus(study.mesh_file(), study.mesh_exodus())

        problems = study_builder.problems(Study.load(smesh_study_dir))
        assert any("not_a_group" in problem for problem in problems)

    def test_bad_group_names_are_reported_alongside_physics_problems(self, smesh_study):
        """Both validation sources run; a user fixes everything in one pass."""
        problems = study_builder.problems(smesh_study, group_names=["hot face", "ok_name"])
        assert any("usable MOOSE name" in problem for problem in problems), (
            "a group name with a space cannot be written into the input unquoted"
        )


class TestStudiesRootTarget:
    def test_it_lands_under_the_studies_root(self, tmp_path):
        target = study_builder.studies_root_target("plate", tmp_path)
        assert target == tmp_path / "plate"

    def test_a_name_with_a_space_is_refused_before_the_container_sees_it(self, tmp_path):
        """docs/container-contract.md section 3: the command is one string parsed by bash."""
        from moosebridge.core.platform import PlatformError

        with pytest.raises(PlatformError, match="space"):
            study_builder.studies_root_target("my plate", tmp_path)

    def test_a_path_separator_is_refused(self, tmp_path):
        with pytest.raises(StudyBuildError, match="path separator"):
            study_builder.studies_root_target("a/b", tmp_path)

    def test_an_empty_name_is_refused(self, tmp_path):
        with pytest.raises(StudyBuildError, match="needs a name"):
            study_builder.studies_root_target("  ", tmp_path)

    @pytest.mark.parametrize("name", [".", ".hidden", "a(1)", "plate!"])
    def test_a_name_the_schema_would_refuse_is_refused_here_first(self, tmp_path, name):
        """`.` resolved to the studies root itself; `a(1)` failed only at Run, after the
        mesh had already been exported into a folder of that name."""
        with pytest.raises(StudyBuildError, match="not usable as a folder name"):
            study_builder.studies_root_target(name, tmp_path)


class TestTheBuilderAppliesTheSchema:
    """The dock must not be able to save a study.json that `Study.load` refuses."""

    def test_a_bc_name_with_a_space_is_refused_before_anything_is_written(self):
        form = plate_form()
        form.bcs[0].name = "hot face"
        with pytest.raises(StudyBuildError, match="bcs/0/name"):
            study_builder.build_study(form)

    def test_a_variable_name_with_a_space_is_refused(self):
        form = plate_form()
        form.variable = "my T"
        with pytest.raises(StudyBuildError):
            study_builder.build_study(form)


class TestMeshPaths:
    def test_the_mesh_lives_inside_the_study(self, tmp_path):
        """Section 2.6: one study = one folder, so it does not reach outside for its mesh."""
        target = study_builder.mesh_target(tmp_path / "plate", "plate")
        assert target == tmp_path / "plate" / "mesh" / "plate.med"

    def test_the_study_json_path_is_relative_and_posix(self, tmp_path):
        study_dir = tmp_path / "plate"
        mesh = study_dir / "mesh" / "plate.med"
        mesh.parent.mkdir(parents=True)
        mesh.touch()
        assert study_builder.mesh_relative(mesh, study_dir) == "mesh/plate.med"


class TestNoSalomeImports:
    def test_study_builder_imports_without_salome(self):
        """Section 2.1's boundary, checked from the plugin side.

        `study_builder` lives under `salome_plugin/`, which *may* import SALOME — but this
        module deliberately does not, because it holds the logic that has to be testable
        without a GUI. A later convenience import would fail here.
        """
        import sys

        forbidden = {"salome", "GEOM", "SMESH", "SalomePyQt", "qtsalome"}
        assert not forbidden & set(sys.modules)

    def test_the_controller_imports_without_salome_or_qt(self):
        import sys

        from moosebridge.salome_plugin import controller  # noqa: F401

        forbidden = {"salome", "GEOM", "SMESH", "SalomePyQt", "qtsalome", "PyQt5"}
        assert not forbidden & set(sys.modules)

    def test_registering_outside_salome_reports_rather_than_raises(self):
        """Importing the package must be safe on a bare interpreter."""
        import moosebridge.salome_plugin as plugin

        assert plugin.register() is False

    def test_registering_in_a_gui_less_salome_session_reports_rather_than_raises(self):
        """The second, non-obvious case — found by running inside `./salome shell`.

        There, `salome_pluginsmanager` imports fine but its `current_plugins_manager` is
        None, because only the desktop builds that singleton. `AddFunction` then raises
        AttributeError. Catching only ImportError let that through, and it would have taken
        the whole Plugins menu down with it.
        """
        import sys
        import types

        import moosebridge.salome_plugin as plugin

        stub = types.ModuleType("salome_pluginsmanager")

        def add_function(*args, **kwargs):
            raise AttributeError("'NoneType' object has no attribute 'AddFunction'")

        stub.AddFunction = add_function
        sys.modules["salome_pluginsmanager"] = stub
        try:
            assert plugin.register() is False
        finally:
            del sys.modules["salome_pluginsmanager"]
