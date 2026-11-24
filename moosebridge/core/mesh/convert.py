"""MED to Exodus II, preserving group names (CLAUDE.md sections 2.4, 3, 8).

This module is the whole point of Phase 2. Section 2.4 makes group names the contract —
an SMESH group name must arrive in MOOSE as a `block` or `boundary` name — and section 8
names losing them in conversion as the project's **most likely failure mode**.

Why the conversion is written by hand rather than delegated (decision D7): `meshio` reads
and writes both formats, but its Exodus writer emits **no sets of any kind**. Its module
contains zero occurrences of `side_set`, `node_set`, `ss_names`, `ns_names` or `eb_names`;
it declares a `num_node_sets` dimension from `mesh.point_sets` and then writes neither the
set contents nor any name array. A `meshio.write` pass would therefore produce a
geometrically perfect mesh with every group name silently gone, which is section 8's
failure delivered by our own converter. So:

* **Read** with `meshio`, which saves hand-parsing MED's HDF5 layout and element ordering.
* **Write** Exodus directly with `netCDF4`, where the name arrays are under our control.

Both are apt-owned and import on the bare system interpreter, so this module stays within
section 2.2's dependency limits and runs with no SALOME present (section 2.1) — unlike
`medcoupling`, which only resolves inside `./salome shell`.

The group dimension decides the MOOSE role:

    group dim == mesh dim       ->  element block   (eb_names)
    group dim == mesh dim - 1   ->  sideset         (ss_names)
    group dim == 0  (nodes)     ->  nodeset         (ns_names)
    anything else               ->  refused, loudly

Sidesets are the hard part: Exodus stores them as `(element, local side)` pairs, while MED
hands us boundary *faces* as their own elements. So the converter builds a
corner-node-set -> (element, side) lookup from the volume connectivity and resolves each
face through it. A face that fails to match is an error, never a silent omission — which
is what makes a wrong side table noisy instead of invisible.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import elements
from .elements import ElementType

#: Exodus caps names at 32 characters; libMesh writes a 256-long `len_name` dimension and
#: a `maximum_name_length = 32` attribute. Both are mirrored here.
MAX_NAME_LENGTH = 32
LEN_NAME = 256

#: Written beside the mesh so validation and the Phase 3 UI can learn the group names
#: without a NetCDF reader. See `group_names()`.
SIDECAR_SUFFIX = ".groups.json"

#: Bumped whenever a change here or in elements.py would make an earlier conversion of the
#: same MED come out differently. A converted mesh records the version that wrote it, so a
#: fix to a side table or a winding rule reaches meshes converted before it (audit R11).
#: 2: planar meshes in any coordinate plane, clockwise 2D elements re-wound (audit M1).
CONVERTER_VERSION = 2


def file_digest(path: Path) -> str:
    """SHA-256 of a file's bytes: what "the mesh changed" means, unlike an mtime."""
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ConversionError(RuntimeError):
    """The mesh cannot be converted without losing or inventing information."""


# -- intermediate model -------------------------------------------------------------


@dataclass
class ElementBlock:
    name: str
    element_type: ElementType
    #: (n_elements, nodes_per_element), 0-based node indices.
    connectivity: "object"


@dataclass
class SideSet:
    name: str
    #: (global 0-based element index, 1-based Exodus side number)
    pairs: List[Tuple[int, int]] = field(default_factory=list)


@dataclass
class NodeSet:
    name: str
    #: 0-based node indices.
    nodes: List[int] = field(default_factory=list)


@dataclass
class MeshData:
    """A mesh reduced to exactly what Exodus needs, and nothing else."""

    points: "object"
    dim: int
    blocks: List[ElementBlock] = field(default_factory=list)
    sidesets: List[SideSet] = field(default_factory=list)
    nodesets: List[NodeSet] = field(default_factory=list)

    @property
    def num_elements(self) -> int:
        return sum(len(block.connectivity) for block in self.blocks)

    def names(self) -> Dict[str, List[str]]:
        """Group names by role — the contract, in the form the sidecar records."""
        return {
            "blocks": [b.name for b in self.blocks],
            "sidesets": [s.name for s in self.sidesets],
            "nodesets": [n.name for n in self.nodesets],
        }


# -- reading ------------------------------------------------------------------------


