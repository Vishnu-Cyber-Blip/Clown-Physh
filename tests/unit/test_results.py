"""Results loading and reporting, against fixture files rather than a real solve."""

from __future__ import annotations

import pytest

from moosebridge.core.results import exodus, report

# A real steady-state MOOSE CSV: two rows, the initial state and the solved state.
PLATE_CSV = "time,T_max,T_min\n0,0,0\n1,500,300\n"

CONVERGED_LOG = """\
 0 Nonlinear |R| = \x1b[32m2.773986e+04\x1b[39m
      0 Linear |R| = 2.773986e+04
      1 Linear |R| = 2.815961e-11
 1 Nonlinear |R| = \x1b[32m3.849471e-11\x1b[39m
\x1b[32m Solve Converged!\x1b[39m
"""

FAILED_LOG = """\
*** ERROR ***
/mnt/d/studies/demo/runs/ts1/case.i:11.1:
missing required parameter 'Physics/SolidMechanics/QuasiStatic/all/displacements'
"""


@pytest.fixture
def finished_run(tmp_path):
    run = tmp_path / "ts1"
    run.mkdir()
    (run / "case.i").write_text("[Mesh]\n[]\n", encoding="utf-8")
    (run / "case_out.csv").write_text(PLATE_CSV, encoding="utf-8")
    (run / "case_out.e").write_bytes(b"\x00not really exodus")
    (run / "moose.log").write_text(CONVERGED_LOG, encoding="utf-8")
    return run


class TestFindOutputs:
    def test_locates_exodus_csv_and_log(self, finished_run):
        found = exodus.find_outputs(finished_run)
        assert found.exodus.name == "case_out.e"
        assert [p.name for p in found.csv_files] == ["case_out.csv"]
        assert found.log.name == "moose.log"
        assert found.complete

    def test_does_not_parse_the_exodus_file(self, finished_run):
        # Scope per CLAUDE.md section 3: locate it, leave reading fields to ParaVis. The
        # fixture is not valid NetCDF, and that must not matter.
        assert exodus.find_outputs(finished_run).exodus.is_file()

    def test_restart_files_are_not_mistaken_for_the_result(self, finished_run):
        (finished_run / "case_out.e-s002").write_bytes(b"\x00")
        found = exodus.find_outputs(finished_run)
        assert found.exodus.name == "case_out.e"
        assert [p.name for p in found.exodus_restarts] == ["case_out.e-s002"]

    def test_empty_run_is_reported_as_incomplete(self, tmp_path):
        empty = tmp_path / "ts2"
        empty.mkdir()
        found = exodus.find_outputs(empty)
        assert not found.complete
        assert found.exodus is None

    def test_missing_directory_raises(self, tmp_path):
        with pytest.raises(exodus.ResultsError, match="no run directory"):
            exodus.find_outputs(tmp_path / "absent")


class TestReadCsv:
    def test_parses_numbers(self, finished_run):
        rows = exodus.read_postprocessor_csv(finished_run / "case_out.csv")
        assert rows[-1] == {"time": 1.0, "T_max": 500.0, "T_min": 300.0}

    def test_final_values_takes_the_last_row(self, finished_run):
        # A Steady solve still writes time = 0 first; the last row is the answer.
        assert exodus.final_values(finished_run)["T_max"] == 500.0

    def test_no_csv_mentions_the_outputs_block(self, tmp_path):
        run = tmp_path / "ts3"
        run.mkdir()
        with pytest.raises(exodus.ResultsError, match=r"csv = true"):
            exodus.final_values(run)

    def test_header_only_csv_raises(self, tmp_path):
        run = tmp_path / "ts4"
        run.mkdir()
        (run / "out.csv").write_text("time,T_max\n", encoding="utf-8")
        with pytest.raises(exodus.ResultsError, match="no data rows"):
            exodus.final_values(run)


class TestParseLog:
    def test_detects_convergence_through_ansi_colour(self, finished_run):
        # MOOSE colours "Solve Converged!" green; matching the raw text misses it.
        summary = report.parse_log(finished_run / "moose.log")
        assert summary.converged is True
        assert summary.had_error is False

    def test_reads_the_final_nonlinear_residual(self, finished_run):
        summary = report.parse_log(finished_run / "moose.log")
        assert summary.nonlinear_iterations == 1
        assert summary.final_residual == pytest.approx(3.849471e-11)

    def test_detects_failure_and_quotes_the_message(self, tmp_path):
        log = tmp_path / "moose.log"
        log.write_text(FAILED_LOG, encoding="utf-8")
        summary = report.parse_log(log)
        assert summary.had_error
        assert "missing required parameter" in summary.error_excerpt

    def test_absent_log_gives_an_empty_summary(self, tmp_path):
        summary = report.parse_log(tmp_path / "nope.log")
        assert summary.converged is None


class TestSummarise:
    def test_a_good_run_is_ok(self, finished_run):
        assert report.summarise(finished_run).ok

    def test_a_run_without_results_is_not_ok(self, tmp_path):
        run = tmp_path / "ts5"
        run.mkdir()
        (run / "moose.log").write_text(FAILED_LOG, encoding="utf-8")
        summary = report.summarise(run)
        assert not summary.ok
        assert summary.postprocessors == {}

    def test_format_mentions_status_and_values(self, finished_run):
        text = report.format_report(report.summarise(finished_run))
        assert "converged" in text
        assert "T_max" in text
        assert "500" in text
        assert "ParaVis" in text
