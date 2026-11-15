"""PhysicsPlugin interface (CLAUDE.md section 3).

One plugin per physics, auto-discovered. Plugins translate the study's physics settings
into HIT blocks; they never hand-concatenate input strings (section 2.3) — they return
structured data for the HIT writer.

Group names are the contract (section 2.4): a name used here must match an SMESH group
name, which in turn becomes a MOOSE ``block`` or ``boundary`` name.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


@dataclass(frozen=True)
class FormField:
    """One input a physics needs from the user, described as plain data (decision D15).

    A plugin returns a list of these from :meth:`PhysicsPlugin.form`, and the dock builds
    its Physics and Materials tabs from the list. That is what makes a new physics
    addable without touching UI code (CLAUDE.md section 6, Phase 5): the plugin says what
    it needs, and nothing in ``salome_plugin`` has to know the physics exists.

    ``target`` says where the value is stored in study.json: ``"physics"`` puts it in the
    plugin's own settings, ``"material"`` puts it on the material as ``{value, units}``,
    so units stay explicit in the file (section 7).
    """

    key: str
    label: str
    kind: str = "real"  # real | int | text | choice
    default: Any = None
    units: str = ""
    target: str = "physics"  # physics | material
    choices: Tuple[str, ...] = ()
    tooltip: str = ""

    def cast(self, value: Any) -> Any:
        """*value* as the type this field stores; ValueError names the field on failure."""
        try:
            if self.kind == "real":
                return float(value)
            if self.kind == "int":
                return int(value)
        except (TypeError, ValueError):
            raise ValueError(f"'{self.label}' must be a number, got {value!r}") from None
        text = str(value).strip()
        if self.kind == "choice" and self.choices and text not in self.choices:
            raise ValueError(f"'{self.label}' must be one of {', '.join(self.choices)}")
        return text


class PhysicsPlugin(abc.ABC):
    """A single physics (heat transfer, solid mechanics, ...)."""

    #: Short identifier used in study.json, e.g. "heat_transfer".
    name: str = ""

    #: What the dock's physics selector shows. Falls back to ``name``.
    label: str = ""

    # -- describing itself to a user interface (decision D15) ---------------------------

    @classmethod
    def form(cls) -> List["FormField"]:
        """The inputs this physics needs, for a user interface to render. Default: none."""
        return []

    def variables_for(self, dim: int) -> List[str]:
        """Solution variables in a *dim*-dimensional study — what a BC may act on."""
        return self.fields()

    def bc_units(self, variable: str, kind: str) -> str:
        """SI units of a boundary value on *variable* (``kind`` is dirichlet/neumann)."""
        return ""

    def default_postprocessors(self, dim: int) -> List[Dict[str, Any]]:
        """Postprocessors worth having by default, in study.json's verbatim form."""
        return []

    def __init__(self, settings: Optional[Mapping[str, Any]] = None) -> None:
        #: The study.json ``physics`` entry this instance was built from, minus "type".
        self.settings: Dict[str, Any] = dict(settings or {})
        self.settings.pop("type", None)

    def hit_template(self) -> Optional[Tuple[str, str]]:
        """Optionally render one top-level block from a Jinja2 template.

        Return ``(block_name, template_name)`` to have ``inputgen/templates/<template>``
        render that block instead of the generic emitter — the per-physics templates
        section 2.3 describes. Ordering stays with the HIT writer either way, and the
        template still receives structured data, never text to splice.

        Returning None (the default) uses the generic recursive emitter, which is all
        either Phase 1 physics needs.
        """
        return None

    @abc.abstractmethod
    def fields(self, study: Any = None) -> List[str]:
        """Solution variable names this physics introduces (e.g. ``["T"]``).

        *study* is passed when the answer depends on it — solid mechanics has one
        displacement per spatial dimension. The HIT writer uses the union over all plugins
        to check that every boundary condition acts on a variable that actually exists.
        """

    @abc.abstractmethod
    def required_groups(self) -> Sequence[str]:
        """Mesh group roles this physics needs, for validation against the actual mesh."""

    @abc.abstractmethod
    def to_hit(self, study: Any) -> Dict[str, Any]:
        """Return nested dicts mirroring HIT structure, for the HIT writer to serialise.

        Must not return rendered input text — see section 2.3.
        """

    @abc.abstractmethod
    def validate(self, study: Any) -> List[str]:
        """Return human-readable problems; empty list means valid."""

    def warnings(self, study: Any) -> List[str]:
        """Return advisories: the study *can* be solved, but probably is not what was meant.

        Deliberately separate from :meth:`validate`, and deliberately not abstract.

        ``validate()`` answers "can this be solved at all" and its findings must block.
        ``warnings()`` answers "is this the problem you intended", and must **not** block —
        everything it reports is legal physics the project has no business forbidding.
        Merging the two would force a choice between refusing valid studies and burying real
        errors among advice.

        The case that motivated it: steady conduction with a single Dirichlet boundary and
        no flux is well posed, converges immediately, and yields a uniform temperature. It
        passed validation, ran in a container, and gave an answer that was correct and
        useless — discoverable only afterwards, and only by someone who already suspected it
        (2026-11-15).

        Default is no warnings, so a plugin that has nothing to say needs no change.
        """
        return []


