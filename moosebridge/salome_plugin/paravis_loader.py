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

import math
from pathlib import Path
from typing import Any, Optional, Sequence

#: Fraction of the model's size that the largest deflection is drawn as, when warping.
#: Real structural deflections are far too small to see (a frame bending 0.3 mm over
#: 1.6 m), so they are exaggerated by a stated factor; ParaVis shows the factor used.
WARP_FRACTION = 0.05

#: Opacity of the undeformed ghost drawn behind a warped result.
GHOST_OPACITY = 0.08

#: Colour map for result fields. "Turbo" is ParaView's perceptually improved rainbow;
#: "Jet" is the fallback for a ParaView without it.
COLOUR_MAPS = ("Turbo", "Jet")

#: Displacement components MOOSE's solid mechanics writes, in order.
DISPLACEMENTS = ("disp_x", "disp_y", "disp_z")

#: Names under which a reader may already offer the displacement as one vector. ParaView's
#: Exodus reader folds ``disp_x/disp_y/disp_z`` into a single 3-vector called ``disp_``
#: (measured on ParaView 6.0 in SALOME 9.16, 2026-11-26) — the three scalars never appear,
#: so a loader that looks only for them silently draws no deformation.
DISPLACEMENT_VECTORS = ("disp_", "disp", "DISPL", "displacement")

#: Returned by :func:`displacement_source` when only the three scalar components exist.
COMPONENTS = "components"


#: Velocity components MOOSE's Navier-Stokes physics writes, and the names ParaView's Exodus
#: reader may fold them into (``vel_``, as it does ``disp_``).
VELOCITIES = ("vel_x", "vel_y", "vel_z")
VELOCITY_VECTORS = ("vel_", "vel", "velocity")


def vector_source(
    arrays: Sequence[str], vectors: Sequence[str], components: Sequence[str]
) -> Optional[str]:
    """A vector field's source among a reader's array names.

    The first name in *vectors* that is present, :data:`COMPONENTS` when the vector must be
    assembled from all of *components*, or None when the field is absent.
    """
    names = list(arrays)
    for name in vectors:
        if name in names:
            return name
    if components and all(name in names for name in components):
        return COMPONENTS
    return None


def displacement_source(point_arrays: Sequence[str]) -> Optional[str]:
    """Where the displacement vector comes from, given a reader's point-array names.

    The name of a ready-made vector array, :data:`COMPONENTS` when it must be assembled from
    ``disp_x/disp_y/disp_z``, or None when the result has no displacement at all.
    """
    return vector_source(point_arrays, DISPLACEMENT_VECTORS, DISPLACEMENTS)


def velocity_source(arrays: Sequence[str]) -> Optional[str]:
    """Where the flow velocity vector comes from; see :func:`vector_source`."""
    return vector_source(arrays, VELOCITY_VECTORS, VELOCITIES)


def dynamic_pressure(density: float, speed: float) -> float:
    """Free-stream dynamic pressure ``q = rho U^2 / 2`` [Pa]; Cp = p / q, CdA = drag / q."""
    return 0.5 * density * speed * speed


def rake_plane(
    body_bounds: Sequence[float],
    flow_direction: Sequence[float],
    margin: float = 0.15,
    gap: float = 0.1,
) -> tuple:
    """Origin and two corner points of a smoke-rake plane just upstream of a body.

    The plane is square to the flow's dominant axis, *gap* (a fraction of the body's length
    along the flow) ahead of the body, and covers the body's frontal extent plus *margin*
    (a fraction of each extent) on every side — like the smoke wand in front of a car in
    a wind tunnel. Returns ``(origin, point1, point2)`` as ParaView's Plane source takes.
    """
    if len(body_bounds) < 6 or len(flow_direction) < 3:
        raise ValueError("need (xmin, xmax, ymin, ymax, zmin, zmax) and a 3-vector")
    axis = max(range(3), key=lambda i: abs(flow_direction[i]))
    if flow_direction[axis] == 0:
        raise ValueError("flow direction is zero")
    lo, hi = body_bounds[2 * axis], body_bounds[2 * axis + 1]
    # Flow along -axis comes from the high end; along +axis, from the low end.
    upstream = hi + gap * (hi - lo) if flow_direction[axis] < 0 else lo - gap * (hi - lo)
    a, b = [i for i in range(3) if i != axis]

    def span(i):
        low, high = body_bounds[2 * i], body_bounds[2 * i + 1]
        pad = margin * (high - low)
        return low - pad, high + pad

    (a0, a1), (b0, b1) = span(a), span(b)
    origin, point1, point2 = [0.0] * 3, [0.0] * 3, [0.0] * 3
    for p in (origin, point1, point2):
        p[axis] = upstream
        p[a], p[b] = a0, b0
    point1[a] = a1
    point2[b] = b1
    return origin, point1, point2


