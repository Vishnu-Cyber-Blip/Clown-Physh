"""Create the five test-block studies under the studies root, each with its own mesh.

    python3 tests/examples/06_test_block/setup_cases.py [studies_root]

Plain Python: no SALOME, no container. The five case definitions in ``cases/`` share one
mesh, ``mesh/block.med``; this copies a definition and the mesh into
``<studies_root>/block_<case>/`` so each is a complete study on its own — one study, one
folder (CLAUDE.md section 2.6). Safe to run again: it refreshes ``study.json`` and the
mesh and leaves earlier ``runs/`` alone.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MESH = HERE / "mesh" / "block.med"
CASES = HERE / "cases"
DEFAULT_ROOT = Path("/mnt/d/studies")


def case_names() -> list:
    return sorted(p.name for p in CASES.iterdir() if (p / "study.json").is_file())


def create(case: str, studies_root: Path) -> Path:
    """Write one case as a complete study and return its folder."""
    raw = json.loads((CASES / case / "study.json").read_text(encoding="utf-8"))
    target = Path(studies_root) / raw["name"]
    (target / "mesh").mkdir(parents=True, exist_ok=True)
    with open(target / "study.json", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(raw, indent=2) + "\n")
    shutil.copyfile(MESH, target / "mesh" / MESH.name)
    # A converted mesh left from an earlier, different block.med must not be reused.
    for stale in list((target / "mesh").glob("*.e")) + list((target / "mesh").glob("*.groups.json")):
        stale.unlink()
    return target


def main(argv: list) -> int:
    root = Path(argv[1]) if len(argv) > 1 else DEFAULT_ROOT
    if not root.is_dir():
        print(f"error: studies root does not exist: {root}", file=sys.stderr)
        return 2
    if not MESH.is_file():
        print(f"error: no mesh at {MESH}; build it with make_mesh.py first", file=sys.stderr)
        return 2
    for case in case_names():
        target = create(case, root)
        print(f"created {target}")
    print("\nrun one with:  python3 -m moosebridge run", root / "block_heat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
