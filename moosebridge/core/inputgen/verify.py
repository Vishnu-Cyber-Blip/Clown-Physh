"""Round-trip a generated ``.i`` through the pinned solver's own parser.

Section 2.3 requires that every generated file round-trip-parse. Decision D2 rules out
doing that on the host — ``pyhit``'s ``hit.so`` links 12 WASP libraries, OpenMPI and Rocky
8's glibc, and is built for Python 3.14.6, so it cannot load in SALOME's Python 3.12 — and
makes this stronger instead: parse **inside the container**, with the ``pyhit`` that ships
beside the pinned ``moose-opt``. That validates against the exact parser the solver uses.

Two things are checked:

* **Stability** — ``load -> render -> load -> render`` is byte-identical, so the file
  carries no syntax the parser silently reinterprets.
* **Meaning** — the block/parameter tree the parser sees matches the ``HitBlock`` tree the
  writer intended. Parsing without this would only prove the file is syntactically valid,
  not that it says what we meant.

The helper script is written into the bind-mounted directory and invoked by *relative*
name, so no path ever enters the container command string (docs/container-contract.md
sections 1 and 3).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import platform as _platform
from .hit_writer import HitBlock

_SCRIPT_NAME = "_pyhit_roundtrip.py"
_RESULT_NAME = "_pyhit_roundtrip.json"

#: Runs under the container's Python 3.14.6. Note `moosetree.find`, not `Node.find` —
#: pyhit's Node has no `find` method, and `params()` yields (key, value) pairs while
#: `items()` yields nothing useful.
_SCRIPT = '''\
"""Written by moosebridge; safe to delete."""
import json
import sys

sys.path.insert(0, "/opt/moose/share/moose/python")
import pyhit  # noqa: E402

RESULT = "{result_name}"


def normalise(text):
    out = []
    for token in text.split():
        try:
            out.append(str(int(token)))
            continue
        except ValueError:
            pass
        try:
            out.append(repr(float(token)))
        except ValueError:
            out.append(token)
    return " ".join(out)


def canonical(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return normalise(repr(value))
    return normalise(str(value))


def node(n):
    return {{
        "name": n.name,
        "params": [[k, canonical(v)] for k, v in n.params()],
        "children": [node(c) for c in n.children],
    }}


def main():
    path = sys.argv[1]
    root = pyhit.load(path)
    first = root.render()

    again_path = path + ".roundtrip"
    with open(again_path, "w") as handle:
        handle.write(first)
    second = pyhit.load(again_path).render()

    payload = {{
        "stable": first == second,
        "tree": [node(child) for child in root.children],
    }}
    with open(RESULT, "w") as handle:
        json.dump(payload, handle, indent=2)
    print("ROUNDTRIP stable=%s blocks=%d" % (payload["stable"], len(payload["tree"])))


main()
'''


class VerificationError(RuntimeError):
    """The generated input failed to round-trip through the solver's parser."""


@dataclass
class VerifyResult:
    stable: bool
    tree: List[Dict[str, Any]]
    output: str


def tree_from_hitblock(root: HitBlock) -> List[Dict[str, Any]]:
    """The writer's intent, in the same shape the container script reports."""
    return [_node_from_hitblock(child) for child in root.children]


def _node_from_hitblock(block: HitBlock) -> Dict[str, Any]:
    return {
        "name": block.name,
        "params": [[key, _canonical(value)] for key, value in block.params.items()],
        "children": [_node_from_hitblock(child) for child in block.children],
    }