def warp_scale_factor(
    max_displacement: float, model_size: float, fraction: float = WARP_FRACTION
) -> float:
    """The factor that draws *max_displacement* as *fraction* of *model_size*.

    Rounded down to 1, 2 or 5 times a power of ten, so the factor shown in the pipeline is
    a number a reader can quote ("deformation x 200"). Zero when there is nothing to warp.
    """
    if max_displacement <= 0.0 or model_size <= 0.0 or fraction <= 0.0:
        return 0.0
    raw = fraction * model_size / max_displacement
    exponent = math.floor(math.log10(raw))
    base = 10.0 ** exponent
    for step in (5.0, 2.0, 1.0):
        if step * base <= raw:
            return step * base
    return base


def diagonal(bounds: Sequence[float]) -> float:
    """Length of a bounding box's diagonal, from ParaView's (xmin, xmax, ymin, ...)."""
    if len(bounds) < 6:
        return 0.0
    return math.sqrt(sum((bounds[2 * i + 1] - bounds[2 * i]) ** 2 for i in range(3)))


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


def open_exodus(
    path: Path,
    field: Optional[str] = None,
    warp: bool = False,
    title: Optional[str] = None,
) -> Any:
    """Open *path* in ParaVis at its **final** time step, coloured by *field*.

    Returns the proxy that is shown coloured — the reader, or the warp filter when
    *warp* is set — so a caller can build further pipeline on it.

    *warp* draws the solid deformed by its displacement, exaggerated so the largest
    deflection is ``WARP_FRACTION`` of the model's size, over a faint ghost of the
    undeformed shape. It needs a displacement (see :func:`displacement_source`); without
    one the plain result is shown. *title* labels the colour bar, e.g. ``"von Mises stress [Pa]"``.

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

    shown = reader
    if warp:
        warped = _warp_by_displacement(simple, reader, view)
        if warped is not None:
            # The undeformed shape stays as a faint grey ghost behind the deformed one.
            # Each property on its own: one that a ParaView lacks must not stop the rest.
            for name, value in (
                ("Representation", "Surface"),
                ("ColorArrayName", ["POINTS", ""]),
                ("AmbientColor", [0.6, 0.6, 0.6]),
                ("DiffuseColor", [0.6, 0.6, 0.6]),
                ("Opacity", GHOST_OPACITY),
            ):
                try:
                    setattr(display, name, value)
                except Exception:
                    pass
            try:
                view.UseDepthPeeling = 1  # correct translucency, so the ghost stays faint
            except Exception:
                pass
            shown = warped
            display = simple.Show(warped, view)
            simple.SetActiveSource(warped)

    if field:
        _colour_by(simple, display, view, shown, field, title)

    try:
        simple.ResetCamera(view)
        view.Update()
        simple.Render(view)
    except Exception:
        # A session without a render view (headless checks) still counts as opened.
        pass

    return shown


def _warp_by_displacement(simple: Any, reader: Any, view: Any) -> Any:
    """A WarpByVector of the displacement field, scaled to be visible; None if impossible."""
    try:
        source = displacement_source(reader.PointData.keys())
    except Exception:
        return None
    if source is None:
        return None
    try:
        # The Exodus reader moves the nodes by the displacement itself, at scale 1. Off, so
        # the reader is the true undeformed shape and the warp alone draws the deflection.
        if hasattr(reader, "ApplyDisplacements"):
            reader.ApplyDisplacements = 0
            reader.UpdatePipeline(view.ViewTime)
        size = diagonal(reader.GetDataInformation().GetBounds())
        if source == COMPONENTS:
            vector = simple.Calculator(Input=reader)
            vector.ResultArrayName = "displacement"
            vector.Function = "disp_x*iHat+disp_y*jHat+disp_z*kHat"
            source, upstream = "displacement", vector
        else:
            upstream = reader
        upstream.UpdatePipeline(view.ViewTime)
        largest = upstream.PointData[source].GetRange(-1)[1]
        factor = warp_scale_factor(largest, size)
        warped = simple.WarpByVector(Input=upstream)
        warped.Vectors = ["POINTS", source]
        warped.ScaleFactor = factor if factor > 0 else 1.0
        simple.RenameSource(f"deformed x{warped.ScaleFactor:g}", warped)
        return warped
    except Exception:
        return None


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


def _colour_by(
    simple: Any,
    display: Any,
    view: Any,
    source: Any,
    field: str,
    title: Optional[str] = None,
) -> None:
    """Colour by *field* if the file carries it, otherwise leave the default.

    The field may be nodal or elemental. MOOSE writes solution variables per node but
    derived quantities such as ``vonmises_stress`` per element, and colouring only looked
    at point data until 2026-11-26 — so a stress field was silently left uncoloured.

    Failing to colour is not a reason to fail the open: the file is loaded either way, and
    the user can pick a field in ParaVis. Section 2.7's spirit — report, do not judge.
    """
    association = None
    for where, attribute in (("POINTS", "PointData"), ("CELLS", "CellData")):
        try:
            if field in list(getattr(source, attribute).keys()):
                association = where
                break
        except Exception:
            continue
    if association is None:
        return

    try:
        simple.ColorBy(display, (association, field))
        display.RescaleTransferFunctionToDataRange(True, False)
        display.SetScalarBarVisibility(view, True)
    except Exception:
        return

    try:
        lut = simple.GetColorTransferFunction(field)
        for preset in COLOUR_MAPS:
            try:
                if lut.ApplyPreset(preset, True):
                    break
            except Exception:
                continue
        if title:
            bar = simple.GetScalarBar(lut, view)
            bar.Title = title
            bar.ComponentTitle = ""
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


def open_flow(
    path: Path,
    speed: float,
    density: float,
    wall: str,
    flow_direction: Sequence[float] = (0.0, 0.0, -1.0),
    rake: tuple = (24, 16),
) -> dict:
    """Open a flow result in ParaVis as a wind-tunnel picture; return the proxies by role.

    * ``streamlines`` — smoke lines seeded from a rake just upstream of the body (see
      :func:`rake_plane`), drawn as tubes coloured by speed.
    * ``surface`` — the body's wall (side set *wall*) coloured by pressure coefficient
      ``Cp = p / q`` (:func:`dynamic_pressure`): stagnation red, suction blue.
    * ``midplane`` / ``wake`` — translucent slices coloured by speed: one along the flow
      through the body's centre, one across the flow just behind it.
    * ``tunnel`` — the air domain's outline, for scale.

    Finite-volume fields are cell data, so they are interpolated to points first. Unlike
    :func:`open_exodus`, failures raise: a flow view that silently drops a layer looks
    like a finished picture (the 2026-11-26 warp bug).
    """
    path = Path(path)
    if not path.is_file():
        raise ParavisError(f"no Exodus file at {path}")
    simple = _simple()
    view = simple.GetActiveViewOrCreate("RenderView")
    q = dynamic_pressure(density, speed)

    volume = simple.ExodusIIReader(registrationName="air", FileName=[str(path)])
    volume.ElementVariables = volume.ElementVariables.Available
    volume.UpdatePipeline()
    _go_to_last_timestep(simple, volume, view)
    time = view.ViewTime

    points = simple.CellDatatoPointData(registrationName="air (point data)", Input=volume)
    points.UpdatePipeline(time)
    source = velocity_source(points.PointData.keys())
    if source is None:
        raise ParavisError(f"no velocity in {path.name}: {list(points.PointData.keys())}")
    if source == COMPONENTS:
        vector = simple.Calculator(registrationName="velocity", Input=points)
        vector.ResultArrayName = "velocity"
        vector.Function = "vel_x*iHat+vel_y*jHat+vel_z*kHat"
        points, source = vector, "velocity"

    # The wall alone: a second reader with only that side set, then the volume's fields
    # resampled onto it (element variables do not live on side sets).
    body = simple.ExodusIIReader(registrationName=wall, FileName=[str(path)])
    body.ElementBlocks = []
    body.SideSetArrayStatus = [wall]
    body.UpdatePipeline(time)
    bounds = body.GetDataInformation().GetBounds()
    sampled = simple.ResampleWithDataset(
        registrationName=f"{wall} (sampled)", SourceDataArrays=points, DestinationMesh=body
    )
    cp = simple.Calculator(registrationName="Cp", Input=sampled)
    cp.ResultArrayName = "Cp"
    cp.Function = f"pressure/{q!r}"

    origin, point1, point2 = rake_plane(bounds, flow_direction)
    seeds = simple.Plane(registrationName="smoke rake", Origin=origin, Point1=point1,
                         Point2=point2, XResolution=rake[0], YResolution=rake[1])
    tracer = simple.StreamTracerWithCustomSource(
        registrationName="streamlines", Input=points, SeedSource=seeds
    )
    tracer.Vectors = ["POINTS", source]
    tracer.MaximumStreamlineLength = 50.0 * diagonal(bounds)
    tubes = simple.Tube(registrationName="smoke", Input=tracer)
    tubes.Radius = 0.0025 * diagonal(bounds)

    centre = [(bounds[2 * i] + bounds[2 * i + 1]) / 2 for i in range(3)]
    axis = max(range(3), key=lambda i: abs(flow_direction[i]))
    lateral = 0 if axis != 0 else 2
    midplane = simple.Slice(registrationName="mid-plane", Input=points)
    midplane.SliceType = "Plane"
    midplane.SliceType.Origin = centre
    midplane.SliceType.Normal = [1.0 if i == lateral else 0.0 for i in range(3)]
    # Just behind the body: past its downstream end by 15 % of its length along the flow.
    sign = 1.0 if flow_direction[axis] > 0 else -1.0
    downstream = bounds[2 * axis + 1] if sign > 0 else bounds[2 * axis]
    behind = list(centre)
    behind[axis] = downstream + sign * 0.15 * (bounds[2 * axis + 1] - bounds[2 * axis])
    wake = simple.Slice(registrationName="wake plane", Input=points)
    wake.SliceType = "Plane"
    wake.SliceType.Origin = behind
    wake.SliceType.Normal = [1.0 if i == axis else 0.0 for i in range(3)]

    for proxy in (volume, points, body, sampled, seeds, tracer):
        simple.Hide(proxy, view)
    tunnel = simple.Show(volume, view)
    tunnel.SetRepresentationType("Outline")
    tunnel.AmbientColor = tunnel.DiffuseColor = [0.6, 0.6, 0.6]
    tunnel.ColorArrayName = ["POINTS", ""]  # solid grey; ColorBy(.., None) fails in PV 6

    speed_lut = simple.GetColorTransferFunction(source)
    speed_lut.VectorMode = "Magnitude"
    speed_lut.ApplyPreset(COLOUR_MAPS[0], True) or speed_lut.ApplyPreset(COLOUR_MAPS[1], True)
    speed_lut.AutomaticRescaleRangeMode = "Never"
    for proxy, opacity in ((tubes, 1.0), (midplane, 0.35), (wake, 0.55)):
        shown = simple.Show(proxy, view)
        simple.ColorBy(shown, ("POINTS", source, "Magnitude"))
        shown.Opacity = opacity
    simple.Hide(wake, view)  # off by default; the mid-plane already shows the wake
    # After ColorBy, which otherwise resets the range to the data's (the wake would vanish).
    speed_lut.RescaleTransferFunction(0.0, 1.3 * speed)

    surface = simple.Show(cp, view)
    cp_lut = simple.GetColorTransferFunction("Cp")
    cp_lut.AutomaticRescaleRangeMode = "Never"
    simple.ColorBy(surface, ("POINTS", "Cp"))
    cp_lut.ApplyPreset("Cool to Warm", True)
    cp_lut.RescaleTransferFunction(-1.5, 1.0)
    surface.SetScalarBarVisibility(view, True)
    shown = simple.GetDisplayProperties(tubes, view)
    shown.SetScalarBarVisibility(view, True)
    simple.GetScalarBar(speed_lut, view).Title = "air speed [m/s]"
    simple.GetScalarBar(speed_lut, view).ComponentTitle = ""
    simple.GetScalarBar(cp_lut, view).Title = "Cp (surface pressure)"
    simple.SetActiveSource(tubes)
    simple.ResetCamera(view)
    simple.Render(view)
    return {"streamlines": tubes, "surface": cp, "midplane": midplane, "wake": wake,
            "tunnel": volume, "rake": seeds, "points": points, "bounds": bounds,
            "tracer": tracer, "speed_array": source}


def pulse_period(spacing: float, speed: float) -> float:
    """Seconds between smoke puffs released *spacing* metres apart in air moving at *speed*."""
    if spacing <= 0 or speed <= 0:
        raise ValueError(f"spacing and speed must be positive, got {spacing}, {speed}")
    return spacing / speed


def pulse_values(phase: float, period: float, t_max: float) -> list:
    """Travel times at which the puffs sit: ``phase, phase + period, ...`` up to *t_max*.

    Contouring the stream tracer's ``IntegrationTime`` at these values puts one puff on
    every streamline each *period*; shifting *phase* through one period moves them all one
    spacing downstream, which loops seamlessly.
    """
    if period <= 0:
        raise ValueError(f"period must be positive, got {period}")
    count = int(max(t_max - phase, 0.0) / period) + 1
    return [phase + k * period for k in range(count)]


# Runs inside ParaView's animation clock; the placeholders are filled by animate_flow.
_PUFF_CUE = """
def start_cue(self):
    pass

