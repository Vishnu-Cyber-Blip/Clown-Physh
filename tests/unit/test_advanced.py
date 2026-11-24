"""The Advanced tab's logic, without a widget: any MOOSE block, edited as data.

`salome_plugin/advanced.py` and the controller methods over it import neither SALOME nor
Qt (decision D12), so the part of the dock that reaches *all* of MOOSE is tested here like
any other module. The syntax comes from the recorded excerpt of the real dump.
"""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from moosebridge.core import physics, syntax
from moosebridge.core.inputgen import hit_writer
from moosebridge.salome_plugin import advanced, study_builder
from moosebridge.salome_plugin.controller import DockController
from moosebridge.salome_plugin.study_builder import NO_PHYSICS, BCForm, FormState

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "syntax_excerpt.json"


@pytest.fixture(scope="module")
def moose() -> syntax.Syntax:
    return syntax.read(FIXTURE)


@pytest.fixture
def controller(tmp_path) -> DockController:
    """A controller whose studies root already holds MOOSE's syntax, so nothing fetches."""
    syntax._LOADED.clear()
    target = syntax.cache_path(tmp_path)
    target.parent.mkdir(parents=True)
    with gzip.open(target, "wt", encoding="utf-8") as handle:
        handle.write(FIXTURE.read_text(encoding="utf-8"))
    form = FormState(name="adv", dim=2, mesh_file="mesh/p.med", physics_type=NO_PHYSICS)
    return DockController(form, studies_root=tmp_path)


class TestDestination:
    def test_a_named_child_takes_the_name(self):
        assert advanced.destination("Kernels/*", "conduction") == ["Kernels", "conduction"]
        assert advanced.needs_name("Kernels/*")

    def test_a_fixed_block_needs_no_name(self):
        assert advanced.destination("Executioner") == ["Executioner"]
        assert advanced.destination("Executioner/TimeStepper") == ["Executioner", "TimeStepper"]
        assert not advanced.needs_name("Executioner")

    def test_a_missing_or_illegal_name_is_refused(self):
        with pytest.raises(advanced.AdvancedError, match="needs a name"):
            advanced.destination("Kernels/*", "  ")
        with pytest.raises(advanced.AdvancedError, match="not usable as a block name"):
            advanced.destination("Kernels/*", "my kernel")

    def test_a_block_inside_a_named_block_is_explained(self):
        with pytest.raises(advanced.AdvancedError, match="add the outer block first"):
            advanced.destination("BCs/*/*", "x")


class TestEditing:
    def test_add_creates_parents(self):
        blocks: dict = {}
        advanced.add(blocks, ["Kernels", "d"], {"type": "Diffusion", "variable": "u"})
        assert blocks == {"Kernels": {"d": {"type": "Diffusion", "variable": "u"}}}

    def test_an_existing_block_is_not_silently_replaced(self):
        blocks = {"Kernels": {"d": {"type": "Diffusion", "variable": "u"}}}
        with pytest.raises(advanced.AdvancedError, match="already exists"):
            advanced.add(blocks, ["Kernels", "d"], {"type": "TimeDerivative"})
        assert blocks["Kernels"]["d"]["type"] == "Diffusion"

    def test_a_sibling_can_be_added_under_an_existing_parent(self):
        blocks = {"Kernels": {"d": {"type": "Diffusion", "variable": "u"}}}
        advanced.add(blocks, ["Kernels", "t"], {"type": "TimeDerivative", "variable": "u"})
        assert set(blocks["Kernels"]) == {"d", "t"}

    def test_remove_prunes_parents_it_empties(self):
        blocks = {"Kernels": {"d": {"type": "Diffusion"}}, "Variables": {"u": {}}}
        advanced.remove(blocks, ["Kernels", "d"])
        assert blocks == {"Variables": {"u": {}}}

    def test_removing_what_is_not_there_is_reported(self):
        with pytest.raises(advanced.AdvancedError, match="no \\[Kernels/x\\]"):
            advanced.remove({}, ["Kernels", "x"])

    def test_rows_list_parents_before_children(self):
        blocks = {
            "Executioner": {"type": "Transient", "dt": 1.0, "TimeStepper": {"type": "ConstantDT"}},
            "Variables": {"u": {}},
        }
        rows = advanced.rows(blocks)
        assert [r.label for r in rows] == [
            "Executioner", "Executioner/TimeStepper", "Variables", "Variables/u",
        ]
        assert rows[0].type == "Transient" and rows[0].summary == "dt = 1.0"
        assert rows[1].depth == 1


