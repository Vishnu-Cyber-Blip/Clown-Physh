"""PhysicsPlugin interface (CLAUDE.md section 3).

One plugin per physics, auto-discovered. Plugins translate the study's physics settings
into HIT blocks; they never hand-concatenate input strings (section 2.3) — they return
structured data for the HIT writer.

Group names are the contract (section 2.4): a name used here must match an SMESH group
name, which in turn becomes a MOOSE ``block`` or ``boundary`` name.
"""

from __future__ import annotations

import abc
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


class PhysicsPlugin(abc.ABC):
    """A single physics (heat transfer, solid mechanics, ...)."""

    #: Short identifier used in study.json, e.g. "heat_transfer".
    name: str = ""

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
    def fields(self) -> List[str]:
        """Solution variable names this physics introduces (e.g. ``["T"]``)."""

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


# -- shared validation helpers ------------------------------------------------------
#
# Both Phase 1 plugins need these, so they live here rather than being copied into each.


def check_boundaries(study: Any, bcs: Sequence[Dict[str, Any]]) -> List[str]:
    """Check every BC boundary name exists in the mesh — the section 2.4 contract.

    For Phase 1's ``GeneratedMesh`` the available names are fixed and known, so this is a
    real check. It proves the validation *path* only; it says nothing about group
    *preservation* through mesh conversion, which is Phase 2's to demonstrate (D5).
    """
    from ..study import generated_mesh_boundaries

    if study.mesh.get("type", "generated") != "generated":
        return []
    available = generated_mesh_boundaries(study.dim)
    problems: List[str] = []
    for bc in bcs:
        boundary = bc.get("boundary")
        for item in boundary if isinstance(boundary, list) else [boundary]:
            if item not in available:
                problems.append(
                    f"BC '{bc.get('name')}' names boundary '{item}', which a {study.dim}D "
                    f"GeneratedMesh does not provide. Available: {', '.join(available)}"
                )
    return problems


def check_required_groups(study: Any, required: Sequence[str]) -> List[str]:
    """Check the groups a physics declares it needs are actually in the mesh."""
    from ..study import generated_mesh_boundaries

    if study.mesh.get("type", "generated") != "generated":
        return []
    available = generated_mesh_boundaries(study.dim)
    return [
        f"physics requires mesh group '{group}', which a {study.dim}D GeneratedMesh does "
        f"not provide. Available: {', '.join(available)}"
        for group in required
        if group not in available
    ]
