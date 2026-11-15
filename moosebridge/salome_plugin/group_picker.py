"""Find SMESH meshes and their groups in the active SALOME study (CLAUDE.md section 3).

**This is the only module in the project that imports SMESH.** Section 2.1 permits it here
and nowhere else; `core/mesh/export.py` deliberately stays duck-typed so that the mesh
object can be handed to it without `core` ever naming the module (decision D9).

Imports are function-local rather than at module scope on purpose. The dock is registered
through `salome_pluginsmanager`, which imports the package while SALOME is starting, and a
top-level `import SMESH` would make the plugin's availability depend on import order inside
a session that is still assembling itself. Deferring also means this module can be imported
on a bare interpreter — so the parts of it that are pure logic stay testable.
"""

from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from ..core.mesh import export as mesh_export

#: Exodus role each SMESH group dimension maps to, per decision D10. The converter decides
#: this independently from the group's dimension relative to the mesh's; this table exists
#: so the dock can *show* the user the same answer before converting, rather than having
#: them discover it from the sidecar afterwards.
ROLE_BLOCK = "block"
ROLE_SIDESET = "sideset"
ROLE_NODESET = "nodeset"
ROLE_UNUSABLE = "unusable"


class GroupInfo(NamedTuple):
    """One SMESH group, as the dock needs to display it."""

    name: str
    role: str
    size: int
    kind: str

    @property
    def usable(self) -> bool:
        return self.role != ROLE_UNUSABLE


def role_for(element_kind: str, mesh_dim: int) -> str:
    """Map an SMESH group's element kind to the Exodus role the converter will give it.

    Mirrors decision D10's table, which keys off *dimension*, not meaning: a group whose
    dimension equals the mesh's becomes an element block, one dimension below becomes a
    sideset, nodes become a nodeset, and anything else is refused rather than guessed at.

    Pure logic, so it is unit-tested without SALOME.
    """
    dimension = {"NODE": 0, "EDGE": 1, "FACE": 2, "VOLUME": 3}.get(element_kind.upper())
    if dimension is None:
        return ROLE_UNUSABLE
    if dimension == 0:
        return ROLE_NODESET
    if dimension == int(mesh_dim):
        return ROLE_BLOCK
    if dimension == int(mesh_dim) - 1:
        return ROLE_SIDESET
    return ROLE_UNUSABLE


def _kind_of(group: Any) -> str:
    """The group's element type as a plain string ('FACE', 'EDGE', 'NODE', 'VOLUME')."""
    try:
        return str(group.GetType()).rsplit(".", 1)[-1].strip("_")
    except AttributeError:
        return "?"


def mesh_dimension(mesh: Any) -> int:
    """The mesh's own spatial dimension, from what it actually contains.

    Taken from element counts rather than from the geometry it was built on: the converter
    keys every role decision off this number (D10), so it must be the same number the
    converter will arrive at.
    """
    try:
        if mesh.NbVolumes():
            return 3
        if mesh.NbFaces():
            return 2
        if mesh.NbEdges():
            return 1
    except AttributeError as exc:
        raise mesh_export.MeshExportError(
            f"object {type(mesh).__name__} does not look like an SMESH mesh: {exc}. "
            f"Pass the mesh returned by smeshBuilder.Mesh(...)."
        ) from exc
    return 0


def groups_of(mesh: Any) -> List[GroupInfo]:
    """Every group on *mesh*, each labelled with the role the converter will give it."""
    dimension = mesh_dimension(mesh)
    infos: List[GroupInfo] = []
    for group in mesh.GetGroups():
        kind = _kind_of(group)
        try:
            size = int(group.Size())
        except AttributeError:
            size = 0
        infos.append(
            GroupInfo(
                name=str(group.GetName()),
                role=role_for(kind, dimension),
                size=size,
                kind=kind,
            )
        )
    return infos


def check(mesh: Any) -> List[str]:
    """Problems with this mesh's group names, reported while it is still open.

    This is the whole reason `validate_group_names` is pure logic (D9): a name that cannot
    carry the section 2.4 contract is cheap to fix here and expensive to diagnose after a
    solve fails on a boundary MOOSE never received.
    """
    problems = mesh_export.validate_group_names(mesh_export.group_names_of(mesh))

    for info in groups_of(mesh):
        if not info.usable:
            problems.append(
                f"group '{info.name}' is a {info.kind} group on a "
                f"{mesh_dimension(mesh)}D mesh, which has no Exodus role (decision D10). "
                f"It would be refused by the converter rather than silently dropped — "
                f"remove it or change what it contains."
            )
    return problems


