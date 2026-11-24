"""The Study model (CLAUDE.md section 3).

One study = one folder (section 2.6)::

    <studies_root>/<study>/
    ├── study.json
    ├── input/case.i          generated
    └── runs/<UTC ts>/        one directory per solve

``dataclasses`` plus a JSON schema, no pydantic (section 2.2). ``jsonschema`` is used when
importable and skipped with a warning when not, so ``core`` still imports on a bare
interpreter.

Shape of ``study.json``. Deliberately split in two:

* ``mesh``, ``physics``, ``materials``, ``bcs`` are **tool-agnostic** — they describe the
  problem, and a physics plugin decides which MOOSE objects realise it. Material values
  carry their units explicitly (section 7).
* ``executioner``, ``postprocessors``, ``outputs`` are **MOOSE-verbatim** — their keys are
  passed through to HIT untouched. Inventing a second vocabulary for them would buy
  nothing and is exactly what section 5's ``--json`` syntax work will drive directly.
"""

from __future__ import annotations

import hashlib
import json
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STUDY_FILENAME = "study.json"

#: The one rule for a name that is written into a MOOSE input as a block name or an
#: unquoted value: a mesh group, a boundary condition, a material, a postprocessor, a
#: variable. Defined once here; ``study.schema.json`` carries the same string (a test
#: asserts they match), ``mesh/export.py`` applies it to SMESH groups, and the dock reuses
#: it — so the CLI path and the GUI path cannot disagree about what is legal.
NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_.-]*$"

#: A study's name becomes a folder under the studies root. It may start with a digit
#: (``01_plate_conduction``) but not with a dot, which rules out ``.`` and ``..`` — names
#: that would resolve to the root itself or to its parent.
STUDY_NAME_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$"

#: A sub-app's name is the stem of its input file, ``<name>.i``, which sits beside the main
#: ``case.i`` in every run folder and is what the main input's ``[MultiApps]`` names in
#: ``input_files`` (decision D17). No dot, so the stem cannot pretend to carry an extension.
SUBAPP_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_-]*$"

#: The main input's stem. A sub-app may not take it: both would be written to ``case.i``.
MAIN_INPUT_STEM = "case"
SCHEMA_PATH = Path(__file__).with_name("schema") / "study.schema.json"


class StudyError(ValueError):
    """study.json is missing, malformed or fails validation."""


