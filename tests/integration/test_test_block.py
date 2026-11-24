"""The test block: one SALOME mesh, every kind of simulation (tests/examples/06_test_block).

The block exists so that all the physics the bridge reaches can be tried on one mesh that
really came out of SMESH. These tests hold it to that: the mesh converts with every group
name intact, MOOSE reads the names back, and each of the five cases solves on it.

The values were measured on the first run in the pinned container (2026-11-16). As
everywhere, they pin the bridge's plumbing, not MOOSE's accuracy (CLAUDE.md section 2.7).
Each one is chosen to be a value that would be *different* if the case had quietly
degenerated — a uniform temperature, a lost coupling, a steady answer from a transient run.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
from pathlib import Path

import pytest

from moosebridge import cli
from moosebridge.core import workflow
from moosebridge.core.mesh import convert
from moosebridge.core.results import report
from moosebridge.core.runner import docker as docker_runner

pytestmark = pytest.mark.docker

BLOCK = Path(__file__).resolve().parents[1] / "examples" / "06_test_block"

EXPECTED = {
    "heat": {"T_max": 500.0, "T_min": 300.0, "T_avg": 400.0},
    "structural": {"tip_disp_y": -4.6532351934111e-4, "vonmises_max": 2.0196062033884e7},
    # Zero here would mean the thermal-expansion coupling was lost (decision D13).
    "thermal_expansion": {"T_max": 500.0, "disp_x_max": 1.2330950220694e-3},
    # 400 here would mean the time term was dropped and the steady answer returned.
    "transient_heat": {"T_max": 500.0, "T_min": 300.0, "T_avg": 392.06987929518},
    # Above the inlet velocity of 1: the no-slip walls have slowed the edges of the duct.
    "duct_flow": {"vel_x_max": 1.6361221625015, "pressure_max": 6.2019125217059},
}

FACES = {"left": (0, 0.0), "right": (0, 1.0), "bottom": (1, 0.0), "top": (1, 0.2),
         "back": (2, 0.0), "front": (2, 0.2)}


def _setup_module():
    spec = importlib.util.spec_from_file_location("setup_cases", BLOCK / "setup_cases.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def block_case(request, studies_root, tmp_path_factory):
    """One case, set up by the block's own setup script, under a test-only name."""
    setup = _setup_module()
    scratch = studies_root / "_test_block"
    scratch.mkdir(exist_ok=True)
    target = setup.create(request.param, scratch)
    try:
        yield request.param, target
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_every_case_has_an_expected_result():
    assert set(_setup_module().case_names()) == set(EXPECTED)


@pytest.mark.parametrize("block_case", ["heat"], indirect=True)
def test_the_mesh_keeps_every_group_and_moose_reads_them_back(block_case, studies_root):
    """Section 2.4 on the mesh everything else here depends on."""
    _case, study_dir = block_case
    exodus = workflow.prepare_mesh(study_dir)

    names = convert.group_names(exodus)
    assert names["blocks"] == ["block"]
    assert set(names["sidesets"]) == set(FACES)
    assert names["nodesets"] == ["anchor"]

    output = docker_runner.mesh_info(exodus, studies_root)
    assert set(re.findall(r"Sideset\s+\d+\s+\(([^)]*)\)", output)) == set(FACES)
    volume = re.search(r"Global mesh volume\s*=\s*(\S+)", output)
    assert float(volume.group(1)) == pytest.approx(0.04, rel=1e-6)


@pytest.mark.parametrize("block_case", ["heat"], indirect=True)
def test_each_face_name_is_on_the_face_it_names(block_case):
    """`left` must be the x = 0 face, not merely a face called left."""
    _case, study_dir = block_case
    data = convert.read_med(study_dir / "mesh" / "block.med")
    flat = [(block, row) for block in data.blocks for row in block.connectivity]
    for sideset in data.sidesets:
        axis, value = FACES[sideset.name]
        for element_index, side_number in sideset.pairs:
            block, row = flat[element_index]
            for local in block.element_type.sides[side_number - 1]:
                assert data.points[int(row[local])][axis] == pytest.approx(value, abs=1e-9)


@pytest.mark.parametrize("block_case", sorted(EXPECTED), indirect=True)
def test_case_solves_on_the_block(block_case, studies_root):
    case, study_dir = block_case
    code = cli.main(["run", str(study_dir), "--studies-root", str(studies_root), "--quiet"])
    assert code == 0, "see the run's moose.log"

    summary = report.summarise(sorted((study_dir / "runs").iterdir())[0])
    assert summary.log.converged is True
    for key, want in EXPECTED[case].items():
        assert summary.postprocessors[key] == pytest.approx(want, rel=1e-6)
