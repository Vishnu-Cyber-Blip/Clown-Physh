"""Build the test block: one mesh every kind of simulation in the bridge can run on.

A 1.0 x 0.2 x 0.2 m box of 20 x 4 x 4 hexahedra with **all six faces named**. That is what
lets one mesh serve heat, structural, thermo-mechanical, transient and fluid-flow studies:
each of them needs somewhere to apply its conditions, and here every face is available.

    cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
    ./salome shell -- python3 /path/to/tests/examples/06_test_block/make_mesh.py [out_dir]

With no argument it builds the mesh and leaves it in the SALOME study, ready for the dock
(Tools > Plugins > MOOSE Bridge). Inside the SALOME GUI use File > Load Script instead.
With an output directory it also writes ``block.med``, which is how the committed
``mesh/block.med`` was produced.

**The face names are MOOSE's own on purpose.** ``left``/``right``/``bottom``/``top``/
``back``/``front`` are the names MOOSE's built-in GeneratedMesh gives the same six faces,
so a template or example written for a generated mesh runs on this SALOME mesh with no
boundary renamed. They are ordinary, legal group names (see core/mesh/export.py).

    left    x = 0        right   x = 1.0
    bottom  y = 0        top     y = 0.2
    back    z = 0        front   z = 0.2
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

LENGTH, WIDTH, HEIGHT = 1.0, 0.2, 0.2

#: 0.05 m edges: 20 elements along the bar, 4 x 4 across it. Small enough to solve in
#: seconds, fine enough that a temperature gradient or a velocity profile is visible.
MESH_SIZE = 0.05

#: MED 4.1. SALOME's default writes MED 6.0.1, whose group names cannot be read outside
#: SALOME — decision D8. Do not change this to the default.
MED_MINOR = 41

#: Face name -> a point at the centre of that face.
FACES = {
    "left": (0.0, WIDTH / 2, HEIGHT / 2),
    "right": (LENGTH, WIDTH / 2, HEIGHT / 2),
    "bottom": (LENGTH / 2, 0.0, HEIGHT / 2),
    "top": (LENGTH / 2, WIDTH, HEIGHT / 2),
    "back": (LENGTH / 2, WIDTH / 2, 0.0),
    "front": (LENGTH / 2, WIDTH / 2, HEIGHT),
}


def build():
    box = geompy.MakeBoxDXDYDZ(LENGTH, WIDTH, HEIGHT)
    geompy.addToStudy(box, "block")

    mesh = smesh.Mesh(box, "block")
    # A target edge length rather than a segment count: opposite edges of a box are the
    # same length, so they get the same division, which is what the hexahedron algorithm
    # requires.
    mesh.Segment().LocalLength(MESH_SIZE)
    mesh.Quadrangle()
    mesh.Hexahedron()

    # Group dimension decides the role (decision D10): volume -> block, face -> sideset,
    # node -> nodeset.
    mesh.GroupOnGeom(box, "block", SMESH.VOLUME)
    for name, (x, y, z) in FACES.items():
        face = geompy.GetFaceNearPoint(box, geompy.MakeVertex(x, y, z))
        geompy.addToStudyInFather(box, face, name)
        mesh.GroupOnGeom(face, name, SMESH.FACE)
    corner = geompy.GetVertexNearPoint(box, geompy.MakeVertex(0.0, 0.0, 0.0))
    geompy.addToStudyInFather(box, corner, "anchor")
    mesh.GroupOnGeom(corner, "anchor", SMESH.NODE)
    return mesh


def main():
    mesh = build()
    if not mesh.Compute():
        print("FAIL: Compute() returned False")
        print(" ", mesh.GetComputeErrors())
        return 1

    print(f"OK block: {mesh.NbNodes()} nodes, {mesh.NbHexas()} hexahedra")
    for group in mesh.GetGroups():
        print(f"   group {group.GetName()!r:9} type={group.GetType()} size={group.Size()}")

    if len(sys.argv) > 1:
        out_dir = Path(sys.argv[1])
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / "block.med"
        mesh.ExportMED(str(target), overwrite=True, minor=MED_MINOR)
        print(f"\nwrote {target} ({target.stat().st_size} bytes)")
    else:
        if salome.sg.hasDesktop():
            salome.sg.updateObjBrowser()
        print("\nMesh is in the study. Open Tools > Plugins > MOOSE Bridge to use it.")
    return 0


# Not `raise SystemExit(...)`: this file is also run through File > Load Script inside the
# SALOME GUI, where exiting the interpreter would take the session with it.
_status = main()
if __name__ == "__main__" and not salome.sg.hasDesktop():
    sys.exit(_status)