def read_med(path: Path) -> MeshData:
    """Read a MED file into :class:`MeshData`, reconstructing its groups.

    `meshio` surfaces MED families in non-standard places: `mesh.cell_tags` and
    `mesh.point_tags` map a family id to its list of group names, while the per-entity
    family ids arrive as `cell_data["cell_tags"]` and `point_data["point_tags"]`. Its own
    MED writer notes these work "only for med -> med", i.e. no other meshio writer
    consults them — which is why this function exists rather than a format pass-through.

    A note on how the MED must have been written: SALOME 9.16's default export is MED
    6.0.1, whose string datatype encoding Ubuntu 24.04's libhdf5 1.10.10 cannot read. The
    group names then fail with "bad version number for datatype message" — the contract,
    lost at the first step. `mesh/export.py` pins the export to MED 4.1 for this reason;
    see `MED_MINOR` there and decision D7.
    """
    import meshio
    import numpy as np

    path = Path(path)
    if not path.is_file():
        raise ConversionError(f"no MED file at {path}")

    try:
        mesh = meshio.read(str(path))
    except KeyError as exc:
        # The characteristic symptom of a too-new MED. Worth naming explicitly: the raw
        # KeyError gives no hint at all about what to do.
        if "datatype message" in str(exc):
            raise ConversionError(
                f"{path.name} cannot be read by the installed libhdf5. This is what a MED "
                f"6.x file from SALOME's default export looks like from outside SALOME. "
                f"Re-export with minor=41 (MED 4.1) — see moosebridge/core/mesh/export.py."
            ) from exc
        raise ConversionError(f"{path.name} is not a readable MED file: {exc}") from exc
    except Exception as exc:
        # h5py raises OSError for a file that is not HDF5 at all, and meshio has its own
        # ReadError. Whatever the cause, it is the user's file that is wrong, so it is
        # reported as such rather than as a traceback.
        raise ConversionError(f"{path.name} is not a readable MED file: {exc}") from exc

    cell_tags: Dict[int, List[str]] = dict(getattr(mesh, "cell_tags", {}) or {})
    point_tags: Dict[int, List[str]] = dict(getattr(mesh, "point_tags", {}) or {})
    family_per_block = mesh.cell_data.get("cell_tags", [])

    # -- which blocks are there, and what dimension is the mesh -------------------
    typed_blocks: List[Tuple[ElementType, "object", "object"]] = []
    for index, cell_block in enumerate(mesh.cells):
        if len(cell_block.data) == 0:
            continue
        element_type = elements.get(cell_block.type)
        families = (
            np.asarray(family_per_block[index])
            if index < len(family_per_block)
            else np.zeros(len(cell_block.data), dtype=int)
        )
        typed_blocks.append((element_type, np.asarray(cell_block.data), families))

    if not typed_blocks:
        raise ConversionError(f"{path.name} contains no elements")

    mesh_dim = max(et.dim for et, _, _ in typed_blocks)
    points = _coordinates(np.asarray(mesh.points), mesh_dim, path)

    data = MeshData(points=points, dim=points.shape[1])
    _read_blocks(data, typed_blocks, cell_tags, mesh_dim, path)
    check_orientation(data, path)
    _read_sidesets(data, typed_blocks, cell_tags, mesh_dim, path)
    _read_nodesets(data, mesh, point_tags)
    _check_group_names(data, path)
    return data


def _check_group_names(data: MeshData, path: Path) -> None:
    """Hold the names read from the MED to the same rules the SMESH export applies.

    `export.export_med` checks group names, but only a mesh exported through it gets that
    check. A study that names a MED directly skipped it: a non-ASCII name then failed deep
    in the Exodus writer with a raw UnicodeEncodeError, and a name with a space converted
    happily and reached the input as `boundary = "my wall"`, which MOOSE reads as two
    boundaries (audit M2). One rule set, applied on both paths.

    An unnamed block is legitimate (MED's "no family") and is skipped, not reported.
    """
    from .export import validate_group_names

    names = [name for role in data.names().values() for name in role if name]
    problems = validate_group_names(names)
    if problems:
        joined = "\n  - ".join(problems)
        raise ConversionError(
            f"{path.name}: the mesh's group names cannot be used as MOOSE block or "
            f"boundary names:\n  - {joined}\nRename the groups in SALOME and export again."
        )