class TestFormsFromSyntax:
    def test_required_first_and_grouped_parameters_hidden(self, moose):
        fields = advanced.form(moose, "BCs/*", "DirichletBC")
        names = [f.name for f in fields]
        assert names[:3] == ["boundary", "value", "variable"]
        assert "enable" not in names, "an 'Advanced'-group parameter belongs behind show_all"
        assert "type" not in names
        assert len(advanced.form(moose, "BCs/*", "DirichletBC", show_all=True)) > len(fields)

    def test_names_that_must_exist_are_offered(self, moose):
        """Section 2.4 in the generic editor: boundaries, blocks and variables are picked
        from what the mesh and the study actually have."""
        fields = {
            f.name: f
            for f in advanced.form(
                moose, "BCs/*", "DirichletBC",
                boundaries=["clamped", "loaded"], block_names=["plate"], variables=["T"],
            )
        }
        assert fields["boundary"].choices == ("clamped", "loaded")
        assert fields["variable"].choices == ("T",)
        assert fields["value"].choices is None
        kernel = {f.name: f for f in advanced.form(moose, "Kernels/*", "Diffusion", block_names=["plate"])}
        assert kernel["block"].choices == ("plate",)

    def test_an_enum_offers_its_options(self, moose):
        fields = {f.name: f for f in advanced.form(moose, "Executioner", "Transient", show_all=True)}
        assert "NEWTON" in fields["solve_type"].choices

    def test_defaults_become_placeholders_not_values(self, moose):
        fields = {f.name: f for f in advanced.form(moose, "Mesh", "GeneratedMesh")}
        assert fields["nx"].placeholder == "default: 1"


class TestParseAndCollect:
    def _fields(self, moose):
        return advanced.form(moose, "BCs/*", "DirichletBC")

    def test_values_are_stored_in_the_type_the_parameter_declares(self, moose):
        params = advanced.collect(
            self._fields(moose), {"boundary": "clamped loaded", "value": "5e2", "variable": "T"},
            "DirichletBC",
        )
        assert params == {
            "type": "DirichletBC", "boundary": "clamped loaded", "value": 500.0, "variable": "T",
        }

    def test_blank_optional_fields_are_left_to_moose(self, moose):
        fields = advanced.form(moose, "Kernels/*", "Diffusion")
        params = advanced.collect(fields, {"variable": "u", "block": "  "}, "Diffusion")
        assert params == {"type": "Diffusion", "variable": "u"}

    def test_a_blank_required_field_is_named(self, moose):
        with pytest.raises(advanced.AdvancedError, match="required and still empty: boundary, value"):
            advanced.collect(self._fields(moose), {"variable": "T"}, "DirichletBC")

    def test_a_non_number_is_reported_by_parameter(self, moose):
        with pytest.raises(advanced.AdvancedError, match="'value' must be a number, got 'hot'"):
            advanced.collect(
                self._fields(moose), {"boundary": "a", "value": "hot", "variable": "T"}, "DirichletBC"
            )


class TestVariables:
    def test_declared_variables_are_added_to_the_physics_own(self):
        blocks = {"Variables": {"c": {}}, "AuxVariables": {"flux": {}}, "Kernels": {"k": {}}}
        assert advanced.variables_in(blocks, ["T"]) == ["T", "c", "flux"]


