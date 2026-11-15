"""Build the plate mesh example 05 uses, inside SALOME.

Needs SALOME, so it is run by hand rather than by the test suite — the same arrangement as
tests/fixtures/make_med_fixtures.py, and for the same reason: the committed MED lets the
example run from a clean clone without a 6.8 GB install.

    cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
    ./salome shell -- python3 /path/to/tests/examples/05_plate_from_dock/make_mesh.py

With no argument it only builds the mesh and leaves it in the study, which is what you want
before opening the dock: the dock is what exports it, and watching it do so is the point of
the exercise. Pass an output directory to also write the MED directly, which is how the
committed one was produced.

Group names are the contract (CLAUDE.md section 2.4), so they are chosen to be real user
names rather than anything MOOSE invents — and deliberately not GeneratedMesh's
left/right/top/bottom, so a name that shows up in MOOSE can only have come from SMESH.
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

#: Matches tests/fixtures/plate_quad4.med, so example 05 solves the same problem as 04.
LENGTH, WIDTH = 1.0, 0.2
MESH_SIZE = WIDTH

#: MED 4.1. SALOME's default writes MED 6.0.1, which Ubuntu's libhdf5 cannot read, and the
#: group names are lost at the first step of the bridge. See decision D8 — and note it
#: appears to work when tested inside `salome shell`, which is the trap.
MED_MINOR = 41


def build():
    """A flat plate in the XY plane, with the four groups the dock's form expects."""
    p0 = geompy.MakeVertex(0.0, 0.0, 0.0)
    p1 = geompy.MakeVertex(LENGTH, 0.0, 0.0)
    p2 = geompy.MakeVertex(LENGTH, WIDTH, 0.0)
    p3 = geompy.MakeVertex(0.0, WIDTH, 0.0)

    bottom = geompy.MakeEdge(p0, p1)
    right = geompy.MakeEdge(p1, p2)
    top = geompy.MakeEdge(p2, p3)
    left = geompy.MakeEdge(p3, p0)
    face = geompy.MakeFace(geompy.MakeWire([bottom, right, top, left]), 1)
    geompy.addToStudy(face, "plate")

    mesh = smesh.Mesh(face, "plate")
    mesh.Segment().LocalLength(MESH_SIZE)
    mesh.Quadrangle()

    # dim == mesh dim -> element block; dim - 1 -> sideset; nodes -> nodeset (decision D10).
    mesh.GroupOnGeom(face, "plate", SMESH.FACE)
    for name, edge in (("clamped", left), ("loaded", right)):
        geompy.addToStudyInFather(face, edge, name)
        mesh.GroupOnGeom(edge, name, SMESH.EDGE)
    geompy.addToStudyInFather(face, p0, "anchor")
    mesh.GroupOnGeom(p0, "anchor", SMESH.NODE)

    return mesh


def main():
    mesh = build()
    if not mesh.Compute():
        print("FAIL: Compute() returned False")
        print(" ", mesh.GetComputeErrors())
        return 1

    print(f"OK plate: {mesh.NbNodes()} nodes, {mesh.NbQuadrangles()} quadrangles")
    for group in mesh.GetGroups():
        print(f"   group {group.GetName()!r:10} type={group.GetType()} size={group.Size()}")

    if len(sys.argv) > 1:
        out_dir = Path(sys.argv[1])
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / "plate.med"
        mesh.ExportMED(str(target), overwrite=True, minor=MED_MINOR)
        print(f"\nwrote {target} ({target.stat().st_size} bytes)")
    else:
        print("\nMesh is in the study. Open Tools > Plugins > MOOSE Bridge to export it.")
    return 0


raise SystemExit(main())
