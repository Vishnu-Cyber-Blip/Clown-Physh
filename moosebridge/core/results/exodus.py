"""Locate a run's outputs and read its postprocessor CSV (CLAUDE.md section 3).

Scope is deliberately narrow. Section 3 describes this file as "locate outputs, read CSV
postprocessors", and that is all it does: the Exodus file is **found, not parsed**. Field
data is ParaVis's job — it reads MOOSE's Exodus natively, which is the whole reason the
project visualises there rather than reimplementing a reader. Keeping netCDF4 out of this
path also keeps core light (section 2.2).

Section 2.7 applies throughout: MOOSE's results are trusted as-is. Nothing here compares
against an analytical answer or judges accuracy.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

#: MOOSE's Exodus outputs: `case_out.e`, plus `case_out.e-s002`... for multi-step files.
EXODUS_SUFFIXES = (".e",)

#: MOOSE names its Exodus output after the input file: `case.i` gives `case_out.e`. That
#: suffix is what distinguishes a *result* from the input mesh a file-mesh study stages
#: into the same run directory (Phase 2). Picking the alphabetically first `.e` instead
#: would be right only by luck.
OUTPUT_STEM_SUFFIX = "_out"


class ResultsError(RuntimeError):
    """A run's outputs are missing or unreadable."""


@dataclass
class RunOutputs:
    """What a single ``runs/<ts>/`` directory contains."""

    run_dir: Path
    exodus: Optional[Path] = None
    exodus_restarts: List[Path] = field(default_factory=list)
    csv_files: List[Path] = field(default_factory=list)
    log: Optional[Path] = None
    #: Sub-app outputs (decision D17), keyed by MOOSE's own label for one sub-app
    #: instance: the MultiApp's name plus its index, e.g. ``thermo0``.
    subapp_exodus: Dict[str, Path] = field(default_factory=dict)
    subapp_csv: Dict[str, Path] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """True when the solver left something to look at."""
        return self.exodus is not None or bool(self.csv_files)


def find_outputs(run_dir: Path) -> RunOutputs:
    """Inventory a run directory.

    Returns an inventory rather than raising on absence: a failed run legitimately has no
    Exodus file, and the caller wants the log in that case.
    """
    run_dir = Path(run_dir)
    if not run_dir.is_dir():
        raise ResultsError(f"no run directory at {run_dir}")

    entries = sorted(run_dir.iterdir())
    # Measured in the pinned container (2026-11-24): a sub-app instance writes
    # `<main stem>_out_<multiapp><index>.e/.csv` beside the main `<main stem>_out.*`.
    # Splitting them off here is what keeps a sub-app's file from being reported as the
    # run's result — `case_out_thermo0.e` sorts after `case_out.e` only by luck.
    main_stems = [
        path.stem
        for path in entries
        if path.suffix in EXODUS_SUFFIXES + (".csv",) and path.stem.endswith(OUTPUT_STEM_SUFFIX)
    ]
    subapp_exodus: Dict[str, Path] = {}
    subapp_csv: Dict[str, Path] = {}
    belongs_to_subapp = set()
    for path in entries:
        for stem in main_stems:
            prefix = stem + "_"
            if path.stem.startswith(prefix) and path.suffix in EXODUS_SUFFIXES + (".csv",):
                label = path.stem[len(prefix):]
                (subapp_csv if path.suffix == ".csv" else subapp_exodus)[label] = path
                belongs_to_subapp.add(path)
                break

    every_exodus = sorted(
        path
        for path in entries
        if path.suffix in EXODUS_SUFFIXES and path not in belongs_to_subapp
    )
    # Prefer MOOSE's own `*_out.e`. A file-mesh run also has the input mesh here, and
    # reporting that as the result would be quietly wrong — it has no solution fields.
    exodus_candidates = [
        path for path in every_exodus if path.stem.endswith(OUTPUT_STEM_SUFFIX)
    ] or every_exodus
    # `.e-s002` and friends are additional time-step files, not separate results.
    restarts = sorted(
        path for path in run_dir.iterdir() if ".e-s" in path.name
    )
    csv_files = sorted(
        path for path in entries if path.suffix == ".csv" and path not in belongs_to_subapp
    )
    log = run_dir / "moose.log"

    return RunOutputs(
        run_dir=run_dir,
        exodus=exodus_candidates[0] if exodus_candidates else None,
        exodus_restarts=restarts,
        csv_files=csv_files,
        log=log if log.is_file() else None,
        subapp_exodus=subapp_exodus,
        subapp_csv=subapp_csv,
    )


def read_postprocessor_csv(path: Path) -> List[Dict[str, float]]:
    """Read a MOOSE postprocessor CSV into rows of floats.

    The first column is ``time``; the rest are postprocessor names, which are the block
    names from ``[Postprocessors]``. Non-numeric cells are kept as strings rather than
    guessed at.
    """
    path = Path(path)
    if not path.is_file():
        raise ResultsError(f"no CSV at {path}")

    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    parsed: List[Dict[str, float]] = []
    for row in rows:
        converted: Dict[str, float] = {}
        for key, value in row.items():
            if key is None:
                continue
            try:
                converted[key] = float(value)
            except (TypeError, ValueError):
                converted[key] = value  # type: ignore[assignment]
        parsed.append(converted)
    return parsed


def final_values(run_dir: Path) -> Dict[str, float]:
    """Postprocessor values at the last time step of a run.

    This is what the CLI prints and what the example tests assert on. With a ``Steady``
    executioner MOOSE still writes two rows — the initial state at ``time = 0`` and the
    solved state at ``time = 1`` — so the *last* row is the one that matters.
    """
    outputs = find_outputs(run_dir)
    if not outputs.csv_files:
        raise ResultsError(
            f"no CSV in {run_dir}. Does the study set `csv = true` under [Outputs]?"
        )
    rows = read_postprocessor_csv(outputs.csv_files[0])
    if not rows:
        raise ResultsError(f"{outputs.csv_files[0]} has a header but no data rows")
    return rows[-1]


def subapp_final_values(run_dir: Path) -> Dict[str, Dict[str, float]]:
    """Each sub-app instance's postprocessors at its last row, keyed like ``thermo0``.

    A sub-app whose CSV is empty is left out rather than failing the whole report.
    """
    found: Dict[str, Dict[str, float]] = {}
    for label, path in sorted(find_outputs(run_dir).subapp_csv.items()):
        rows = read_postprocessor_csv(path)
        if rows:
            found[label] = rows[-1]
    return found
