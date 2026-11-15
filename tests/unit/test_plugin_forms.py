"""Plugins describe their own forms, and the dock's logic is built from that (D15).

CLAUDE.md section 6 sets Phase 5's exit criterion as *"new physics addable without UI
code"*. `TestANewPhysicsNeedsNoUiCode` is that criterion as a test: a plugin that exists
only inside the test reaches the dock's selector, gets a form, and produces a study that
generates a valid input — while nothing under `salome_plugin/` knows it exists.

No SALOME and no Qt anywhere here; that is the point of decision D12.
"""

from __future__ import annotations

import gc
from typing import Any, Dict, List, Sequence

import pytest

from moosebridge.core import physics
from moosebridge.core.inputgen import hit_writer
from moosebridge.core.physics.base import FormField, PhysicsPlugin
from moosebridge.salome_plugin import study_builder
from moosebridge.salome_plugin.controller import DockController
from moosebridge.salome_plugin.study_builder import BCForm, FormState, MaterialForm, StudyBuildError


def form_for(physics_type: str, **values) -> FormState:
    return FormState(
        name="guided",
        dim=3,
        mesh_file="mesh/bar.med",
        physics_type=physics_type,
        material=MaterialForm(name="steel"),
        values=values,
    )


class TestFormDescriptions:
    @pytest.mark.parametrize("cls", physics.iter_plugin_classes())
    def test_every_shipped_plugin_describes_a_form(self, cls):
        fields = cls.form()
        assert fields, f"{cls.name} offers the dock nothing to render"
        assert len({f.key for f in fields}) == len(fields), "field keys must be unique"
        for entry in fields:
            assert entry.target in ("physics", "material")
            assert entry.kind in ("real", "int", "text", "choice")
            entry.cast(entry.default)  # a default the field itself would refuse is a bug
            if entry.target == "material":
                assert entry.units, f"{entry.key}: units must be explicit (section 7)"

    @pytest.mark.parametrize("cls", physics.iter_plugin_classes())
    def test_every_shipped_plugin_has_a_label(self, cls):
        assert cls.label

    def test_the_coupled_form_is_built_from_its_halves(self):
        """A field added to either physics must show up in the coupled one unasked."""
        from moosebridge.core.physics.heat_transfer import HeatTransfer
        from moosebridge.core.physics.solid_mechanics import SolidMechanics
        from moosebridge.core.physics.thermo_mechanical import ThermoMechanical

        coupled = {f.key for f in ThermoMechanical.form()}
        assert {f.key for f in HeatTransfer.form()} <= coupled
        assert {f.key for f in SolidMechanics.form()} <= coupled
        assert {"stress_free_temperature", "thermal_expansion_coefficient"} <= coupled

    def test_cast_reports_the_field_by_its_label(self):
        entry = FormField("youngs_modulus", "Young's modulus", "real", 1.0, "Pa", "material")
        assert entry.cast("2.1e11") == 2.1e11
        with pytest.raises(ValueError, match="'Young's modulus' must be a number"):
            entry.cast("stiff")

    def test_a_choice_outside_its_options_is_refused(self):
        entry = FormField("strain", "Strain", "choice", "SMALL", choices=("SMALL", "FINITE"))
        with pytest.raises(ValueError, match="one of SMALL, FINITE"):
            entry.cast("HUGE")


class TestTheSelector:
    def test_it_lists_every_plugin_with_its_label(self):
        choices = dict(study_builder.physics_choices())
        assert set(choices) >= {"heat_transfer", "solid_mechanics", "thermo_mechanical"}
        assert choices["heat_transfer"] == "Heat conduction (steady)"

    def test_the_controller_passes_them_through(self):
        controller = DockController()
        assert controller.physics_choices() == study_builder.physics_choices()
        assert [f.key for f in controller.form_fields("solid_mechanics")] == [
            "strain", "youngs_modulus", "poissons_ratio",
        ]
        assert controller.form_fields("no_such_physics") == []


