"""The Advanced tab's logic: any MOOSE block, edited as data (Phase 5, decisions D12/D14).

**No SALOME and no Qt in this module**, for the reason `study_builder.py` gives: the dock
is closed out by a person clicking, so everything it decides lives where a test can reach.

The guided tabs cover the physics that have a plugin. This covers everything else. A study
carries verbatim ``blocks`` (decision D14) — a nested mapping in MOOSE's own vocabulary —
and the functions here add to it, remove from it and describe it, using MOOSE's own syntax
dump (`core/syntax.py`) to say which objects exist and what parameters they take.

Three rules keep it honest:

* **Nothing here judges the physics.** A value is parsed to the type the parameter
  declares and stored. Whether the result can be solved is MOOSE's call, through
  ``--check-input`` (the Check button), not this module's.
* **Names that must exist are offered, not typed.** A parameter whose type is a boundary,
  a block or a variable gets its choices from the mesh's groups and the study's variables
  — the section 2.4 contract, carried into the generic editor.
* **Empty means "leave it to MOOSE".** A field left blank is not written, so MOOSE's
  default applies and the input stays as short as a hand-written one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..core.syntax import Hit, Param, Syntax

STAR = "*"


class AdvancedError(ValueError):
    """The requested edit cannot be made; the message says why."""


# -- where an object goes -------------------------------------------------------------


def needs_name(hit_path: str) -> bool:
    """True when the syntax path ends in a named child: ``Kernels/*`` wants a name."""
    return hit_path.split("/")[-1] == STAR


def destination(hit_path: str, name: str = "") -> List[str]:
    """Turn a syntax path into the path of a real block.

    ``Kernels/*`` + ``conduction`` -> ``[Kernels, conduction]``; ``Executioner`` stays as
    it is. Every ``*`` needs a name; only the last one is asked for, which covers every
    object in practice (a doubly-starred path is a block inside a user-named block, and
    that is added once its parent exists).
    """
    parts = [part for part in hit_path.split("/") if part]
    if not parts:
        raise AdvancedError("no block chosen")
    stars = parts.count(STAR)
    if stars > 1:
        raise AdvancedError(
            f"[{hit_path}] is nested inside another named block; add the outer block "
            "first, then add this one under it"
        )
    if stars == 1:
        clean = name.strip()
        if not clean:
            raise AdvancedError(f"[{hit_path}] needs a name for the new block")
        if not _legal_name(clean):
            raise AdvancedError(
                f"'{clean}' is not usable as a block name: use a letter or underscore "
                "first, then letters, digits, underscore, dot or hyphen"
            )
        parts[parts.index(STAR)] = clean
    return parts


def _legal_name(name: str) -> bool:
    import re

    from ..core.study import NAME_PATTERN

    return bool(re.match(NAME_PATTERN, name))


# -- editing the blocks ---------------------------------------------------------------


def get(blocks: Mapping[str, Any], path: Sequence[str]) -> Optional[Any]:
    node: Any = blocks
    for part in path:
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def add(blocks: Dict[str, Any], path: Sequence[str], params: Mapping[str, Any]) -> None:
    """Put a block with *params* at *path*, creating parents as needed.

    A block that already exists is refused rather than replaced: replacing would silently
    drop whatever sub-blocks and parameters it held. Remove it first to redefine it.
    """
    path = list(path)
    if not path:
        raise AdvancedError("no block chosen")
    existing = get(blocks, path)
    if isinstance(existing, Mapping) and any(not isinstance(v, Mapping) for v in existing.values()):
        raise AdvancedError(
            f"[{'/'.join(path)}] already exists; remove it first if you mean to redefine it"
        )
    node = blocks
    for part in path[:-1]:
        child = node.get(part)
        if child is None:
            child = node[part] = {}
        elif not isinstance(child, dict):
            raise AdvancedError(f"'{part}' is a parameter, not a block; cannot add under it")
        node = child
    target = node.setdefault(path[-1], {})
    target.update(params)


def remove(blocks: Dict[str, Any], path: Sequence[str]) -> None:
    """Remove the block at *path*, and any parents it leaves empty."""
    path = list(path)
    if get(blocks, path) is None:
        raise AdvancedError(f"there is no [{'/'.join(path)}] to remove")
    parents: List[Tuple[Dict[str, Any], str]] = []
    node = blocks
    for part in path[:-1]:
        parents.append((node, part))
        node = node[part]
    del node[path[-1]]
    for parent, key in reversed(parents):
        if parent[key] == {}:
            del parent[key]
        else:
            break


@dataclass(frozen=True)
class Row:
    """One block, for a tree view."""

    path: Tuple[str, ...]
    type: str
    summary: str

    @property
    def label(self) -> str:
        return "/".join(self.path)

    @property
    def depth(self) -> int:
        return len(self.path) - 1


def rows(blocks: Mapping[str, Any]) -> List[Row]:
    """Every block in *blocks*, parents before children, in a stable order."""
    found: List[Row] = []

    def walk(node: Mapping[str, Any], path: Tuple[str, ...]) -> None:
        params = {k: v for k, v in node.items() if not isinstance(v, Mapping)}
        if path:
            shown = ", ".join(f"{k} = {_show(v)}" for k, v in params.items() if k != "type")
            found.append(Row(path, str(params.get("type", "")), shown))
        for key, value in node.items():
            if isinstance(value, Mapping):
                walk(value, path + (key,))

    walk(blocks, ())
    return found


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return " ".join(str(item) for item in value)
    return str(value)


# -- forms from MOOSE's syntax --------------------------------------------------------


@dataclass(frozen=True)
class Field:
    """One parameter as the dock should present it."""

    param: Param
    #: Names to offer, or None for free entry. Offered names are suggestions the user can
    #: still overtype: a boundary created by a mesh generator in `blocks` is legitimate
    #: and unknown to the bridge.
    choices: Optional[Tuple[str, ...]] = None

    @property
    def name(self) -> str:
        return self.param.name

    @property
    def required(self) -> bool:
        return self.param.required

    @property
    def placeholder(self) -> str:
        return "" if self.param.default is None else f"default: {self.param.default}"


def form(
    syntax: Syntax,
    hit_path: str,
    type_name: Optional[str] = None,
    boundaries: Sequence[str] = (),
    block_names: Sequence[str] = (),
    variables: Sequence[str] = (),
    show_all: bool = False,
) -> List[Field]:
    """The parameter form for an object: required first, then the ungrouped ones.

    MOOSE files its plumbing parameters under groups such as "Advanced" and the tagging
    ones. Those are left out unless *show_all* is set — a kernel has three parameters a
    user means to set and two dozen they never will.
    """
    path = hit_path.split("/")
    fields: List[Field] = []
    for param in syntax.parameters(path, type_name).values():
        if param.name in ("type", "active", "inactive", "isObjectAction", "control_tags"):
            continue
        if not show_all and not param.required and _rarely_set(param.group):
            continue
        fields.append(Field(param, _choices(param, boundaries, block_names, variables)))
    return fields


#: Parameter groups left out of the short form. Chosen by what the groups hold in the
#: pinned image: "Advanced" and the tagging groups are plumbing. Other groups are *not*
#: hidden — "Nonlinear Solver" holds `solve_type`, which hiding every grouped parameter
#: took off the [Executioner] form when this was first run against the real dump.
_RARELY_SET = ("advanced", "tag", "restart")


def _rarely_set(group: str) -> bool:
    lowered = group.lower()
    return any(word in lowered for word in _RARELY_SET)


def _choices(param: Param, boundaries, block_names, variables) -> Optional[Tuple[str, ...]]:
    kind = param.kind
    if kind == "boundary":
        return tuple(boundaries)
    if kind == "block":
        return tuple(block_names)
    if kind == "variable":
        return tuple(variables)
    if kind == "choice":
        return tuple(param.options)
    if kind == "bool":
        return ("true", "false")
    return None


def parse(param: Param, text: Any) -> Any:
    """*text* as the value to store for *param*, or None when it should not be written.

    Lists stay as the text typed (``top bottom``): HIT's list syntax is exactly that, the
    writer quotes anything containing a space, and re-typing each element would only add
    a way to get it wrong.
    """
    raw = str(text).strip() if text is not None else ""
    if raw == "":
        return None
    if param.is_list:
        return raw
    kind = param.kind
    try:
        if kind == "real":
            return float(raw)
        if kind == "int":
            return int(raw)
    except ValueError:
        raise AdvancedError(f"'{param.name}' must be a number, got '{raw}'") from None
    if kind == "bool":
        lowered = raw.lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise AdvancedError(f"'{param.name}' must be true or false, got '{raw}'")
    return raw


def collect(
    fields: Sequence[Field], values: Mapping[str, Any], type_name: Optional[str] = None
) -> Dict[str, Any]:
    """The parameters to store, from what was typed. Blank fields are left out.

    A required parameter left blank is reported — the one check made here, because the
    form itself marked it as required and MOOSE would refuse the input for it anyway.
    """
    params: Dict[str, Any] = {}
    if type_name:
        params["type"] = type_name
    missing: List[str] = []
    for entry in fields:
        value = parse(entry.param, values.get(entry.name))
        if value is None:
            if entry.required:
                missing.append(entry.name)
            continue
        params[entry.name] = value
    if missing:
        raise AdvancedError("required and still empty: " + ", ".join(missing))
    return params


def variables_in(blocks: Mapping[str, Any], extra: Sequence[str] = ()) -> List[str]:
    """Variable names the study is known to have: the physics' own, plus [Variables] and
    [AuxVariables] in the verbatim blocks. Variables a MOOSE action creates cannot be seen
    from here, which is why offered names are suggestions rather than a closed list."""
    names = list(extra)
    for block in ("Variables", "AuxVariables"):
        for name, body in (blocks.get(block) or {}).items():
            if isinstance(body, Mapping) and name not in names:
                names.append(name)
    return names


def describe(hit: Hit) -> str:
    """One line for a search result."""
    return hit.label + (f" — {hit.description}" if hit.description else "")
