"""Phase 2's exit criterion, as libMesh sees it.

`CLAUDE.md` section 6 asks for "group names verified in Exodus for 3D tet, hex, 2D quad".
`tests/unit/test_mesh_convert.py` asserts the names are in the file we wrote; these tests
carry the stronger claim — that **MOOSE reads them back**. The distinction matters: our
writer and a NetCDF reader can only ever agree with each other, whereas `moose-opt` is the
consumer the contract actually exists for.

Three things are checked per mesh, and the third is the one that would catch a subtly wrong
converter rather than an obviously broken one:

1. MOOSE reports the block and sideset names SMESH gave them.
2. MOOSE reports a **positive** mesh volume. MED orders 3D element nodes with the opposite
   handedness to Exodus, and an unpermuted conversion reads back as -0.04 instead of +0.04
   while otherwise looking perfectly healthy (decision D7).
3. Each named sideset's bounding box lies on the plane its name implies, so a name has not
   merely survived but survived *attached to the right face*.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from moosebridge.core.mesh import convert
from moosebridge.core.runner import docker as docker_runner

pytestmark = pytest.mark.docker

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: name -> (expected block, expected sidesets, expected volume)
MESHES = {
    "bar_tet4": ("bar", {"clamped", "loaded", "insulated"}, 0.04),
    "bar_tet10": ("bar", {"clamped", "loaded", "insulated"}, 0.04),
    "bar_hex8": ("bar", {"clamped", "loaded", "insulated"}, 0.04),
    "plate_quad4": ("plate", {"clamped", "loaded"}, 0.2),
}

#: Where each named boundary must be, as (axis index, value). The bar fixtures are
#: 1.0 x 0.2 x 0.2; the plate is 1.0 x 0.2 in XY.
PLANES = {"clamped": (0, 0.0), "loaded": (0, 1.0), "insulated": (1, 0.0)}

_VOLUME = re.compile(r"Global mesh volume\s*=\s*(\S+)")
_SUBDOMAIN = re.compile(r"Subdomain\s+\d+\s+\(([^)]*)\)")
_SIDESET = re.compile(r"Sideset\s+\d+\s+\(([^)]*)\)")


@pytest.fixture(params=sorted(MESHES))
def converted_in_root(request, studies_root):
    """Convert one fixture inside the studies root, where the container can see it.

    Must be the real root rather than tmp_path: it is the only directory bind-mounted into
    the container, and Docker Desktop's daemon cannot see the distro's /home (decision D3).
    """
    name = request.param
    work = Path(studies_root) / f"_test_mesh_{name}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        med = work / f"{name}.med"
        shutil.copyfile(FIXTURES / f"{name}.med", med)
        yield name, convert.convert(med)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _sideset_blocks(output: str):
    """Split MOOSE's 'Mesh Sidesets' section into one chunk per sideset."""
    section = output.split("Mesh Sidesets:", 1)
    if len(section) < 2:
        return {}
    body = section[1].split("Mesh Edgesets:", 1)[0]
    chunks = {}
    current = None
    for line in body.splitlines():
        match = _SIDESET.search(line)
        if match:
            current = match.group(1)
            chunks[current] = []
        elif current:
            chunks[current].append(line)
    return {name: "\n".join(lines) for name, lines in chunks.items()}


def test_moose_reads_the_names_and_the_mesh_is_not_inverted(converted_in_root, studies_root):
    name, exodus = converted_in_root
    want_block, want_sidesets, want_volume = MESHES[name]

    output = docker_runner.mesh_info(exodus, studies_root)

    assert want_block in _SUBDOMAIN.findall(output), (
        f"MOOSE did not report block '{want_block}' for {name}; "
        f"found {_SUBDOMAIN.findall(output)}"
    )
    assert set(_SIDESET.findall(output)) == want_sidesets

    volume = _VOLUME.search(output)
    assert volume, "MOOSE did not report a global mesh volume"
    assert float(volume.group(1)) == pytest.approx(want_volume, rel=1e-6), (
        "a negative volume here means the MED-to-Exodus node permutation in "
        "core/mesh/elements.py is wrong — the mesh is inverted (D7)"
    )


def test_named_sidesets_are_on_the_planes_their_names_imply(converted_in_root, studies_root):
    """A name that survived but moved to another face would pass the test above."""
    name, exodus = converted_in_root
    output = docker_runner.mesh_info(exodus, studies_root)

    chunks = _sideset_blocks(output)
    assert chunks, "MOOSE reported no sidesets at all"

    for sideset, text in chunks.items():
        axis, value = PLANES[sideset]
        bounds = re.findall(
            r"Bounding box (minimum|maximum): \(x,y,z\)=\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)",
            text,
        )
        assert bounds, f"no bounding box reported for sideset '{sideset}'"
        for _which, *coords in bounds:
            assert float(coords[axis]) == pytest.approx(value, abs=1e-9), (
                f"sideset '{sideset}' of {name} is at "
                f"{'xyz'[axis]}={coords[axis]}, expected {value}"
            )


def test_group_names_match_what_the_converter_recorded(converted_in_root, studies_root):
    """The sidecar, the Exodus file and MOOSE must all say the same thing."""
    name, exodus = converted_in_root
    want_block, want_sidesets, _volume = MESHES[name]

    sidecar = convert.group_names(exodus)
    assert sidecar["blocks"] == [want_block]
    assert set(sidecar["sidesets"]) == want_sidesets
    assert sidecar["nodesets"] == ["anchor"]

    output = docker_runner.mesh_info(exodus, studies_root)
    assert set(_SIDESET.findall(output)) == set(sidecar["sidesets"])
