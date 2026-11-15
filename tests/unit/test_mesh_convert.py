"""The section 2.4 contract: group names survive MED to Exodus.

Section 8 names group loss in mesh conversion as the project's most likely failure mode, so
these are the tests that matter most in the repository. They run on a bare interpreter
against the committed MED fixtures — no SALOME, no Docker — because the names in those
fixtures came out of real SMESH and are therefore evidence rather than a restatement of
what the converter happens to do.

The names are read back out of the written Exodus file with `netCDF4`, i.e. by a different
library than the one that wrote them, so the assertion is on the file's actual content.

`tests/integration/test_mesh_bridge.py` carries the stronger claim — that libMesh agrees —
but needs the container, so it lives there.
"""

from __future__ import annotations

from pathlib import Path

import pytest

meshio = pytest.importorskip("meshio", reason="the mesh bridge needs meshio (python3-meshio)")
netCDF4 = pytest.importorskip("netCDF4", reason="the mesh bridge needs netCDF4 (python3-netcdf4)")
np = pytest.importorskip("numpy")

from moosebridge.core.mesh import convert, elements  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: What each fixture must yield. Written out rather than derived, so a converter change
#: that quietly renames or drops a group fails here instead of agreeing with itself.
#: The bar fixtures are 1.0 x 0.2 x 0.2; the plate is 1.0 x 0.2 in the XY plane.
EXPECTED = {
    "bar_tet4": {
        "exodus_type": "TETRA4",
        "dim": 3,
        "blocks": ["bar"],
        "sidesets": {"clamped", "loaded", "insulated"},
        "nodesets": ["anchor"],
        "volume": 0.04,
    },
    "bar_tet10": {
        "exodus_type": "TETRA10",
        "dim": 3,
        "blocks": ["bar"],
        "sidesets": {"clamped", "loaded", "insulated"},
        "nodesets": ["anchor"],
        "volume": 0.04,
    },
    "bar_hex8": {
        "exodus_type": "HEX8",
        "dim": 3,
        "blocks": ["bar"],
        "sidesets": {"clamped", "loaded", "insulated"},
        "nodesets": ["anchor"],
        "volume": 0.04,
    },
    "plate_quad4": {
        "exodus_type": "QUAD4",
        "dim": 2,
        "blocks": ["plate"],
        "sidesets": {"clamped", "loaded"},
        "nodesets": ["anchor"],
        "volume": 0.2,
    },
}

#: Where each named boundary must sit. This is what distinguishes "the name is in the file"
#: from "the name is on the right face" — a wrong side table in elements.py would keep the
#: former and break the latter.
PLANES = {
    "clamped": (0, 0.0),
    "loaded": (0, 1.0),
    "insulated": (1, 0.0),
}

ALL_FIXTURES = sorted(EXPECTED)


def decode_names(dataset, variable):
    """Read one of Exodus's `|S1` NUL-padded name matrices."""
    if variable not in dataset.variables:
        return []
    rows = np.ma.filled(dataset.variables[variable][:], b"")
    return [b"".join(row).decode("ascii").strip("\x00").strip() for row in rows]


@pytest.fixture(params=ALL_FIXTURES)
def converted(request, tmp_path):
    """Convert one fixture into tmp_path, returning (name, MeshData, exodus path)."""
    name = request.param
    data = convert.read_med(FIXTURES / f"{name}.med")
    target = convert.write_exodus(data, tmp_path / f"{name}.e")
    return name, data, target


class TestGroupNamesSurvive:
    """The contract itself."""

    def test_block_sideset_and_nodeset_names_are_in_the_file(self, converted):
        name, _data, path = converted
        want = EXPECTED[name]
        with netCDF4.Dataset(str(path)) as out:
            assert decode_names(out, "eb_names") == want["blocks"]
            assert set(decode_names(out, "ss_names")) == want["sidesets"]
            assert decode_names(out, "ns_names") == want["nodesets"]

    def test_no_group_is_silently_dropped(self, converted):
        """Every named SMESH group must appear somewhere — none may vanish."""
        name, _data, path = converted
        want = EXPECTED[name]
        expected_all = set(want["blocks"]) | want["sidesets"] | set(want["nodesets"])
        with netCDF4.Dataset(str(path)) as out:
            found = set()
            for variable in ("eb_names", "ss_names", "ns_names"):
                found.update(n for n in decode_names(out, variable) if n)
        assert found == expected_all

    def test_sidecar_agrees_with_the_file(self, converted):
        _name, data, path = converted
        sidecar = convert.group_names(path)
        with netCDF4.Dataset(str(path)) as out:
            assert sidecar["blocks"] == decode_names(out, "eb_names")
            assert sidecar["sidesets"] == decode_names(out, "ss_names")
            assert sidecar["nodesets"] == decode_names(out, "ns_names")
        assert sidecar == {k: v for k, v in data.names().items()}


