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


def _plate_variant(tmp_path, name, transform):
    """The real-SMESH plate fixture with its points moved, written back to MED.

    meshio's MED writer carries `cell_tags` / `point_tags` through "med -> med", so the
    group names are still the ones SMESH wrote; only the coordinates change.
    """
    mesh = meshio.read(str(FIXTURES / "plate_quad4.med"))
    points = np.asarray(mesh.points, dtype=float)
    if points.shape[1] == 2:
        points = np.c_[points, np.zeros(len(points))]
    moved = meshio.Mesh(transform(points), mesh.cells,
                        cell_data=mesh.cell_data, point_data=mesh.point_data)
    moved.cell_tags = mesh.cell_tags
    moved.point_tags = mesh.point_tags
    target = tmp_path / f"plate_{name}.med"
    meshio.write(str(target), moved, file_format="med")
    return target


def _zeros(p):
    return np.zeros(len(p))


#: A plate that is valid but not in XY with an anticlockwise winding (audit M1). Each maps
#: the fixture's (x, y) so that the fixture's x still ends up as MOOSE's x, which is what
#: PLANES checks the boundaries against.
PLATE_VARIANTS = {
    "xz_plane": lambda p: np.c_[p[:, 0], _zeros(p), p[:, 1]],
    "yz_plane": lambda p: np.c_[_zeros(p), p[:, 0], p[:, 1]],
    "mirrored_clockwise": lambda p: np.c_[p[:, 0], -p[:, 1], _zeros(p)],
}


class TestPlanarMeshesInAnyPlane:
    """Audit M1: valid planar meshes used to be refused as "inverted"."""

    @pytest.fixture(params=sorted(PLATE_VARIANTS))
    def variant(self, request, tmp_path):
        return convert.read_med(_plate_variant(tmp_path, request.param,
                                               PLATE_VARIANTS[request.param]))

    def test_converts_to_a_2d_mesh_with_its_groups(self, variant):
        assert variant.dim == 2
        assert variant.points.shape[1] == 2
        names = variant.names()
        assert names["blocks"] == ["plate"]
        assert set(names["sidesets"]) == {"clamped", "loaded"}
        assert names["nodesets"] == ["anchor"]

    def test_every_element_is_anticlockwise(self, variant):
        block = variant.blocks[0]
        for row in block.connectivity:
            area = convert._signed_measure(variant.points, row[: block.element_type.corners],
                                           block.element_type)
            assert area > 0.0

    def test_total_area_is_kept(self, variant):
        block = variant.blocks[0]
        total = sum(
            convert._signed_measure(variant.points, row[: block.element_type.corners],
                                    block.element_type)
            for row in block.connectivity
        )
        assert total == pytest.approx(EXPECTED["plate_quad4"]["volume"], rel=1e-9)

    def test_boundaries_stay_on_their_edges_after_rewinding(self, variant):
        """Re-winding renumbers sides; the sidesets must follow, not keep stale numbers."""
        flat = [(block, row) for block in variant.blocks for row in block.connectivity]
        for sideset in variant.sidesets:
            axis, value = PLANES[sideset.name]
            for element_index, side_number in sideset.pairs:
                block, row = flat[element_index]
                corners = row[: block.element_type.corners]
                for local in block.element_type.sides[side_number - 1]:
                    assert variant.points[int(corners[local])][axis] == pytest.approx(
                        value, abs=1e-9
                    )

    def test_writes_a_valid_exodus_file(self, variant, tmp_path):
        target = convert.write_exodus(variant, tmp_path / "plate.e")
        with netCDF4.Dataset(str(target)) as out:
            assert len(out.dimensions["num_dim"]) == 2

    def test_a_tilted_plate_is_refused_with_the_real_reason(self, tmp_path):
        def tilted(p):
            return np.c_[p[:, 0], p[:, 1], 0.5 * p[:, 1]]

        with pytest.raises(convert.ConversionError, match="coordinate plane"):
            convert.read_med(_plate_variant(tmp_path, "tilted", tilted))

    def test_an_xy_plate_keeps_x_and_y(self):
        points = np.array([[0.0, 1.0, 0.0], [2.0, 3.0, 0.0]])
        assert convert._coordinates(points, 2).tolist() == [[0.0, 1.0], [2.0, 3.0]]

    def test_a_degenerate_element_is_still_refused(self):
        quad = elements.SUPPORTED["quad"]
        points = np.array([[0.0, 0], [1.0, 0], [2.0, 0], [3.0, 0]])
        data = convert.MeshData(
            points=points, dim=2,
            blocks=[convert.ElementBlock("plate", quad, np.array([[0, 1, 2, 3]]))],
        )
        with pytest.raises(convert.ConversionError, match="degenerate"):
            convert.check_orientation(data)


