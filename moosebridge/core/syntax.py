"""MOOSE's own description of its input syntax (CLAUDE.md section 3, Phase 5).

``moose-opt --json`` prints every block the solver accepts, every object type that can go
in it, and every parameter of every object — its type, default, allowed options and a
description. Reading that is what lets the bridge offer *all* of MOOSE rather than only the
physics somebody wrote a plugin for: forms are generated from it, and a study's blocks can
be checked against it while the user is still typing.

**What this module is for, and what it is not.** Everything :meth:`Syntax.check_tree`
reports is an *advisory*. The dump describes syntax, not meaning — it cannot know that a
kernel needs a material property some other block must supply. The judge is MOOSE itself,
through ``--check-input`` before every solve (decision D14). This module exists so the
dock can show a list of object types, build a form, and flag an obvious slip early.

**The dump, as measured on the pinned image (2026-11-15), not as remembered:**

* 78 MB of text, about 30 s to produce. So it is fetched once per image digest and cached,
  cut down to the keys this module uses and gzipped (a few MB).
* It is not pure JSON: deprecation warnings come first, and the payload sits between
  ``**START JSON DATA**`` and ``**END JSON DATA**``.
* Top level is ``{"blocks": {...}, "global": {...}}``; 103 top-level blocks.
* A node carries any of five keys:

  ==================  ========================================================
  ``actions``         the Actions behind this block; their parameters are the
                      block's own parameters
  ``types``           object types for a block that takes ``type =`` itself
                      (``[Mesh]``, ``[Executioner]``)
  ``star``            the node describing *any* named child (``[Kernels/<x>]``)
  ``subblock_types``  inside a ``star`` node: the object types for that child
  ``subblocks``       children with fixed names (``[Executioner/TimeStepper]``)
  ==================  ========================================================

* A parameter carries ``cpp_type``, ``basic_type``, ``required``, ``default`` (absent when
  there is none), ``options`` (a space-separated string), ``description``, ``group_name``,
  ``deprecated``, ``out_of_range_allowed``.

Core stays SALOME-free (section 2.1) and needs nothing beyond the standard library.
"""

from __future__ import annotations

import difflib
import gzip
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from . import platform as _platform

CACHE_DIRNAME = ".moosebridge"
START_MARKER = "**START JSON DATA**"
END_MARKER = "**END JSON DATA**"

#: Blocks whose parameters are not described by the dump in a checkable way.
#: ``[GlobalParams]`` accepts any parameter of any object by design.
_UNCHECKED_BLOCKS = frozenset({"GlobalParams"})

#: Parameters MOOSE accepts on every block without listing them everywhere.
_ALWAYS_ALLOWED = frozenset({"type", "active", "inactive"})


class SyntaxUnavailable(RuntimeError):
    """The syntax dump could not be produced or read."""


# -- parameters -----------------------------------------------------------------------


@dataclass(frozen=True)
class Param:
    """One parameter of a block or object, reduced to what a form needs."""

    name: str
    cpp_type: str = ""
    basic_type: str = ""
    required: bool = False
    default: Optional[str] = None
    options: Tuple[str, ...] = ()
    description: str = ""
    group: str = ""
    out_of_range_allowed: bool = False

    @property
    def is_list(self) -> bool:
        return self.basic_type.startswith("Array") or self.cpp_type.startswith("std::vector")

    @property
    def kind(self) -> str:
        """What sort of widget this parameter wants.

        ``boundary`` / ``block`` / ``variable`` are the ones that make the dock more than
        a text editor: their values are names that must exist, so they can be offered from
        the mesh's groups and the study's variables rather than typed. That is the section
        2.4 contract surfacing in the generic editor.
        """
        cpp = self.cpp_type
        if "BoundaryName" in cpp:
            return "boundary"
        if "SubdomainName" in cpp:
            return "block"
        if "VariableName" in cpp:
            return "variable"
        if self.options:
            return "choice"
        if self.basic_type == "Boolean":
            return "bool"
        if self.basic_type == "Integer":
            return "int"
        if self.basic_type == "Real":
            return "real"
        return "text"