def _signed_measure(points, corners, element_type: ElementType) -> Optional[float]:
    """Signed volume (3D) or area (2D) of one element, or None if not checkable.

    Sign is the whole point: a negative value means the element is inverted, which is what
    an unpermuted MED connectivity produces and what makes MOOSE report a negative mesh
    volume.
    """
    import numpy as np

    p = [points[int(c)] for c in corners]
    if element_type.dim == 3:
        if element_type.corners == 4:
            return float(np.linalg.det(np.array([p[1] - p[0], p[2] - p[0], p[3] - p[0]]))) / 6.0
        if element_type.corners == 8:
            # Six tets on a fixed diagonal — enough to catch an inverted or twisted hex.
            tets = (
                (0, 1, 3, 4), (1, 2, 3, 6), (1, 3, 4, 6),
                (3, 4, 6, 7), (1, 4, 5, 6), (4, 6, 7, 5),
            )
            return sum(
                float(np.linalg.det(np.array([p[b] - p[a], p[c] - p[a], p[d] - p[a]]))) / 6.0
                for a, b, c, d in tets
            )
        return None
    if element_type.dim == 2:
        # Shoelace over the corner ring, using only the first two coordinates.
        total = 0.0
        for i in range(element_type.corners):
            x1, y1 = p[i][0], p[i][1]
            x2, y2 = p[(i + 1) % element_type.corners][0], p[(i + 1) % element_type.corners][1]
            total += x1 * y2 - x2 * y1
        return total / 2.0
    return None


def check_orientation(data: MeshData, path: Optional[Path] = None) -> None:
    """Refuse a mesh whose elements are inverted.

    This is the converter policing its own element tables. An inverted mesh is the quiet
    kind of wrong — MOOSE may still read it, reporting only a negative total volume — so
    catching it here turns a silent corruption into an error at conversion time. If this
    fires for a newly added element type, its `permutation` in elements.py is wrong.
    """
    where = f"{path.name}: " if path else ""
    for block in data.blocks:
        bad = 0
        for row in block.connectivity:
            measure = _signed_measure(data.points, row[: block.element_type.corners],
                                      block.element_type)
            if measure is not None and measure <= 0.0:
                bad += 1
        if bad and block.element_type.dim == 2:
            # Clockwise elements were re-wound on read, so what is left has zero area.
            raise ConversionError(
                f"{where}{bad} of {len(block.connectivity)} "
                f"{block.element_type.exodus} elements in block '{block.name}' are "
                f"degenerate (zero area). Re-mesh the face in SALOME; a collapsed element "
                f"cannot be solved on."
            )
        if bad:
            raise ConversionError(
                f"{where}{bad} of {len(block.connectivity)} "
                f"{block.element_type.exodus} elements in block '{block.name}' are "
                f"inverted (non-positive volume). MED orders 3D element nodes with the "
                f"opposite handedness to Exodus, so this means the `permutation` for "
                f"{block.element_type.meshio} in moosebridge/core/mesh/elements.py is "
                f"wrong or missing. Writing it anyway would hand MOOSE a mesh whose only "
                f"symptom is a negative reported volume."
            )


def _coordinates(points, mesh_dim: int, path: Optional[Path] = None):
    """Drop constant coordinates so a planar mesh becomes genuinely 2D.

    SALOME's `autoDimension` usually does this already, but a planar mesh exported with
    three coordinates would otherwise reach MOOSE as a surface in 3D space, which it
    cannot solve on — and the resulting error says nothing about coordinates.

    The constant coordinate is found, not assumed to be the last one: a plate drawn in the
    XZ or YZ plane keeps the other two, in their original order (audit M1). Before, only a
    constant *z* was dropped, so an XZ plate kept three columns, its area was taken from x
    and y alone, came out zero, and the mesh was refused as "inverted". The kept columns
    become MOOSE's x and y.
    """
    import numpy as np

    if points.shape[1] <= mesh_dim:
        return points
    constant = [
        column
        for column in range(points.shape[1])
        if np.allclose(points[:, column], points[0, column], atol=1e-12)
    ]
    surplus = points.shape[1] - mesh_dim
    if len(constant) < surplus:
        where = f"{path.name}: " if path else ""
        raise ConversionError(
            f"{where}a {mesh_dim}D mesh must lie in a coordinate plane (x, y or z "
            f"constant), but this one does not — it is tilted or curved. Rebuild the "
            f"geometry in the XY, XZ or YZ plane in SALOME and mesh it again."
        )
    # Prefer dropping trailing columns, which is what the old rule did, so an XY plate
    # keeps (x, y) exactly as before.
    drop = set(sorted(constant, reverse=True)[:surplus])
    keep = [column for column in range(points.shape[1]) if column not in drop]
    return np.ascontiguousarray(points[:, keep])


