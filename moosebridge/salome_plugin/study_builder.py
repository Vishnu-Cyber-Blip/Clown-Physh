"""Turn dock form state into a validated :class:`~moosebridge.core.study.Study`.

**This module imports nothing from SALOME, and nothing from Qt.** It lives under
`salome_plugin/` because it exists only to serve the dock, but every line of it runs on a
bare interpreter — which is the point. A dock's logic is otherwise trapped behind a widget
tree that can only be exercised by clicking, and `CLAUDE.md` section 6 makes Phase 3's exit
criterion a *GUI* run, not a tested one. Keeping the decisions here means the GUI layer is
reduced to reading widgets and calling these functions, and the decisions themselves are
unit-tested like anything else in `core`.

The same reasoning that put the group-name rules in `core/mesh/export.py` rather than in
the dock (decision D9) applies one level up.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core import physics, platform
from ..core.physics.base import FormField, PhysicsPlugin
from ..core.mesh import export as mesh_export
from ..core.study import STUDY_NAME_PATTERN, Study, StudyError, validate_against_schema

#: What a GUI-created study's mesh is called inside its folder. A study owns its mesh
#: (section 2.6), so the dock exports into the study rather than referring outward.
MESH_SUBDIR = "mesh"


#: ``FormState.physics_type`` for a study with no guided physics: everything is in the
#: Advanced tab's verbatim blocks.
NO_PHYSICS = ""


class StudyBuildError(ValueError):
    """The form state cannot produce a usable study."""


# -- form state -----------------------------------------------------------------------


@dataclass
class MaterialForm:
    """One material, with units carried explicitly (section 7)."""

    name: str = "material"
    thermal_conductivity: float = 45.0
    specific_heat: float = 460.0
    density: float = 7850.0
    block: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"name": self.name}
        if self.block:
            entry["block"] = self.block
        entry["thermal_conductivity"] = {
            "value": float(self.thermal_conductivity),
            "units": "W/(m*K)",
        }
        entry["specific_heat"] = {"value": float(self.specific_heat), "units": "J/(kg*K)"}
        entry["density"] = {"value": float(self.density), "units": "kg/m^3"}
        return entry


@dataclass
class BCForm:
    """A Dirichlet boundary condition bound to a mesh group name."""

    name: str
    boundary: str
    value: float
    variable: str = "T"
    units: str = "K"
    type: str = "dirichlet"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "variable": self.variable,
            "boundary": self.boundary,
            "value": float(self.value),
            "units": self.units,
        }


@dataclass
class FormState:
    """Everything the dock's five tabs collect, in one plain object.

    Held as data rather than read off widgets on demand so the controller can be driven
    headlessly: a test builds a ``FormState``, calls :func:`build_study`, and asserts on
    the result without a Qt event loop existing.
    """

    name: str = "study"
    dim: int = 2
    mesh_file: Optional[str] = None
    physics_type: str = "heat_transfer"
    variable: str = "T"
    initial_condition: float = 300.0
    material: MaterialForm = field(default_factory=MaterialForm)
    bcs: List[BCForm] = field(default_factory=list)
    solve_type: str = "NEWTON"
    postprocessors: bool = True
    #: Values for the chosen plugin's form fields, by ``FormField.key`` (decision D15).
    #: This is what the dock fills in. A key that is absent falls back to the named
    #: attribute above when there is one (``variable``, ``initial_condition``, the
    #: material's properties) and otherwise to the field's own default — so form state
    #: written before plugins described their forms still means what it meant.
    values: Dict[str, Any] = field(default_factory=dict)
    #: MOOSE-verbatim blocks from the Advanced tab (decision D14), merged after the
    #: physics. With ``physics_type = NO_PHYSICS`` they are the whole problem.
    blocks: Dict[str, Any] = field(default_factory=dict)


_UNSET = object()

#: Defaults of the pre-D15 named attributes, used by :func:`field_value` to tell "set by
#: the caller" from "left alone".
_LEGACY_DEFAULTS: Dict[type, Dict[str, Any]] = {
    FormState: {"variable": "T", "initial_condition": 300.0},
    MaterialForm: {"thermal_conductivity": 45.0, "specific_heat": 460.0, "density": 7850.0},
}


# -- what the plugins offer -----------------------------------------------------------


def physics_choices() -> List[Tuple[str, str]]:
    """``(name, label)`` for every discovered physics — the dock's selector.

    Read from the plugin registry each time, never from a list kept here: a plugin dropped
    into ``core/physics/`` appears in the dock with no change to any UI code, which is
    Phase 5's exit criterion.
    """
    return [(cls.name, cls.label or cls.name) for cls in physics.iter_plugin_classes()]


def form_fields(physics_type: str) -> List[FormField]:
    """The form the plugin for *physics_type* asks for."""
    return list(physics.get(physics_type).form())


def field_value(form: FormState, entry: FormField) -> Any:
    """The value *form* holds for *entry*, cast to the field's type."""
    if entry.key in form.values:
        raw = form.values[entry.key]
    else:
        # The named attributes predate plugin-described forms. One is honoured only when
        # it was actually set — that is, when it differs from its own default. Otherwise
        # the plugin's default wins, so a physics whose variable is `c` is not handed the
        # `T` that FormState happens to default to.
        holder = form if entry.target == "physics" else form.material
        legacy = _LEGACY_DEFAULTS[type(holder)].get(entry.key, _UNSET)
        current = getattr(holder, entry.key, _UNSET) if legacy is not _UNSET else _UNSET
        raw = current if current is not _UNSET and current != legacy else entry.default
    try:
        return entry.cast(raw)
    except ValueError as exc:
        raise StudyBuildError(str(exc)) from exc


