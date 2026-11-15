"""The templates library: ready-made studies to start from (Phase 5).

A template is a complete, working ``study.json``. Each one shipped here has been solved in
the pinned container, and a container test solves every one of them again — so a template
is a known-good starting point rather than a sketch (CLAUDE.md section 5: confirm, do not
guess).

They matter most for physics without a plugin. Fluid flow, for instance, is written
entirely in verbatim ``blocks`` (decision D14); nobody should have to assemble that from an
empty page, and with a template nobody has to.

Layout, shipped as package data::

    moosebridge/templates/<name>/study.json
    moosebridge/templates/<name>/about.txt     first line: one-line summary
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from . import platform
from .study import STUDY_FILENAME, STUDY_NAME_PATTERN, Study, StudyError

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"
ABOUT_NAME = "about.txt"


class TemplateError(StudyError):
    """No such template, or it cannot be instantiated as asked."""


@dataclass(frozen=True)
class Template:
    name: str
    summary: str
    directory: Path

    @property
    def study_json(self) -> Path:
        return self.directory / STUDY_FILENAME

    @property
    def about(self) -> str:
        path = self.directory / ABOUT_NAME
        return path.read_text(encoding="utf-8").strip() if path.is_file() else self.summary


def list_templates() -> List[Template]:
    """Every shipped template, by name."""
    found: List[Template] = []
    if not TEMPLATE_DIR.is_dir():
        return found
    for folder in sorted(TEMPLATE_DIR.iterdir()):
        if not (folder / STUDY_FILENAME).is_file():
            continue
        about = folder / ABOUT_NAME
        lines = about.read_text(encoding="utf-8").strip().splitlines() if about.is_file() else []
        found.append(Template(folder.name, lines[0].strip() if lines else "", folder))
    return found


def get(name: str) -> Template:
    for template in list_templates():
        if template.name == name:
            return template
    available = ", ".join(t.name for t in list_templates()) or "<none>"
    raise TemplateError(f"no template named '{name}'. Available: {available}")


def load(name: str) -> Study:
    """The template as a :class:`Study`, not yet written anywhere."""
    return Study.load(get(name).directory)


def instantiate(
    template: str,
    name: str,
    studies_root: Optional[Path] = None,
    overwrite: bool = False,
) -> Path:
    """Create a new study called *name* from *template*, straight in the studies root.

    Written into the root for the same reason the dock writes there (decision D3): it is
    the only directory the container can see, so a study made anywhere else would only be
    copied in on its first run.
    """
    source = get(template)
    clean = str(name).strip()
    if not re.match(STUDY_NAME_PATTERN, clean):
        raise TemplateError(
            f"study name '{clean}' is not usable as a folder name: use letters, digits, "
            "underscore, dot or hyphen, and do not start with a dot"
        )
    root = Path(studies_root) if studies_root else platform.studies_root()
    if not root.is_dir():
        raise TemplateError(f"studies root does not exist: {root}")
    target = platform.assert_runnable_study_path(root / clean, root)
    if (target / STUDY_FILENAME).exists() and not overwrite:
        raise TemplateError(
            f"a study named '{clean}' already exists at {target}; choose another name"
        )

    target.mkdir(parents=True, exist_ok=True)
    raw = json.loads(source.study_json.read_text(encoding="utf-8"))
    raw["name"] = clean
    with open(target / STUDY_FILENAME, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(raw, indent=2) + "\n")

    # A template built on a SALOME mesh carries it along, so the new study is whole.
    mesh_dir = source.directory / "mesh"
    if mesh_dir.is_dir():
        (target / "mesh").mkdir(exist_ok=True)
        for item in sorted(mesh_dir.iterdir()):
            if item.suffix.lower() == ".med":
                shutil.copyfile(item, target / "mesh" / item.name)

    Study.load(target)  # the schema's verdict on what was just written
    return target