@dataclass
class Study:
    """A complete problem definition, loaded from ``study.json``."""

    name: str
    units: str = "SI"
    mesh: Dict[str, Any] = field(default_factory=dict)
    physics: List[Dict[str, Any]] = field(default_factory=list)
    materials: List[Dict[str, Any]] = field(default_factory=list)
    bcs: List[Dict[str, Any]] = field(default_factory=list)
    executioner: Dict[str, Any] = field(default_factory=dict)
    postprocessors: List[Dict[str, Any]] = field(default_factory=list)
    outputs: Dict[str, Any] = field(default_factory=dict)
    #: MOOSE-verbatim blocks, merged into the input after the physics plugins (decision
    #: D14). A nested mapping in the solver's own vocabulary — a mapping is a block, anything
    #: else a parameter. This is how everything without a plugin gets in: fluids, transient
    #: kernels, functions, initial conditions. A study may consist of nothing else.
    blocks: Dict[str, Any] = field(default_factory=dict)
    #: Sub-app inputs for MOOSE's MultiApps (decision D17): ``{name: body}``, where *body*
    #: has the same keys as a study except ``name`` and ``subapps``. Each is generated as
    #: ``<name>.i`` beside ``case.i``. The ``[MultiApps]`` and ``[Transfers]`` that use them
    #: belong in this study's ``blocks``, in MOOSE's own vocabulary.
    subapps: Dict[str, Any] = field(default_factory=dict)

    #: Folder the study was loaded from. Not serialised, not hashed.
    directory: Optional[Path] = field(default=None, compare=False, repr=False)

    # -- construction ---------------------------------------------------------------

    @classmethod
    def load(cls, path: Path, validate: bool = True) -> "Study":
        """Load from a study folder or a ``study.json`` path."""
        path = Path(path)
        json_path = path / STUDY_FILENAME if path.is_dir() else path
        if not json_path.is_file():
            raise StudyError(f"no {STUDY_FILENAME} at {json_path}")
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise StudyError(f"{json_path} is not valid JSON: {exc}") from exc

        if validate:
            validate_against_schema(raw)

        known = {f for f in cls.__dataclass_fields__ if f != "directory"}
        unknown = set(raw) - known
        if unknown:
            raise StudyError(
                f"{json_path}: unknown top-level key(s): {', '.join(sorted(unknown))}"
            )

        study = cls(**{k: v for k, v in raw.items() if k in known})
        study.directory = json_path.parent
        return study

    # -- serialisation --------------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """Plain data, without ``directory``."""
        data = asdict(self)
        data.pop("directory", None)
        # Left out when empty, so a study that does not use `blocks` serialises — and
        # hashes — exactly as it did before the key existed.
        if not data.get("blocks"):
            data.pop("blocks", None)
        # Same reasoning: a study without sub-apps hashes as it always did.
        if not data.get("subapps"):
            data.pop("subapps", None)
        return data

    def dump(self, path: Optional[Path] = None) -> Path:
        """Write ``study.json``. Defaults to the folder it was loaded from."""
        target = Path(path) if path else self.directory
        if target is None:
            raise StudyError("no path given and this Study has no directory")
        json_path = target / STUDY_FILENAME if target.is_dir() else target
        json_path.write_text(self._canonical_json() + "\n", encoding="utf-8")
        return json_path

    def _canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2)

    def study_hash(self) -> str:
        """Short, stable digest of the definition, stamped into the ``.i`` header.

        Hashes the canonical JSON, so key order and whitespace in the file on disk do not
        change it, and ``directory`` is excluded — the same study staged elsewhere hashes
        the same.
        """
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    # -- sub-apps (decision D17) -----------------------------------------------------

    def subapp_studies(self) -> List[Tuple[str, "Study"]]:
        """Each sub-app as a :class:`Study` of its own, in name order.

        A sub-app is a complete problem, so it goes through the same plugins, the same
        writer and the same validation as a main study. It lives in this study's folder:
        a file mesh it names is relative to that folder, like the main study's.
        """
        found: List[Tuple[str, Study]] = []
        for name in sorted(self.subapps):
            body = self.subapps[name]
            if not isinstance(body, dict):
                raise StudyError(f"sub-app '{name}' must be an object, not {type(body).__name__}")
            if name == MAIN_INPUT_STEM:
                raise StudyError(
                    f"a sub-app may not be called '{MAIN_INPUT_STEM}': its input would be "
                    f"written over the main {MAIN_INPUT_STEM}.i"
                )
            nested = {"name", "subapps"} & set(body)
            if nested:
                raise StudyError(
                    f"sub-app '{name}' may not set {', '.join(sorted(nested))}; its name is "
                    "its key, and sub-apps of sub-apps are not supported"
                )
            known = {f for f in Study.__dataclass_fields__ if f not in ("directory", "name")}
            unknown = set(body) - known
            if unknown:
                raise StudyError(
                    f"sub-app '{name}': unknown key(s): {', '.join(sorted(unknown))}"
                )
            sub = Study(name=name, **{"units": self.units, **body})
            sub.directory = self.directory
            found.append((name, sub))
        return found

    # -- convenience ----------------------------------------------------------------

    @property
    def dim(self) -> int:
        """Spatial dimension, from the mesh descriptor."""
        return int(self.mesh.get("dim", 3))

    def material(self, name: Optional[str] = None) -> Dict[str, Any]:
        """One material by name, or the only one when the study has a single material."""
        if not self.materials:
            raise StudyError(f"study '{self.name}' defines no materials")
        if name is None:
            if len(self.materials) > 1:
                raise StudyError(
                    f"study '{self.name}' has {len(self.materials)} materials; name one"
                )
            return self.materials[0]
        for mat in self.materials:
            if mat.get("name") == name:
                return mat
        raise StudyError(f"study '{self.name}' has no material named '{name}'")

    def boundaries(self) -> List[str]:
        """Every mesh boundary name the BCs refer to.

        These are the names that must exist in the mesh — the section 2.4 contract. For a
        ``generated`` mesh they are ``GeneratedMesh``'s built-in names (decision D5); for a
        ``file`` mesh they are real SMESH group names, checked against
        :meth:`available_boundaries`.
        """
        seen: List[str] = []
        for bc in self.bcs:
            boundary = bc.get("boundary")
            for item in boundary if isinstance(boundary, list) else [boundary]:
                if item and item not in seen:
                    seen.append(item)
        return seen

    # -- the mesh ---------------------------------------------------------------------

    @property
    def mesh_type(self) -> str:
        """``generated`` or ``file``. Absent means generated, as in Phase 1's examples."""
        return str(self.mesh.get("type", "generated"))

    def mesh_file(self) -> Optional[Path]:
        """Absolute path to the mesh file ``study.json`` names, or None for a generated mesh.

        The path in ``study.json`` is relative to the study folder — section 2.6's "one
        study = one folder" means a study must not reach outside itself for its mesh.
        """
        if self.mesh_type != "file":
            return None
        name = self.mesh.get("file")
        if not name:
            raise StudyError(
                f"study '{self.name}' has mesh type 'file' but no 'file' key naming it"
            )
        if self.directory is None:
            raise StudyError(
                f"study '{self.name}' names a mesh file but was not loaded from a folder, "
                "so the path cannot be resolved"
            )
        return (self.directory / str(name)).resolve()

    def mesh_exodus(self) -> Optional[Path]:
        """The Exodus file MOOSE will actually read.

        ``study.json`` may name either the MED straight out of SALOME or an already
        converted Exodus; MOOSE only reads the latter, so a ``.med`` maps to its ``.e``
        sibling. Producing that file is ``mesh/convert.py``'s job, not this one's.
        """
        source = self.mesh_file()
        if source is None:
            return None
        return source.with_suffix(".e") if source.suffix.lower() == ".med" else source

    def available_boundaries(self) -> Optional[Tuple[str, ...]]:
        """Boundary names this study's mesh offers, or None when they cannot be known yet.

        None is deliberately different from an empty tuple: it means "not determinable"
        (a file mesh that has not been converted yet), and a validator must skip rather
        than report every boundary as missing.
        """
        if self.mesh_type == "generated":
            return generated_mesh_boundaries(self.dim)

        exodus = self.mesh_exodus()
        if exodus is None:
            return None
        from .mesh.convert import ConversionError, group_names

        try:
            names = group_names(exodus)
        except ConversionError:
            return None
        # MOOSE accepts a sideset or a nodeset name wherever a `boundary` is wanted.
        return tuple(names.get("sidesets", []) + names.get("nodesets", []))

    def available_blocks(self) -> Optional[Tuple[str, ...]]:
        """Block names this study's mesh offers, or None when not determinable.

        A ``generated`` mesh has a single unnamed block, addressable only by its id, so
        there are no names to check against — hence None rather than ().
        """
        if self.mesh_type != "file":
            return None
        exodus = self.mesh_exodus()
        if exodus is None:
            return None
        from .mesh.convert import ConversionError, group_names

        try:
            return tuple(n for n in group_names(exodus).get("blocks", []) if n)
        except ConversionError:
            return None


