"""Verbatim `blocks` in study.json (decision D14), and the templates library.

`blocks` is how everything without a plugin gets in — fluids, transient kernels, functions.
The templates are complete studies that use it, each solved in the pinned container; the
container suite solves them again (tests/integration/test_templates.py).
"""

from __future__ import annotations

import json

import pytest

from moosebridge import cli
from moosebridge.core import physics, templates
from moosebridge.core import study as study_mod
from moosebridge.core.inputgen import hit_writer as hw
from moosebridge.core.inputgen import verify
from moosebridge.core.study import Study, StudyError

BLOCKS_ONLY = {
    "name": "generic",
    "mesh": {"type": "generated", "dim": 2, "nx": 4, "ny": 4},
    "physics": [],
    "blocks": {
        "Variables": {"u": {}},
        "Kernels": {"diff": {"type": "Diffusion", "variable": "u"}},
    },
    "bcs": [
        {"name": "a", "type": "dirichlet", "variable": "u", "boundary": "left", "value": 1.0},
        {"name": "b", "type": "dirichlet", "variable": "u", "boundary": "right", "value": 0.0},
    ],
    "executioner": {"type": "Steady"},
}


def _load(tmp_path, raw) -> Study:
    folder = tmp_path / raw["name"]
    folder.mkdir(exist_ok=True)
    (folder / "study.json").write_text(json.dumps(raw), encoding="utf-8")
    return Study.load(folder)


class TestBlocksInTheSchema:
    def test_a_study_made_only_of_blocks_is_valid(self, tmp_path):
        study = _load(tmp_path, BLOCKS_ONLY)
        assert study.physics == []
        assert "Kernels" in study.blocks

    def test_a_study_with_neither_physics_nor_blocks_is_refused(self, tmp_path):
        """No plugin and no blocks means no equations — nothing to solve."""
        raw = dict(BLOCKS_ONLY)
        del raw["blocks"]
        with pytest.raises(StudyError):
            _load(tmp_path, raw)

    def test_empty_blocks_do_not_count(self, tmp_path):
        with pytest.raises(StudyError):
            _load(tmp_path, dict(BLOCKS_ONLY, blocks={}))

    def test_a_study_without_blocks_serialises_and_hashes_as_before(self, plate_study):
        """Existing studies must not change identity because a new key exists — the hash
        is stamped into every generated input, and example 05's recorded JSON is compared
        byte for byte."""
        assert "blocks" not in plate_study.to_dict()
        assert plate_study.blocks == {}

    def test_blocks_survive_a_round_trip_through_disk(self, tmp_path):
        study = _load(tmp_path, BLOCKS_ONLY)
        study.dump()
        again = Study.load(study.directory)
        assert again.blocks == study.blocks
        assert again.study_hash() == study.study_hash()


class TestBlocksInTheInput:
    def test_a_blocks_only_study_builds(self, tmp_path):
        study = _load(tmp_path, BLOCKS_ONLY)
        root = hw.build(study, physics.plugins_for(study.physics))
        assert [c.name for c in root.children] == [
            "Mesh", "Variables", "Kernels", "BCs", "Executioner",
        ]
        assert root.child("Kernels").child("diff").params == {"type": "Diffusion", "variable": "u"}

    def test_blocks_extend_what_a_plugin_emitted(self, plate_study):
        """The useful case: a plugin's study, plus one object the plugin does not know."""
        plate_study.blocks = {
            "Kernels": {"source": {"type": "BodyForce", "variable": "T", "value": 1000.0}}
        }
        root = hw.build(plate_study, physics.plugins_for(plate_study.physics))
        assert {c.name for c in root.child("Kernels").children} == {"heat_conduction", "source"}

    def test_blocks_cannot_silently_redefine_a_plugins_parameter(self, plate_study):
        plate_study.blocks = {"Kernels": {"heat_conduction": {"type": "Diffusion"}}}
        with pytest.raises(hw.InputGenError, match="redefines 'type'"):
            hw.build(plate_study, physics.plugins_for(plate_study.physics))

    def test_the_bc_variable_check_stands_down_when_blocks_are_present(self, tmp_path):
        """A MOOSE action in `blocks` can create variables this code cannot see (the
        Navier-Stokes Physics block creates vel_x), so refusing would be a false alarm.
        MOOSE's own input check covers it instead."""
        raw = json.loads(json.dumps(BLOCKS_ONLY))
        raw["bcs"][0]["variable"] = "made_by_an_action"
        study = _load(tmp_path, raw)
        hw.build(study, physics.plugins_for(study.physics))  # must not raise

    def test_unknown_blocks_are_ordered_after_the_known_ones(self, tmp_path):
        raw = json.loads(json.dumps(BLOCKS_ONLY))
        raw["blocks"]["Zebra"] = {"x": 1}
        raw["blocks"]["Functions"] = {"f": {"type": "ParsedFunction", "expression": "x"}}
        study = _load(tmp_path, raw)
        names = [c.name for c in hw.build(study, []).children]
        assert names.index("Functions") < names.index("Kernels") < names.index("Zebra")