class TestTwoDimensionalReversal:
    def test_reversals_are_genuine_reorderings(self):
        for element_type in elements.SUPPORTED.values():
            if element_type.reversal:
                assert element_type.dim == 2
                assert sorted(element_type.reversal) == list(range(len(element_type.reversal)))

    def test_rewinding_a_tri6_keeps_mid_edge_nodes_on_their_edges(self):
        """The TET10 lesson applied to TRI6: corners alone would pass an area check."""
        tri6 = elements.SUPPORTED["triangle6"]
        corners = np.array([[0.0, 0.0], [0.0, 1.0], [1.0, 0.0]])  # clockwise
        mids = np.array([(corners[0] + corners[1]) / 2, (corners[1] + corners[2]) / 2,
                         (corners[2] + corners[0]) / 2])
        points = np.vstack([corners, mids])
        fixed = convert._rewind_clockwise(points, np.array([[0, 1, 2, 3, 4, 5]]), tri6)[0]
        assert convert._signed_measure(points, fixed[:3], tri6) > 0.0
        for mid_slot, (a, b) in zip((3, 4, 5), ((0, 1), (1, 2), (2, 0))):
            expected = (points[fixed[a]] + points[fixed[b]]) / 2
            assert points[fixed[mid_slot]] == pytest.approx(expected)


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


class TestReconversionFollowsContentAndVersion:
    """Audit R11: whether a converted mesh is current is decided by what it was made from."""

    @staticmethod
    def _sidecar(exodus):
        import json

        return json.loads(exodus.with_suffix(exodus.suffix + convert.SIDECAR_SUFFIX).read_text())

    def test_the_sidecar_records_its_source_and_converter(self, tmp_path):
        import shutil

        med = tmp_path / "bar.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        sidecar = self._sidecar(convert.ensure_exodus(med))
        assert sidecar["converter"] == convert.CONVERTER_VERSION
        assert sidecar["source_sha256"] == convert.file_digest(med)

    def test_an_unchanged_mesh_is_not_converted_again(self, tmp_path, monkeypatch):
        import shutil

        med = tmp_path / "bar.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        convert.ensure_exodus(med)
        monkeypatch.setattr(convert, "convert", lambda *a, **k: pytest.fail("reconverted"))
        convert.ensure_exodus(med)

    def test_a_replaced_mesh_with_an_older_mtime_is_reconverted(self, tmp_path):
        import os
        import shutil

        med = tmp_path / "mesh.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        exodus = convert.ensure_exodus(med)
        assert convert.group_names(exodus)["blocks"] == ["bar"]

        shutil.copyfile(FIXTURES / "plate_quad4.med", med)
        older = exodus.stat().st_mtime - 3600
        os.utime(med, (older, older))

        convert.ensure_exodus(med)
        assert convert.group_names(exodus)["blocks"] == ["plate"]

    def test_a_mesh_from_an_older_converter_is_reconverted(self, tmp_path, monkeypatch):
        import shutil

        med = tmp_path / "bar.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        convert.ensure_exodus(med)
        monkeypatch.setattr(convert, "CONVERTER_VERSION", convert.CONVERTER_VERSION + 1)
        exodus = convert.ensure_exodus(med)
        assert self._sidecar(exodus)["converter"] == convert.CONVERTER_VERSION

    def test_a_sidecar_without_provenance_is_reconverted(self, tmp_path):
        """Meshes converted before R11 carry no digest; they are redone once, not trusted."""
        import json
        import shutil

        med = tmp_path / "bar.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        exodus = convert.ensure_exodus(med)
        path = exodus.with_suffix(exodus.suffix + convert.SIDECAR_SUFFIX)
        payload = json.loads(path.read_text())
        del payload["source_sha256"], payload["converter"]
        path.write_text(json.dumps(payload))

        convert.ensure_exodus(med)
        assert "source_sha256" in self._sidecar(exodus)


class TestConvertEntryPoint:
    def test_convert_defaults_to_a_sibling_exodus_file(self, tmp_path):
        import shutil

        med = tmp_path / "bar_hex8.med"
        shutil.copyfile(FIXTURES / "bar_hex8.med", med)
        written = convert.convert(med)
        assert written == tmp_path / "bar_hex8.e"
        assert written.is_file()
        assert convert.group_names(written)["blocks"] == ["bar"]
