"""Sub-app inputs for MOOSE's MultiApps (decision D17).

A study's ``subapps`` are complete problems of their own, each generated as ``<name>.i``
beside the main ``case.i``. The ``[MultiApps]`` and ``[Transfers]`` blocks that run them
and move fields between them stay in the main study's verbatim ``blocks``, in MOOSE's own
vocabulary — the bridge does not invent a second one for them.

What this module adds is the one check the bridge can make that MOOSE cannot make until
the run folder exists: that the sub-app inputs the main input asks for and the sub-apps
the study declares are the same set. Measured in the pinned container (2026-11-24), MOOSE
resolves ``input_files`` relative to the **main input file**, and the run folder holds
exactly the files the bridge copies there, so a name in one list and not the other is
either a missing file at solve time or a sub-app nobody runs.

Nothing here imports SALOME (CLAUDE.md section 2.1).
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from .study import Study

INPUT_SUFFIX = ".i"


def input_name(subapp: str) -> str:
    """The file a sub-app is generated into, as the main input names it."""
    return f"{subapp}{INPUT_SUFFIX}"


def referenced_inputs(study: Study) -> Dict[str, List[str]]:
    """``{multiapp block: [input files]}`` from the study's verbatim ``[MultiApps]``.

    ``input_files`` may be one name, a space-separated string or a list, as MOOSE accepts.
    """
    multiapps = study.blocks.get("MultiApps") if isinstance(study.blocks, Mapping) else None
    found: Dict[str, List[str]] = {}
    if not isinstance(multiapps, Mapping):
        return found
    for block, body in multiapps.items():
        if not isinstance(body, Mapping):
            continue
        files = body.get("input_files")
        if files is None:
            continue
        names = files if isinstance(files, (list, tuple)) else str(files).split()
        found[str(block)] = [str(name) for name in names]
    return found


def problems(study: Study) -> List[str]:
    """What is inconsistent between the declared sub-apps and the MultiApps that use them."""
    declared = {input_name(name): name for name in study.subapps}
    referenced = referenced_inputs(study)
    issues: List[str] = []

    for block, files in referenced.items():
        for name in files:
            if name in declared:
                continue
            if "/" in name or "\\" in name:
                issues.append(
                    f"[MultiApps/{block}] names '{name}'. Sub-app inputs sit beside case.i "
                    f"in the run folder, so name it by its bare file name."
                )
            elif name.endswith(INPUT_SUFFIX):
                stem = name[: -len(INPUT_SUFFIX)]
                issues.append(
                    f"[MultiApps/{block}] runs '{name}', but the study declares no sub-app "
                    f"'{stem}'. Add it under \"subapps\", or correct the name"
                    + (f" (declared: {', '.join(sorted(study.subapps))})" if study.subapps
                       else "")
                    + "."
                )
            else:
                issues.append(
                    f"[MultiApps/{block}] names '{name}', which is not a sub-app input "
                    f"(<name>{INPUT_SUFFIX})."
                )

    used = {name for files in referenced.values() for name in files}
    for file_name, subapp in sorted(declared.items()):
        if file_name not in used:
            issues.append(
                f"sub-app '{subapp}' is declared but no [MultiApps] block runs it. Set "
                f"input_files = {file_name} on the MultiApp that should, or remove it."
            )
    return issues


def mesh_names(study: Study) -> Dict[str, Any]:
    """``{run-folder file name: owner}`` for every file mesh the main input and sub-apps read.

    Every mesh is copied into the run folder by its bare name and read from there, so two
    *different* files with one name would overwrite each other. The caller refuses that.
    """
    owners: Dict[str, Any] = {}
    for owner, member in [("the main study", study)] + [
        (f"sub-app '{name}'", sub) for name, sub in study.subapp_studies()
    ]:
        exodus = member.mesh_exodus()
        if exodus is not None:
            owners.setdefault(exodus.name, []).append((owner, exodus))
    return owners