def summary(mesh: Any) -> Dict[str, List[str]]:
    """Group names by role, in the same shape `convert.group_names()` returns.

    Lets the dock populate its block and boundary pickers *before* the mesh is exported,
    and the same widgets then refresh from the sidecar afterwards without special-casing.
    """
    buckets: Dict[str, List[str]] = {"blocks": [], "sidesets": [], "nodesets": []}
    for info in groups_of(mesh):
        if info.role == ROLE_BLOCK:
            buckets["blocks"].append(info.name)
        elif info.role == ROLE_SIDESET:
            buckets["sidesets"].append(info.name)
        elif info.role == ROLE_NODESET:
            buckets["nodesets"].append(info.name)
    return buckets


def boundary_names(mesh: Any) -> List[str]:
    """Names usable as a MOOSE ``boundary``: sidesets and nodesets both qualify."""
    buckets = summary(mesh)
    return buckets["sidesets"] + buckets["nodesets"]


# -- finding meshes in the SALOME study ------------------------------------------------


def meshes_in_study() -> List[Tuple[str, Any]]:
    """Every SMESH mesh in the active study, as ``(name, mesh object)``.

    Returns the ``smeshBuilder`` wrapper rather than the raw CORBA object, because that is
    what carries ``ExportMED`` and ``GetGroups`` — the two methods the rest of the bridge
    calls on it.

    **Walks the study tree, because `smeshBuilder` has no study-wide enumerator.** This was
    measured inside `./salome shell` on 9.16, not recalled:

    * `smesh.GetMeshes()` **does not exist** — an earlier version of this function called
      it and failed with `AttributeError: 'smeshBuilder' object has no attribute
      'GetMeshes'`.
    * `smesh.GetMeshNames()` exists but takes an argument, so it is not the enumerator the
      name suggests.
    * `salome.myStudy.FindComponent("SMESH")` plus `NewChildIterator` does work.

    The SMESH component's children include the `Hypotheses` and `Algorithms` folders
    alongside the meshes, so entries are filtered by whether the object carries
    `GetMeshInfo` — verified to admit the mesh and reject both folders.
    """
    import salome
    from salome.smesh import smeshBuilder

    salome.salome_init()
    smesh = smeshBuilder.New()

    component = salome.myStudy.FindComponent("SMESH")
    if component is None:
        return []

    found: List[Tuple[str, Any]] = []
    iterator = salome.myStudy.NewChildIterator(component)
    while iterator.More():
        sobject = iterator.Value()
        iterator.Next()

        obj = sobject.GetObject()
        if obj is None or not hasattr(obj, "GetMeshInfo"):
            continue  # the Hypotheses / Algorithms folders, not a mesh
        try:
            found.append((str(sobject.GetName()), smesh.Mesh(obj)))
        except Exception:
            # A study can hold mesh objects that are not computed or not wrappable; they
            # are not candidates for export, and skipping is better than failing the list.
            continue
    return found


def selected_mesh() -> Optional[Any]:
    """The mesh currently selected in the object browser, or None.

    Selection is how a user says "this one" in SALOME, so the dock offers it as the
    default and falls back to a combo box over :func:`meshes_in_study`.
    """
    import salome
    import SMESH
    from salome.smesh import smeshBuilder

    salome.salome_init()
    smesh = smeshBuilder.New()

    try:
        entries = salome.sg.getAllSelected()
    except AttributeError:
        return None

    for entry in entries:
        mesh_object = as_smesh_mesh(salome.IDToObject(entry), SMESH)
        if mesh_object is None:
            continue
        try:
            return smesh.Mesh(mesh_object)
        except Exception:
            continue
    return None


def as_smesh_mesh(obj: Any, smesh_module: Any) -> Optional[Any]:
    """*obj* narrowed to an ``SMESH_Mesh``, or None when it is anything else.

    The gate in front of ``smesh.Mesh(obj)``, which is not a pure wrapper: handed a
    *geometry* object it **creates a new, empty mesh on that shape** in the user's study.
    Measured on 9.16 — with a box selected, the study's mesh list went from ``[]`` to
    ``['audit_box']``, and the dock then described the empty mesh as a success.

    ``hasattr(obj, "GetMeshInfo")`` is not a sufficient test here: an SMESH *group* has
    that method too. Narrowing to the mesh interface is the only check that admits meshes
    and nothing else. *smesh_module* is passed in so this stays testable without SALOME.
    """
    if obj is None:
        return None
    try:
        return obj._narrow(smesh_module.SMESH_Mesh)
    except Exception:
        return None