class TestBuildingFromAForm:
    def test_solid_mechanics_from_the_dock(self):
        """Structural analysis was CLI-only until the forms came from the plugins."""
        form = form_for("solid_mechanics", youngs_modulus="2.1e11", strain="FINITE")
        form.bcs = [
            BCForm("fix_x", "clamped", 0.0, "disp_x", "m"),
            BCForm("fix_y", "clamped", 0.0, "disp_y", "m"),
            BCForm("fix_z", "clamped", 0.0, "disp_z", "m"),
            BCForm("load", "loaded", -1e6, "disp_y", "Pa", "neumann"),
        ]
        study = study_builder.build_study(form)

        assert study.physics[0] == {
            "type": "solid_mechanics", "material": "steel", "strain": "FINITE",
            "boundaries": ["clamped", "loaded"],
        }
        assert study.materials[0]["youngs_modulus"] == {"value": 2.1e11, "units": "Pa"}
        assert study.materials[0]["poissons_ratio"] == {"value": 0.3, "units": "-"}
        assert {pp["name"] for pp in study.postprocessors} >= {"disp_y_min", "vonmises_max"}
        assert [bc["type"] for bc in study.bcs] == ["dirichlet"] * 3 + ["neumann"]

    def test_thermo_mechanical_from_the_dock(self):
        form = form_for("thermo_mechanical", stress_free_temperature="293.15")
        study = study_builder.build_study(form)
        entry = study.physics[0]
        assert entry["stress_free_temperature"] == 293.15
        assert entry["variable"] == "T" and entry["strain"] == "SMALL"
        assert study.materials[0]["thermal_expansion_coefficient"] == {
            "value": 1.2e-05, "units": "1/K",
        }

    def test_a_non_numeric_entry_is_reported_by_field_name(self):
        form = form_for("solid_mechanics", youngs_modulus="stiff")
        with pytest.raises(StudyBuildError, match="Young's modulus"):
            study_builder.build_study(form)

    def test_bc_variables_follow_the_physics_and_the_dimension(self):
        assert study_builder.bc_variables(form_for("heat_transfer")) == ["T"]
        assert study_builder.bc_variables(form_for("solid_mechanics")) == [
            "disp_x", "disp_y", "disp_z",
        ]
        flat = form_for("thermo_mechanical")
        flat.dim = 2
        assert study_builder.bc_variables(flat) == ["T", "disp_x", "disp_y"]

    def test_a_renamed_temperature_variable_is_what_bcs_are_offered(self):
        assert study_builder.bc_variables(form_for("heat_transfer", variable="temp")) == ["temp"]

    def test_bc_units_come_from_the_physics(self):
        form = form_for("thermo_mechanical")
        assert study_builder.bc_units(form, "T", "dirichlet") == "K"
        assert study_builder.bc_units(form, "disp_x", "dirichlet") == "m"
        assert study_builder.bc_units(form, "disp_x", "neumann") == "Pa"

    def test_the_result_is_coloured_by_the_physics_first_variable(self):
        assert study_builder.primary_variable(form_for("heat_transfer")) == "T"
        assert study_builder.primary_variable(form_for("solid_mechanics")) == "disp_x"

    def test_form_state_written_before_plugin_forms_still_means_the_same(self):
        """`values` is new; the named attributes are still honoured when it is empty —
        which is what keeps example 05's recorded study byte-identical."""
        form = FormState(
            name="old", mesh_file="mesh/p.med", variable="temp", initial_condition=350.0,
            material=MaterialForm(name="cu", thermal_conductivity=400.0),
        )
        study = study_builder.build_study(form)
        assert study.physics[0]["variable"] == "temp"
        assert study.physics[0]["initial_condition"] == 350.0
        assert study.materials[0]["thermal_conductivity"]["value"] == 400.0

    def test_an_unknown_physics_is_a_build_error_not_a_crash(self):
        with pytest.raises(StudyBuildError, match="no physics plugin named"):
            study_builder.build_study(form_for("warp_drive"))