#: Boundary names MOOSE's GeneratedMesh creates, by dimension. These are the only
#: boundary names available in Phase 1 (decision D5); real SMESH group names arrive with
#: the MED converter in Phase 2.
GENERATED_MESH_BOUNDARIES = {
    1: ("left", "right"),
    2: ("left", "right", "bottom", "top"),
    3: ("left", "right", "bottom", "top", "back", "front"),
}


def generated_mesh_boundaries(dim: int) -> tuple:
    """Boundary names a ``GeneratedMesh`` of this dimension provides."""
    try:
        return GENERATED_MESH_BOUNDARIES[int(dim)]
    except KeyError:
        raise StudyError(f"GeneratedMesh dim must be 1, 2 or 3, got {dim!r}") from None


def material_value(material: Dict[str, Any], key: str) -> float:
    """Read a numeric material property, accepting either form.

    Properties are normally ``{"value": 45.0, "units": "W/(m*K)"}`` so the units are
    explicit in the file (section 7); a bare number is also accepted.
    """
    if key not in material:
        raise StudyError(
            f"material '{material.get('name', '?')}' has no property '{key}'"
        )
    entry = material[key]
    if isinstance(entry, dict):
        if "value" not in entry:
            raise StudyError(
                f"material '{material.get('name', '?')}' property '{key}' has no 'value'"
            )
        return float(entry["value"])
    return float(entry)


def validate_against_schema(raw: Dict[str, Any]) -> None:
    """Validate against ``schema/study.schema.json`` when ``jsonschema`` is importable.

    Section 2.2 keeps core's dependencies minimal. ``jsonschema`` is packaged for Ubuntu
    24.04 (``python3-jsonschema``) and so is present in the interpreter SALOME uses, but a
    bare interpreter without it should still be able to import and run core.
    """
    try:
        import jsonschema
    except ImportError:
        warnings.warn(
            "jsonschema is not importable; study.json structure not validated",
            RuntimeWarning,
            stacklevel=2,
        )
        return

    if not SCHEMA_PATH.is_file():
        raise StudyError(f"schema missing from the package: {SCHEMA_PATH}")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    try:
        jsonschema.validate(raw, schema)
    except jsonschema.ValidationError as exc:
        location = "/".join(str(p) for p in exc.absolute_path) or "<root>"
        raise StudyError(f"study.json invalid at {location}: {exc.message}") from exc
