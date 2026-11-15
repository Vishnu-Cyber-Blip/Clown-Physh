"""Physics plugin registry (CLAUDE.md section 3: "one plugin per physics, auto-discovered").

Discovery is by module scan rather than an explicit list, so adding a physics means adding
a file — the direction section 6 Phase 5 is heading in.
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any, Dict, Iterator, List, Mapping, Sequence, Type

from ..study import StudyError
from .base import PhysicsPlugin

__all__ = ["PhysicsPlugin", "iter_plugin_classes", "get", "plugins_for"]

#: Modules in this package that are not physics plugins.
_NOT_PLUGINS = {"base"}


def _load_modules() -> None:
    for info in pkgutil.iter_modules(__path__):
        if info.name in _NOT_PLUGINS or info.name.startswith("_"):
            continue
        importlib.import_module(f"{__name__}.{info.name}")


def _subclasses(cls: Type[PhysicsPlugin]) -> Iterator[Type[PhysicsPlugin]]:
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def iter_plugin_classes() -> List[Type[PhysicsPlugin]]:
    """Every discovered plugin class that declares a ``name``."""
    _load_modules()
    seen: Dict[str, Type[PhysicsPlugin]] = {}
    for cls in _subclasses(PhysicsPlugin):
        if getattr(cls, "name", ""):
            seen[cls.name] = cls
    return [seen[key] for key in sorted(seen)]


def get(name: str) -> Type[PhysicsPlugin]:
    """Look up a plugin class by its study.json ``type``."""
    for cls in iter_plugin_classes():
        if cls.name == name:
            return cls
    available = ", ".join(cls.name for cls in iter_plugin_classes()) or "<none>"
    # StudyError, not KeyError: this is a mistake in study.json, and every front end
    # already reports StudyError as a message rather than a traceback.
    raise StudyError(f"no physics plugin named '{name}'. Available: {available}")


def plugins_for(entries: Sequence[Mapping[str, Any]]) -> List[PhysicsPlugin]:
    """Instantiate the plugins a study's ``physics`` list asks for."""
    built: List[PhysicsPlugin] = []
    for entry in entries:
        if "type" not in entry:
            raise StudyError("every study.json physics entry needs a 'type'")
        built.append(get(entry["type"])(entry))
    return built