class TestRoundTripNumbers:
    """The parser turns numeric-looking text into numbers; the comparison must not care.

    Audit R6: `"nl_rel_tol": "1e-8"` came back as the float 1e-08 and a correct file was
    called a mismatch. With verbatim blocks, strings like "1 0" and "0" are everywhere.
    """

    @pytest.mark.parametrize(
        "written,parsed",
        [("1e-8", 1e-08), ("50", 50), ("0", 0), ("300.0", 300.0), (1e-8, "1e-08")],
    )
    def test_the_same_number_spelled_two_ways_compares_equal(self, written, parsed):
        assert verify._canonical(written) == verify._canonical(parsed)

    def test_lists_and_space_separated_strings_agree(self):
        assert verify._canonical(["lu", 1e-10]) == verify._canonical("lu 1e-10")
        assert verify._canonical([1.0, 0.01]) == verify._canonical("1.0 0.01")
        assert verify._canonical("1 0 0") == "1 0 0"

    def test_different_values_still_differ(self):
        assert verify._canonical("1e-8") != verify._canonical("1e-9")
        assert verify._canonical("NEWTON") != verify._canonical("PJFNK")

    def test_the_container_script_normalises_the_same_way(self):
        """Two copies of one rule: the script runs inside the image and cannot import
        this package. If they drift, every numeric string fails verification again."""
        namespace: dict = {}
        source = verify._SCRIPT.split("def node(n):")[0].split('RESULT = "{result_name}"')[1]
        exec(source, namespace)
        for value in ["1e-8", "50", "1 0 0", "lu 1e-10", "NEWTON", "", "300.0", "-pc_type"]:
            assert namespace["normalise"](value) == verify._normalise(value)


class TestTemplates:
    def test_the_library_is_not_empty_and_every_entry_has_a_summary(self):
        found = templates.list_templates()
        assert {t.name for t in found} >= {
            "plate_conduction", "cantilever_beam", "thermal_expansion_bar",
            "transient_heat", "channel_flow", "duct_flow",
        }
        assert all(t.summary for t in found)

    @pytest.mark.parametrize("name", [t.name for t in templates.list_templates()])
    def test_every_template_loads_validates_and_builds(self, name):
        study = templates.load(name)
        assert study.name == name
        plugins = physics.plugins_for(study.physics)
        hw.build(study, plugins)  # runs every plugin's validate()

    @pytest.mark.parametrize(
        "template,example",
        [
            ("plate_conduction", "01_plate_conduction"),
            ("cantilever_beam", "02_cantilever_beam"),
            ("thermal_expansion_bar", "03_thermal_expansion_bar"),
        ],
    )
    def test_templates_built_from_examples_have_not_drifted(self, examples_dir, template, example):
        """Same study, two homes: only the name may differ."""
        a = json.loads(templates.get(template).study_json.read_text(encoding="utf-8"))
        b = json.loads((examples_dir / example / "study.json").read_text(encoding="utf-8"))
        a.pop("name"), b.pop("name")
        assert a == b

    def test_the_test_block_cases_load_and_build(self, examples_dir, tmp_path):
        """tests/examples/06_test_block: five studies on one SALOME mesh. Set up through
        the block's own script, so the script is exercised too."""
        import importlib.util

        block = examples_dir / "06_test_block"
        spec = importlib.util.spec_from_file_location("setup_cases", block / "setup_cases.py")
        setup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(setup)

        assert setup.case_names() == [
            "duct_flow", "heat", "structural", "thermal_expansion", "transient_heat",
        ]
        from moosebridge.core import workflow

        for case in setup.case_names():
            study_dir = setup.create(case, tmp_path)
            assert study_dir.name == f"block_{case}"
            workflow.prepare_mesh(study_dir)  # converts block.med; names become known
            study = Study.load(study_dir)
            assert set(study.available_boundaries()) == {
                "left", "right", "bottom", "top", "back", "front", "anchor",
            }
            hw.build(study, physics.plugins_for(study.physics))  # every plugin validates

    def test_the_duct_template_is_the_block_case_on_a_generated_mesh(self, examples_dir):
        """Same blocks, two meshes: the template must not drift from the case."""
        template = templates.load("duct_flow")
        case = json.loads(
            (examples_dir / "06_test_block" / "cases" / "duct_flow" / "study.json").read_text(
                encoding="utf-8"
            )
        )
        assert template.blocks == case["blocks"]
        assert template.executioner == case["executioner"]

    def test_the_fluid_template_needs_no_plugin(self):
        """The point of `blocks`: physics nobody wrote a plugin for."""
        study = templates.load("channel_flow")
        assert study.physics == []
        assert "NavierStokes" in study.blocks["Physics"]

    def test_an_unknown_template_lists_what_exists(self):
        with pytest.raises(templates.TemplateError, match="plate_conduction"):
            templates.get("warp_drive")