def _rewind_clockwise(points, connectivity, element_type: ElementType):
    """Reverse the winding of clockwise 2D elements, returning the corrected rows.

    Needs only the first two coordinates, which `_coordinates` has made the mesh's own
    plane. Degenerate (zero-area) elements are left alone so `check_orientation` still
    refuses them.
    """
    import numpy as np

    if element_type.dim != 2 or not element_type.reversal or len(connectivity) == 0:
        return connectivity
    corners = connectivity[:, : element_type.corners]
    x = points[corners, 0]
    y = points[corners, 1]
    area = 0.5 * np.sum(x * np.roll(y, -1, axis=1) - np.roll(x, -1, axis=1) * y, axis=1)
    clockwise = area < 0.0
    if not clockwise.any():
        return connectivity
    fixed = connectivity.copy()
    fixed[clockwise] = connectivity[clockwise][:, list(element_type.reversal)]
    return fixed


def _group_names(cell_tags: Dict[int, List[str]], family: int) -> List[str]:
    return [str(n) for n in cell_tags.get(int(family), []) if str(n).strip()]


def _read_blocks(data, typed_blocks, cell_tags, mesh_dim, path) -> None:
    """Element blocks: the cells at the mesh's own dimension, split by family."""
    import numpy as np

    at_dim = [(et, conn, fams) for et, conn, fams in typed_blocks if et.dim == mesh_dim]
    if len({et.meshio for et, _, _ in at_dim}) > 1:
        kinds = ", ".join(sorted(et.meshio for et, _, _ in at_dim))
        raise ConversionError(
            f"{path.name} mixes element types at its own dimension ({kinds}). Exodus "
            f"blocks are homogeneous, and splitting a named group across two blocks would "
            f"give two blocks the same name. Mesh with a single element type."
        )

    for element_type, connectivity, families in at_dim:
        for family in sorted(set(int(f) for f in families)):
            names = _group_names(cell_tags, family)
            if len(names) > 1:
                raise ConversionError(
                    f"{path.name}: elements belong to several groups at once "
                    f"({', '.join(names)}). Exodus element blocks partition the mesh, so "
                    f"overlapping blocks cannot be represented. Make the volume groups "
                    f"disjoint, or express the overlap as a sideset or nodeset instead."
                )
            rows = np.asarray(families, dtype=int) == family
            selected = connectivity[rows]
            # MED is opposite-handed to Exodus in 3D; without this the mesh reaches MOOSE
            # inverted (measured: volume -0.04 instead of +0.04). See elements.py.
            if element_type.permutation:
                selected = selected[:, list(element_type.permutation)]
            # A clockwise 2D element is SALOME's reversed face, not a table error (M1).
            selected = _rewind_clockwise(data.points, selected, element_type)
            data.blocks.append(
                ElementBlock(
                    # Family 0 is MED's "no family". libMesh itself writes an empty
                    # eb_names entry for an unnamed block, so match that rather than
                    # inventing a name the user never typed.
                    name=names[0] if names else "",
                    element_type=element_type,
                    connectivity=np.ascontiguousarray(selected),
                )
            )


def _side_lookup(data: MeshData) -> Dict[frozenset, Tuple[int, int]]:
    """Corner-node set -> (global element index, 1-based side number).

    Built once over every element block, so a boundary face found anywhere in the mesh
    resolves in one lookup.
    """
    lookup: Dict[frozenset, Tuple[int, int]] = {}
    offset = 0
    for block in data.blocks:
        element_type = block.element_type
        for local_index, row in enumerate(block.connectivity):
            corners = [int(n) for n in row[: element_type.corners]]
            for side_number, side in enumerate(element_type.sides, start=1):
                key = frozenset(corners[i] for i in side)
                lookup.setdefault(key, (offset + local_index, side_number))
        offset += len(block.connectivity)
    return lookup


