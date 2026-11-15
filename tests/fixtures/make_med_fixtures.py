"""Generate the MED fixtures the Phase 2 converter tests run against.

This is the only script in the project that needs SALOME, and it is deliberately not part
of the test run: it is executed by hand, its small MED outputs are committed, and the
converter suite then runs on a bare interpreter with no SALOME and no Docker.

    cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
    ./salome shell -- python3 /tmp/make_med_fixtures.py /mnt/d/studies/_med_fixtures

Why committed fixtures rather than generating on demand: CLAUDE.md section 2.4 makes group
names the contract, so the converter's tests must assert on names that came out of real
SMESH rather than ones we synthesised. Committing them means that authority survives
without every contributor needing a 6.8 GB SALOME install. The meshes are kept to a handful
of elements so the files stay a few KB.

Four fixtures, matching the section 6 exit criterion plus the quadratic tet section 8 calls
out by name:

    bar_tet4.med    3D tetrahedra
    bar_tet10.med   3D quadratic tetrahedra
    bar_hex8.med    3D hexahedra
    plate_quad4.med 2D quadrangles

Group names are deliberately *not* GeneratedMesh's left/right/top/bottom/back/front. Those
are legal group names, but real user names are the thing under test: a fixture that reused
MOOSE's own names could not show that a name came from SMESH rather than from MOOSE.
"""

import sys
from pathlib import Path

import salome

salome.salome_init()

import SMESH  # noqa: E402
from salome.geom import geomBuilder  # noqa: E402
from salome.smesh import smeshBuilder  # noqa: E402

geompy = geomBuilder.New()
smesh = smeshBuilder.New()

#: A bar rather than a cube, so the three face groups are visually distinguishable and a
#: transposed axis in the converter would be obvious rather than symmetric.
LENGTH, WIDTH, HEIGHT = 1.0, 0.2, 0.2

#: MED minor version to export. **Do not change this to the default.**
#:
#: SALOME 9.16's default (`minor=-1`) writes MED 6.0.1. Its string datatype encoding cannot
#: be read by Ubuntu 24.04's apt-owned libhdf5 1.10.10, so every attempt to read the group
#: names off-SALOME fails with
#:     KeyError: Unable to open object (bad version number for datatype message)
#: on FAS/<mesh>/{ELEME,NOEUD}/FAM_*/GRO/NOM — i.e. precisely the group names that
#: CLAUDE.md section 2.4 makes the contract. It appears to work when tested inside
#: `./salome shell`, because that puts SALOME's own newer libhdf5 ahead on
#: LD_LIBRARY_PATH; on the bare interpreter that core must run on, it does not.
#:
#: Measured: minor=-1/0..30 -> MED 6.0.1, names unreadable. minor=40 -> MED 4.0.1 and
#: minor=41 -> MED 4.1.0, both read back correctly. 41 is the newest that works.
MED_MINOR = 41

#: Coarse on purpose — see the module docstring. Expressed as a target edge length rather
#: than a segment count: a box's opposite edges are the same length, so LocalLength gives
#: them the same discretisation automatically, which is what Hexa_3D requires. Setting a
#: per-edge segment count instead leaves opposite edges mismatched and the hex algorithm
#: fails with "Non-quadrilateral faces are not opposite".
MESH_SIZE = WIDTH


def _face_groups_3d(mesh, box):
    """Name three faces of the box, as a user would in the GUI."""
    picks = {
        "clamped": (0.0, WIDTH / 2, HEIGHT / 2),
        "loaded": (LENGTH, WIDTH / 2, HEIGHT / 2),
        "insulated": (LENGTH / 2, 0.0, HEIGHT / 2),
    }
    for name, (x, y, z) in picks.items():
        face = geompy.GetFaceNearPoint(box, geompy.MakeVertex(x, y, z))
        geompy.addToStudyInFather(box, face, name)
        mesh.GroupOnGeom(face, name, SMESH.FACE)


def _anchor_node_group(mesh, box):
    """A single-vertex node group, so the converter's nodeset path is exercised too."""
    vertex = geompy.GetVertexNearPoint(box, geompy.MakeVertex(0.0, 0.0, 0.0))
    geompy.addToStudyInFather(box, vertex, "anchor")
    mesh.GroupOnGeom(vertex, "anchor", SMESH.NODE)


