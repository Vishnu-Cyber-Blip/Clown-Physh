"""`core/syntax.py` against a recorded excerpt of the real dump.

`tests/fixtures/syntax_excerpt.json` was cut from the pinned image's own
`moose-opt --json` output (2026-11-15), already in the reduced shape `syntax.slim` writes.
So these assert against what MOOSE actually says rather than a hand-made imitation of it —
the same reason the MED fixtures came out of real SMESH. The container tests fetch the
whole dump and check the reader against it.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from moosebridge.core import syntax
from moosebridge.core.inputgen import hit_writer as hw

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "syntax_excerpt.json"


@pytest.fixture(scope="module")
def moose() -> syntax.Syntax:
    return syntax.read(FIXTURE)


def tree(mapping) -> hw.HitBlock:
    root = hw.HitBlock("")
    for name, body in mapping.items():
        root.children.append(hw.block_from_mapping(name, body))
    return root


class TestExtractAndSlim:
    RAW = (
        "\n*** Deprecation Warning ***\nnoise before the payload\n"
        "**START JSON DATA**\n"
        + json.dumps(
            {
                "blocks": {
                    "Kernels": {
                        "star": {
                            "actions": {
                                "AddKernelAction": {
                                    "parameters": {
                                        "isObjectAction": {
                                            "cpp_type": "bool", "basic_type": "Boolean",
                                            "default": "1", "description": "x",
                                            "file_info": {"a": 1},
                                        },
                                        "old": {"cpp_type": "bool", "deprecated": True},
                                    },
                                    "tasks": {},
                                }
                            },
                            "subblock_types": {
                                "Diffusion": {
                                    "description": "The Laplacian operator",
                                    "file_info": {"x": 1},
                                    "parameters": {
                                        "variable": {
                                            "cpp_type": "NonlinearVariableName",
                                            "basic_type": "String", "required": True,
                                            "options": "", "description": "the variable",
                                            "group_name": "",
                                        }
                                    },
                                }
                            },
                        }
                    }
                },
                "global": {},
            }
        )
        + "\n**END JSON DATA**\n"
    )

    def test_the_payload_is_taken_from_between_the_markers(self):
        """The dump is not pure JSON: warnings come first. Measured, not assumed."""
        data = syntax.extract_json(self.RAW)
        assert list(data["blocks"]) == ["Kernels"]

    def test_output_without_markers_is_refused_with_a_reason(self):
        with pytest.raises(syntax.SyntaxUnavailable, match="START JSON DATA"):
            syntax.extract_json('{"blocks": {}}')

    def test_slim_keeps_what_forms_need_and_drops_the_rest(self):
        reduced = syntax.slim(syntax.extract_json(self.RAW))
        star = reduced["blocks"]["Kernels"]["star"]
        # `subblock_types` and `types` answer the same question, so they are one key.
        assert list(star["types"]) == ["Diffusion"]
        variable = star["types"]["Diffusion"]["parameters"]["variable"]
        assert variable == {
            "cpp_type": "NonlinearVariableName",
            "basic_type": "String",
            "required": True,
            "description": "the variable",
        }
        # Action parameters become the block's own; deprecated ones are dropped.
        assert list(star["params"]) == ["isObjectAction"]
        assert "file_info" not in json.dumps(reduced)

    def test_a_dump_without_blocks_is_refused(self):
        with pytest.raises(syntax.SyntaxUnavailable, match="no 'blocks'"):
            syntax.slim({"global": {}})


class TestNavigation:
    def test_top_level_blocks(self, moose):
        assert {"Kernels", "BCs", "Executioner", "Mesh"} <= set(moose.top_blocks())

    def test_any_named_child_resolves_through_the_star_node(self, moose):
        assert moose.node(["Kernels", "whatever_i_called_it"]) is not None
        assert "Diffusion" in moose.object_types(["Kernels", "whatever_i_called_it"])

    def test_a_block_that_takes_type_itself(self, moose):
        assert {"Steady", "Transient"} <= set(moose.object_types(["Executioner"]))
        assert {"GeneratedMesh", "FileMesh"} <= set(moose.object_types(["Mesh"]))

    def test_fixed_children_are_found_before_the_star(self, moose):
        assert "TimeStepper" in moose.fixed_children(["Executioner"])
        assert "ConstantDT" in moose.object_types(["Executioner", "TimeStepper"])

    def test_an_unknown_block_is_none_not_an_error(self, moose):
        assert moose.node(["Kernals"]) is None
        assert moose.object_types(["Kernals"]) == []
        assert moose.parameters(["Kernals", "x"], "Diffusion") == {}


class TestParameters:
    def test_required_parameters_come_first(self, moose):
        params = list(moose.parameters(["BCs", "hot"], "DirichletBC").values())
        required = [p.required for p in params]
        assert required == sorted(required, reverse=True)
        assert {p.name for p in params if p.required} == {"boundary", "value", "variable"}

    def test_kinds_that_let_the_dock_offer_names_instead_of_free_text(self, moose):
        """Boundary, block and variable parameters are the section 2.4 contract showing
        up in the generic editor: their values must exist, so they can be picked."""
        params = moose.parameters(["BCs", "hot"], "DirichletBC")
        assert params["boundary"].kind == "boundary"
        assert params["boundary"].is_list
        assert params["variable"].kind == "variable"
        assert params["value"].kind == "real"
        assert moose.parameters(["Kernels", "k"], "Diffusion")["block"].kind == "block"

    def test_options_become_a_choice(self, moose):
        solve_type = moose.parameters(["Executioner"], "Transient")["solve_type"]
        assert solve_type.kind == "choice"
        assert "NEWTON" in solve_type.options

    def test_defaults_are_carried(self, moose):
        assert moose.parameters(["Mesh"], "GeneratedMesh")["nx"].default == "1"


class TestSearch:
    def test_a_name_match_comes_first(self, moose):
        hits = moose.search("dirichletbc")
        assert hits[0].type == "DirichletBC"
        assert hits[0].path == "BCs/*"
        assert "BCs/*  type = DirichletBC" == hits[0].label

    def test_descriptions_are_searched_too(self, moose):
        assert any(hit.type == "Diffusion" for hit in moose.search("laplacian"))

    def test_nothing_and_empty(self, moose):
        assert moose.search("zzzznotathing") == []
        assert moose.search("   ") == []

    def test_the_limit_is_respected(self, moose):
        assert len(moose.search("e", limit=3)) == 3


class TestAdvisories:
    """Advice, never a refusal: the dump knows syntax, not meaning (decision D14)."""

    GOOD = {
        "Mesh": {"type": "GeneratedMesh", "dim": 2, "nx": 4, "ny": 4},
        "Variables": {"T": {"initial_condition": 300.0}},
        "Kernels": {"diff": {"type": "Diffusion", "variable": "T"}},
        "BCs": {"hot": {"type": "DirichletBC", "variable": "T", "boundary": "left", "value": 1.0}},
        "Executioner": {"type": "Steady", "solve_type": "NEWTON"},
    }

    def test_a_correct_input_draws_no_advice(self, moose):
        assert moose.check_tree(tree(self.GOOD)) == []

    def test_a_missing_type_on_a_variable_is_not_reported(self, moose):
        """The dump lists `type` as required on [Variables/<x>], but MOOSE defaults it.
        Reporting it flagged every working example when first measured."""
        assert moose.check_tree(tree({"Variables": {"T": {}}})) == []

    def test_an_unknown_block_with_a_suggestion(self, moose):
        advice = moose.check_tree(tree({"Kernals": {"d": {"type": "Diffusion"}}}))
        assert len(advice) == 1
        assert advice[0].startswith("[Kernals] is not a block MOOSE knows — did you mean Kernels")

    def test_an_unknown_type_is_reported_once_not_once_per_parameter(self, moose):
        advice = moose.check_tree(
            tree({"Kernels": {"t": {"type": "TimeDerivitive", "variable": "T", "foo": 1}}})
        )
        assert len(advice) == 1
        assert "TimeDerivitive is not an object MOOSE offers here" in advice[0]
        assert "TimeDerivative" in advice[0]

    def test_an_unknown_and_a_missing_parameter(self, moose):
        advice = moose.check_tree(tree({"Kernels": {"d": {"type": "Diffusion", "varible": "T"}}}))
        assert any("has no parameter 'varible'" in a and "variable" in a for a in advice)
        assert any("missing required parameter 'variable'" in a for a in advice)

    def test_a_required_parameter_supplied_by_global_params_is_fine(self, moose):
        advice = moose.check_tree(
            tree({"GlobalParams": {"variable": "T", "anything": 1},
                  "Kernels": {"d": {"type": "Diffusion"}}})
        )
        assert advice == []

    def test_a_value_outside_the_allowed_options(self, moose):
        advice = moose.check_tree(tree({"Executioner": {"type": "Steady", "solve_type": "NEWTONN"}}))
        assert len(advice) == 1
        assert "solve_type = NEWTONN is not one of:" in advice[0]

    def test_options_are_matched_case_insensitively(self, moose):
        assert moose.check_tree(tree({"Executioner": {"type": "Steady", "solve_type": "newton"}})) == []

    def test_a_sub_block_the_parent_does_not_take(self, moose):
        advice = moose.check_tree(
            tree({"Executioner": {"type": "Transient", "TimeSteper": {"type": "ConstantDT", "dt": 1}}})
        )
        assert any("does not take a sub-block named 'TimeSteper'" in a for a in advice)
        assert any("TimeStepper" in a for a in advice)


class TestTheCache:
    def test_the_path_is_keyed_by_image_digest(self, tmp_path):
        """A moved pin must never read the old image's syntax."""
        a = syntax.cache_path(tmp_path, "idaholab/moose@sha256:aaaaaaaaaaaabbbb")
        b = syntax.cache_path(tmp_path, "idaholab/moose@sha256:ccccccccccccdddd")
        assert a.name == "syntax-aaaaaaaaaaaa.json.gz"
        assert a != b
        assert a.parent == tmp_path / ".moosebridge"

    def test_a_missing_cache_explains_how_to_get_it(self, tmp_path):
        with pytest.raises(syntax.SyntaxUnavailable, match="moosebridge syntax fetch"):
            syntax.load(tmp_path, fetch_if_missing=False)

    def test_a_gzipped_cache_reads_back(self, tmp_path):
        target = syntax.cache_path(tmp_path)
        target.parent.mkdir()
        with gzip.open(target, "wt", encoding="utf-8") as handle:
            handle.write(FIXTURE.read_text(encoding="utf-8"))
        loaded = syntax.load(tmp_path, fetch_if_missing=False)
        assert "Kernels" in loaded.top_blocks()

    def test_a_corrupt_cache_is_reported_not_raised_raw(self, tmp_path):
        bad = tmp_path / "syntax.json"
        bad.write_text("{not json", encoding="utf-8")
        with pytest.raises(syntax.SyntaxUnavailable, match="not a readable syntax file"):
            syntax.read(bad)

    def test_the_module_imports_no_salome(self):
        import sys

        assert not {"salome", "SMESH", "qtsalome"} & set(sys.modules)