class TestThroughTheController:
    """The sequence the Advanced tab's buttons drive."""

    def test_search_then_add_builds_a_study_with_no_guided_physics(self, controller):
        found = controller.syntax_search("diffusion")
        assert found.ok
        assert any(hit.type == "Diffusion" for hit in found.data["hits"])

        assert controller.add_block("Variables/*", None, "u", {}).ok
        added = controller.add_block("Kernels/*", "Diffusion", "diff", {"variable": "u"})
        assert added.ok and added.message == "added [Kernels/diff]"
        assert controller.bc_variable_choices() == ["u"]

        controller.form.bcs = [BCForm("hi", "left", 1.0, "u", ""), BCForm("lo", "right", 0.0, "u", "")]
        study = study_builder.build_study(controller.form)
        assert study.physics == [] and study.materials == []
        assert study.blocks["Kernels"]["diff"] == {"type": "Diffusion", "variable": "u"}

        study.mesh = {"type": "generated", "dim": 2, "nx": 2, "ny": 2}
        root = hit_writer.build(study, physics.plugins_for(study.physics))
        assert [c.name for c in root.children] == [
            "Mesh", "Variables", "Kernels", "BCs", "Executioner", "Outputs",
        ]

    def test_a_form_mistake_is_a_message_and_changes_nothing(self, controller):
        result = controller.add_block("BCs/*", "DirichletBC", "hot", {"variable": "T"})
        assert not result.ok
        assert "required and still empty" in result.message
        assert controller.form.blocks == {}

    def test_an_executioner_from_the_advanced_tab_replaces_the_solver_tabs(self, controller):
        """How a transient solve is set up from the dock. Merging the two would be refused
        — they disagree about `type` — so the Advanced one wins outright."""
        controller.add_block("Variables/*", None, "u", {})
        added = controller.add_block("Executioner", "Transient", "", {"dt": "0.5", "end_time": "2"})
        assert added.ok, added.text
        study = study_builder.build_study(controller.form)
        assert study.executioner == {"type": "Transient", "dt": 0.5, "end_time": 2.0}
        assert "Executioner" not in study.blocks

    def test_blocks_extend_a_guided_physics(self, controller):
        controller.form.physics_type = "heat_transfer"
        controller.form.material.name = "steel"
        controller.add_block("Kernels/*", "TimeDerivative", "storage", {"variable": "T"})
        study = study_builder.build_study(controller.form)
        assert study.physics[0]["type"] == "heat_transfer"
        assert study.blocks == {"Kernels": {"storage": {"type": "TimeDerivative", "variable": "T"}}}
        assert controller.bc_variable_choices() == ["T"]

    def test_remove(self, controller):
        controller.add_block("Variables/*", None, "u", {})
        assert controller.remove_block(["Variables", "u"]).ok
        assert controller.form.blocks == {}
        assert not controller.remove_block(["Variables", "u"]).ok

    def test_advisories_flag_a_slip_without_blocking(self, controller):
        controller.add_block("Variables/*", None, "u", {})
        controller.form.blocks["Kernels"] = {"d": {"type": "Difusion", "variable": "u"}}
        advice = controller.advisories()
        assert any("Difusion is not an object MOOSE offers" in line for line in advice)
        study_builder.build_study(controller.form)  # advice never stops the build

    def test_only_block_templates_are_offered_and_one_loads(self, controller):
        names = [name for name, _summary in controller.template_choices()]
        assert set(names) == {"transient_heat", "channel_flow", "duct_flow"}

        result = controller.load_template("channel_flow")
        assert result.ok
        assert controller.form.physics_type == NO_PHYSICS
        assert "NavierStokes" in controller.form.blocks["Physics"]
        assert controller.form.blocks["Executioner"]["type"] == "Steady"
        assert "vel_x_max" in controller.form.blocks["Postprocessors"]
        study = study_builder.build_study(controller.form)
        assert study.executioner["automatic_scaling"] is True

    def test_a_plugin_template_points_at_the_first_tab_instead(self, controller):
        result = controller.load_template("cantilever_beam")
        assert not result.ok
        assert "choose that physics on the first tab" in result.message

    def test_no_salome_and_no_qt_were_imported(self):
        import sys

        assert not {"salome", "SMESH", "qtsalome", "PyQt5"} & set(sys.modules)