def build_bar_hex8():
    box = geompy.MakeBoxDXDYDZ(LENGTH, WIDTH, HEIGHT)
    geompy.addToStudy(box, "bar_hex8")

    mesh = smesh.Mesh(box, "bar_hex8")
    mesh.Segment().LocalLength(MESH_SIZE)
    mesh.Quadrangle()
    mesh.Hexahedron()

    mesh.GroupOnGeom(box, "bar", SMESH.VOLUME)
    _face_groups_3d(mesh, box)
    _anchor_node_group(mesh, box)
    return mesh


def build_bar_tet4():
    box = geompy.MakeBoxDXDYDZ(LENGTH, WIDTH, HEIGHT)
    geompy.addToStudy(box, "bar_tet4")

    mesh = smesh.Mesh(box, "bar_tet4")
    # NETGEN 1D-2D-3D in one algorithm; max size keeps the count small.
    netgen = mesh.Tetrahedron(smeshBuilder.NETGEN_1D2D3D)
    netgen.SetMaxSize(WIDTH)
    netgen.SetMinSize(WIDTH / 2)
    netgen.SetFineness(smeshBuilder.Coarse)

    mesh.GroupOnGeom(box, "bar", SMESH.VOLUME)
    _face_groups_3d(mesh, box)
    _anchor_node_group(mesh, box)
    return mesh


def build_bar_tet10():
    mesh = build_bar_tet4()
    mesh.SetName("bar_tet10")
    return mesh


def build_plate_quad4():
    """A 2D mesh, built flat in the XY plane so MED carries 2D coordinates."""
    p0 = geompy.MakeVertex(0.0, 0.0, 0.0)
    p1 = geompy.MakeVertex(LENGTH, 0.0, 0.0)
    p2 = geompy.MakeVertex(LENGTH, WIDTH, 0.0)
    p3 = geompy.MakeVertex(0.0, WIDTH, 0.0)

    bottom = geompy.MakeEdge(p0, p1)
    right = geompy.MakeEdge(p1, p2)
    top = geompy.MakeEdge(p2, p3)
    left = geompy.MakeEdge(p3, p0)
    face = geompy.MakeFace(geompy.MakeWire([bottom, right, top, left]), 1)
    geompy.addToStudy(face, "plate_quad4")

    mesh = smesh.Mesh(face, "plate_quad4")
    mesh.Segment().LocalLength(MESH_SIZE)
    mesh.Quadrangle()

    mesh.GroupOnGeom(face, "plate", SMESH.FACE)
    # In 2D the boundary is edges, so these become sidesets rather than the faces above.
    for name, edge in (("clamped", left), ("loaded", right)):
        geompy.addToStudyInFather(face, edge, name)
        mesh.GroupOnGeom(edge, name, SMESH.EDGE)
    geompy.addToStudyInFather(face, p0, "anchor")
    mesh.GroupOnGeom(p0, "anchor", SMESH.NODE)
    return mesh


def describe(mesh):
    """What the mesh actually contains, so the converter is written against fact."""
    counts = {
        "nodes": mesh.NbNodes(),
        "edges": mesh.NbEdges(),
        "triangles": mesh.NbTriangles(),
        "quadrangles": mesh.NbQuadrangles(),
        "tetras": mesh.NbTetras(),
        "hexas": mesh.NbHexas(),
    }
    present = {k: v for k, v in counts.items() if v}
    groups = [(g.GetName(), str(g.GetType()), g.Size()) for g in mesh.GetGroups()]
    return present, groups


def main():
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/medfix")
    out_dir.mkdir(parents=True, exist_ok=True)

    builders = [
        ("bar_tet4", build_bar_tet4, False),
        ("bar_tet10", build_bar_tet10, True),
        ("bar_hex8", build_bar_hex8, False),
        ("plate_quad4", build_plate_quad4, False),
    ]

    for name, builder, quadratic in builders:
        mesh = builder()
        ok = mesh.Compute()
        if not ok:
            print(f"FAIL {name}: Compute() returned False")
            print("  ", mesh.GetComputeErrors())
            continue
        if quadratic:
            # TET4 -> TET10. theForce3d=0 places medium nodes on the geometry.
            mesh.ConvertToQuadratic(0)

        target = out_dir / f"{name}.med"
        mesh.ExportMED(str(target), overwrite=True, minor=MED_MINOR)

        present, groups = describe(mesh)
        size = target.stat().st_size
        print(f"\nOK {name} -> {target.name} ({size} bytes)")
        print(f"   elements: {present}")
        for gname, gtype, gsize in groups:
            print(f"   group {gname!r:14} type={gtype:<8} size={gsize}")


main()
