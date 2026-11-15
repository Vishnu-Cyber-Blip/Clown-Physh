"""The HIT writer: value formatting, nesting, header, assembly."""

from __future__ import annotations

import pytest

from moosebridge.core.inputgen import hit_writer as hw


class TestFormatValue:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (True, "true"),
            (False, "false"),
            (2, "2"),
            (0.1, "0.1"),
            (210000000000.0, "210000000000.0"),
            (-1000000.0, "-1000000.0"),
            ("SMALL", "SMALL"),
            ("GeneratedMesh", "GeneratedMesh"),
        ],
    )
    def test_scalars_are_bare(self, value, expected):
        assert hw.format_value(value) == expected

    def test_lists_are_space_joined_and_quoted(self):
        # Unquoted, HIT would read only the first token.
        assert hw.format_value(["disp_x", "disp_y", "disp_z"]) == '"disp_x disp_y disp_z"'

    def test_single_element_list_is_still_quoted(self):
        # petsc_options_value = "lu" — a vector parameter of one element.
        assert hw.format_value(["lu"]) == '"lu"'

    def test_string_with_whitespace_is_quoted(self):
        assert hw.format_value("a b") == '"a b"'

    def test_empty_string_is_quoted(self):
        assert hw.format_value("") == '""'

    def test_floats_round_trip_exactly(self):
        value = 0.1 + 0.2
        assert float(hw.format_value(value)) == value


class TestBlockFromMapping:
    def test_mappings_become_children_and_scalars_become_params(self):
        block = hw.block_from_mapping(
            "Physics", {"SolidMechanics": {"QuasiStatic": {"all": {"strain": "SMALL"}}}}
        )
        assert block.params == {}
        assert [c.name for c in block.children] == ["SolidMechanics"]
        quasi = block.children[0].children[0]
        assert quasi.name == "QuasiStatic"
        assert quasi.children[0].params == {"strain": "SMALL"}

    def test_param_order_is_insertion_order(self):
        block = hw.block_from_mapping("Mesh", {"type": "GeneratedMesh", "dim": 2, "nx": 4})
        assert list(block.params) == ["type", "dim", "nx"]


class TestMerge:
    def test_disjoint_mappings_combine(self):
        target = {"Materials": {"a": {"type": "A"}}}
        hw.merge_mappings(target, {"Materials": {"b": {"type": "B"}}}, "other")
        assert sorted(target["Materials"]) == ["a", "b"]

    def test_identical_values_are_allowed(self):
        target = {"GlobalParams": {"displacements": ["disp_x"]}}
        hw.merge_mappings(target, {"GlobalParams": {"displacements": ["disp_x"]}}, "other")
        assert target["GlobalParams"]["displacements"] == ["disp_x"]

    def test_conflicting_values_raise(self):
        target = {"GlobalParams": {"displacements": ["disp_x"]}}
        with pytest.raises(hw.InputGenError, match="redefines 'displacements'"):
            hw.merge_mappings(
                target, {"GlobalParams": {"displacements": ["disp_y"]}}, "other"
            )


class TestRender:
    def _tree(self):
        root = hw.HitBlock("")
        root.children.append(
            hw.block_from_mapping("Mesh", {"type": "GeneratedMesh", "dim": 2})
        )
        root.children.append(
            hw.block_from_mapping(
                "Physics", {"SolidMechanics": {"QuasiStatic": {"all": {"strain": "SMALL"}}}}
            )
        )
        return root

    def test_nesting_and_indentation(self):
        text = hw.render(self._tree(), [])
        assert "[Physics]\n  [SolidMechanics]\n    [QuasiStatic]\n      [all]\n" in text
        assert "        strain = SMALL\n      []\n    []\n  []\n[]\n" in text

    def test_blocks_are_emitted_nested_not_as_a_path(self):
        # pyhit renders path syntax as nested blocks, so emitting nested keeps the
        # written and parsed forms identical.
        text = hw.render(self._tree(), [])
        assert "[Physics/SolidMechanics" not in text

    def test_header_lines_are_comments(self):
        text = hw.render(self._tree(), ["one", "two"])
        assert text.startswith("# one\n# two\n\n")

    def test_file_ends_with_a_single_newline(self):
        text = hw.render(self._tree(), [])
        assert text.endswith("[]\n")
        assert not text.endswith("[]\n\n")

    def test_override_replaces_a_block(self, tmp_path):
        root = self._tree()
        text = hw.render(root, [], overrides={"Mesh": "[Mesh]\n  # supplied\n[]"})
        assert "# supplied" in text
        assert "type = GeneratedMesh" not in text