class TestInstantiate:
    def test_it_creates_a_loadable_study_under_the_root(self, tmp_path):
        target = templates.instantiate("transient_heat", "my_run", tmp_path)
        assert target == tmp_path / "my_run"
        study = Study.load(target)
        assert study.name == "my_run"
        assert study.executioner["type"] == "Transient"

    def test_an_existing_study_is_not_overwritten(self, tmp_path):
        templates.instantiate("plate_conduction", "mine", tmp_path)
        with pytest.raises(templates.TemplateError, match="already exists"):
            templates.instantiate("cantilever_beam", "mine", tmp_path)

    @pytest.mark.parametrize("name", [".", "..", "a b", "a/b", ""])
    def test_bad_names_are_refused_before_anything_is_written(self, tmp_path, name):
        with pytest.raises(StudyError):
            templates.instantiate("plate_conduction", name, tmp_path)
        assert list(tmp_path.iterdir()) == []

    def test_the_name_rule_is_the_schemas(self):
        schema = json.loads(study_mod.SCHEMA_PATH.read_text(encoding="utf-8"))
        assert schema["properties"]["name"]["pattern"] == study_mod.STUDY_NAME_PATTERN


class TestCli:
    def test_templates_lists_them(self, capsys):
        assert cli.main(["templates"]) == 0
        out = capsys.readouterr().out
        assert "channel_flow" in out and "Navier-Stokes" in out

    def test_new_creates_a_study(self, tmp_path, capsys):
        assert cli.main(["new", "plate_conduction", "p1", "--studies-root", str(tmp_path)]) == 0
        assert (tmp_path / "p1" / "study.json").is_file()

    def test_new_with_an_unknown_template_is_a_message_not_a_traceback(self, tmp_path, capsys):
        assert cli.main(["new", "nope", "p1", "--studies-root", str(tmp_path)]) == 2
        assert "no template named 'nope'" in capsys.readouterr().err

    def _root_with_syntax(self, tmp_path):
        import gzip
        from pathlib import Path

        from moosebridge.core import syntax

        syntax._LOADED.clear()
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "syntax_excerpt.json"
        target = syntax.cache_path(tmp_path)
        target.parent.mkdir(parents=True)
        with gzip.open(target, "wt", encoding="utf-8") as handle:
            handle.write(fixture.read_text(encoding="utf-8"))
        return tmp_path

    def test_syntax_show_prints_an_objects_parameters(self, tmp_path, capsys):
        root = self._root_with_syntax(tmp_path)
        code = cli.main(["syntax", "show", "BCs/x", "DirichletBC", "--studies-root", str(root)])
        out = capsys.readouterr().out
        assert code == 0
        assert "* boundary (boundary)" in out
        assert "* value (real)" in out

    def test_syntax_search_finds_an_object(self, tmp_path, capsys):
        root = self._root_with_syntax(tmp_path)
        assert cli.main(["syntax", "search", "dirichlet", "--studies-root", str(root)]) == 0
        assert "BCs/*  type = DirichletBC" in capsys.readouterr().out

    def test_syntax_show_on_an_unknown_block_is_a_message(self, tmp_path, capsys):
        root = self._root_with_syntax(tmp_path)
        assert cli.main(["syntax", "show", "Kernals", "--studies-root", str(root)]) == 2
        assert "MOOSE has no block [Kernals]" in capsys.readouterr().err

    def test_syntax_without_a_fetched_dump_would_fetch_so_it_needs_docker(self, tmp_path, monkeypatch, capsys):
        """`show`/`search` fetch on first use; without the pinned image that is refused
        cleanly rather than starting a pull."""
        from moosebridge.core import platform, syntax

        syntax._LOADED.clear()
        monkeypatch.setattr(platform, "docker_available", lambda: False)
        assert cli.main(["syntax", "show", "--studies-root", str(tmp_path)]) == 2
        assert "no usable docker client" in capsys.readouterr().err