def _param_from(name: str, raw: Dict[str, Any]) -> Param:
    return Param(
        name=name,
        cpp_type=str(raw.get("cpp_type", "")),
        basic_type=str(raw.get("basic_type", "")),
        required=bool(raw.get("required", False)),
        default=None if raw.get("default") is None else str(raw["default"]),
        options=tuple(str(raw.get("options", "")).split()),
        description=str(raw.get("description", "")),
        group=str(raw.get("group", raw.get("group_name", ""))),
        out_of_range_allowed=bool(raw.get("out_of_range_allowed", False)),
    )


# -- reducing the raw dump ------------------------------------------------------------


def extract_json(raw: str) -> Dict[str, Any]:
    """Pull the JSON payload out of ``moose-opt --json``'s output.

    The output is not pure JSON — warnings come first — so the payload is taken from
    between the two markers MOOSE prints around it.
    """
    start = raw.find(START_MARKER)
    end = raw.rfind(END_MARKER)
    if start < 0 or end < 0 or end <= start:
        raise SyntaxUnavailable(
            f"the syntax dump has no {START_MARKER} / {END_MARKER} markers; this does not "
            "look like the output of `moose-opt --json`"
        )
    try:
        return json.loads(raw[start + len(START_MARKER) : end])
    except json.JSONDecodeError as exc:
        raise SyntaxUnavailable(f"the syntax dump is not valid JSON: {exc}") from exc


