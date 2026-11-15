"""Phase 1's exit criterion: examples 01 and 02 run to completion via the CLI.

The expected values below were measured in the pinned container while this work was
planned, from inputs equivalent to the ones these studies generate. They are therefore a
real regression target rather than a restatement of whatever the code happens to produce.

Section 2.7 still applies: these assertions pin the *bridge's plumbing* — that the solve
ran, wrote its outputs, and that the numbers reaching the report are the ones MOOSE
produced. They are not a check on MOOSE's accuracy.
"""

from __future__ import annotations

import pytest

from moosebridge import cli
from moosebridge.core.results import exodus, report

pytestmark = pytest.mark.docker

#: Measured in the container: idaholab/moose@sha256:47fc6c5b..., commit 167ee97d.
EXPECTED = {
    "01_plate_conduction": {"T_max": 500.0, "T_min": 300.0},
    "02_cantilever_beam": {
        "tip_disp_y": -1.711592533843e-3,
        "vonmises_max": 3.9958886048833e7,
    },
    # Phase 4. Conduction and elasticity in one input, coupled by thermal expansion. A
    # non-zero disp_x_max is the plumbing check that matters: with `eigenstrain_names`
    # missing from the action the solve still converges, and this value is exactly 0.
    "03_thermal_expansion_bar": {
        "T_max": 500.0,
        "T_min": 300.0,
        "disp_x_max": 1.2084644126723e-3,
        "vonmises_max": 3.042615082798e7,
    },
    # Phase 3. The dock's own recorded output, solved — until now only its JSON was
    # compared against the builder, and nothing ran it (audit T1).
    "05_plate_from_dock": {"T_max": 500.0, "T_min": 300.0},
    # Phase 2. Same physics and the same answer as example 01, on a mesh that came from
    # SMESH via MED with every BC bound to a real group name — so an identical result here
    # is evidence the mesh bridge changed nothing it should not have.
    "04_plate_from_smesh": {"T_max": 500.0, "T_min": 300.0},
}


@pytest.mark.parametrize("staged_study", sorted(EXPECTED), indirect=True)
def test_example_runs_to_completion(staged_study, studies_root):
    code = cli.main(["run", str(staged_study), "--studies-root", str(studies_root), "--quiet"])
    assert code == 0, "CLI reported failure; see the run's moose.log"

    runs = sorted((staged_study / "runs").iterdir())
    assert len(runs) == 1
    run_dir = runs[0]

    summary = report.summarise(run_dir)
    assert summary.log.converged is True
    assert not summary.log.had_error

    # The run directory must be self-contained: MOOSE writes beside the input, so the
    # input is copied in and solved there (decision D6).
    names = {path.name for path in run_dir.iterdir()}
    assert "case.i" in names
    assert "moose.log" in names
    assert summary.outputs.exodus is not None
    assert summary.outputs.csv_files

    expected = EXPECTED[staged_study.name.removeprefix("_test_")]
    for key, want in expected.items():
        assert summary.postprocessors[key] == pytest.approx(want, rel=1e-6)


@pytest.mark.parametrize("staged_study", ["03_thermal_expansion_bar"], indirect=True)
def test_thermal_expansion_also_solves_with_finite_strain(staged_study, studies_root):
    """FINITE strain with thermal expansion, measured rather than assumed to work."""
    import json

    raw = json.loads((staged_study / "study.json").read_text(encoding="utf-8"))
    raw["physics"][0]["strain"] = "FINITE"
    (staged_study / "study.json").write_text(json.dumps(raw), encoding="utf-8")

    code = cli.main(["run", str(staged_study), "--studies-root", str(studies_root), "--quiet"])
    assert code == 0
    summary = report.summarise(sorted((staged_study / "runs").iterdir())[0])
    assert summary.log.converged is True
    assert summary.postprocessors["disp_x_max"] == pytest.approx(1.2099060225528e-3, rel=1e-6)


@pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
def test_outputs_are_owned_by_the_host_user(staged_study, studies_root):
    """``--user`` keeps results owned by us, not root (container contract section 3)."""
    import os

    cli.main(["run", str(staged_study), "--studies-root", str(studies_root), "--quiet"])
    run_dir = sorted((staged_study / "runs").iterdir())[0]
    found = exodus.find_outputs(run_dir)

    assert found.exodus.stat().st_uid == os.getuid()


@pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
def test_dry_run_generates_and_verifies_without_solving(staged_study, studies_root):
    code = cli.main(
        ["run", str(staged_study), "--studies-root", str(studies_root), "--dry-run"]
    )
    assert code == 0
    assert (staged_study / "input" / "case.i").is_file()
    assert not (staged_study / "runs").exists()


@pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
def test_two_runs_get_separate_directories(staged_study, studies_root):
    args = ["run", str(staged_study), "--studies-root", str(studies_root), "--quiet", "--no-verify"]
    assert cli.main(args) == 0
    assert cli.main(args) == 0

    runs = sorted((staged_study / "runs").iterdir())
    assert len(runs) == 2, "a second run must not overwrite the first (section 2.6)"


@pytest.mark.parametrize("staged_study", ["02_cantilever_beam"], indirect=True)
def test_a_rejected_study_fails_before_solving(staged_study, studies_root):
    """A study the physics plugin rejects must never reach the solver."""
    import json

    raw = json.loads((staged_study / "study.json").read_text(encoding="utf-8"))
    raw["bcs"] = [bc for bc in raw["bcs"] if bc["name"] != "fix_z"]
    (staged_study / "study.json").write_text(json.dumps(raw), encoding="utf-8")

    code = cli.main(["run", str(staged_study), "--studies-root", str(studies_root), "--quiet"])
    assert code == 3
    assert not (staged_study / "runs").exists()
