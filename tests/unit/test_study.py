"""The Study model: loading, hashing, schema validation, mesh boundary names."""

from __future__ import annotations

import json

import pytest

from moosebridge.core import study as study_mod
from moosebridge.core.study import Study, StudyError, generated_mesh_boundaries, material_value


class TestLoad:
    def test_loads_a_folder(self, examples_dir):
        s = Study.load(examples_dir / "01_plate_conduction")
        assert s.name == "01_plate_conduction"
        assert s.units == "SI"
        assert s.dim == 2

    def test_loads_a_study_json_path(self, examples_dir):
        s = Study.load(examples_dir / "01_plate_conduction" / "study.json")
        assert s.name == "01_plate_conduction"

    def test_records_its_directory(self, examples_dir):
        s = Study.load(examples_dir / "02_cantilever_beam")
        assert s.directory == examples_dir / "02_cantilever_beam"

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(StudyError, match="no study.json"):
            Study.load(tmp_path)

    def test_malformed_json_raises(self, tmp_path):
        (tmp_path / "study.json").write_text("{not json", encoding="utf-8")
        with pytest.raises(StudyError, match="not valid JSON"):
            Study.load(tmp_path)

    def test_unknown_top_level_key_raises(self, tmp_path, examples_dir):
        raw = json.loads(
            (examples_dir / "01_plate_conduction" / "study.json").read_text(encoding="utf-8")
        )
        raw["solver"] = {}
        (tmp_path / "study.json").write_text(json.dumps(raw), encoding="utf-8")
        with pytest.raises(StudyError):
            Study.load(tmp_path)


class TestSchema:
    def _raw(self, examples_dir, name="01_plate_conduction"):
        return json.loads((examples_dir / name / "study.json").read_text(encoding="utf-8"))

    def test_examples_validate(self, examples_dir):
        for name in ("01_plate_conduction", "02_cantilever_beam"):
            study_mod.validate_against_schema(self._raw(examples_dir, name))

    def test_name_with_a_space_is_rejected(self, examples_dir):
        # The name becomes a directory under the studies root, which must stay space-free
        # (docs/container-contract.md section 3).
        raw = self._raw(examples_dir)
        raw["name"] = "has a space"
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)

    @pytest.mark.parametrize("name", [".", "..", ".hidden", "a/b"])
    def test_names_that_escape_or_alias_the_studies_root_are_rejected(self, examples_dir, name):
        """`..` used to pass, and staging then wrote study.json outside the root."""
        raw = self._raw(examples_dir)
        raw["name"] = name
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)

    @pytest.mark.parametrize(
        "path",
        [("bcs", 0, "name"), ("bcs", 0, "variable"), ("materials", 0, "name"),
         ("postprocessors", 0, "name"), ("physics", 0, "variable")],
    )
    def test_names_written_into_the_input_must_be_legal_hit_names(self, examples_dir, path):
        """A BC called `hot face` used to generate `[hot face]`, which cannot parse."""
        raw = self._raw(examples_dir)
        section, index, key = path
        raw[section][index][key] = "hot face"
        with pytest.raises(StudyError, match=f"{section}/{index}/{key}"):
            study_mod.validate_against_schema(raw)

    def test_every_example_still_validates(self, examples_dir):
        for folder in sorted(examples_dir.iterdir()):
            if (folder / "study.json").is_file():
                study_mod.validate_against_schema(self._raw(examples_dir, folder.name))

    def test_bad_bc_kind_is_rejected(self, examples_dir):
        raw = self._raw(examples_dir)
        raw["bcs"][0]["type"] = "robin"
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)

    def test_units_must_be_si(self, examples_dir):
        raw = self._raw(examples_dir)
        raw["units"] = "imperial"
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)

    def test_missing_required_key_is_rejected(self, examples_dir):
        raw = self._raw(examples_dir)
        del raw["executioner"]
        with pytest.raises(StudyError):
            study_mod.validate_against_schema(raw)


class TestHash:
    def test_is_stable_across_loads(self, examples_dir):
        a = Study.load(examples_dir / "01_plate_conduction")
        b = Study.load(examples_dir / "01_plate_conduction")
        assert a.study_hash() == b.study_hash()

    def test_ignores_the_directory(self, examples_dir, tmp_path):
        a = Study.load(examples_dir / "01_plate_conduction")
        b = Study.load(examples_dir / "01_plate_conduction")
        b.directory = tmp_path
        assert a.study_hash() == b.study_hash()

    def test_changes_with_the_definition(self, plate_study):
        before = plate_study.study_hash()
        plate_study.bcs[0]["value"] = 501.0
        assert plate_study.study_hash() != before

    def test_two_studies_differ(self, plate_study, beam_study):
        assert plate_study.study_hash() != beam_study.study_hash()


class TestDump:
    def test_round_trips_through_disk(self, plate_study, tmp_path):
        plate_study.dump(tmp_path)
        again = Study.load(tmp_path)
        assert again.study_hash() == plate_study.study_hash()


class TestAccessors:
    def test_single_material_needs_no_name(self, plate_study):
        assert plate_study.material()["name"] == "steel"

    def test_named_material(self, plate_study):
        assert plate_study.material("steel")["name"] == "steel"

    def test_unknown_material_raises(self, plate_study):
        with pytest.raises(StudyError, match="no material named"):
            plate_study.material("aluminium")

    def test_ambiguous_material_raises(self, plate_study):
        plate_study.materials.append({"name": "copper"})
        with pytest.raises(StudyError, match="name one"):
            plate_study.material()

    def test_boundaries_are_deduplicated_in_order(self, beam_study):
        assert beam_study.boundaries() == ["left", "right"]


class TestMaterialValue:
    def test_reads_the_value_units_form(self):
        assert material_value({"name": "x", "k": {"value": 45.0, "units": "W/(m*K)"}}, "k") == 45.0

    def test_reads_a_bare_number(self):
        assert material_value({"name": "x", "k": 45}, "k") == 45.0

    def test_missing_property_raises(self):
        with pytest.raises(StudyError, match="no property 'k'"):
            material_value({"name": "x"}, "k")

    def test_value_less_dict_raises(self):
        with pytest.raises(StudyError, match="no 'value'"):
            material_value({"name": "x", "k": {"units": "W/(m*K)"}}, "k")


class TestGeneratedMeshBoundaries:
    @pytest.mark.parametrize(
        "dim,expected",
        [
            (1, ("left", "right")),
            (2, ("left", "right", "bottom", "top")),
            (3, ("left", "right", "bottom", "top", "back", "front")),
        ],
    )
    def test_names_by_dimension(self, dim, expected):
        assert generated_mesh_boundaries(dim) == expected

    def test_bad_dimension_raises(self):
        with pytest.raises(StudyError, match="dim must be 1, 2 or 3"):
            generated_mesh_boundaries(4)
