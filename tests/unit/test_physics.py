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
        # StudyError, so the CLI and the dock report it as a message, not a traceback.
        from moosebridge.core.study import StudyError

        with pytest.raises(StudyError, match="heat_transfer"):
            physics.get("magnetostatics")

    def test_a_physics_entry_without_a_type_is_a_study_error(self):
        from moosebridge.core.study import StudyError

        with pytest.raises(StudyError, match="needs a 'type'"):
            physics.plugins_for([{"variable": "T"}])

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


class TestHeatTransferWarnings:
    """Advisories: the study solves, but probably is not the one that was meant.

    These exist because of a real run on 2026-11-15. A study was set up in the GUI with one
    boundary condition instead of two, passed validation (one Dirichlet is enough to be well
    posed), ran in the container, converged in a single iteration, and reported
    `T_max = T_min = 500`. Correct, and useless, with nothing anywhere saying so.
    """

    def test_a_single_dirichlet_bc_is_warned_about(self, plate_study):
        plate_study.bcs = [plate_study.bcs[0]]
        plugin = HeatTransfer(plate_study.physics[0])

        advisories = plugin.warnings(plate_study)
        assert len(advisories) == 1
        assert "only one boundary condition" in advisories[0]

    def test_the_warning_names_the_boundary_and_value(self, plate_study):
        """Generic advice gets ignored; this must be about *this* study."""
        plate_study.bcs = [plate_study.bcs[0]]
        only = plate_study.bcs[0]

        text = HeatTransfer(plate_study.physics[0]).warnings(plate_study)[0]
        assert str(only["boundary"]) in text
        assert str(only["value"]) in text
        assert "T_max will equal T_min" in text

    def test_it_does_NOT_block_the_study(self, plate_study):
        """The whole point: this is legal physics, so validate() must stay clean."""
        plate_study.bcs = [plate_study.bcs[0]]
        plugin = HeatTransfer(plate_study.physics[0])

        assert plugin.warnings(plate_study) != []
        assert plugin.validate(plate_study) == [], "a one-BC study is solvable, not invalid"

    def test_two_bcs_warn_about_nothing(self, plate_study):
        assert len(plate_study.bcs) == 2, "the example should have two"
        assert HeatTransfer(plate_study.physics[0]).warnings(plate_study) == []

    def test_no_bcs_at_all_is_an_error_not_a_warning(self, plate_study):
        """Zero BCs is singular — that belongs to validate(), not here."""
        plate_study.bcs = []
        plugin = HeatTransfer(plate_study.physics[0])

        assert plugin.warnings(plate_study) == []
        assert any("singular" in p for p in plugin.validate(plate_study))

    def test_the_base_class_default_is_silent(self, beam_study):
        """Non-abstract with an empty default, so solid_mechanics needed no change."""
        from moosebridge.core.physics.solid_mechanics import SolidMechanics

        assert SolidMechanics(beam_study.physics[0]).warnings(beam_study) == []


class TestFileMeshValidation:
    """Section 2.4's contract, now checked against a real mesh rather than a fixed list.

    Phase 1 could only validate against GeneratedMesh's invented names (D5). These tests
    are the ones that exercise validation against group names that came out of SMESH.
    """

    def test_the_example_is_valid(self, smesh_study):
        plugin = HeatTransfer(smesh_study.physics[0])
        assert plugin.validate(smesh_study) == []

    def test_real_group_names_are_discovered_from_the_mesh(self, smesh_study):
        assert set(smesh_study.available_boundaries()) == {"clamped", "loaded", "anchor"}
        assert smesh_study.available_blocks() == ("plate",)

    def test_a_bc_naming_a_group_the_mesh_lacks_is_caught(self, smesh_study):
        smesh_study.bcs[0]["boundary"] = "not_a_group"
        problems = HeatTransfer(smesh_study.physics[0]).validate(smesh_study)
        assert any("not_a_group" in p and "does not provide" in p for p in problems)

    def test_the_message_lists_what_the_mesh_does_offer(self, smesh_study):
        smesh_study.bcs[0]["boundary"] = "typo"
        problems = HeatTransfer(smesh_study.physics[0]).validate(smesh_study)
        assert any("clamped" in p for p in problems)

    def test_generated_mesh_names_are_not_silently_accepted(self, smesh_study):
        """'left' works on a GeneratedMesh but this mesh has no such group."""
        smesh_study.bcs[0]["boundary"] = "left"
        problems = HeatTransfer(smesh_study.physics[0]).validate(smesh_study)
        assert any("left" in p for p in problems)

    def test_a_material_on_a_missing_block_is_caught(self, smesh_study):
        smesh_study.materials[0]["block"] = "nonexistent"
        problems = HeatTransfer(smesh_study.physics[0]).validate(smesh_study)
        assert any("nonexistent" in p and "block" in p for p in problems)

    def test_declared_required_groups_are_checked_against_the_mesh(self, smesh_study):
        settings = dict(smesh_study.physics[0])
        settings["boundaries"] = ["clamped", "absent_group"]
        problems = HeatTransfer(settings).validate(smesh_study)
        assert any("absent_group" in p for p in problems)
        assert not any("'clamped'" in p for p in problems)

    def test_validation_is_skipped_when_the_mesh_is_not_converted_yet(self, smesh_study_dir):
        """Unconvertible-yet names must not be reported as every boundary missing.

        available_boundaries() returns None rather than () in that case, and the checks
        skip. The CLI converts before it validates, so this is the transient state only.
        """
        from moosebridge.core.study import Study

        study = Study.load(smesh_study_dir)
        assert study.available_boundaries() is None
        assert HeatTransfer(study.physics[0]).validate(study) == []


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

    def test_finite_strain_gets_the_finite_strain_stress_material(self, beam_study):
        """The stress material must match the strain formulation.

        FINITE strain with ComputeLinearElasticStress validated, round-tripped, and then
        stopped in the solver ("only works for small strains"). Measured 2026-11-15.
        """
        settings = dict(beam_study.physics[0], strain="FINITE")
        plugin = SolidMechanics(settings)
        assert plugin.validate(beam_study) == []
        hit = plugin.to_hit(beam_study)
        assert hit["Materials"]["steel_stress"]["type"] == "ComputeFiniteStrainElasticStress"
        assert hit["Physics"]["SolidMechanics"]["QuasiStatic"]["all"]["strain"] == "FINITE"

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
