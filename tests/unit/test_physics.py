"""Physics plugins: discovery, the HIT they emit, and the validation they enforce."""

from __future__ import annotations

import pytest

from moosebridge.core import physics
from moosebridge.core.physics.heat_transfer import HeatTransfer
from moosebridge.core.physics.solid_mechanics import SolidMechanics


class TestDiscovery:
    def test_both_phase_1_plugins_are_found(self):
        names = [cls.name for cls in physics.iter_plugin_classes()]
        assert "heat_transfer" in names
        assert "solid_mechanics" in names

    def test_base_is_not_a_plugin(self):
        assert "" not in [cls.name for cls in physics.iter_plugin_classes()]

    def test_get_by_name(self):
        assert physics.get("heat_transfer") is HeatTransfer

    def test_unknown_name_lists_what_is_available(self):
        with pytest.raises(KeyError, match="heat_transfer"):
            physics.get("magnetostatics")

    def test_plugins_for_passes_settings_through(self, beam_study):
        built = physics.plugins_for(beam_study.physics)
        assert len(built) == 1
        assert built[0].settings["strain"] == "SMALL"
        # "type" selects the plugin; it is not one of its settings.
        assert "type" not in built[0].settings


class TestHeatTransferHit:
    def test_emits_the_module_conduction_kernel(self, plate_study):
        hit = HeatTransfer(plate_study.physics[0]).to_hit(plate_study)
        kernel = hit["Kernels"]["heat_conduction"]
        # Registered syntax name is HeatConduction; the C++ class is HeatConductionKernel.
        assert kernel["type"] == "HeatConduction"
        assert kernel["variable"] == "T"

    def test_emits_material_properties_as_numbers(self, plate_study):
        hit = HeatTransfer(plate_study.physics[0]).to_hit(plate_study)
        steel = hit["Materials"]["steel"]
        assert steel["type"] == "HeatConductionMaterial"
        assert steel["thermal_conductivity"] == 45.0
        assert steel["specific_heat"] == 460.0

    def test_initial_condition_is_optional(self, plate_study):
        del plate_study.physics[0]["initial_condition"]
        hit = HeatTransfer(plate_study.physics[0]).to_hit(plate_study)
        assert hit["Variables"]["T"] == {}

    def test_fields(self, plate_study):
        assert HeatTransfer(plate_study.physics[0]).fields() == ["T"]


class TestHeatTransferValidation:
    def test_the_example_is_valid(self, plate_study):
        assert HeatTransfer(plate_study.physics[0]).validate(plate_study) == []

    def test_transient_executioner_is_refused(self, plate_study):
        plate_study.executioner["type"] = "Transient"
        problems = HeatTransfer(plate_study.physics[0]).validate(plate_study)
        assert any("Steady" in p for p in problems)

    def test_no_bc_on_the_variable_is_caught(self, plate_study):
        plate_study.bcs = []
        problems = HeatTransfer(plate_study.physics[0]).validate(plate_study)
        assert any("singular" in p for p in problems)

    def test_flux_only_is_caught(self, plate_study):
        for bc in plate_study.bcs:
            bc["type"] = "neumann"
        problems = HeatTransfer(plate_study.physics[0]).validate(plate_study)
        assert any("no Dirichlet" in p for p in problems)

    def test_negative_conductivity_is_caught(self, plate_study):
        plate_study.materials[0]["thermal_conductivity"]["value"] = -1.0
        problems = HeatTransfer(plate_study.physics[0]).validate(plate_study)
        assert any("thermal_conductivity <= 0" in p for p in problems)

    def test_boundary_absent_from_a_2d_generated_mesh_is_caught(self, plate_study):
        # "front" exists only in 3D — the section 2.4 contract, checked against the only
        # mesh Phase 1 has (decision D5).
        plate_study.bcs[0]["boundary"] = "front"
        problems = HeatTransfer(plate_study.physics[0]).validate(plate_study)
        assert any("GeneratedMesh does not provide" in p for p in problems)

    def test_declared_required_group_is_checked(self, plate_study):
        settings = dict(plate_study.physics[0])
        settings["boundaries"] = ["inlet"]
        plugin = HeatTransfer(settings)
        assert plugin.required_groups() == ("inlet",)
        problems = plugin.validate(plate_study)
        assert any("requires mesh group 'inlet'" in p for p in problems)


class TestSolidMechanicsHit:
    def test_displacements_go_in_global_params(self, beam_study):
        # Both CommonSolidMechanicsAction and the QuasiStatic subblock require
        # `displacements`; GlobalParams satisfies the pair at once. Supplying it on only
        # one of the two is a hard error from the solver.
        hit = SolidMechanics(beam_study.physics[0]).to_hit(beam_study)
        assert hit["GlobalParams"]["displacements"] == ["disp_x", "disp_y", "disp_z"]

    def test_uses_the_modern_physics_action_path(self, beam_study):
        hit = SolidMechanics(beam_study.physics[0]).to_hit(beam_study)
        action = hit["Physics"]["SolidMechanics"]["QuasiStatic"]["all"]
        assert action["strain"] == "SMALL"
        assert action["add_variables"] is True
        assert action["generate_output"] == ["vonmises_stress"]

    def test_emits_elasticity_and_stress_materials(self, beam_study):
        hit = SolidMechanics(beam_study.physics[0]).to_hit(beam_study)
        materials = hit["Materials"]
        assert materials["steel_elasticity"]["type"] == "ComputeIsotropicElasticityTensor"
        assert materials["steel_elasticity"]["youngs_modulus"] == 210000000000.0
        assert materials["steel_elasticity"]["poissons_ratio"] == 0.3
        assert materials["steel_stress"]["type"] == "ComputeLinearElasticStress"

    @pytest.mark.parametrize(
        "dim,expected",
        [(1, ["disp_x"]), (2, ["disp_x", "disp_y"]), (3, ["disp_x", "disp_y", "disp_z"])],
    )
    def test_displacements_follow_dimension(self, beam_study, dim, expected):
        beam_study.mesh["dim"] = dim
        hit = SolidMechanics(beam_study.physics[0]).to_hit(beam_study)
        assert hit["GlobalParams"]["displacements"] == expected


class TestSolidMechanicsValidation:
    def test_the_example_is_valid(self, beam_study):
        assert SolidMechanics(beam_study.physics[0]).validate(beam_study) == []

    def test_unconstrained_body_is_caught(self, beam_study):
        beam_study.bcs = [bc for bc in beam_study.bcs if bc["name"] != "fix_z"]
        problems = SolidMechanics(beam_study.physics[0]).validate(beam_study)
        assert any("disp_z" in p and "singular" in p for p in problems)

    def test_bad_strain_is_caught(self, beam_study):
        settings = dict(beam_study.physics[0], strain="HUGE")
        problems = SolidMechanics(settings).validate(beam_study)
        assert any("SMALL or FINITE" in p for p in problems)

    def test_poisson_ratio_out_of_range_is_caught(self, beam_study):
        beam_study.materials[0]["poissons_ratio"]["value"] = 0.5
        problems = SolidMechanics(beam_study.physics[0]).validate(beam_study)
        assert any("poissons_ratio" in p for p in problems)

    def test_transient_executioner_is_refused(self, beam_study):
        beam_study.executioner["type"] = "Transient"
        problems = SolidMechanics(beam_study.physics[0]).validate(beam_study)
        assert any("Dynamic" in p for p in problems)
