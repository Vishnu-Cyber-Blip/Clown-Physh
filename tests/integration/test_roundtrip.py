"""Section 2.3's round-trip requirement, satisfied the way decision D2 specifies.

``pyhit`` cannot run on the host, so the generated file is parsed **inside the container**
with the ``pyhit`` that ships beside the pinned ``moose-opt``. That checks the file against
the exact parser the solver will use, which is stronger than any host-side parse.
"""

from __future__ import annotations

import pytest

from moosebridge import __version__
from moosebridge.core import physics
from moosebridge.core.inputgen import hit_writer, verify
from moosebridge.core.study import Study

pytestmark = pytest.mark.docker

EXAMPLE_NAMES = ["01_plate_conduction", "02_cantilever_beam", "03_thermal_expansion_bar"]


@pytest.mark.parametrize("staged_study", EXAMPLE_NAMES, indirect=True)
def test_generated_input_round_trips(staged_study, studies_root):
    study = Study.load(staged_study)
    plugins = physics.plugins_for(study.physics)
    tree = hit_writer.build(study, plugins)

    input_file = staged_study / "input" / "case.i"
    hit_writer.write(study, plugins, input_file, __version__)

    result = verify.roundtrip(input_file, expected=tree, studies_root=studies_root)

    assert result.stable
    assert [node["name"] for node in result.tree] == [
        child.name for child in tree.children
    ]


@pytest.mark.parametrize("staged_study", ["02_cantilever_beam"], indirect=True)
def test_verifier_cleans_up_after_itself(staged_study, studies_root):
    study = Study.load(staged_study)
    plugins = physics.plugins_for(study.physics)
    input_file = hit_writer.write(
        study, plugins, staged_study / "input" / "case.i", __version__
    )

    verify.roundtrip(input_file, studies_root=studies_root)

    # Section 2.6: no hidden state. Only the input should remain.
    assert sorted(p.name for p in input_file.parent.iterdir()) == ["case.i"]


@pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
def test_a_tree_mismatch_is_detected(staged_study, studies_root):
    """The verifier must compare *meaning*, not merely confirm the file parses."""
    study = Study.load(staged_study)
    plugins = physics.plugins_for(study.physics)
    input_file = hit_writer.write(
        study, plugins, staged_study / "input" / "case.i", __version__
    )

    # A tree the file does not match.
    wrong = hit_writer.build(study, plugins)
    wrong.children.append(hit_writer.block_from_mapping("Debug", {"show_actions": True}))

    with pytest.raises(verify.VerificationError, match="writer intended"):
        verify.roundtrip(input_file, expected=wrong, studies_root=studies_root)


@pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
def test_unparseable_input_is_reported(staged_study, studies_root):
    broken = staged_study / "input" / "case.i"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("[Mesh]\n  type = GeneratedMesh\n", encoding="utf-8")  # no []

    with pytest.raises(verify.VerificationError):
        verify.roundtrip(broken, studies_root=studies_root)