# -- shared validation helpers ------------------------------------------------------
#
# Both Phase 1 plugins need these, so they live here rather than being copied into each.


def _source_of(study: Any) -> str:
    """How to describe the mesh in a message, so the user knows where to look."""
    if study.mesh_type == "generated":
        return f"a {study.dim}D GeneratedMesh"
    exodus = study.mesh_exodus()
    return f"the mesh {exodus.name}" if exodus else "the mesh"


def check_boundaries(study: Any, bcs: Sequence[Dict[str, Any]]) -> List[str]:
    """Check every BC boundary name exists in the mesh — the section 2.4 contract.

    This is where the contract is actually enforced, and it works for both mesh kinds:

    * ``generated`` — the names are fixed and known (decision D5).
    * ``file`` — the names are the real SMESH group names the converter wrote, read from
      the sidecar beside the Exodus file. A BC naming a group the mesh does not have is
      caught here, before the solver is ever started.

    ``available_boundaries()`` returns None when the names cannot be determined yet — a
    file mesh that has not been converted. Skipping is right in that case: reporting every
    boundary as missing would be worse than saying nothing, and the CLI converts before it
    validates, so in practice the names are there.
    """
    available = study.available_boundaries()
    if available is None:
        return []

    problems: List[str] = []
    for bc in bcs:
        boundary = bc.get("boundary")
        for item in boundary if isinstance(boundary, list) else [boundary]:
            if item not in available:
                problems.append(
                    f"BC '{bc.get('name')}' names boundary '{item}', which "
                    f"{_source_of(study)} does not provide. "
                    f"Available: {', '.join(available) or '<none>'}"
                )
    return problems


def check_required_groups(study: Any, required: Sequence[str]) -> List[str]:
    """Check the groups a physics declares it needs are actually in the mesh."""
    available = study.available_boundaries()
    if available is None:
        return []
    return [
        f"physics requires mesh group '{group}', which {_source_of(study)} does not "
        f"provide. Available: {', '.join(available) or '<none>'}"
        for group in required
        if group not in available
    ]


def check_material_blocks(study: Any) -> List[str]:
    """Check any material ``block`` names exist in the mesh.

    The same section 2.4 contract on the block side: a material restricted to a block the
    mesh does not have would leave part of the domain with no material at all, which MOOSE
    reports far less clearly than this does.
    """
    available = study.available_blocks()
    if available is None:
        return []

    problems: List[str] = []
    for material in study.materials:
        blocks = material.get("block")
        if blocks is None:
            continue
        for item in blocks if isinstance(blocks, list) else [blocks]:
            if str(item) not in available:
                problems.append(
                    f"material '{material.get('name')}' is restricted to block '{item}', "
                    f"which {_source_of(study)} does not provide. "
                    f"Available: {', '.join(available) or '<none>'}"
                )
    return problems
