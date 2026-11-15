"""SMESH to MED (CLAUDE.md section 3), plus the group-name rules that protect section 2.4.

**This module imports nothing from SALOME.** Section 3 places `export.py` in `core/`, while
section 2.1 says only `salome_plugin` may import `salome`/`GEOM`/`SMESH`. Both hold at once
because the export is *duck-typed*: the caller already holds the SMESH mesh object, and this
module just calls `ExportMED` on it. Nothing here needs the SMESH module itself — not even a
function-local import — so `core` keeps importing and running on a bare interpreter, and
this module stays unit-testable against a stand-in object (decision D8).

The group-name rules live here rather than after the fact because a name problem is far
cheaper to report while the user still has the mesh open in SALOME than after a MOOSE run
fails on a name it never received. `convert.read_med` applies the same rules, so a MED that
reaches the bridge without passing through `export_med` — a study naming one directly — is
held to them too.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, List, Optional, Sequence

from ..study import NAME_PATTERN

#: MED minor version to export. **Do not pass SALOME's default instead.**
#:
#: SALOME 9.16's default (`minor=-1`) writes MED 6.0.1, whose string datatype encoding
#: Ubuntu 24.04's apt-owned libhdf5 1.10.10 cannot read. Every group name then fails with
#:     KeyError: Unable to open object (bad version number for datatype message)
#: on FAS/<mesh>/{ELEME,NOEUD}/FAM_*/GRO/NOM — exactly the names section 2.4 makes the
#: contract, gone at the very first step of the bridge.
#:
#: The trap is that it *appears* to work when tested inside `./salome shell`, which puts
#: SALOME's own newer libhdf5 ahead on LD_LIBRARY_PATH. On the bare interpreter that
#: `core` must run on, it does not. Measured: minor=-1 and 0..30 all write MED 6.0.1 with
#: unreadable names; minor=40 writes MED 4.0.1 and minor=41 writes MED 4.1.0, both read
#: back correctly. 41 is the newest that works. See decision D7.
MED_MINOR = 41

#: Exodus truncates names beyond this, which would silently break the name match.
MAX_NAME_LENGTH = 32

#: MOOSE block and boundary names reach HIT unquoted, so keep them to characters that need
#: no quoting and that read back identically.
#:
#: `left`, `right`, `top`, `bottom`, `front` and `back` are ordinary names here. An earlier
#: version refused them because MOOSE's GeneratedMesh creates boundaries with those names,
#: but a study has either a generated mesh or a file mesh, never both, so there is nothing
#: to confuse them with — and they are the names people most often give a boundary. The
#: rule was also applied on the dock path only, so the same mesh was refused in the GUI
#: and accepted by the CLI (audit M3).
_LEGAL_NAME = re.compile(NAME_PATTERN)


class MeshExportError(RuntimeError):
    """The mesh cannot be exported in a form the rest of the bridge can rely on."""


def validate_group_names(names: Sequence[str]) -> List[str]:
    """Return human-readable problems with a set of group names; empty means fine.

    Pure logic, so it is testable without SALOME and reusable by the Phase 3 dock to grey
    out a bad name before the user commits to it.
    """
    problems: List[str] = []
    seen: dict = {}

    for name in names:
        text = str(name)
        if not text.strip():
            problems.append("a group has an empty name; it could not be referenced at all")
            continue
        if text != text.strip():
            problems.append(f"group '{text}' has leading or trailing whitespace")
        if len(text) > MAX_NAME_LENGTH:
            problems.append(
                f"group '{text}' is {len(text)} characters; Exodus caps names at "
                f"{MAX_NAME_LENGTH}, so it would be truncated and stop matching study.json"
            )
        if not _LEGAL_NAME.match(text):
            problems.append(
                f"group '{text}' is not a usable MOOSE name. Use a letter or underscore "
                f"first, then letters, digits, underscore, dot or hyphen — the name is "
                f"written into the input file unquoted"
            )
        key = text.lower()
        if key in seen and seen[key] != text:
            problems.append(
                f"groups '{seen[key]}' and '{text}' differ only in case, which several "
                f"tools downstream treat as the same name"
            )
        elif key in seen:
            problems.append(f"group '{text}' is defined more than once")
        seen[key] = text

    return problems


def group_names_of(smesh_mesh: Any) -> List[str]:
    """The names of a mesh's groups, via SMESH's public API only."""
    try:
        return [str(group.GetName()) for group in smesh_mesh.GetGroups()]
    except AttributeError as exc:
        raise MeshExportError(
            f"object {type(smesh_mesh).__name__} does not look like an SMESH mesh: "
            f"{exc}. Pass the mesh returned by smeshBuilder.Mesh(...)."
        ) from exc


def export_med(
    smesh_mesh: Any,
    path: Path,
    minor: int = MED_MINOR,
    validate: bool = True,
) -> Path:
    """Export an SMESH mesh to MED at *path*, pinned to a readable MED version.

    *smesh_mesh* is whatever `smeshBuilder.Mesh(...)` returned — this module never imports
    SMESH and only calls its public methods.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if validate:
        problems = validate_group_names(group_names_of(smesh_mesh))
        if problems:
            joined = "\n  - ".join(problems)
            raise MeshExportError(
                f"the mesh's group names cannot carry the section 2.4 contract:\n"
                f"  - {joined}"
            )

    try:
        smesh_mesh.ExportMED(str(path), overwrite=True, minor=minor)
    except AttributeError as exc:
        raise MeshExportError(
            f"object {type(smesh_mesh).__name__} has no ExportMED; pass an SMESH mesh. "
            f"({exc})"
        ) from exc
    except TypeError as exc:
        raise MeshExportError(
            f"ExportMED rejected the arguments: {exc}. SALOME 9.16 accepts "
            f"ExportMED(path, overwrite=..., minor=...); an older SALOME may not take "
            f"`minor`, in which case the export cannot be pinned to MED 4.1 and the group "
            f"names will not be readable outside SALOME (see MED_MINOR)."
        ) from exc

    if not path.is_file():
        raise MeshExportError(f"ExportMED reported success but wrote no file at {path}")
    return path


def export_and_convert(
    smesh_mesh: Any, med_path: Path, exodus_path: Optional[Path] = None
) -> Path:
    """SMESH straight through to Exodus — the whole plugin-side path in one call.

    Kept here so the Phase 3 dock has a single entry point, and so the MED intermediate is
    always left on disk next to the mesh for inspection when a conversion surprises someone.
    """
    from .convert import convert

    med = export_med(smesh_mesh, med_path)
    return convert(med, exodus_path)
