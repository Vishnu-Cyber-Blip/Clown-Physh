"""Open a MOOSE Exodus result in ParaVis (CLAUDE.md section 3).

ParaVis is ParaView 6.0 embedded in SALOME, and it reads MOOSE's Exodus output natively —
section 1 is explicit that visualisation is ParaVis's job, not ours. So this module is
deliberately thin: open the file, show it, colour it by the physics' field, reset the
camera. Anything more elaborate is a pipeline the user builds themselves in ParaVis, which
is better at it than a dock panel would be.

**On the import.** Inside SALOME the ParaView Python API is reached through ``pvsimple``,
which is ParaVis's wrapper around ``paraview.simple`` wired to the embedded server; plain
``paraview.simple`` is the standalone name. Which one resolves depends on how the session
was started, so both are tried rather than assumed — the same rule Phase 2 applied to
format facts: derive it from the environment that actually runs it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


class ParavisError(RuntimeError):
    """ParaVis is not available, or would not open the file."""


def _simple():
    """The ParaView ``simple`` module, however this session exposes it."""
    try:
        import pvsimple

        return pvsimple
    except ImportError:
        pass
    try:
        from paraview import simple

        return simple
    except ImportError as exc:
        raise ParavisError(
            "neither `pvsimple` nor `paraview.simple` is importable. ParaVis is part of "
            "SALOME (ParaView 6.0 in 9.16) — this module only runs inside a SALOME "
            "session, not on a bare interpreter."
        ) from exc


def open_exodus(path: Path, field: Optional[str] = None) -> Any:
    """Open *path* in ParaVis, show it, and colour by *field* when it is present.

    Returns the reader proxy so a caller can build further pipeline on it.
    """
    path = Path(path)
    if not path.is_file():
        raise ParavisError(f"no Exodus file at {path}")

    simple = _simple()

    reader = simple.ExodusIIReader(FileName=[str(path)])
    # MOOSE writes its solution variables as nodal fields; selecting all of them means the
    # user can switch between them in ParaVis without reopening the file.
    try:
        reader.PointVariables = reader.PointVariables.Available
        reader.ElementVariables = reader.ElementVariables.Available
    except AttributeError:
        # Older/newer reader proxies name these differently; colouring still works.
        pass
    reader.UpdatePipeline()

    view = simple.GetActiveViewOrCreate("RenderView")
    display = simple.Show(reader, view)
    simple.SetActiveSource(reader)

    if field:
        _colour_by(simple, display, view, reader, field)

    try:
        simple.ResetCamera(view)
        view.Update()
        simple.Render(view)
    except Exception:
        # A session without a render view (headless checks) still counts as opened.
        pass

    return reader


def _colour_by(simple: Any, display: Any, view: Any, reader: Any, field: str) -> None:
    """Colour by *field* if the file carries it, otherwise leave the default.

    Failing to colour is not a reason to fail the open: the file is loaded either way, and
    the user can pick a field in ParaVis. Section 2.7's spirit — report, do not judge.
    """
    try:
        available = list(reader.PointData.keys())
    except Exception:
        available = []

    if field not in available:
        return

    try:
        simple.ColorBy(display, ("POINTS", field))
        display.RescaleTransferFunctionToDataRange(True, False)
        display.SetScalarBarVisibility(view, True)
    except Exception:
        pass


def activate_module() -> None:
    """Bring the PARAVIS module to the front, so the user sees what was opened.

    Best effort: the result is already loaded whether or not the GUI switches modules, and
    a session without a desktop (an offscreen harness) has no module to activate.
    """
    try:
        import salome

        salome.salome_init()
        import SalomePyQt

        SalomePyQt.SalomePyQt().activateModule("ParaViS")
    except Exception:
        pass
