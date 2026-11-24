"""Phase 5 against the real container: templates solve, MOOSE judges inputs, syntax reads.

Three claims that only the pinned image can back:

1. **Every shipped template solves.** A template is offered as a known-good starting point,
   so each is solved here rather than trusted. The values were measured on the first run;
   as everywhere, they pin the bridge's plumbing, not MOOSE's accuracy (section 2.7).
2. **MOOSE's own input check accepts good input and refuses bad input** with a message a
   user can act on, leaving no run folder behind.
3. **The syntax reader agrees with the real dump**: fetched whole, it draws no advisories
   on any template or example that is known to solve.
"""

from __future__ import annotations

import json
import shutil

import pytest

from moosebridge import cli
from moosebridge.core import physics, syntax, templates, workflow
from moosebridge.core.inputgen import hit_writer
from moosebridge.core.results import report
from moosebridge.core.study import Study

pytestmark = pytest.mark.docker

#: Measured in idaholab/moose@sha256:47fc6c5b..., 2026-11-15.
EXPECTED = {
    "plate_conduction": {"T_max": 500.0, "T_min": 300.0},
    "cantilever_beam": {"tip_disp_y": -1.711592533843e-3, "vonmises_max": 3.9958886048833e7},
    "thermal_expansion_bar": {"disp_x_max": 1.2084644126723e-3},
    # Transient: 20 steps of 10 s. T_avg is the value that shows the time term is live —
    # the steady answer for this plate would be 400.
    "transient_heat": {"T_max": 500.0, "T_min": 300.0, "T_avg": 392.06987929518},
    # Fluids, with no plugin: the Navier-Stokes Physics block in verbatim `blocks`.
    "channel_flow": {"vel_x_max": 1.457260902819, "pressure_max": 1.049172432696},
    # The 3D counterpart. Same numbers as the test block's duct_flow case, which solves the
    # same problem on a mesh from SMESH — agreement between the two is evidence that the
    # mesh bridge changed nothing it should not have.
    "duct_flow": {"vel_x_max": 1.6361221625015, "pressure_max": 6.2019125217059},
}


@pytest.fixture
def from_template(request, studies_root):
    name = f"_test_tpl_{request.param}"
    shutil.rmtree(studies_root / name, ignore_errors=True)
    try:
        yield request.param, templates.instantiate(request.param, name, studies_root)
    finally:
        shutil.rmtree(studies_root / name, ignore_errors=True)


def test_every_shipped_template_has_an_expected_result():
    """A template added without a measured result would be shipped unsolved."""
    assert {t.name for t in templates.list_templates()} == set(EXPECTED)


@pytest.mark.parametrize("from_template", sorted(EXPECTED), indirect=True)
def test_template_solves(from_template, studies_root):
    name, study_dir = from_template
    code = cli.main(["run", str(study_dir), "--studies-root", str(studies_root), "--quiet"])
    assert code == 0, "see the run's moose.log"

    summary = report.summarise(sorted((study_dir / "runs").iterdir())[0])
    assert summary.log.converged is True
    for key, want in EXPECTED[name].items():
        assert summary.postprocessors[key] == pytest.approx(want, rel=1e-6)


@pytest.mark.parametrize("from_template", ["transient_heat"], indirect=True)
def test_a_transient_run_reports_its_time_steps(from_template, studies_root):
    _name, study_dir = from_template
    cli.main(["run", str(study_dir), "--studies-root", str(studies_root), "--quiet"])
    summary = report.summarise(sorted((study_dir / "runs").iterdir())[0])
    assert summary.log.time_steps == 20
    assert summary.postprocessors["time"] == pytest.approx(200.0)


@pytest.mark.parametrize("from_template", ["transient_heat"], indirect=True)
def test_check_accepts_a_good_study_and_leaves_nothing_behind(from_template, studies_root, capsys):
    _name, study_dir = from_template
    assert cli.main(["check", str(study_dir), "--studies-root", str(studies_root)]) == 0
    assert "input accepted by MOOSE" in capsys.readouterr().out
    assert not (study_dir / "runs").exists()
    assert not (study_dir / "_check").exists()


@pytest.mark.parametrize("from_template", ["transient_heat"], indirect=True)
def test_moose_refuses_a_bad_block_before_solving(from_template, studies_root, capsys):
    """An object type MOOSE does not have: valid HIT, round-trips perfectly, cannot run.

    Only MOOSE can catch this in general, which is why its check is the one that decides.
    """
    _name, study_dir = from_template
    raw = json.loads((study_dir / "study.json").read_text(encoding="utf-8"))
    raw["blocks"]["Kernels"]["storage"]["type"] = "HeatConductionTimeDerivitive"
    (study_dir / "study.json").write_text(json.dumps(raw), encoding="utf-8")

    code = cli.main(["run", str(study_dir), "--studies-root", str(studies_root), "--quiet"])
    err = capsys.readouterr().err
    assert code == 2
    assert "MOOSE refused the input before solving" in err
    assert "HeatConductionTimeDerivitive" in err
    assert list((study_dir / "runs").iterdir()) == [], "a refused input must leave no run folder"


@pytest.fixture(scope="module")
def moose_syntax(studies_root):
    """The whole dump, fetched once (about half a minute) if this host has no cache yet."""
    return syntax.load(studies_root)


def test_the_real_dump_has_the_blocks_the_bridge_writes(moose_syntax):
    assert {"Kernels", "BCs", "Materials", "Physics", "Executioner", "FunctorMaterials"} <= set(
        moose_syntax.top_blocks()
    )
    assert "ComputeThermalExpansionEigenstrain" in moose_syntax.object_types(["Materials", "x"])
    assert "Flow" in moose_syntax.fixed_children(["Physics", "NavierStokes"])


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_no_advisories_on_a_template_that_solves(moose_syntax, name):
    """The reader's own regression test: advice on a working input is a false alarm."""
    study = templates.load(name)
    root = hit_writer.build(study, physics.plugins_for(study.physics))
    assert moose_syntax.check_tree(root) == []


@pytest.mark.parametrize("from_template", ["transient_heat"], indirect=True)
def test_the_reader_and_moose_agree_on_a_bad_type(moose_syntax, from_template):
    _name, study_dir = from_template
    study = Study.load(study_dir)
    study.blocks["Kernels"]["storage"]["type"] = "HeatConductionTimeDerivitive"
    advice = moose_syntax.check_tree(hit_writer.build(study, []))
    assert any("HeatConductionTimeDerivative" in line for line in advice), advice