def _canonical(value: Any) -> str:
    """Normalise a value for comparison across the writer and the parser.

    The two sides agree on text, not on Python types: the writer holds a list where the
    parser holds the space-joined string it parsed back, and ``True`` on one side is
    ``true`` on the other.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return _normalise(" ".join(_canonical(item) for item in value))
    if isinstance(value, float):
        return _normalise(repr(value))
    return _normalise(str(value))


def _normalise(text: str) -> str:
    """Spell every number in *text* one way, token by token.

    The parser turns numeric-looking text into numbers, so the string ``"1e-8"`` in
    study.json came back as the float ``1e-08`` and the comparison called a correct file a
    mismatch (audit R6). Both sides now pass through this — the in-container script has an
    identical copy — so only a real difference in value survives.
    """
    out = []
    for token in text.split():
        try:
            out.append(str(int(token)))
            continue
        except ValueError:
            pass
        try:
            out.append(repr(float(token)))
        except ValueError:
            out.append(token)
    return " ".join(out)


def roundtrip(
    input_file: Path,
    expected: Optional[HitBlock] = None,
    image: str = _platform.MOOSE_IMAGE,
    studies_root: Optional[Path] = None,
    timeout: float = 300.0,
) -> VerifyResult:
    """Parse *input_file* in the container; raise VerificationError on any mismatch."""
    input_file = Path(input_file)
    if not input_file.is_file():
        raise VerificationError(f"no input file at {input_file}")

    work_dir = input_file.parent
    root = Path(studies_root) if studies_root else _platform.studies_root()
    _platform.assert_runnable_study_path(work_dir, root)
    # Before the container, not after: this function *is* a `docker run`, so a daemon
    # without the pinned image would start the 8 GB pull right here (audit R1).
    _platform.assert_solver_available(image)

    script_path = work_dir / _SCRIPT_NAME
    result_path = work_dir / _RESULT_NAME
    rendered_path = work_dir / (input_file.name + ".roundtrip")

    # newline="\n" explicitly: this file is executed by the container's Linux Python, and
    # a stray CR would break it (docs/operating-notes.md section 4). Path.write_text only
    # grew a newline argument in 3.10, and pyproject declares >=3.9.
    with open(script_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(_SCRIPT.format(result_name=_RESULT_NAME))
    argv = [
        "docker",
        "run",
        "--rm",
        "--user",
        _platform.container_user(),
        "-v",
        f"{root}:{root}",
        "-w",
        str(work_dir),
        image,
        # One string, with the mandatory environment prefix. Relative names only.
        f"source /environment && python3 {_SCRIPT_NAME} {input_file.name}",
    ]

    try:
        try:
            completed = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise VerificationError(
                f"the in-container pyhit parse of {input_file.name} did not finish within "
                f"{timeout:g} s. Check that Docker Desktop is responsive."
            ) from exc
        except OSError as exc:
            raise VerificationError(f"could not start docker for the round-trip: {exc}") from exc
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode != 0:
            raise VerificationError(
                f"in-container pyhit parse of {input_file.name} failed "
                f"(exit {completed.returncode}):\n{output.strip()}"
            )
        if not result_path.is_file():
            raise VerificationError(
                f"verifier produced no result file. Output:\n{output.strip()}"
            )
        payload = json.loads(result_path.read_text(encoding="utf-8"))
    finally:
        for path in (script_path, result_path, rendered_path):
            try:
                path.unlink()
            except OSError:
                pass

    result = VerifyResult(
        stable=bool(payload.get("stable")), tree=payload.get("tree", []), output=output
    )

    if not result.stable:
        raise VerificationError(
            f"{input_file.name} does not round-trip stably: re-rendering the parsed file "
            "produces different text, so the parser is reinterpreting something."
        )

    if expected is not None:
        want = tree_from_hitblock(expected)
        if want != result.tree:
            raise VerificationError(
                "the parsed input does not match what the writer intended.\n"
                + _diff(want, result.tree)
            )

    return result


def _diff(want: List[Dict[str, Any]], got: List[Dict[str, Any]]) -> str:
    """A short, readable account of the first structural difference."""
    want_names = [node["name"] for node in want]
    got_names = [node["name"] for node in got]
    if want_names != got_names:
        return f"  blocks written: {want_names}\n  blocks parsed:  {got_names}"

    for want_node, got_node in zip(want, got):
        trail = _diff_node(want_node, got_node, want_node["name"])
        if trail:
            return trail
    return "  (trees differ below the top level)"


def _diff_node(want: Dict[str, Any], got: Dict[str, Any], path: str) -> str:
    if want["params"] != got["params"]:
        return (
            f"  in [{path}]\n"
            f"    written: {want['params']}\n"
            f"    parsed:  {got['params']}"
        )
    want_kids = [k["name"] for k in want["children"]]
    got_kids = [k["name"] for k in got["children"]]
    if want_kids != got_kids:
        return f"  in [{path}]\n    written children: {want_kids}\n    parsed children:  {got_kids}"
    for want_kid, got_kid in zip(want["children"], got["children"]):
        trail = _diff_node(want_kid, got_kid, f"{path}/{want_kid['name']}")
        if trail:
            return trail
    return ""
