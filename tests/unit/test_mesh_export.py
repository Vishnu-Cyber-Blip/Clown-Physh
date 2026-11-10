"""The SMESH-side export: group-name rules, and the MED version pin that makes them readable.

Everything here runs with no SALOME present, against a stand-in mesh object. That is the
point of decision D8: `core/mesh/export.py` is duck-typed and imports nothing from SALOME,
so section 2.1 holds literally and the module is testable on a bare interpreter.
"""

from __future__ import annotations

import sys

import pytest

from moosebridge.core.mesh import export


class FakeGroup:
    def __init__(self, name: str) -> None:
        self._name = name

    def GetName(self) -> str:
        return self._name


class FakeSmeshMesh:
    """Just enough of SMESH's mesh API for export_med to drive."""

    def __init__(self, names=(), write: bool = True) -> None:
        self._names = list(names)
        self.write = write
        self.calls = []

    def GetGroups(self):
        return [FakeGroup(name) for name in self._names]

    def ExportMED(self, path, overwrite=None, minor=None):
        self.calls.append({"path": path, "overwrite": overwrite, "minor": minor})
        if self.write:
            with open(path, "wb") as handle:
                handle.write(b"\x89HDF\r\n\x1a\n")


class TestSalomeIndependence:
    def test_importing_the_module_pulls_in_no_salome(self):
        """Section 2.1: only salome_plugin may import salome/GEOM/SMESH.

        export.py names ExportMED but never imports SMESH — the mesh object is passed in.
        If someone adds a convenience import, this fails.
        """
        forbidden = {"salome", "GEOM", "SMESH", "SalomePyQt", "qtsalome"}
        assert not forbidden & set(sys.modules)


class TestValidateGroupNames:
    def test_good_names_pass(self):
        assert export.validate_group_names(["clamped", "loaded", "hot_face", "part.a", "x-1"]) == []

    def test_empty_name_is_caught(self):
        problems = export.validate_group_names(["clamped", "   "])
        assert any("empty name" in p for p in problems)

    def test_too_long_is_caught_with_the_exodus_limit(self):
        problems = export.validate_group_names(["g" * 40])
        assert any("Exodus caps names at 32" in p for p in problems)

    def test_space_inside_is_caught(self):
        problems = export.validate_group_names(["hot face"])
        assert any("usable MOOSE name" in p for p in problems)

    def test_leading_digit_is_caught(self):
        problems = export.validate_group_names(["1st_face"])
        assert any("usable MOOSE name" in p for p in problems)

    @pytest.mark.parametrize("reserved", sorted(export.RESERVED_NAMES))
    def test_generated_mesh_names_are_reserved(self, reserved):
        """A real group called 'left' would be ambiguous against GeneratedMesh's own."""
        problems = export.validate_group_names([reserved])
        assert any("GeneratedMesh" in p for p in problems)

    def test_duplicates_are_caught(self):
        problems = export.validate_group_names(["clamped", "clamped"])
        assert any("more than once" in p for p in problems)

    def test_case_only_difference_is_caught(self):
        problems = export.validate_group_names(["Clamped", "clamped"])
        assert any("differ only in case" in p for p in problems)

    def test_reserved_set_matches_generated_mesh_boundaries(self):
        from moosebridge.core.study import GENERATED_MESH_BOUNDARIES

        every = {n for names in GENERATED_MESH_BOUNDARIES.values() for n in names}
        assert export.RESERVED_NAMES == every


class TestExportMed:
    def test_pins_the_med_version(self, tmp_path):
        """The whole reason export.py exists rather than a bare ExportMED call.

        SALOME's default writes MED 6.0.1, whose group names cannot be read by Ubuntu's
        libhdf5 — the contract is lost at the first step. See MED_MINOR and D7.
        """
        mesh = FakeSmeshMesh(["clamped"])
        export.export_med(mesh, tmp_path / "m.med")
        assert mesh.calls[0]["minor"] == 41
        assert export.MED_MINOR == 41

    def test_writes_to_the_requested_path_and_creates_parents(self, tmp_path):
        mesh = FakeSmeshMesh(["clamped"])
        target = tmp_path / "nested" / "deeper" / "m.med"
        written = export.export_med(mesh, target)
        assert written == target
        assert target.is_file()

    def test_bad_group_names_stop_the_export(self, tmp_path):
        mesh = FakeSmeshMesh(["hot face", "left"])
        with pytest.raises(export.MeshExportError, match="section 2.4"):
            export.export_med(mesh, tmp_path / "m.med")
        assert mesh.calls == [], "must not export a mesh whose names cannot carry through"

    def test_validation_can_be_waived(self, tmp_path):
        mesh = FakeSmeshMesh(["hot face"])
        export.export_med(mesh, tmp_path / "m.med", validate=False)
        assert len(mesh.calls) == 1

    def test_a_non_mesh_object_is_reported_clearly(self, tmp_path):
        with pytest.raises(export.MeshExportError, match="does not look like an SMESH mesh"):
            export.export_med(object(), tmp_path / "m.med")

    def test_silent_failure_to_write_is_caught(self, tmp_path):
        mesh = FakeSmeshMesh(["clamped"], write=False)
        with pytest.raises(export.MeshExportError, match="wrote no file"):
            export.export_med(mesh, tmp_path / "m.med")

    def test_an_older_salome_without_minor_is_explained(self, tmp_path):
        class NoMinor(FakeSmeshMesh):
            def ExportMED(self, path, overwrite=None):  # no `minor`
                raise TypeError("ExportMED() got an unexpected keyword argument 'minor'")

        with pytest.raises(export.MeshExportError, match="MED 4.1"):
            export.export_med(NoMinor(["clamped"]), tmp_path / "m.med")


class TestGroupNamesOf:
    def test_reads_names_through_the_public_api(self):
        mesh = FakeSmeshMesh(["a", "b"])
        assert export.group_names_of(mesh) == ["a", "b"]

    def test_wrong_object_type_is_explained(self):
        with pytest.raises(export.MeshExportError, match="smeshBuilder.Mesh"):
            export.group_names_of(object())
