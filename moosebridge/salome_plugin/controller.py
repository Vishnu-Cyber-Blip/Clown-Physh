"""What the dock's buttons actually do (CLAUDE.md section 3).

Split out of `dock.py` so that every action is callable without a widget. The dock reads
its forms, fills a :class:`~.study_builder.FormState`, and calls one method here; the
method returns a result object the dock renders. No Qt type crosses this boundary in
either direction.

That split is what makes Phase 3 verifiable. The exit criterion is a GUI run, and a GUI
run cannot be asserted on in CI — but a controller can, and the only thing left untested
is then the wiring between a widget and a one-line call.

Nothing here imports salome either: the SMESH mesh arrives as an opaque object from
`group_picker`, exactly as `core/mesh/export.py` expects it (decision D9).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import workflow
from ..core.mesh import convert as mesh_convert
from ..core.mesh import export as mesh_export
from ..core.results import report as report_mod
from ..core.study import Study
from . import study_builder
from .study_builder import FormState, StudyBuildError


@dataclass
class Result:
    """Outcome of one controller action, in a form a status bar can render directly."""

    ok: bool
    message: str = ""
    problems: List[str] = field(default_factory=list)
    #: Advisories. Never affect ``ok`` — a result can be valid *and* carry warnings.
    warnings: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        """The message, then problems, then warnings — each marked for what it is.

        Warnings are prefixed differently from problems on purpose: a user who cannot tell
        "this will not run" from "this will run but is probably not what you meant" learns
        to ignore both.
        """
        lines = [self.message] if self.message else []
        lines.extend(f"  - {problem}" for problem in self.problems)
        lines.extend(f"  ! {warning}" for warning in self.warnings)
        return "\n".join(lines)


class DockController:
    """The dock's behaviour, with no user interface attached.

    One instance per dock. It owns the form state, the study folder once created, and the
    running job once submitted — deliberately, so the widgets stay stateless and a headless
    harness can drive the same object through the same sequence.
    """

    def __init__(
        self,
        form: Optional[FormState] = None,
        studies_root: Optional[Path] = None,
    ) -> None:
        self.form = form or FormState()
        self.studies_root = Path(studies_root) if studies_root else None
        self.study_dir: Optional[Path] = None
        self.mesh: Any = None
        self.submitted: Optional[workflow.SubmittedRun] = None
        self._log_position = 0
        #: Advisories from the last run(), kept so the final report can repeat them.
        self._run_warnings: List[str] = []

    # -- what the plugins offer (decision D15) ------------------------------------------
    #
    # The dock asks these and renders the answers. It never names a physics itself, so a
    # plugin added to core/physics/ reaches the GUI with no change to dock.py.

    def physics_choices(self) -> List[Any]:
        """``(name, label)`` for every discovered physics."""
        return study_builder.physics_choices()

    def form_fields(self, physics_type: Optional[str] = None) -> List[Any]:
        """The form the chosen physics asks for; empty if the name is unknown."""
        try:
            return study_builder.form_fields(physics_type or self.form.physics_type)
        except Exception:
            return []

    def bc_variable_choices(self) -> List[str]:
        """Variables a BC may act on. Empty, not an error, while the form is incomplete."""
        try:
            return study_builder.bc_variables(self.form)
        except Exception:
            return []

    def bc_units(self, variable: str, kind: str) -> str:
        try:
            return study_builder.bc_units(self.form, variable, kind)
        except Exception:
            return ""

    # -- the Advanced tab: any MOOSE block (decision D14) -------------------------------
    #
    # Thin wrappers over `advanced.py` and `core/syntax.py` that turn every failure into
    # a Result, so no exception reaches a Qt slot.

    def _syntax(self) -> Any:
        """MOOSE's syntax for the pinned image. The first call on a host fetches it from
        the container, which takes about half a minute; after that it is a cached file."""
        from ..core import syntax

        return syntax.load(self.studies_root)

    def syntax_search(self, text: str, limit: int = 60) -> Result:
        try:
            hits = self._syntax().search(text, limit=limit)
        except Exception as exc:
            return Result(ok=False, message=str(exc))
        if not hits:
            return Result(ok=False, message=f"MOOSE has nothing matching '{text}'")
        return Result(ok=True, message=f"{len(hits)} match(es)", data={"hits": hits})

    def object_form(self, hit_path: str, type_name: Optional[str], show_all: bool = False) -> List[Any]:
        """The parameter form for one object, with names offered where names must exist."""
        from . import advanced

        try:
            return advanced.form(
                self._syntax(),
                hit_path,
                type_name or None,
                boundaries=self.boundary_choices(),
                block_names=self.block_choices(),
                variables=self.bc_variable_choices(),
                show_all=show_all,
            )
        except Exception:
            return []

    def add_block(
        self,
        hit_path: str,
        type_name: Optional[str],
        name: str,
        values: Dict[str, Any],
        show_all: bool = False,
    ) -> Result:
        """Add one MOOSE block to the study from what was typed into its form."""
        from . import advanced

        try:
            path = advanced.destination(hit_path, name)
            fields = self.object_form(hit_path, type_name, show_all)
            params = advanced.collect(fields, values, type_name or None)
            advanced.add(self.form.blocks, path, params)
        except advanced.AdvancedError as exc:
            return Result(ok=False, message=str(exc))
        return Result(
            ok=True,
            message=f"added [{'/'.join(path)}]",
            warnings=self.advisories(),
            data={"path": path},
        )

    def remove_block(self, path: Any) -> Result:
        from . import advanced

        try:
            advanced.remove(self.form.blocks, list(path))
        except advanced.AdvancedError as exc:
            return Result(ok=False, message=str(exc))
        return Result(ok=True, message=f"removed [{'/'.join(path)}]")

    def block_rows(self) -> List[Any]:
        from . import advanced

        return advanced.rows(self.form.blocks)

    def advisories(self) -> List[str]:
        """What MOOSE's syntax has to say about the study as it stands. Advice only.

        Empty when the study cannot be built yet or the syntax is not available: this is
        a convenience while editing, and MOOSE's own check is one button away.
        """
        from ..core import physics
        from ..core.inputgen import hit_writer

        try:
            moose = self._syntax()
        except Exception:
            return []
        try:
            study = study_builder.build_study(self.form)
            study.directory = self.study_dir
            tree = hit_writer.build(study, physics.plugins_for(study.physics))
        except Exception:
            # The whole input cannot be built yet — no mesh exported, or the guided half
            # is still incomplete. The verbatim blocks can be checked on their own, and
            # they are the part this advice exists for.
            tree = hit_writer.HitBlock("")
            for name, body in self.form.blocks.items():
                if isinstance(body, dict):
                    tree.children.append(hit_writer.block_from_mapping(name, body))
        try:
            return moose.check_tree(tree)
        except Exception:
            return []

    def check_input(self) -> Result:
        """Save, then ask MOOSE itself whether the input is acceptable — without solving."""
        saved = self.save()
        if not saved.ok:
            return saved
        try:
            workflow.check(self.study_dir, self.studies_root)
        except Exception as exc:
            return Result(ok=False, message=str(exc), warnings=self.advisories())
        return Result(
            ok=True,
            message="MOOSE accepted the input (--check-input)",
            warnings=self.advisories(),
        )

    def template_choices(self) -> List[Any]:
        """``(name, summary)`` of the templates that can be loaded into the Advanced tab —
        the ones written in verbatim blocks. A plugin-based template is the same thing as
        choosing that physics on the first tab, so it is not offered here."""
        from ..core import templates

        found = []
        for template in templates.list_templates():
            try:
                if not templates.load(template.name).physics:
                    found.append((template.name, template.summary))
            except Exception:
                continue
        return found

    def load_template(self, name: str) -> Result:
        """Replace the Advanced tab's blocks with a template's.

        The template's boundary conditions are handed back rather than applied: they name
        the template's own mesh boundaries (`left`, `right`), and binding them to this
        mesh's groups is a choice only the user can make.
        """
        import copy

        from ..core import templates

        try:
            study = templates.load(name)
        except Exception as exc:
            return Result(ok=False, message=str(exc))
        if study.physics:
            return Result(
                ok=False,
                message=f"'{name}' uses the guided physics '{study.physics[0].get('type')}'; "
                "choose that physics on the first tab instead",
            )

        blocks = copy.deepcopy(study.blocks)
        blocks["Executioner"] = copy.deepcopy(study.executioner)
        for entry in study.postprocessors:
            body = {k: v for k, v in entry.items() if k != "name"}
            blocks.setdefault("Postprocessors", {})[entry["name"]] = body
        self.form.blocks = blocks
        self.form.physics_type = study_builder.NO_PHYSICS
        return Result(
            ok=True,
            message=f"loaded template '{name}' — {len(self.block_rows())} blocks. Its "
            "boundary conditions name the template's own boundaries; re-enter them on the "
            "BCs tab against this mesh's groups.",
            data={"bcs": list(study.bcs)},
        )

    def is_running(self) -> bool:
        """True while a submitted solve has not finished."""
        if self.submitted is None:
            return False
        try:
            return self.submitted.status().state.value == "running"
        except Exception:
            return False

    # -- mesh ------------------------------------------------------------------------

    def inspect_mesh(self, mesh: Any) -> Result:
        """Hold onto an SMESH mesh and report what it offers, without exporting anything.

        Separate from :meth:`export_mesh` on purpose: a group-name problem is cheapest to
        report the moment the mesh is picked, while the user still has it open and can
        rename a group (decision D9).
        """
        from . import group_picker

        self.mesh = mesh
        try:
            problems = group_picker.check(mesh)
            buckets = group_picker.summary(mesh)
            dimension = group_picker.mesh_dimension(mesh)
        except mesh_export.MeshExportError as exc:
            self.mesh = None
            return Result(ok=False, message=str(exc))

        self.form.dim = dimension
        described = ", ".join(
            f"{role}: {', '.join(names) or '<none>'}" for role, names in buckets.items()
        )
        return Result(
            ok=not problems,
            message=f"{dimension}D mesh — {described}",
            problems=problems,
            data={"groups": buckets, "dim": dimension},
        )

    def export_mesh(self, mesh_name: str = "mesh") -> Result:
        """SMESH → MED → Exodus, into the study's own folder.

        One call into `export.export_and_convert()`, which was written for exactly this
        caller: it pins MED 4.1 (D8), writes Exodus with the group names intact (D7), and
        leaves the MED beside the result for inspection.
        """
        if self.mesh is None:
            return Result(ok=False, message="pick an SMESH mesh first")

        try:
            study_dir = study_builder.studies_root_target(self.form.name, self.studies_root)
        except StudyBuildError as exc:
            return Result(ok=False, message=str(exc))
        except Exception as exc:  # PlatformError: space in the path, outside the root
            return Result(ok=False, message=str(exc))

        med_path = study_builder.mesh_target(study_dir, mesh_name)
        try:
            exodus = mesh_export.export_and_convert(self.mesh, med_path)
        except (mesh_export.MeshExportError, mesh_convert.ConversionError) as exc:
            return Result(ok=False, message=str(exc))

        self.study_dir = study_dir
        self.form.mesh_file = study_builder.mesh_relative(med_path, study_dir)

        names = mesh_convert.group_names(exodus)
        return Result(
            ok=True,
            message=f"exported {med_path.name} and converted to {exodus.name}",
            data={"exodus": exodus, "med": med_path, "groups": names},
        )

    def boundary_choices(self) -> List[str]:
        """Names a BC may legally be bound to — the combo box's contents.

        Read from the converted mesh when there is one, so the list is what MOOSE will
        actually see, and from the live SMESH mesh before that, so the BCs tab is usable
        the moment a mesh is picked.
        """
        if self.study_dir is not None and self.form.mesh_file:
            study = self._study_on_disk()
            if study is not None:
                available = study.available_boundaries()
                if available:
                    return list(available)

        if self.mesh is not None:
            from . import group_picker

            return group_picker.boundary_names(self.mesh)
        return []

    def block_choices(self) -> List[str]:
        """Block names a material may be restricted to."""
        if self.study_dir is not None and self.form.mesh_file:
            study = self._study_on_disk()
            if study is not None:
                available = study.available_blocks()
                if available:
                    return list(available)

        if self.mesh is not None:
            from . import group_picker

            return group_picker.summary(self.mesh)["blocks"]
        return []

    def _study_on_disk(self) -> Optional[Study]:
        """The study as currently written, or None if it has not been written yet."""
        if self.study_dir is None:
            return None
        try:
            return Study.load(self.study_dir)
        except Exception:
            return None

    # -- the study -------------------------------------------------------------------

    def validate(self) -> Result:
        """Every problem with the current form state, without writing anything.

        Runs the physics plugins' own `validate()`, so the dock reports exactly what the
        CLI would refuse to solve — one rule set, not a GUI copy of it.
        """
        try:
            study = study_builder.build_study(self.form)
        except StudyBuildError as exc:
            return Result(ok=False, message=str(exc))

        # The plugins check BC names against the mesh, which needs the study to know where
        # it lives — otherwise `mesh_file()` cannot resolve the relative path.
        study.directory = self.study_dir

        group_names = None
        if self.mesh is not None:
            group_names = mesh_export.group_names_of(self.mesh)

        problems = study_builder.problems(study, group_names)
        advisories = study_builder.warnings(study)

        if problems:
            return Result(
                ok=False,
                message="this study cannot be solved yet:",
                problems=problems,
                warnings=advisories,
            )
        if advisories:
            # ok stays True: these are legal studies. Run must remain available.
            return Result(ok=True, message="study is valid, with one thing to check:",
                          warnings=advisories)
        return Result(ok=True, message="study is valid")

    def save(self) -> Result:
        """Write ``study.json`` into the study folder."""
        try:
            study_dir = self.study_dir or study_builder.studies_root_target(
                self.form.name, self.studies_root
            )
            path = study_builder.write_study(self.form, study_dir)
        except StudyBuildError as exc:
            return Result(ok=False, message=str(exc))
        except Exception as exc:
            return Result(ok=False, message=str(exc))

        self.study_dir = study_dir
        return Result(ok=True, message=f"wrote {path}", data={"study_json": path})

    # -- running ---------------------------------------------------------------------

    def run(self, ncpus: int = 1, verify_input: bool = True, check_input: bool = True) -> Result:
        """Save, then start the solve. Returns as soon as MOOSE is running.

        Goes through `workflow.submit()`, which is the same path `moosebridge run` takes —
        including decision D6's staging rules. The dock must not re-implement that
        sequence (decision D11).

        One solve at a time: a second submission would replace ``self.submitted`` and leave
        the first job running with nothing able to follow or cancel it.
        """
        if self.is_running():
            return Result(
                ok=False,
                message=(
                    f"a solve is already running in {self.submitted.run_dir.name}. "
                    "Wait for it to finish, or press Cancel first."
                ),
            )

        saved = self.save()
        if not saved.ok:
            return saved

        checked = self.validate()
        if not checked.ok:
            return checked

        try:
            self.submitted = workflow.submit(
                self.study_dir,
                studies_root=self.studies_root,
                ncpus=ncpus,
                verify_input=verify_input,
                check_input=check_input,
            )
        except Exception as exc:
            return Result(ok=False, message=str(exc))

        self._log_position = 0
        self._run_warnings = list(checked.warnings)
        return Result(
            ok=True,
            message=f"solving in {self.submitted.run_dir.name}",
            # Carried through so a user who presses Run without pressing Validate still
            # sees them — which is exactly the person who most needs to.
            warnings=checked.warnings,
            data={"run_dir": self.submitted.run_dir, "job_id": self.submitted.job_id},
        )

    def poll(self) -> Dict[str, Any]:
        """One tick of progress: new log text, state, and parsed progress (section 7).

        Called from the dock's ``QTimer``. Returns only what has been appended since the
        last call, so a long solve does not re-render its whole log every tick.
        """
        if self.submitted is None:
            return {"running": False, "new_text": "", "state": None}

        status = self.submitted.status()
        log_path = self.submitted.log_path()

        new_text = ""
        if log_path.is_file():
            with open(log_path, "rb") as handle:
                handle.seek(self._log_position)
                chunk = handle.read()
                self._log_position = handle.tell()
            # MOOSE colours its residuals; a text widget would show the raw escape codes.
            new_text = report_mod.strip_ansi(chunk.decode("utf-8", errors="replace"))

        running = status.state.value == "running"
        progress = report_mod.parse_log(log_path) if log_path.is_file() else None

        return {
            "running": running,
            "new_text": new_text,
            "state": status.state,
            "time_steps": progress.time_steps if progress else 0,
            "converged": progress.converged if progress else None,
        }

    def summarise(self) -> Result:
        """The finished run's report — the same text the CLI prints."""
        if self.submitted is None:
            return Result(ok=False, message="nothing has been run yet")

        summary = report_mod.summarise(self.submitted.run_dir)
        return Result(
            ok=summary.ok,
            message=report_mod.format_report(summary),
            # Repeated here on purpose. The warning shown when Run was pressed is replaced
            # by this report when the solve ends — which is exactly when a user looking at
            # a uniform field needs to be told why (2026-11-15, three studies in a row).
            warnings=list(self._run_warnings),
            data={
                "report": summary,
                "exodus": summary.outputs.exodus,
                "postprocessors": summary.postprocessors,
            },
        )

    def cancel(self) -> Result:
        if self.submitted is None:
            return Result(ok=False, message="nothing is running")
        self.submitted.cancel()
        return Result(ok=True, message="cancelled")

    # -- results ---------------------------------------------------------------------

    def open_in_paravis(self) -> Result:
        """Hand the run's Exodus to ParaVis."""
        if self.submitted is None:
            return Result(ok=False, message="nothing has been run yet")

        summary = report_mod.summarise(self.submitted.run_dir)
        if summary.outputs.exodus is None:
            return Result(ok=False, message="this run produced no Exodus file")

        from . import paravis_loader

        try:
            # Coloured by the physics' first variable — temperature for heat, disp_x for
            # solid mechanics — rather than by a name only the heat form used to have.
            try:
                field_name = study_builder.primary_variable(self.form)
            except Exception:
                field_name = None
            paravis_loader.open_exodus(summary.outputs.exodus, field=field_name)
        except Exception as exc:
            return Result(ok=False, message=f"could not open in ParaVis: {exc}")
        return Result(ok=True, message=f"opened {summary.outputs.exodus.name} in ParaVis")