def _read_sidesets(data, typed_blocks, cell_tags, mesh_dim, path) -> None:
    """Boundary groups: cells one dimension below the mesh, resolved to (elem, side)."""
    boundary = [(et, conn, fams) for et, conn, fams in typed_blocks if et.dim == mesh_dim - 1]
    named: Dict[str, List[Tuple[int, int]]] = {}
    lookup: Optional[Dict[frozenset, Tuple[int, int]]] = None

    for element_type, connectivity, families in boundary:
        for row, family in zip(connectivity, families):
            names = _group_names(cell_tags, family)
            if not names:
                continue
            if lookup is None:
                lookup = _side_lookup(data)
            corners = frozenset(int(n) for n in row[: element_type.corners])
            match = lookup.get(corners)
            if match is None:
                raise ConversionError(
                    f"{path.name}: a face in group '{names[0]}' does not match any side of "
                    f"any element. Its corner nodes are {sorted(corners)}. Either the mesh "
                    f"has boundary elements not attached to the volume, or this "
                    f"converter's side table for "
                    f"{data.blocks[0].element_type.meshio if data.blocks else '?'} is "
                    f"wrong — see moosebridge/core/mesh/elements.py."
                )
            for name in names:
                named.setdefault(name, []).append(match)

    _reject_misplaced_groups(typed_blocks, cell_tags, mesh_dim, path)
    data.sidesets = [SideSet(name=name, pairs=pairs) for name, pairs in named.items()]


def _reject_misplaced_groups(typed_blocks, cell_tags, mesh_dim, path) -> None:
    """A named group at a dimension Exodus has no role for is an error, not a silent drop.

    In a 3D mesh MED routinely carries unnamed edge elements, which are simply ignored; a
    *named* edge group is different — the user meant something by it, and dropping it would
    lose a contract name without saying so.
    """
    for element_type, _conn, families in typed_blocks:
        if element_type.dim in (mesh_dim, mesh_dim - 1):
            continue
        offenders = sorted(
            {
                name
                for family in set(int(f) for f in families)
                for name in _group_names(cell_tags, family)
            }
        )
        if offenders:
            raise ConversionError(
                f"{path.name}: group(s) {', '.join(offenders)} are on "
                f"{element_type.meshio} elements (dimension {element_type.dim}) in a "
                f"{mesh_dim}D mesh. Exodus has no role for that: blocks are "
                f"{mesh_dim}D, sidesets {mesh_dim - 1}D and nodesets are nodes. Put the "
                f"group on one of those, or remove it."
            )


def _read_nodesets(data, mesh, point_tags) -> None:
    import numpy as np

    if not point_tags:
        return
    families = mesh.point_data.get("point_tags")
    if families is None:
        return
    families = np.asarray(families, dtype=int)
    for family, names in sorted(point_tags.items()):
        node_ids = [int(i) for i in np.nonzero(families == int(family))[0]]
        if not node_ids:
            continue
        for name in names:
            if str(name).strip():
                data.nodesets.append(NodeSet(name=str(name), nodes=node_ids))


# -- writing ------------------------------------------------------------------------


def _check_names(data: MeshData) -> None:
    for role, names in data.names().items():
        for name in names:
            if len(name) > MAX_NAME_LENGTH:
                raise ConversionError(
                    f"{role[:-1]} name '{name}' is {len(name)} characters; Exodus caps "
                    f"names at {MAX_NAME_LENGTH}, so it would be silently truncated and "
                    f"stop matching the name in study.json."
                )