def tick(self):
    from paraview.simple import FindSource
    period, t_max, frames = {period!r}, {t_max!r}, {frames!r}
    # Normalised time 0..1 across the scene; stop one step short of a full period so the
    # last frame does not repeat the first.
    phase = period * self.GetAnimationTime() * (frames - 1) / frames
    count = int(max(t_max - phase, 0.0) / period) + 1
    FindSource({name!r}).Isosurfaces = [phase + k * period for k in range(count)]

def end_cue(self):
    pass
"""


def animate_flow(flow: dict, speed: float, frames: int = 60, spacing: float = 0.25,
                 fps: int = 15) -> dict:
    """Animate smoke puffs travelling down the streamlines of :func:`open_flow`.

    The result is steady (one solved field), so nothing moves by itself. Every streamline
    point already carries ``IntegrationTime``, the seconds the air took to get there, so
    contouring it at :func:`pulse_values` and advancing the phase each frame moves the
    puffs at the air's own speed: evenly in the free stream, bunched up in the wake.

    The scene's clock runs from the solved time step onwards, so the readers keep showing
    the solved field throughout (before it they would show the zero initial step).
    Returns the scene, the slow-motion factor and the puff source.
    """
    simple = _simple()
    view = simple.GetActiveViewOrCreate("RenderView")
    tracer = flow["tracer"]
    t_solved = view.ViewTime
    tracer.UpdatePipeline(t_solved)
    t_max = tracer.PointData["IntegrationTime"].GetRange()[1]
    period = pulse_period(spacing, speed)

    name = "smoke puffs (points)"
    puffs = simple.Contour(registrationName=name, Input=tracer)
    puffs.ContourBy = ["POINTS", "IntegrationTime"]
    puffs.ComputeScalars = 1
    puffs.Isosurfaces = pulse_values(0.0, period, t_max)
    balls = simple.Glyph(registrationName="smoke puffs", Input=puffs, GlyphType="Sphere")
    balls.ScaleArray = ["POINTS", "No scale array"]
    balls.ScaleFactor = 0.012 * diagonal(flow["bounds"])
    balls.GlyphMode = "All Points"
    simple.Hide(puffs, view)
    shown = simple.Show(balls, view)
    simple.ColorBy(shown, ("POINTS", flow["speed_array"], "Magnitude"))
    simple.GetColorTransferFunction(flow["speed_array"]).RescaleTransferFunction(0.0, 1.3 * speed)
    # Faint lines as the track the puffs run on; the mid-plane would hide them.
    simple.GetDisplayProperties(flow["streamlines"], view).Opacity = 0.15
    simple.Hide(flow["midplane"], view)

    scene = simple.GetAnimationScene()
    scene.PlayMode = "Sequence"
    for prop in ("LockStartTime", "LockEndTime"):
        try:
            setattr(scene, prop, 1)
        except AttributeError:
            pass
    scene.StartTime, scene.EndTime = t_solved, t_solved + 1.0
    scene.NumberOfFrames = frames
    try:
        scene.Loop = 1
    except AttributeError:
        pass
    cue = simple.PythonAnimationCue()
    cue.Script = _PUFF_CUE.format(period=period, t_max=t_max, frames=frames, name=name)
    scene.Cues.append(cue)
    scene.AnimationTime = t_solved
    simple.Render(view)
    slow_motion = (frames / fps) / period
    return {"scene": scene, "puffs": balls, "slow_motion": slow_motion, "fps": fps,
            "period": period}
