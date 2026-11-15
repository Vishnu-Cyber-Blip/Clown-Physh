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
    """Open *path* in ParaVis at its **final** time step, coloured by *field*.

    Returns the reader proxy so a caller can build further pipeline on it.

    **The time step is the whole point of this function.** A MOOSE ``Steady`` run writes
    *two* steps to Exodus — ``t = 0`` holding the initial condition, and ``t = 1`` holding
    the solved field — and ParaView opens at the **first** one. So a reader that is merely
    shown displays the initial condition: for a study with ``initial_condition = 300``, a
    flat 300 K field and a colour bar pinned at 3.0e+02, which looks exactly like a solve
    that did nothing.

    Measured 2026-11-15, on a converged run whose CSV reported ``T_max = 500``: the view
    showed ~300 until the scene was advanced. Anyone opening the result by hand needs the
    VCR "last frame" button for the same reason.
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

    # Advance BEFORE colouring, so the transfer function is built from the solved field
    # rather than from the initial condition.
    _go_to_last_timestep(simple, reader, view)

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


def _go_to_last_timestep(simple: Any, reader: Any, view: Any) -> Optional[float]:
    """Move the scene and the view to the final time step; return it, or None.

    Both the animation scene and the view's own ``ViewTime`` are set. They are *supposed*
    to be coupled, but which one actually drives the displayed field has varied across
    ParaView versions, and getting this wrong silently shows the wrong data rather than
    failing — so both are set and neither is trusted alone.

    A file with no time steps (a mesh-only Exodus) is not an error; there is simply
    nothing to advance to.
    """
    try:
        steps = list(reader.TimestepValues or [])
    except AttributeError:
        return None
    if not steps:
        return None

    last = steps[-1]

    try:
        scene = simple.GetAnimationScene()
        scene.UpdateAnimationUsingDataTimeSteps()
        scene.GoToLast()
    except Exception:
        pass

    try:
        view.ViewTime = last
    except Exception:
        pass

    return last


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