def write_exodus(
    data: MeshData, path: Path, title: str = "", source: Optional[Path] = None
) -> Path:
    """Write *data* as an Exodus II file, names and all.

    The structure mirrors what libMesh itself writes — separate `coordx`/`coordy`/`coordz`
    variables, `|S1` char arrays of width `len_name` for every name list, 1-based
    connectivity and 1-based global element ids in sidesets, and the `file_size = 1`
    (64-bit offset) NetCDF3 flavour that the Exodus library produces.
    """
    import netCDF4
    import numpy as np

    _check_names(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with netCDF4.Dataset(str(path), "w", format="NETCDF3_64BIT_OFFSET") as out:
        out.api_version = np.float32(8.11)
        out.version = np.float32(8.11)
        out.floating_point_word_size = np.int32(8)
        out.file_size = np.int32(1)
        out.maximum_name_length = np.int32(MAX_NAME_LENGTH)
        out.int64_status = np.int32(0)
        out.title = title or path.name

        out.createDimension("len_name", LEN_NAME)
        out.createDimension("len_string", LEN_NAME)
        out.createDimension("len_line", 81)
        out.createDimension("four", 4)
        out.createDimension("time_step", None)
        out.createDimension("num_dim", data.dim)
        out.createDimension("num_nodes", len(data.points))
        out.createDimension("num_elem", data.num_elements)
        out.createDimension("num_el_blk", len(data.blocks))

        out.createVariable("time_whole", "f8", ("time_step",))

        for axis in range(data.dim):
            var = out.createVariable("coord" + "xyz"[axis], "f8", ("num_nodes",))
            var[:] = np.asarray(data.points[:, axis], dtype="f8")
        _write_names(out, "coor_names", list("xyz"[: data.dim]), "num_dim")

        # Identity maps. Optional in Exodus, but libMesh writes them and their absence
        # makes some readers invent their own numbering.
        out.createVariable("node_num_map", "i4", ("num_nodes",))[:] = np.arange(
            1, len(data.points) + 1, dtype="i4"
        )
        out.createVariable("elem_num_map", "i4", ("num_elem",))[:] = np.arange(
            1, data.num_elements + 1, dtype="i4"
        )

        _write_blocks(out, data)
        _write_sidesets(out, data)
        _write_nodesets(out, data)

    _write_sidecar(data, path, source)
    return path


def _write_names(out, variable: str, names: Sequence[str], count_dim: str) -> None:
    """Write a name list as Exodus's `|S1` char matrix, NUL-filled."""
    import netCDF4
    import numpy as np

    var = out.createVariable(variable, "S1", (count_dim, "len_name"), fill_value="\x00")
    padded = np.array(
        [name.encode("ascii")[:MAX_NAME_LENGTH] for name in names], dtype=f"S{LEN_NAME}"
    )
    var[:] = netCDF4.stringtochar(padded)


def _write_ids(out, variable: str, count_dim: str, count: int) -> None:
    """The `*_prop1` id array and its matching `*_status` flags."""
    import numpy as np

    prop = out.createVariable(variable + "_prop1", "i4", (count_dim,))
    # setncattr, not `prop.name = ...`: netCDF4 reserves `name` on Variable objects and
    # rebinding it raises. The attribute itself is what Exodus calls the property name.
    prop.setncattr("name", "ID")
    prop[:] = np.arange(1, count + 1, dtype="i4")
    out.createVariable(variable + "_status", "i4", (count_dim,))[:] = np.ones(count, dtype="i4")


def _write_blocks(out, data: MeshData) -> None:
    import numpy as np

    _write_ids(out, "eb", "num_el_blk", len(data.blocks))
    _write_names(out, "eb_names", [b.name for b in data.blocks], "num_el_blk")

    for index, block in enumerate(data.blocks, start=1):
        rows, per_element = block.connectivity.shape
        out.createDimension(f"num_el_in_blk{index}", rows)
        out.createDimension(f"num_nod_per_el{index}", per_element)
        var = out.createVariable(
            f"connect{index}", "i4", (f"num_el_in_blk{index}", f"num_nod_per_el{index}")
        )
        var.elem_type = block.element_type.exodus
        # Exodus connectivity is 1-based.
        var[:] = np.asarray(block.connectivity, dtype="i4") + 1


def _write_sidesets(out, data: MeshData) -> None:
    import numpy as np

    if not data.sidesets:
        return
    out.createDimension("num_side_sets", len(data.sidesets))
    _write_ids(out, "ss", "num_side_sets", len(data.sidesets))
    _write_names(out, "ss_names", [s.name for s in data.sidesets], "num_side_sets")

    for index, sideset in enumerate(data.sidesets, start=1):
        out.createDimension(f"num_side_ss{index}", len(sideset.pairs))
        elems = out.createVariable(f"elem_ss{index}", "i4", (f"num_side_ss{index}",))
        sides = out.createVariable(f"side_ss{index}", "i4", (f"num_side_ss{index}",))
        elems[:] = np.array([e + 1 for e, _ in sideset.pairs], dtype="i4")
        sides[:] = np.array([s for _, s in sideset.pairs], dtype="i4")


def _write_nodesets(out, data: MeshData) -> None:
    import numpy as np

    if not data.nodesets:
        return
    out.createDimension("num_node_sets", len(data.nodesets))
    _write_ids(out, "ns", "num_node_sets", len(data.nodesets))
    _write_names(out, "ns_names", [n.name for n in data.nodesets], "num_node_sets")

    for index, nodeset in enumerate(data.nodesets, start=1):
        out.createDimension(f"num_nod_ns{index}", len(nodeset.nodes))
        var = out.createVariable(f"node_ns{index}", "i4", (f"num_nod_ns{index}",))
        var[:] = np.array([n + 1 for n in nodeset.nodes], dtype="i4")


def _write_sidecar(data: MeshData, mesh_path: Path, source: Optional[Path] = None) -> Path:
    """Record the group names next to the mesh, as plain JSON.

    This keeps `netCDF4` out of the *validation* path: `physics/base.py` checks BC boundary
    names against the mesh's real groups, and reading a small JSON file is both cheaper and
    one dependency lighter than opening the Exodus file to do it. It is also directly
    readable by a human wondering what names a mesh offers.

    It also records what the mesh was made from — the source MED's digest and the
    converter version — which is how `ensure_exodus` knows whether it is still current.
    """
    sidecar = mesh_path.with_suffix(mesh_path.suffix + SIDECAR_SUFFIX)
    payload = dict(data.names())
    payload["mesh"] = mesh_path.name
    payload["dim"] = data.dim
    payload["converter"] = CONVERTER_VERSION
    if source is not None:
        payload["source"] = Path(source).name
        payload["source_sha256"] = file_digest(Path(source))
    sidecar.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sidecar


# -- the one call most callers want -------------------------------------------------


def convert(med_path: Path, exodus_path: Optional[Path] = None) -> Path:
    """MED in, Exodus out. Returns the path written."""
    med_path = Path(med_path)
    target = Path(exodus_path) if exodus_path else med_path.with_suffix(".e")
    data = read_med(med_path)
    return write_exodus(data, target, title=med_path.stem, source=med_path)


def ensure_exodus(source: Path, target: Optional[Path] = None) -> Path:
    """Make sure an Exodus file exists for *source*, converting only when needed.

    *source* may be the MED straight out of SALOME or an already converted Exodus. The
    conversion is skipped only when the Exodus's sidecar says it was made from a MED with
    exactly these bytes, by this converter version. So calling this before every run
    costs one hash on an unchanged mesh, and is safe to repeat from the UI.

    It used to compare mtimes, which missed two cases (audit R11): a MED replaced by a file
    with an older mtime (a copy that preserved times, a restore from backup) kept the old
    Exodus, and a fix to the converter never reached a mesh converted before it.
    """
    source = Path(source)
    if not source.is_file():
        raise ConversionError(f"no mesh file at {source}")

    if source.suffix.lower() != ".med":
        if target is not None and Path(target) != source:
            raise ConversionError(
                f"{source.name} is already Exodus; refusing to write it to "
                f"{Path(target).name} as if it were a conversion."
            )
        sidecar = source.with_suffix(source.suffix + SIDECAR_SUFFIX)
        if not sidecar.is_file():
            raise ConversionError(
                f"{source.name} is an Exodus mesh with no {SIDECAR_SUFFIX} beside it, so "
                f"its group names are unknown to validation. Point study.json at the MED "
                f"instead and let the bridge convert it, which writes the sidecar."
            )
        return source

    exodus = Path(target) if target else source.with_suffix(".e")
    sidecar = exodus.with_suffix(exodus.suffix + SIDECAR_SUFFIX)
    if exodus.is_file() and _made_from(sidecar, source):
        return exodus
    return convert(source, exodus)


def _made_from(sidecar: Path, source: Path) -> bool:
    """Whether *sidecar* records a conversion of exactly *source*, by this converter."""
    if not sidecar.is_file():
        return False
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        payload.get("converter") == CONVERTER_VERSION
        and payload.get("source_sha256") == file_digest(source)
    )


def group_names(mesh_path: Path) -> Dict[str, List[str]]:
    """The group names a converted mesh offers, read from the sidecar.

    Used by validation so a study's BC boundary names can be checked against the mesh
    without a NetCDF dependency — the section 2.4 contract, enforced before the solver is
    ever started.
    """
    mesh_path = Path(mesh_path)
    sidecar = mesh_path.with_suffix(mesh_path.suffix + SIDECAR_SUFFIX)
    if not sidecar.is_file():
        raise ConversionError(
            f"no group sidecar at {sidecar.name}. It is written beside the mesh by "
            f"convert(); regenerate the mesh with `moosebridge mesh <study>`."
        )
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    return {role: list(payload.get(role, [])) for role in ("blocks", "sidesets", "nodesets")}
