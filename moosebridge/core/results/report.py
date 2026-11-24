"""Summarise a run: final postprocessor values plus what the log says (section 3, 7).

Section 2.7 is the boundary here. This module reports what MOOSE produced — final
postprocessor values, whether the solve converged, how many steps it took. It does not
compare against an analytical solution, compute an error norm, or judge whether a number
is right. MOOSE's results are trusted as-is.

Section 7 also wants the log parsed for progress: the ``Time Step`` and nonlinear residual
lines are what the Phase 3 UI will tail, so the parser for them lives here rather than in
the GUI layer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .exodus import RunOutputs, ResultsError, final_values, find_outputs, subapp_final_values

#: " Solve Converged!" / " Solve Did NOT Converge!"
_CONVERGED = re.compile(r"Solve Converged!")
_NOT_CONVERGED = re.compile(r"Solve Did NOT Converge!")
#: "Time Step 3, time = 0.3"
_TIME_STEP = re.compile(r"^Time Step\s+(\d+)", re.MULTILINE)
#: " 2 Nonlinear |R| = 1.234e-09"
_NONLINEAR = re.compile(r"^\s*(\d+)\s+Nonlinear \|R\| = \s*(\S+)", re.MULTILINE)
_ERROR = re.compile(r"\*\*\* ERROR \*\*\*")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    """Remove the colour codes MOOSE writes into its log.

    Needed by anything that is not a terminal: the parser below, and the dock's log pane,
    which would otherwise show ``\\x1b[32m`` around every residual.
    """
    return _ANSI.sub("", text)


@dataclass
class LogSummary:
    converged: Optional[bool] = None
    time_steps: int = 0
    nonlinear_iterations: Optional[int] = None
    final_residual: Optional[float] = None
    had_error: bool = False
    error_excerpt: str = ""


@dataclass
class RunReport:
    run_dir: Path
    outputs: RunOutputs
    log: LogSummary = field(default_factory=LogSummary)
    postprocessors: Dict[str, float] = field(default_factory=dict)
    #: Final values per sub-app instance, e.g. ``{"thermo0": {...}}`` (decision D17).
    subapp_postprocessors: Dict[str, Dict[str, float]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """True when the solver converged and left results behind."""
        return bool(self.log.converged) and not self.log.had_error and self.outputs.complete


def parse_log(path: Path) -> LogSummary:
    """Pull convergence and progress out of ``moose.log``.

    ANSI colour codes are stripped first — MOOSE colours "Solve Converged!" green, so a
    naive match against the raw bytes misses it.
    """
    path = Path(path)
    if not path.is_file():
        return LogSummary()

    raw = path.read_text(encoding="utf-8", errors="replace")
    text = strip_ansi(raw)

    summary = LogSummary()
    if _NOT_CONVERGED.search(text):
        summary.converged = False
    elif _CONVERGED.search(text):
        summary.converged = True

    steps = _TIME_STEP.findall(text)
    summary.time_steps = int(steps[-1]) if steps else 0

    nonlinear = _NONLINEAR.findall(text)
    if nonlinear:
        summary.nonlinear_iterations = int(nonlinear[-1][0])
        try:
            summary.final_residual = float(nonlinear[-1][1])
        except ValueError:
            summary.final_residual = None

    if _ERROR.search(text):
        summary.had_error = True
        summary.error_excerpt = _error_excerpt(text)

    return summary


def error_excerpt(text: str, lines: int = 6) -> str:
    """The first few lines after ``*** ERROR ***``, which carry the actual message.

    MOOSE follows the message with a C++ stack trace; that is cut off, since it says
    nothing a user of the bridge can act on.
    """
    match = _ERROR.search(text)
    if not match:
        return ""
    useful: List[str] = []
    for line in text[match.end() :].splitlines():
        if line.startswith("Stack frames:"):
            break
        if line.strip():
            useful.append(line.rstrip())
        if len(useful) >= lines:
            break
    return "\n".join(useful)


_error_excerpt = error_excerpt


def summarise(run_dir: Path) -> RunReport:
    """Inventory, log summary and final postprocessor values for one run."""
    run_dir = Path(run_dir)
    outputs = find_outputs(run_dir)
    report = RunReport(run_dir=run_dir, outputs=outputs)

    if outputs.log is not None:
        report.log = parse_log(outputs.log)

    try:
        report.postprocessors = final_values(run_dir)
    except ResultsError:
        # A failed run has no CSV. The log summary is what the caller needs then.
        report.postprocessors = {}
    try:
        report.subapp_postprocessors = subapp_final_values(run_dir)
    except ResultsError:
        report.subapp_postprocessors = {}

    return report


def _postprocessor_table(lines: List[str], row: Dict[str, float], title: str) -> None:
    """Append one table of final values, headed by the step they belong to."""
    values = {k: v for k, v in row.items() if k != "time"}
    if not values:
        return
    lines.append("")
    final_time = row.get("time")
    heading = f"{title} (final step):"
    if final_time is not None:
        heading = f"{title} (final step, time = {final_time:g}):"
    lines.append(heading)
    width = max(len(name) for name in values)
    for name, value in values.items():
        if isinstance(value, float):
            lines.append(f"  {name:<{width}}  {value:.6g}")
        else:
            lines.append(f"  {name:<{width}}  {value}")


def format_report(report: RunReport) -> str:
    """A short plain-text summary for the CLI."""
    lines: List[str] = []
    status = (
        "converged"
        if report.log.converged
        else "DID NOT CONVERGE"
        if report.log.converged is False
        else "unknown"
    )
    lines.append(f"run:    {report.run_dir}")
    lines.append(f"solve:  {status}")

    if report.log.nonlinear_iterations is not None:
        detail = f"  nonlinear iterations: {report.log.nonlinear_iterations}"
        if report.log.final_residual is not None:
            detail += f", final |R| = {report.log.final_residual:.3e}"
        lines.append(detail)
    if report.log.time_steps:
        lines.append(f"  time steps: {report.log.time_steps}")

    if report.outputs.exodus is not None:
        lines.append(f"exodus: {report.outputs.exodus.name}  (open in ParaVis)")
    for path in report.outputs.csv_files:
        lines.append(f"csv:    {path.name}")
    for label, path in sorted(report.outputs.subapp_exodus.items()):
        lines.append(f"exodus: {path.name}  (sub-app {label})")

    # `time` is the CSV's own first column, not something [Postprocessors] declared, so it
    # is reported as the step it belongs to rather than listed as a postprocessor.
    _postprocessor_table(lines, report.postprocessors, "postprocessors")
    for label, values in sorted(report.subapp_postprocessors.items()):
        _postprocessor_table(lines, values, f"sub-app {label} postprocessors")

    if report.log.had_error:
        lines.append("")
        lines.append("MOOSE reported an error:")
        for line in report.log.error_excerpt.splitlines():
            lines.append(f"  {line}")

    return "\n".join(lines)