def _slim_params(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name, param in (raw or {}).items():
        if not isinstance(param, dict) or param.get("deprecated"):
            continue
        slim: Dict[str, Any] = {
            "cpp_type": param.get("cpp_type", ""),
            "basic_type": param.get("basic_type", ""),
        }
        if param.get("required"):
            slim["required"] = True
        if "default" in param and param["default"] not in (None, ""):
            slim["default"] = param["default"]
        if param.get("options"):
            slim["options"] = param["options"]
        if param.get("out_of_range_allowed"):
            slim["out_of_range_allowed"] = True
        if param.get("description"):
            slim["description"] = param["description"]
        if param.get("group_name"):
            slim["group"] = param["group_name"]
        out[name] = slim
    return out


def _slim_types(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        name: {
            "description": entry.get("description", ""),
            "parameters": _slim_params(entry.get("parameters")),
        }
        for name, entry in (raw or {}).items()
        if isinstance(entry, dict)
    }


def _slim_node(node: Dict[str, Any]) -> Dict[str, Any]:
    """One node of the dump, in this module's own smaller shape.

    ``params``     the block's own parameters (merged over its actions)
    ``types``      object types selectable with ``type =`` on this block
    ``star``       node for any named child
    ``subblocks``  nodes for fixed-name children

    ``types`` and ``subblock_types`` are folded together: in the raw dump the first is
    used on fixed blocks and the second on ``star`` nodes, but both answer the same
    question — which ``type =`` values this block accepts.
    """
    out: Dict[str, Any] = {}
    params: Dict[str, Any] = {}
    for action in (node.get("actions") or {}).values():
        if isinstance(action, dict):
            params.update(_slim_params(action.get("parameters")))
    if params:
        out["params"] = params

    types: Dict[str, Any] = {}
    types.update(_slim_types(node.get("types")))
    types.update(_slim_types(node.get("subblock_types")))
    if types:
        out["types"] = types

    if isinstance(node.get("star"), dict):
        out["star"] = _slim_node(node["star"])
    subblocks = {
        name: _slim_node(child)
        for name, child in (node.get("subblocks") or {}).items()
        if isinstance(child, dict)
    }
    if subblocks:
        out["subblocks"] = subblocks
    return out


def slim(data: Dict[str, Any]) -> Dict[str, Any]:
    """Reduce a parsed dump to the keys this module reads (78 MB down to a few)."""
    blocks = data.get("blocks")
    if not isinstance(blocks, dict) or not blocks:
        raise SyntaxUnavailable("the syntax dump has no 'blocks' section")
    return {
        "format": 1,
        "blocks": {name: _slim_node(node) for name, node in blocks.items() if isinstance(node, dict)},
    }


# -- the cache ------------------------------------------------------------------------


def cache_path(studies_root: Optional[Path] = None, image: str = _platform.MOOSE_IMAGE) -> Path:
    """Where the reduced dump for *image* lives.

    Under the studies root, because that is the one directory the container can write to
    (decision D3). Keyed by image digest, so a moved pin never reads a stale syntax. It is
    a cache in the strict sense: deleting it costs one 30-second regeneration.
    """
    root = Path(studies_root) if studies_root else _platform.studies_root()
    digest = image.rsplit("sha256:", 1)[-1][:12] if "sha256:" in image else "unpinned"
    return root / CACHE_DIRNAME / f"syntax-{digest}.json.gz"


def fetch(
    studies_root: Optional[Path] = None,
    image: str = _platform.MOOSE_IMAGE,
    timeout: float = 900.0,
) -> Path:
    """Run ``moose-opt --json`` in the pinned container and cache the reduced result."""
    from .runner.docker import container_argv

    root = Path(studies_root) if studies_root else _platform.studies_root()
    target = cache_path(root, image)
    work = target.parent
    work.mkdir(parents=True, exist_ok=True)
    _platform.assert_runnable_study_path(work, root)
    _platform.assert_solver_available(image)

    raw_name = "_syntax_dump.raw"
    raw_path = work / raw_name
    argv = container_argv(
        # Redirected inside the container: 78 MB through a pipe into Python is slower and
        # gains nothing. stderr is dropped — it is the same deprecation noise every time.
        command=f"source /environment && moose-opt --json > {raw_name} 2>/dev/null",
        work_dir=work,
        studies_root=root,
        image=image,
    )
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        if completed.returncode != 0 or not raw_path.is_file():
            raise SyntaxUnavailable(
                f"`moose-opt --json` failed (exit {completed.returncode}): "
                f"{(completed.stdout + completed.stderr).strip()[-400:]}"
            )
        reduced = slim(extract_json(raw_path.read_text(encoding="utf-8", errors="replace")))
    except subprocess.TimeoutExpired as exc:
        raise SyntaxUnavailable(f"`moose-opt --json` did not finish within {timeout:g} s") from exc
    except OSError as exc:
        raise SyntaxUnavailable(f"could not produce the syntax dump: {exc}") from exc
    finally:
        try:
            raw_path.unlink()
        except OSError:
            pass

    partial = target.with_suffix(".part")
    with gzip.open(partial, "wt", encoding="utf-8") as handle:
        json.dump(reduced, handle, separators=(",", ":"))
    shutil.move(str(partial), str(target))
    return target


def read(path: Path) -> "Syntax":
    """Load a reduced dump written by :func:`fetch` (gzipped or plain JSON)."""
    path = Path(path)
    if not path.is_file():
        raise SyntaxUnavailable(f"no syntax file at {path}")
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise SyntaxUnavailable(f"{path.name} is not a readable syntax file: {exc}") from exc
    return Syntax(data)


_LOADED: Dict[str, "Syntax"] = {}


def load(
    studies_root: Optional[Path] = None,
    image: str = _platform.MOOSE_IMAGE,
    fetch_if_missing: bool = True,
) -> "Syntax":
    """The syntax for *image*: from memory, else from the cache, else fetched (once)."""
    path = cache_path(studies_root, image)
    key = str(path)
    if key in _LOADED:
        return _LOADED[key]
    if not path.is_file():
        if not fetch_if_missing:
            raise SyntaxUnavailable(
                f"MOOSE's syntax has not been fetched yet (expected {path}). Run "
                "`moosebridge syntax fetch` — it takes about half a minute, once."
            )
        fetch(studies_root, image)
    syntax = read(path)
    _LOADED[key] = syntax
    return syntax


# -- querying -------------------------------------------------------------------------


@dataclass
class Hit:
    """One search result."""

    path: str
    type: str = ""
    description: str = ""

    @property
    def label(self) -> str:
        return f"{self.path}  type = {self.type}" if self.type else self.path


@dataclass
class Syntax:
    """Queryable view of the reduced dump."""

    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def _blocks(self) -> Dict[str, Any]:
        return self.data.get("blocks", {})

    def top_blocks(self) -> List[str]:
        return sorted(self._blocks)

    # -- navigation ------------------------------------------------------------------

    def node(self, path: Sequence[str]) -> Optional[Dict[str, Any]]:
        """The node describing the block at *path*, or None if MOOSE has no such block.

        A name is looked up among the fixed-name children first and falls back to the
        ``star`` node, which is how ``[Kernels/anything]`` resolves.
        """
        path = [p for p in path if p]
        if not path:
            return None
        node = self._blocks.get(path[0])
        for name in path[1:]:
            if node is None:
                return None
            node = (node.get("subblocks") or {}).get(name) or node.get("star")
        return node

    def object_types(self, path: Sequence[str]) -> List[str]:
        """Values ``type =`` may take on the block at *path*."""
        node = self.node(path)
        return sorted((node or {}).get("types", {}))

    def fixed_children(self, path: Sequence[str]) -> List[str]:
        node = self.node(path)
        return sorted((node or {}).get("subblocks", {}))

    def accepts_named_children(self, path: Sequence[str]) -> bool:
        node = self.node(path)
        return bool(node and node.get("star"))

    def type_description(self, path: Sequence[str], type_name: str) -> str:
        node = self.node(path) or {}
        return str(node.get("types", {}).get(type_name, {}).get("description", ""))

    def parameters(self, path: Sequence[str], type_name: Optional[str] = None) -> Dict[str, Param]:
        """Parameters of the block at *path*, including those of *type_name* if given.

        Required parameters first, then the rest alphabetically — the order a form wants.
        """
        node = self.node(path)
        if node is None:
            return {}
        raw: Dict[str, Any] = dict(node.get("params", {}))
        if type_name:
            raw.update(node.get("types", {}).get(type_name, {}).get("parameters", {}))
        params = [_param_from(name, entry) for name, entry in raw.items()]
        params.sort(key=lambda p: (not p.required, p.name))
        return {p.name: p for p in params}

    # -- search ----------------------------------------------------------------------

    def _walk(self) -> Iterator[Tuple[List[str], Dict[str, Any]]]:
        stack: List[Tuple[List[str], Dict[str, Any]]] = [
            ([name], node) for name, node in sorted(self._blocks.items(), reverse=True)
        ]
        while stack:
            path, node = stack.pop()
            yield path, node
            for name, child in sorted((node.get("subblocks") or {}).items(), reverse=True):
                stack.append((path + [name], child))
            if node.get("star"):
                stack.append((path + ["*"], node["star"]))

    def search(self, text: str, limit: int = 50) -> List[Hit]:
        """Blocks and object types whose name or description mentions *text*.

        Name matches come before description matches, since a user who types
        ``DirichletBC`` wants that object, not every object that mentions it.
        """
        needle = text.strip().lower()
        if not needle:
            return []
        by_name: List[Hit] = []
        by_description: List[Hit] = []
        for path, node in self._walk():
            shown = "/".join(path)
            if needle in path[-1].lower() and path[-1] != "*":
                by_name.append(Hit(shown))
                # A block that takes named children is usually wanted *for* one of them:
                # searching "Variables" is a search for [Variables/<name>], which needs no
                # `type` and so would otherwise appear nowhere in the results.
                if node.get("star"):
                    by_name.append(
                        Hit(f"{shown}/*", "", f"a new named block inside [{shown}]")
                    )
            for type_name, entry in node.get("types", {}).items():
                description = str(entry.get("description", ""))
                if needle in type_name.lower():
                    by_name.append(Hit(shown, type_name, description))
                elif needle in description.lower():
                    by_description.append(Hit(shown, type_name, description))
        by_name.sort(key=lambda hit: (len(hit.type or hit.path), hit.path))
        return (by_name + by_description)[:limit]

    # -- advisories ------------------------------------------------------------------

    def check_tree(self, root: Any) -> List[str]:
        """Advisories about a ``HitBlock`` tree, for showing while a study is being built.

        Never grounds for refusing a study — see the module docstring. Reports: a block
        MOOSE does not have, a ``type`` that block does not offer, a parameter the object
        does not take, a required parameter that is missing, and a value outside a
        parameter's allowed options.
        """
        advisories: List[str] = []
        global_params = set()
        for block in getattr(root, "children", []):
            if block.name == "GlobalParams":
                global_params = set(block.params)
        for block in getattr(root, "children", []):
            if block.name in _UNCHECKED_BLOCKS:
                continue
            if block.name not in self._blocks:
                advisories.append(
                    f"[{block.name}] is not a block MOOSE knows"
                    + _suggest(block.name, self._blocks)
                )
                continue
            self._check_block(block, [block.name], global_params, advisories)
        return advisories

    def _check_block(self, block: Any, path: List[str], global_params: set, out: List[str]) -> None:
        node = self.node(path) or {}
        shown = "/".join(path)
        types = node.get("types", {})
        type_name = block.params.get("type")
        type_name = str(type_name) if type_name is not None else None

        known_type = True
        if type_name is not None and types and type_name not in types:
            known_type = False
            out.append(f"[{shown}] type = {type_name} is not an object MOOSE offers here" + _suggest(type_name, types))

        # With an unknown type the object's parameters are unknown too; reporting each of
        # them as unexpected would bury the one finding that matters.
        if known_type:
            params = self.parameters(path, type_name)
            if params:
                for name, value in block.params.items():
                    if name in _ALWAYS_ALLOWED:
                        continue
                    param = params.get(name)
                    if param is None:
                        out.append(f"[{shown}] has no parameter '{name}'" + _suggest(name, params))
                    elif param.options and not param.out_of_range_allowed:
                        allowed = {option.lower() for option in param.options}
                        tokens = value if isinstance(value, (list, tuple)) else str(value).split()
                        bad = [str(t) for t in tokens if str(t).lower() not in allowed]
                        if bad:
                            out.append(
                                f"[{shown}] {name} = {' '.join(bad)} is not one of: "
                                f"{' '.join(param.options)}"
                            )
                for name, param in params.items():
                    # `type` is listed as required on blocks such as [Variables/<x>], yet
                    # MOOSE supplies a default there — reporting it flagged every working
                    # example (measured), so it is never reported as missing.
                    if name in _ALWAYS_ALLOWED:
                        continue
                    if param.required and name not in block.params and name not in global_params:
                        out.append(f"[{shown}] is missing required parameter '{name}'")

        for child in block.children:
            fixed = (node.get("subblocks") or {}).get(child.name)
            if fixed is None and not node.get("star"):
                out.append(
                    f"[{shown}] does not take a sub-block named '{child.name}'"
                    + _suggest(child.name, node.get("subblocks") or {})
                )
                continue
            self._check_block(child, path + [child.name], global_params, out)


def _suggest(name: str, candidates: Any) -> str:
    close = difflib.get_close_matches(name, list(candidates), n=3, cutoff=0.6)
    return f" — did you mean {', '.join(close)}?" if close else ""
