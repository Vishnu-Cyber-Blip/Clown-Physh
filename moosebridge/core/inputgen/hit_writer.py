"""Build and render MOOSE input (CLAUDE.md sections 2.3, 3, 7).

Section 2.3 forbids hand-concatenating input strings and calls for a tested HIT writer
plus Jinja2 templates. Decision D2 rules out ``pyhit`` on the host, so this is the
pure-Python route. There is exactly **one** path from data to text::

    Study + PhysicsPlugin.to_hit()  ->  HitBlock tree  ->  Jinja2  ->  case.i
             (nested mappings)          (one data model)   (only emitter)

* Plugins return nested mappings and never rendered text, as ``physics/base.py`` requires.
* This module owns the single data model and is the only place that assembles it.
* All text comes from ``templates/`` — nothing here writes HIT syntax by hand.

The generated file is verified against the pinned solver's own parser by
``inputgen/verify.py``, satisfying section 2.3's round-trip requirement.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .. import multiapps
from .. import study as _study
from ..study import Study

TEMPLATE_DIR = Path(__file__).with_name("templates")

#: Blocks are emitted in this order. MOOSE does not care, but a stable order keeps
#: generated files diffable and makes the expected-output fixtures meaningful.
BLOCK_ORDER = (
    "GlobalParams",
    "Mesh",
    "Problem",
    "Variables",
    "AuxVariables",
    "Functions",
    "ICs",
    "Kernels",
    "AuxKernels",
    "FVKernels",
    "Physics",
    "Materials",
    "FunctorMaterials",
    "BCs",
    "FVBCs",
    "Preconditioning",
    "Executioner",
    "Postprocessors",
    "Outputs",
)

#: Tool-agnostic BC kinds (study.schema.json) mapped to framework objects.
BC_TYPES = {"dirichlet": "DirichletBC", "neumann": "NeumannBC"}


class InputGenError(ValueError):
    """The study cannot be turned into valid input."""


@dataclass
class HitBlock:
    """One HIT block: ``[name] ... []``.

    ``params`` preserves insertion order (dicts are ordered), which is what gives the
    rendered file a stable layout.
    """

    name: str
    params: Dict[str, Any] = field(default_factory=dict)
    children: List["HitBlock"] = field(default_factory=list)
    comment: str = ""

    def child(self, name: str) -> Optional["HitBlock"]:
        for block in self.children:
            if block.name == name:
                return block
        return None

    def add(self, block: "HitBlock") -> "HitBlock":
        self.children.append(block)
        return block


# -- mapping -> HitBlock ------------------------------------------------------------


def block_from_mapping(name: str, mapping: Mapping[str, Any]) -> HitBlock:
    """Convert a nested mapping into a block tree.

    The rule is simply: a mapping value becomes a child block, anything else becomes a
    parameter. That is the whole contract plugins code against.
    """
    block = HitBlock(name)
    for key, value in mapping.items():
        if isinstance(value, Mapping):
            block.children.append(block_from_mapping(key, value))
        else:
            block.params[key] = value
    return block


def merge_mappings(target: Dict[str, Any], incoming: Mapping[str, Any], origin: str) -> None:
    """Deep-merge *incoming* into *target*, refusing to silently overwrite.

    Two plugins may both contribute to ``[Materials]``; neither may redefine the other's
    parameter to a different value. A conflict is a study configuration error, and failing
    loudly here is far better than emitting input that quietly means something else.
    """
    for key, value in incoming.items():
        if key in target and isinstance(target[key], dict) and isinstance(value, Mapping):
            merge_mappings(target[key], value, origin)
        elif key in target and target[key] != value:
            raise InputGenError(
                f"{origin} redefines '{key}': {target[key]!r} -> {value!r}. "
                "Two physics plugins disagree about the same block."
            )
        else:
            target[key] = dict(value) if isinstance(value, Mapping) else value


# -- building the tree --------------------------------------------------------------


def _mesh_blocks(study: Study) -> Dict[str, Any]:
    mesh = dict(study.mesh)
    kind = mesh.pop("type", "generated")

    if kind == "generated":
        return {"Mesh": {"type": "GeneratedMesh", **mesh}}

    if kind == "file":
        exodus = study.mesh_exodus()
        if exodus is None:
            raise InputGenError(
                f"study '{study.name}' has mesh type 'file' but no resolvable mesh path"
            )
        mesh.pop("file", None)
        # `dim` is in study.json for validation and for the physics plugins; the Exodus
        # file carries its own dimension, and passing it to FileMesh would be a second
        # source of truth that could disagree with the mesh.
        mesh.pop("dim", None)
        # A *relative* name, deliberately. The runner copies the mesh into runs/<ts>/
        # beside the input (decision D6), so this resolves there and no absolute host path
        # is baked into the generated file — which is also what keeps the container command
        # free of spaces (docs/container-contract.md section 3).
        return {"Mesh": {"type": "FileMesh", "file": exodus.name, **mesh}}

    raise InputGenError(
        f"mesh type '{kind}' is not supported. Use 'generated' for MOOSE's built-in "
        "GeneratedMesh, or 'file' for a SALOME mesh converted by core/mesh/convert.py."
    )


def _bc_blocks(study: Study) -> Dict[str, Any]:
    bcs: Dict[str, Any] = {}
    seen: Dict[str, Any] = {}
    for bc in study.bcs:
        kind = bc.get("type")
        if kind not in BC_TYPES:
            raise InputGenError(
                f"BC '{bc.get('name')}' has unknown type '{kind}'; "
                f"expected one of {sorted(BC_TYPES)}"
            )

        name = bc["name"]
        # A HIT block is keyed by name, so a repeat would overwrite the earlier one and
        # quietly drop a boundary condition from the solve. The file would still be valid
        # HIT and would still round-trip, so nothing downstream would notice — the solve
        # would simply be of a different problem (CLAUDE.md section 8's failure mode).
        if name in seen:
            raise InputGenError(
                f"two boundary conditions are both named '{name}' — one on "
                f"'{seen[name]}' and one on '{bc['boundary']}'. A MOOSE [BCs] block is "
                f"keyed by name, so only the last would survive and the other would be "
                f"silently dropped. Give them distinct names."
            )
        seen[name] = bc["boundary"]

        params: Dict[str, Any] = {
            "type": BC_TYPES[kind],
            "variable": bc["variable"],
            "boundary": bc["boundary"],
        }
        if "value" in bc:
            params["value"] = bc["value"]
        bcs[name] = params
    return {"BCs": bcs} if bcs else {}


def _check_bc_variables(study: Study, plugins: Iterable[Any]) -> None:
    """Every boundary condition must act on a variable some physics actually solves for.

    Each plugin validates only the BCs on its own variables, so a BC on a mistyped one
    (``Temp`` for ``T``) belonged to nobody: it was never checked, was written into the
    input, and failed only in the solver (audit R7). With coupled physics there are
    several variables in play and the mistake is easier to make.
    """
    # Not checkable once verbatim blocks are in play: a MOOSE action there (a Physics
    # block, say) creates variables this code cannot see, so refusing would be a false
    # alarm. MOOSE's own input check, run before every solve, covers that case.
    if study.blocks:
        return

    known: List[str] = []
    for plugin in plugins:
        for name in plugin.fields(study):
            if name not in known:
                known.append(name)

    for bc in study.bcs:
        if bc.get("variable") not in known:
            raise InputGenError(
                f"BC '{bc.get('name')}' acts on variable '{bc.get('variable')}', which no "
                f"physics in this study solves for. Available: {', '.join(known) or '<none>'}"
            )


def _named_list_blocks(entries: Sequence[Mapping[str, Any]], block: str) -> Dict[str, Any]:
    """Turn ``[{name, type, ...}, ...]`` into ``{block: {name: {type, ...}}}``.

    Used for the MOOSE-verbatim sections (postprocessors), where study.json keys pass
    straight through to HIT.

    Duplicate names are refused for the same reason as in :func:`_bc_blocks`: the target is
    a name-keyed HIT block, so a repeat silently discards an entry rather than failing.
    """
    out: Dict[str, Any] = {}
    for entry in entries:
        name = entry["name"]
        if name in out:
            raise InputGenError(
                f"two entries in [{block}] are both named '{name}'. The block is keyed by "
                f"name, so only the last would survive. Give them distinct names."
            )
        out[name] = {k: v for k, v in entry.items() if k != "name"}
    return {block: out} if out else {}


def build(study: Study, plugins: Iterable[Any]) -> HitBlock:
    """Assemble the whole input as a block tree.

    *plugins* are already-instantiated :class:`~moosebridge.core.physics.base.PhysicsPlugin`
    objects matching ``study.physics``.
    """
    plugins = list(plugins)  # walked twice below; a generator would be spent after once
    tree: Dict[str, Any] = {}
    merge_mappings(tree, _mesh_blocks(study), "mesh")

    for plugin in plugins:
        problems = plugin.validate(study)
        if problems:
            joined = "\n  - ".join(problems)
            raise InputGenError(f"physics '{plugin.name}' rejected the study:\n  - {joined}")
        contribution = plugin.to_hit(study)
        if not isinstance(contribution, Mapping):
            raise InputGenError(
                f"physics '{plugin.name}'.to_hit() returned {type(contribution).__name__}; "
                "it must return nested mappings, never rendered text (physics/base.py)."
            )
        merge_mappings(tree, contribution, f"physics '{plugin.name}'")

    merge_mappings(tree, _bc_blocks(study), "bcs")
    _check_bc_variables(study, plugins)

    if study.executioner:
        merge_mappings(tree, {"Executioner": dict(study.executioner)}, "executioner")
    merge_mappings(
        tree, _named_list_blocks(study.postprocessors, "Postprocessors"), "postprocessors"
    )
    if study.outputs:
        merge_mappings(tree, {"Outputs": dict(study.outputs)}, "outputs")

    # Verbatim blocks last (decision D14). `merge_mappings` adds to what is there and
    # refuses to change it, so `blocks` can extend a plugin's [Kernels] or [Materials] but
    # cannot silently redefine a parameter the plugin set.
    if study.blocks:
        merge_mappings(tree, study.blocks, "blocks")

    # Sub-apps (decision D17): what [MultiApps] runs and what the study declares must be
    # the same set, or the solve fails on a missing file — or a sub-app is never run.
    if study.subapps or multiapps.referenced_inputs(study):
        issues = multiapps.problems(study)
        if issues:
            joined = "\n  - ".join(issues)
            raise InputGenError(f"the study's sub-apps do not match its [MultiApps]:\n  - {joined}")

    root = HitBlock("")
    for name in _ordered(tree):
        root.children.append(block_from_mapping(name, tree[name]))
    return root


def _ordered(tree: Mapping[str, Any]) -> List[str]:
    known = [name for name in BLOCK_ORDER if name in tree]
    extra = sorted(set(tree) - set(BLOCK_ORDER))
    return known + extra


# -- rendering ----------------------------------------------------------------------


def format_value(value: Any) -> str:
    """Format one parameter value as HIT.

    Quoting matters: a multi-valued parameter must be quoted or HIT reads only the first
    token. Lists are space-joined and quoted; a scalar is quoted when it contains
    whitespace or is empty. Floats use ``repr`` so they round-trip exactly.
    """
    if isinstance(value, (list, tuple)):
        return '"' + " ".join(_scalar(item) for item in value) + '"'
    text = _scalar(value)
    if text == "" or any(char.isspace() for char in text):
        return f'"{text}"'
    return text


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        return str(value)
    return str(value)


def _environment():
    from jinja2 import Environment, FileSystemLoader, StrictUndefined

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    env.filters["hit_value"] = format_value
    return env


def header_lines(study: Study, version: str) -> List[str]:
    """The header comment section 7 requires on every generated file."""
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        f"Generated by moosebridge {version} - do not edit by hand.",
        f"study:      {study.name}",
        f"study hash: {study.study_hash()}",
        f"generated:  {stamp}",
        f"units:      {study.units}",
    ]


def render(
    root: HitBlock,
    header: Sequence[str],
    overrides: Optional[Mapping[str, str]] = None,
) -> str:
    """Render a block tree to HIT text.

    *overrides* maps a top-level block name to pre-rendered text, for the per-physics
    template hook (``PhysicsPlugin.hit_template``). Ordering still belongs to this module;
    Jinja2 remains the only thing that emits text.
    """
    template = _environment().get_template("input.i.jinja")
    return template.render(
        header=list(header),
        blocks=root.children,
        overrides=dict(overrides or {}),
    )


def generate(study: Study, plugins: Iterable[Any], version: str) -> str:
    """Study to input text, in one call."""
    plugins = list(plugins)
    root = build(study, plugins)
    overrides = _render_overrides(study, plugins)
    return render(root, header_lines(study, version), overrides)


def _render_overrides(study: Study, plugins: Sequence[Any]) -> Dict[str, str]:
    """Render any per-physics template a plugin asks for (section 2.3's templates/)."""
    env = _environment()
    out: Dict[str, str] = {}
    for plugin in plugins:
        spec = getattr(plugin, "hit_template", lambda: None)()
        if not spec:
            continue
        block, template_name = spec
        out[block] = env.get_template(template_name).render(study=study, plugin=plugin)
    return out


def write(study: Study, plugins: Iterable[Any], path: Path, version: str) -> Path:
    """Generate and write ``case.i``, creating parent directories."""
    text = generate(study, plugins, version)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="\n": the HIT parser and the container both read this file under Linux, and
    # .gitattributes forces LF for a reason (docs/operating-notes.md section 4).
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


# Re-exported for callers that want to read material properties the same way plugins do.
material_value = _study.material_value