def plugin_for(form: FormState) -> PhysicsPlugin:
    """The plugin the form selects, built from the form's physics-side values."""
    try:
        cls = physics.get(form.physics_type)
    except StudyError as exc:
        raise StudyBuildError(str(exc)) from exc
    settings = {
        entry.key: field_value(form, entry) for entry in cls.form() if entry.target == "physics"
    }
    return cls(dict(settings, type=form.physics_type))


def bc_variables(form: FormState) -> List[str]:
    """Variables a boundary condition may act on, for the BCs tab's selector.

    The physics' own, then any declared under [Variables] in the verbatim blocks. Variables
    a MOOSE action creates cannot be seen from here, so the dock's selector stays editable.
    """
    from . import advanced

    own = [] if form.physics_type == NO_PHYSICS else plugin_for(form).variables_for(int(form.dim))
    return advanced.variables_in(form.blocks, own)


def bc_units(form: FormState, variable: str, kind: str) -> str:
    if form.physics_type == NO_PHYSICS:
        return ""
    plugin = plugin_for(form)
    if variable not in plugin.variables_for(int(form.dim)):
        return ""  # a variable from the verbatim blocks: its units are the user's to know
    return plugin.bc_units(variable, kind)


def primary_variable(form: FormState) -> str:
    """The field ParaVis should colour by when a result is opened."""
    variables = bc_variables(form)
    return variables[0] if variables else ""


# -- building -------------------------------------------------------------------------


def build_study(form: FormState) -> Study:
    """Assemble a :class:`Study` from form state. Does not write anything to disk.

    The ``executioner`` and ``postprocessors`` sections are MOOSE-verbatim by design (see
    `core/study.py`'s module docstring), so they are emitted here in the solver's own
    vocabulary rather than translated twice.
    """
    if not str(form.name).strip():
        raise StudyBuildError("the study needs a name; it becomes its folder name")
    if form.mesh_file is None:
        raise StudyBuildError(
            "no mesh has been exported yet. Pick an SMESH mesh and export it first — a "
            "GUI study always solves on the mesh you built, never on a GeneratedMesh."
        )

    mesh: Dict[str, Any] = {
        "type": "file",
        "dim": int(form.dim),
        "file": str(form.mesh_file),
    }

    # Everything physics-specific comes from the plugin's own form description. Nothing
    # below names a physics, a property or a variable — which is why a new plugin needs no
    # change here (decision D15).
    physics_entries: List[Dict[str, Any]] = []
    material_entries: List[Dict[str, Any]] = []
    postprocessors: List[Dict[str, Any]] = []

    # NO_PHYSICS: the whole problem is in the Advanced tab's verbatim blocks, and there is
    # no plugin to ask for a form, a material or postprocessors.
    if form.physics_type != NO_PHYSICS:
        plugin = plugin_for(form)

        physics_entry: Dict[str, Any] = {
            "type": form.physics_type,
            "material": form.material.name,
        }
        material_entry: Dict[str, Any] = {"name": form.material.name}
        if form.material.block:
            material_entry["block"] = form.material.block
        for entry in type(plugin).form():
            value = field_value(form, entry)
            if entry.target == "material":
                material_entry[entry.key] = {"value": value, "units": entry.units}
            else:
                physics_entry[entry.key] = value

        # Deduplicated in order: with coupled physics several BCs share one boundary, and
        # a repeated name in `boundaries` would only repeat the same "missing group"
        # finding.
        boundaries: List[str] = []
        for bc in form.bcs:
            if bc.boundary not in boundaries:
                boundaries.append(bc.boundary)
        if boundaries:
            physics_entry["boundaries"] = boundaries

        physics_entries.append(physics_entry)
        material_entries.append(material_entry)
        if form.postprocessors:
            postprocessors = plugin.default_postprocessors(int(form.dim))

    executioner: Dict[str, Any] = {
        "type": "Steady",
        "solve_type": form.solve_type,
        "petsc_options_iname": ["-pc_type"],
        "petsc_options_value": ["lu"],
    }

    # An [Executioner] written in the Advanced tab *replaces* the Solver tab's rather than
    # merging with it: the two would otherwise disagree about `type`, and merging refuses
    # a redefinition. This is how a Transient solve is set up from the dock.
    blocks = copy.deepcopy(form.blocks)
    custom_executioner = blocks.pop("Executioner", None)
    if isinstance(custom_executioner, dict) and custom_executioner:
        executioner = custom_executioner

    study = Study(
        name=str(form.name).strip(),
        units="SI",
        mesh=mesh,
        physics=physics_entries,
        materials=material_entries,
        bcs=[bc.to_dict() for bc in form.bcs],
        executioner=executioner,
        postprocessors=postprocessors,
        outputs={"exodus": True, "csv": True},
        blocks=blocks,
    )

    # The same schema `Study.load` applies, run before anything is written — so the dock
    # cannot save a study.json that the CLI, or its own Run button, would then refuse.
    try:
        validate_against_schema(study.to_dict())
    except StudyError as exc:
        raise StudyBuildError(str(exc)) from exc
    return study


