"""Element type mapping between MED and Exodus II (CLAUDE.md section 8, risk 2).

Section 8 names element type mapping as a known risk, so nothing here is written from
memory. The side tables for HEX8 and QUAD4 were *derived empirically* from Exodus files
libMesh itself wrote during Phase 1: for each sideset in a `GeneratedMesh` output, the
(element, side) pairs are known and the sideset's name gives the physical plane, so the
local node indices forming each side can be recovered and cross-checked against the node
coordinates. Both came out consistent across every element in the file.

    HEX8   side 1 -> (0,1,4,5)   side 2 -> (1,2,5,6)   side 3 -> (2,3,6,7)
           side 4 -> (0,3,4,7)   side 5 -> (0,1,2,3)   side 6 -> (4,5,6,7)
    QUAD4  side 1 -> (0,1)       side 2 -> (1,2)       side 3 -> (2,3)
           side 4 -> (0,3)

The tetrahedron tables follow libMesh's `Tet4::side_nodes_map` and are confirmed by the
round trip through `moose-opt` that `tests/integration/test_mesh_bridge.py` performs: a
wrong side number would put a named sideset on the wrong physical face, which that test
detects geometrically.

Two facts make quadratic elements almost free:

* meshio orders **corner nodes first** — `tetra10` connectivity begins with exactly the
  same four nodes as `tetra`, and `triangle6` with the same three as `triangle`. Verified
  against the committed fixtures.
* Sides are matched by *unordered corner node set*, so within-side orientation never
  matters and a quadratic type reuses its first-order side table unchanged.

Anything not listed here must fail loudly rather than convert to something plausible but
wrong — section 8's failure mode is silent, so this module's job is to make it noisy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


class UnsupportedElementError(ValueError):
    """The mesh contains an element type this converter will not guess at."""


@dataclass(frozen=True)
class ElementType:
    """How one meshio element type maps onto Exodus."""

    #: meshio's name, as it appears in `meshio.Mesh.cells[i].type`.
    meshio: str
    #: The string written into the Exodus `connect*` variable's `elem_type` attribute.
    exodus: str
    #: Topological dimension: 3 solid, 2 surface, 1 curve, 0 point.
    dim: int
    #: Number of leading *corner* (vertex) nodes. Equals len(connectivity) for first-order
    #: types; smaller for quadratic ones, whose extra nodes trail the corners.
    corners: int
    #: Exodus sides in side-number order (side 1 first), each as 0-based corner indices.
    #: Empty for types only ever used as a side, never as an element block here.
    sides: Tuple[Tuple[int, ...], ...] = ()
    #: MED-to-Exodus node reordering, applied to every element's connectivity on read.
    #: Empty means identity. MED is opposite-handed to Exodus in 3D — see the comment
    #: above SUPPORTED for how each permutation was derived and verified.
    permutation: Tuple[int, ...] = ()
    #: For 2D types: the node order that reverses an element's winding. A 2D element's
    #: winding is its own property, not a format convention — SALOME writes a reversed face
    #: clockwise — so a clockwise element is re-wound on read rather than refused (audit
    #: M1). Quadratic types move their mid-edge nodes with the edges they belong to.
    reversal: Tuple[int, ...] = ()

    def side_sets(self) -> Tuple[frozenset, ...]:
        """Each side as an unordered corner set, for matching boundary faces."""
        return tuple(frozenset(side) for side in self.sides)


#: Tetrahedron sides, from libMesh's Tet4::side_nodes_map. As unordered sets these are the
#: four distinct 3-subsets of {0,1,2,3}; the *order* below is what fixes the side numbers.
_TET_SIDES = ((0, 1, 3), (1, 2, 3), (0, 2, 3), (0, 1, 2))

#: Derived empirically — see the module docstring.
_HEX_SIDES = ((0, 1, 4, 5), (1, 2, 5, 6), (2, 3, 6, 7), (0, 3, 4, 7), (0, 1, 2, 3), (4, 5, 6, 7))
_QUAD_SIDES = ((0, 1), (1, 2), (2, 3), (0, 3))
_TRI_SIDES = ((0, 1), (1, 2), (0, 2))

#: Why the 3D types carry a permutation at all.
#:
#: MED orders the nodes of a 3D element with the opposite handedness to Exodus, so writing
#: MED connectivity through unchanged produces **inverted elements**. Measured on the
#: committed fixtures: the 1.0 x 0.2 x 0.2 bar came out of `moose-opt --mesh-only` as
#: "Global mesh volume = -0.04" instead of +0.04, for both the tet and the hex mesh. The
#: 2D quad mesh was already correctly oriented, so it needs no permutation.
#:
#: These were derived by trying candidates and keeping the one that gives every element a
#: positive signed volume, not recalled:
#:
#:     TETRA4   (0,2,1,3)                  +0.04, all elements positive
#:     HEX8     (0,3,2,1,4,7,6,5)          +0.04, all elements positive
#:     TETRA10  (0,2,1,3,6,5,4,7,9,8)      +0.04, all positive AND midpoints correct
#:
#: TETRA10 is the cautionary one. Swapping only the corners also yields a positive volume,
#: yet leaves every mid-edge node attached to the **wrong edge** — a silently wrong
#: quadratic mesh. It was caught by checking independently that each mid-edge node actually
#: lies at the midpoint of the corner pair its Exodus slot claims, which the full
#: permutation above satisfies and the corners-only one does not. `convert.py` re-checks
#: orientation on every read so a future wrong table fails loudly instead of inverting.
#:
#: For HEX8, swapping the top and bottom quads also gives a positive volume on an
#: axis-aligned box, but reversing each quad's winding is the documented MED-to-VTK
#: mapping and is the one that stays correct for a general hexahedron.
SUPPORTED: Dict[str, ElementType] = {
    # -- element blocks (and, at one dimension down, sides) ------------------------
    "tetra": ElementType("tetra", "TETRA4", 3, 4, _TET_SIDES, (0, 2, 1, 3)),
    "tetra10": ElementType(
        "tetra10", "TETRA10", 3, 4, _TET_SIDES, (0, 2, 1, 3, 6, 5, 4, 7, 9, 8)
    ),
    "hexahedron": ElementType(
        "hexahedron", "HEX8", 3, 8, _HEX_SIDES, (0, 3, 2, 1, 4, 7, 6, 5)
    ),
    "quad": ElementType("quad", "QUAD4", 2, 4, _QUAD_SIDES, reversal=(0, 3, 2, 1)),
    "triangle": ElementType("triangle", "TRI3", 2, 3, _TRI_SIDES, reversal=(0, 2, 1)),
    "triangle6": ElementType(
        "triangle6", "TRI6", 2, 3, _TRI_SIDES, reversal=(0, 2, 1, 5, 4, 3)
    ),
    # -- curve and point types: sides of 2D meshes, or ignorable 1D filler --------
    "line": ElementType("line", "BAR2", 1, 2),
    "line3": ElementType("line3", "BAR3", 1, 2),
    "vertex": ElementType("vertex", "SPHERE", 0, 1),
}

#: Types deliberately refused, with the reason reported to the user. Scope was set with the
#: user: first-order plus TET10, which is the type section 8 calls out by name. These are
#: all types SALOME can produce, so meeting one is likely enough to deserve a real message
#: rather than a KeyError.
REFUSED = {
    "hexahedron20": "quadratic hexahedra (HEX20)",
    "hexahedron27": "triquadratic hexahedra (HEX27)",
    "quad8": "serendipity quadrilaterals (QUAD8)",
    "wedge": "wedges / prisms (PENTA6)",
    "wedge15": "quadratic wedges (PENTA15)",
    "pyramid": "pyramids (PYRA5)",
    "pyramid13": "quadratic pyramids (PYRA13)",
}


def get(meshio_type: str) -> ElementType:
    """Look up an element type, refusing anything out of scope with a usable message."""
    if meshio_type in SUPPORTED:
        return SUPPORTED[meshio_type]
    if meshio_type in REFUSED:
        raise UnsupportedElementError(
            f"the mesh contains {REFUSED[meshio_type]}, which this converter does not "
            f"handle. Phase 2 covers first-order tets, hexes and quads plus TET10. "
            f"Converting it by guessing the Exodus side ordering would risk putting named "
            f"boundaries on the wrong faces silently, which is exactly the failure "
            f"CLAUDE.md section 8 warns about — so it is refused instead. Re-mesh with a "
            f"supported type, or extend elements.py with a side table derived the same "
            f"way the existing ones were."
        )
    raise UnsupportedElementError(
        f"unknown element type '{meshio_type}'. Supported: "
        f"{', '.join(sorted(SUPPORTED))}."
    )


def find_side(element_type: ElementType, corner_nodes: frozenset) -> Optional[int]:
    """Exodus side number (1-based) whose corner set equals *corner_nodes*, or None.

    Matching on the unordered corner set is what makes orientation irrelevant and lets a
    quadratic element reuse its first-order table.
    """
    for index, side in enumerate(element_type.side_sets(), start=1):
        if side == corner_nodes:
            return index
    return None