class TestGeometry:
    def test_element_type_maps_correctly(self, converted):
        name, data, path = converted
        assert data.blocks[0].element_type.exodus == EXPECTED[name]["exodus_type"]
        with netCDF4.Dataset(str(path)) as out:
            assert out.variables["connect1"].elem_type == EXPECTED[name]["exodus_type"]

    def test_dimension_is_right(self, converted):
        name, data, _path = converted
        assert data.dim == EXPECTED[name]["dim"]

    def test_elements_are_positively_oriented(self, converted):
        """MED is opposite-handed to Exodus in 3D; an unpermuted mesh inverts (D7).

        Without the permutations in elements.py the bar fixtures come out of MOOSE as
        "Global mesh volume = -0.04". The total here is signed, so it catches that.
        """
        name, data, _path = converted
        block = data.blocks[0]
        total = sum(
            convert._signed_measure(data.points, row[: block.element_type.corners],
                                    block.element_type)
            for row in block.connectivity
        )
        assert total == pytest.approx(EXPECTED[name]["volume"], rel=1e-9)

    def test_named_boundaries_land_on_the_right_faces(self, converted):
        """A sideset's faces must lie on the plane its name implies.

        This is the test that would catch a wrong side table: the name would still be
        present and the file still valid, but the boundary would be somewhere else.
        """
        _name, data, _path = converted
        flat = [
            (block, row)
            for block in data.blocks
            for row in block.connectivity
        ]
        for sideset in data.sidesets:
            axis, value = PLANES[sideset.name]
            for element_index, side_number in sideset.pairs:
                block, row = flat[element_index]
                corners = row[: block.element_type.corners]
                side = block.element_type.sides[side_number - 1]
                for local in side:
                    coordinate = data.points[int(corners[local])][axis]
                    assert coordinate == pytest.approx(value, abs=1e-9), (
                        f"sideset '{sideset.name}' includes a node at "
                        f"{'xyz'[axis]}={coordinate}, expected {value}"
                    )

    def test_connectivity_is_one_based_in_the_file(self, converted):
        _name, _data, path = converted
        with netCDF4.Dataset(str(path)) as out:
            connectivity = out.variables["connect1"][:]
            assert connectivity.min() >= 1
            assert connectivity.max() <= len(out.dimensions["num_nodes"])

    def test_sideset_element_ids_are_one_based_and_in_range(self, converted):
        _name, data, path = converted
        with netCDF4.Dataset(str(path)) as out:
            for index in range(1, len(data.sidesets) + 1):
                elems = out.variables[f"elem_ss{index}"][:]
                sides = out.variables[f"side_ss{index}"][:]
                assert elems.min() >= 1
                assert elems.max() <= data.num_elements
                assert sides.min() >= 1