class TestHeaderLines:
    def test_carries_version_hash_and_timestamp(self, plate_study):
        lines = hw.header_lines(plate_study, "9.9.9")
        joined = "\n".join(lines)
        assert "moosebridge 9.9.9" in joined
        assert plate_study.study_hash() in joined
        assert "generated:" in joined
        assert "units:      SI" in joined


class TestDuplicateNamesAreRefused:
    """A name-keyed HIT block drops a repeat silently, so generation must refuse one.

    Found 2026-11-15 while investigating why GUI studies kept arriving with one boundary
    condition. `[BCs]` is keyed by name, so two BCs called `hot` produce a file with one
    `hot` block: valid HIT, round-trips perfectly, and solves a different problem. Nothing
    downstream can catch it — which is precisely CLAUDE.md section 8's failure mode.

    The dock made this reachable: its name field defaulted to `hot` and never reset, so
    changing only the boundary and value gave two identically named conditions.
    """

    def test_two_bcs_with_the_same_name_are_refused(self, plate_study):
        from moosebridge.core import physics

        plate_study.bcs = [
            {"name": "hot", "type": "dirichlet", "variable": "T",
             "boundary": "left", "value": 500.0},
            {"name": "hot", "type": "dirichlet", "variable": "T",
             "boundary": "right", "value": 300.0},
        ]
        with pytest.raises(hw.InputGenError) as excinfo:
            hw.build(plate_study, physics.plugins_for(plate_study.physics))

        message = str(excinfo.value)
        assert "both named 'hot'" in message
        # Naming both boundaries is what makes the message actionable.
        assert "left" in message and "right" in message

    def test_distinct_names_on_the_same_boundary_are_fine(self, plate_study):
        """Only the *name* collides in HIT; two conditions on one boundary are legal."""
        from moosebridge.core import physics

        plate_study.bcs = [
            {"name": "hot", "type": "dirichlet", "variable": "T",
             "boundary": "left", "value": 500.0},
            {"name": "also_hot", "type": "dirichlet", "variable": "T",
             "boundary": "left", "value": 500.0},
        ]
        root = hw.build(plate_study, physics.plugins_for(plate_study.physics))
        bcs = root.child("BCs")
        assert {child.name for child in bcs.children} == {"hot", "also_hot"}

    def test_both_bcs_survive_into_the_tree(self, plate_study):
        """The regression this is really guarding: two BCs in, two BCs out."""
        from moosebridge.core import physics

        root = hw.build(plate_study, physics.plugins_for(plate_study.physics))
        bcs = root.child("BCs")
        assert len(bcs.children) == len(plate_study.bcs) == 2

    def test_duplicate_postprocessor_names_are_refused(self, plate_study):
        from moosebridge.core import physics

        plate_study.postprocessors = [
            {"name": "T_max", "type": "NodalExtremeValue", "variable": "T",
             "value_type": "max"},
            {"name": "T_max", "type": "NodalExtremeValue", "variable": "T",
             "value_type": "min"},
        ]
        with pytest.raises(hw.InputGenError, match="both named 'T_max'"):
            hw.build(plate_study, physics.plugins_for(plate_study.physics))