@pytest.fixture
def scalar_diffusion():
    """A physics that exists only for the duration of one test.

    Subclassing PhysicsPlugin is all it takes to be discovered, so the class is dropped and
    collected afterwards — otherwise it would stay in every later test's plugin list.
    """

    class ScalarDiffusion(PhysicsPlugin):
        name = "scalar_diffusion"
        label = "Scalar diffusion (test only)"

        @classmethod
        def form(cls) -> List[FormField]:
            return [
                FormField("variable", "Concentration variable", "text", "c"),
                FormField("diffusivity", "Diffusivity", "real", 1.0e-9, "m^2/s", "material"),
            ]

        def fields(self, study: Any = None) -> List[str]:
            return [str(self.settings.get("variable", "c"))]

        def bc_units(self, variable: str, kind: str) -> str:
            return "mol/m^3"

        def required_groups(self) -> Sequence[str]:
            return ()

        def to_hit(self, study: Any) -> Dict[str, Any]:
            var = self.fields()[0]
            return {
                "Variables": {var: {}},
                "Kernels": {"diffusion": {"type": "Diffusion", "variable": var}},
            }

        def validate(self, study: Any) -> List[str]:
            return []

    yield ScalarDiffusion
    # Discovery lists only classes that declare a name, so clearing it takes the class out
    # of the registry at once — without depending on when the garbage collector, or
    # pytest's own reference to the fixture value, lets go of it.
    ScalarDiffusion.name = ""
    gc.collect()


class TestANewPhysicsNeedsNoUiCode:
    """Phase 5's exit criterion (CLAUDE.md section 6), asserted."""

    def test_it_appears_in_the_docks_selector(self, scalar_diffusion):
        assert ("scalar_diffusion", "Scalar diffusion (test only)") in DockController().physics_choices()

    def test_the_dock_gets_a_form_for_it(self, scalar_diffusion):
        fields = DockController().form_fields("scalar_diffusion")
        assert [(f.key, f.target) for f in fields] == [
            ("variable", "physics"), ("diffusivity", "material"),
        ]

    def test_the_bc_tab_is_offered_its_variable_and_units(self, scalar_diffusion):
        controller = DockController(form_for("scalar_diffusion"))
        assert controller.bc_variable_choices() == ["c"]
        assert controller.bc_units("c", "dirichlet") == "mol/m^3"

    def test_a_study_built_from_its_form_generates_a_valid_input(self, scalar_diffusion):
        form = form_for("scalar_diffusion", diffusivity="2e-9")
        form.bcs = [BCForm("high", "left", 1.0, "c", "mol/m^3"),
                    BCForm("low", "right", 0.0, "c", "mol/m^3")]
        study = study_builder.build_study(form)

        assert study.physics[0] == {
            "type": "scalar_diffusion", "material": "steel", "variable": "c",
            "boundaries": ["left", "right"],
        }
        assert study.materials[0]["diffusivity"] == {"value": 2e-9, "units": "m^2/s"}

        study.mesh = {"type": "generated", "dim": 2, "nx": 4, "ny": 4}
        root = hit_writer.build(study, physics.plugins_for(study.physics))
        assert root.child("Kernels").child("diffusion").params["type"] == "Diffusion"
        assert {c.name for c in root.child("BCs").children} == {"high", "low"}

    def test_nothing_under_salome_plugin_names_a_physics(self):
        """The mechanism behind the criterion: the GUI layer holds no physics names, so
        there is nothing in it to edit when one is added."""
        from pathlib import Path

        import moosebridge.salome_plugin as package

        names = [cls.name for cls in physics.iter_plugin_classes()]
        for path in Path(package.__file__).parent.glob("*.py"):
            if path.name == "study_builder.py":
                # Holds the one default: a new dock opens on heat conduction.
                continue
            text = path.read_text(encoding="utf-8")
            for name in names:
                assert f'"{name}"' not in text, f"{path.name} hard-codes the physics '{name}'"

    def test_it_is_gone_afterwards(self):
        assert "scalar_diffusion" not in [cls.name for cls in physics.iter_plugin_classes()]