class TestOrientationGuard:
    """An inverted mesh must be refused, not written."""

    def test_inverted_elements_are_refused(self):
        tetra = elements.SUPPORTED["tetra"]
        points = np.array([[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
        # Swapping two nodes flips the sign of the volume.
        flipped = np.array([[0, 2, 1, 3]])
        data = convert.MeshData(
            points=points,
            dim=3,
            blocks=[convert.ElementBlock("bar", tetra, flipped)],
        )
        with pytest.raises(convert.ConversionError, match="inverted"):
            convert.check_orientation(data)

    def test_the_message_points_at_the_permutation(self):
        tetra = elements.SUPPORTED["tetra"]
        points = np.array([[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
        data = convert.MeshData(
            points=points,
            dim=3,
            blocks=[convert.ElementBlock("bar", tetra, np.array([[0, 2, 1, 3]]))],
        )
        with pytest.raises(convert.ConversionError, match="elements.py"):
            convert.check_orientation(data)


class TestElementTypes:
    @pytest.mark.parametrize("refused", sorted(elements.REFUSED))
    def test_out_of_scope_types_fail_loudly(self, refused):
        """Section 8's failure mode is silent, so refusing must not be."""
        with pytest.raises(elements.UnsupportedElementError) as excinfo:
            elements.get(refused)
        message = str(excinfo.value)
        assert "section 8" in message
        assert "elements.py" in message

    def test_unknown_type_lists_what_is_supported(self):
        with pytest.raises(elements.UnsupportedElementError, match="tetra"):
            elements.get("dodecahedron")

    def test_quadratic_types_reuse_their_first_order_side_table(self):
        """meshio puts corner nodes first, so the tables are shared — verify they are."""
        assert elements.SUPPORTED["tetra10"].sides == elements.SUPPORTED["tetra"].sides
        assert elements.SUPPORTED["triangle6"].sides == elements.SUPPORTED["triangle"].sides

    def test_corner_counts_are_below_node_counts_for_quadratic(self):
        assert elements.SUPPORTED["tetra10"].corners == 4
        assert elements.SUPPORTED["triangle6"].corners == 3

    def test_find_side_matches_regardless_of_order(self):
        hexa = elements.SUPPORTED["hexahedron"]
        assert elements.find_side(hexa, frozenset({0, 1, 4, 5})) == 1
        assert elements.find_side(hexa, frozenset({5, 4, 1, 0})) == 1
        assert elements.find_side(hexa, frozenset({4, 5, 6, 7})) == 6
        assert elements.find_side(hexa, frozenset({0, 1, 2})) is None

    def test_every_hex_side_is_distinct(self):
        hexa = elements.SUPPORTED["hexahedron"]
        assert len(set(hexa.side_sets())) == 6

    def test_every_tet_side_is_distinct(self):
        tetra = elements.SUPPORTED["tetra"]
        assert len(set(tetra.side_sets())) == 4

    def test_permutations_are_genuine_reorderings(self):
        """A permutation must use each node slot exactly once."""
        for element_type in elements.SUPPORTED.values():
            if not element_type.permutation:
                continue
            assert sorted(element_type.permutation) == list(range(len(element_type.permutation)))


class TestReadErrors:
    def test_missing_file(self, tmp_path):
        with pytest.raises(convert.ConversionError, match="no MED file"):
            convert.read_med(tmp_path / "absent.med")

    def test_not_a_med_file(self, tmp_path):
        bogus = tmp_path / "bogus.med"
        bogus.write_text("this is not HDF5", encoding="utf-8")
        # ConversionError specifically: h5py's raw OSError used to escape as a traceback.
        with pytest.raises(convert.ConversionError, match="not a readable MED file"):
            convert.read_med(bogus)

    def test_over_long_name_is_refused(self, tmp_path):
        tetra = elements.SUPPORTED["tetra"]
        points = np.array([[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
        data = convert.MeshData(
            points=points,
            dim=3,
            blocks=[convert.ElementBlock("x" * 40, tetra, np.array([[0, 1, 2, 3]]))],
        )
        with pytest.raises(convert.ConversionError, match="caps names"):
            convert.write_exodus(data, tmp_path / "out.e")

    def test_group_names_without_a_sidecar_explains_itself(self, tmp_path):
        orphan = tmp_path / "mesh.e"
        orphan.write_bytes(b"\x00")
        with pytest.raises(convert.ConversionError, match="sidecar"):
            convert.group_names(orphan)


class TestGroupNamesAreCheckedOnTheConverterPath:
    """A MED named directly by a study never went through export_med's name check.

    Reproduced 2026-11-15: a block called `évier` failed in the Exodus writer with a raw
    UnicodeEncodeError, and a sideset called `my wall` converted and reached the input as
    `boundary = "my wall"` — which MOOSE reads as two boundaries (audit M2).
    """

    def _data(self, block="bar", sideset="wall"):
        tetra = elements.SUPPORTED["tetra"]
        points = np.array([[0.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
        return convert.MeshData(
            points=points,
            dim=3,
            blocks=[convert.ElementBlock(block, tetra, np.array([[0, 1, 2, 3]]))],
            sidesets=[convert.SideSet(sideset, [(0, 1)])],
        )

    def test_good_names_pass(self):
        convert._check_group_names(self._data(), Path("m.med"))

    def test_an_unnamed_block_is_not_a_problem(self):
        convert._check_group_names(self._data(block=""), Path("m.med"))

    def test_a_name_with_a_space_is_refused(self):
        with pytest.raises(convert.ConversionError, match="my wall"):
            convert._check_group_names(self._data(sideset="my wall"), Path("m.med"))

    def test_a_non_ascii_name_is_refused_with_a_message(self):
        with pytest.raises(convert.ConversionError, match="Rename the groups"):
            convert._check_group_names(self._data(block="évier"), Path("m.med"))

    def test_everyday_names_are_fine(self):
        convert._check_group_names(self._data(block="top", sideset="left"), Path("m.med"))


class TestConvertEntryPoint:
    def test_convert_defaults_to_a_sibling_exodus_file(self, tmp_path):
        import shutil

        med = tmp_path / "bar_hex8.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        written = convert.convert(med)
        assert written == tmp_path / "bar_hex8.e"
        assert written.is_file()
        assert convert.group_names(written)["blocks"] == ["bar"]