def write_study(form: FormState, directory: Path) -> Path:
    """Build and write ``study.json`` into *directory*, returning its path."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    study = build_study(form)
    study.directory = directory
    return study.dump(directory)


# -- validation -----------------------------------------------------------------------


def problems(study: Study, group_names: Optional[Sequence[str]] = None) -> List[str]:
    """Every reason this study would fail, as text the dock can list verbatim.

    Two independent sources, because they catch different things at different times:

    * **Group names** (`mesh_export.validate_group_names`) — whether the names *can*
      carry the section 2.4 contract at all: length, legal characters, duplicates.
      Checkable the moment a mesh is picked, before anything is exported.
    * **The physics plugins** (`plugin.validate`) — whether this particular problem is
      well posed, and whether every BC names a boundary the mesh really provides.

    Reported together so a user fixes everything in one pass rather than discovering the
    second class only after the first is clean.
    """
    found: List[str] = []
    if group_names is not None:
        found.extend(mesh_export.validate_group_names(list(group_names)))

    try:
        plugins = physics.plugins_for(study.physics)
    except Exception as exc:  # unknown physics type, surfaced rather than raised
        found.append(str(exc))
        return found

    for plugin in plugins:
        try:
            found.extend(plugin.validate(study))
        except StudyError as exc:
            # A plugin reaches into the study for things that may not be resolvable yet —
            # `available_boundaries()` needs the study's folder to resolve a relative mesh
            # path, and raises when it has none. In the dock that is an ordinary
            # intermediate state (validate pressed before the mesh is exported), not a
            # crash, so it is reported in the same list as everything else.
            found.append(str(exc))
    return found


def warnings(study: Study) -> List[str]:
    """Advisories from every plugin: solvable, but probably not what was intended.

    Companion to :func:`problems`, and kept separate for the reason set out in
    `PhysicsPlugin.warnings`: these must never block a run. The dock shows them and leaves
    Run enabled.
    """
    found: List[str] = []
    try:
        plugins = physics.plugins_for(study.physics)
    except Exception:
        # An unknown physics type is already reported by problems(); nothing to add.
        return found

    for plugin in plugins:
        try:
            found.extend(plugin.warnings(study))
        except StudyError as exc:
            # Same intermediate-state tolerance as problems(): a study that cannot yet
            # resolve its mesh is an ordinary state in the dock, not a crash.
            found.append(str(exc))
    return found


def studies_root_target(name: str, studies_root: Optional[Path] = None) -> Path:
    """Where a GUI-created study's folder goes, checked for runnability up front.

    A study made in the dock is written **straight into the studies root**, not copied
    there later: the root is the only directory bind-mounted into the container (D3), so
    writing anywhere else would mean `workflow.stage()` copying the mesh a second time for
    no reason. Checking the path here means a space in it is reported while the user is
    still naming the study, rather than from a failed `docker run` (D6).
    """
    root = Path(studies_root) if studies_root else platform.studies_root()
    clean = str(name).strip()
    if not clean:
        raise StudyBuildError("the study needs a name; it becomes its folder name")
    if "/" in clean or "\\" in clean:
        raise StudyBuildError(
            f"study name '{clean}' contains a path separator; it is a folder name, not a path"
        )

    target = root / clean
    # assert_runnable_study_path checks containment and the space rule. The folder need
    # not exist yet — it resolves lexically.
    platform.assert_runnable_study_path(target, root)
    # The schema's own rule, applied while the user is still typing. Without it a name
    # such as `a(1)` passed here, the mesh was exported into that folder, and the study
    # was refused only when Run tried to load it; `.` resolved to the studies root itself.
    if not re.match(STUDY_NAME_PATTERN, clean):
        raise StudyBuildError(
            f"study name '{clean}' is not usable as a folder name here: use letters, "
            "digits, underscore, dot or hyphen, and do not start with a dot"
        )
    return target


def mesh_target(study_dir: Path, mesh_name: str) -> Path:
    """Absolute path the dock exports MED to, inside the study (section 2.6)."""
    return Path(study_dir) / MESH_SUBDIR / f"{mesh_name}.med"


def mesh_relative(mesh_path: Path, study_dir: Path) -> str:
    """The ``mesh.file`` value for study.json — relative to the study folder, POSIX form."""
    relative = Path(mesh_path).resolve().relative_to(Path(study_dir).resolve())
    return relative.as_posix()