class TestEveryBcActsOnARealVariable:
    """A BC on a variable no physics solves for used to belong to nobody.

    Each plugin validates the BCs on its own variables only, so `Temp` for `T` was never
    checked, was written into the input, and failed in the solver (audit R7).
    """

    def test_a_mistyped_variable_is_refused_and_the_real_ones_are_listed(self, plate_study):
        from moosebridge.core import physics

        plate_study.bcs.append(
            {"name": "typo", "type": "dirichlet", "variable": "Temp",
             "boundary": "top", "value": 1.0}
        )
        with pytest.raises(hw.InputGenError) as excinfo:
            hw.build(plate_study, physics.plugins_for(plate_study.physics))
        message = str(excinfo.value)
        assert "'typo'" in message and "'Temp'" in message
        assert "Available: T" in message

    def test_a_displacement_that_does_not_exist_in_2d_is_refused(self, beam_study):
        from moosebridge.core import physics

        beam_study.mesh["dim"] = 2
        beam_study.mesh.pop("nz"), beam_study.mesh.pop("zmax")
        with pytest.raises(hw.InputGenError, match="disp_z"):
            hw.build(beam_study, physics.plugins_for(beam_study.physics))

    def test_a_generator_of_plugins_is_accepted(self, plate_study):
        """build() walks the plugins twice; it must not depend on being handed a list."""
        from moosebridge.core import physics

        plugins = (p for p in physics.plugins_for(plate_study.physics))
        assert hw.build(plate_study, plugins).child("BCs") is not None


class TestBuild:
    def test_mesh_type_is_translated(self, plate_study):
        from moosebridge.core import physics

        root = hw.build(plate_study, physics.plugins_for(plate_study.physics))
        mesh = root.child("Mesh")
        assert mesh is not None
        assert mesh.params["type"] == "GeneratedMesh"

    def test_block_order_is_canonical(self, beam_study):
        from moosebridge.core import physics

        root = hw.build(beam_study, physics.plugins_for(beam_study.physics))
        names = [child.name for child in root.children]
        assert names == [
            "GlobalParams",
            "Mesh",
            "Physics",
            "Materials",
            "BCs",
            "Executioner",
            "Postprocessors",
            "Outputs",
        ]

    def test_bc_kinds_map_to_framework_objects(self, beam_study):
        from moosebridge.core import physics

        root = hw.build(beam_study, physics.plugins_for(beam_study.physics))
        bcs = root.child("BCs")
        types = {child.name: child.params["type"] for child in bcs.children}
        assert types["fix_x"] == "DirichletBC"
        assert types["tip_load"] == "NeumannBC"

    def test_unknown_bc_kind_raises(self, plate_study):
        from moosebridge.core import physics

        plate_study.bcs[0]["type"] = "robin"
        with pytest.raises(hw.InputGenError, match="unknown type 'robin'"):
            hw.build(plate_study, physics.plugins_for(plate_study.physics))

    def test_an_unknown_mesh_type_is_refused(self, plate_study):
        """Phase 2 added 'file'; anything else is still an error.

        This test used to assert the message named Phase 2 as the thing that would add
        file meshes. Phase 2 has, so the refusal now lists the two types that exist
        instead — see TestFileMesh below for the accepted one.
        """
        from moosebridge.core import physics

        plate_study.mesh["type"] = "exodus"
        with pytest.raises(hw.InputGenError, match="is not supported"):
            hw.build(plate_study, physics.plugins_for(plate_study.physics))

    def test_file_mesh_emits_filemesh_with_a_bare_filename(self, smesh_study):
        """Phase 2's mesh branch.

        The filename must stay bare: the runner copies the mesh into runs/<ts>/ beside the
        input (D6), so a relative name resolves there and no absolute host path — which
        could contain a space — enters the generated file.
        """
        from moosebridge.core import physics

        root = hw.build(smesh_study, physics.plugins_for(smesh_study.physics))
        mesh = root.child("Mesh")
        assert mesh.params["type"] == "FileMesh"
        assert mesh.params["file"] == "plate.e"
        assert "/" not in mesh.params["file"]

    def test_file_mesh_does_not_leak_study_only_keys(self, smesh_study):
        """`file` and `dim` are for the bridge, not for MOOSE.

        `dim` especially: the Exodus file carries its own dimension, and passing a second
        one that could disagree with it would be a bug waiting to happen.
        """
        from moosebridge.core import physics

        root = hw.build(smesh_study, physics.plugins_for(smesh_study.physics))
        assert set(root.child("Mesh").params) == {"type", "file"}

    def test_validation_failure_is_reported_not_rendered(self, plate_study):
        from moosebridge.core import physics

        plate_study.bcs = []
        with pytest.raises(hw.InputGenError, match="rejected the study"):
            hw.build(plate_study, physics.plugins_for(plate_study.physics))
