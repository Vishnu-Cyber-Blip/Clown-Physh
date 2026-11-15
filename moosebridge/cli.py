"""``moosebridge`` command line — the headless path (CLAUDE.md section 3).

Same core as the SALOME plugin uses; nothing here imports salome (section 2.1). This is the
path section 5.5 requires to work before any GUI work begins.

This module is deliberately thin: argument parsing, printing and the wait loop, and nothing
else. The sequence a run actually performs — stage, convert, generate, verify, submit —
lives in :mod:`moosebridge.core.workflow`, because the Phase 3 dock runs exactly the same
sequence and a second copy of decision D6's staging rules would drift (decision D11).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

from . import __version__
from .core import platform, workflow
from .core.inputgen import hit_writer, verify
from .core.mesh import convert as mesh_convert
from .core.mesh import elements, export as mesh_export
from .core.results import report as report_mod
from .core.results.exodus import ResultsError
from .core.runner.base import JobState
from .core.runner.docker import DockerRunnerError
from .core.study import Study, StudyError
from .core.syntax import SyntaxUnavailable
from .core.workflow import WorkflowError

#: Re-exported so the names stay where callers and tests expect them.
from .core.workflow import (  # noqa: F401  (re-export)
    INPUT_NAME,
    INPUT_SUBDIR,
    RUNS_SUBDIR,
    generate,
    new_run_dir,
    prepare_mesh,
    stage,
)

#: Kept as an alias: ``workflow`` raises the same class under core's name, and the CLI's
#: error handling has always caught ``CliError``.
CliError = WorkflowError


# -- commands -----------------------------------------------------------------------


def cmd_gen(args: argparse.Namespace) -> int:
    study_dir = workflow.study_dir_of(Path(args.study)).resolve()
    input_file = generate(study_dir)
    print(f"wrote {input_file}")
    if args.show:
        print()
        print(input_file.read_text(encoding="utf-8"), end="")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    studies_root = Path(args.studies_root) if args.studies_root else platform.studies_root()

    # --dry-run stops before the solver, so it does its own short version of the sequence
    # rather than asking submit() to start something it would immediately abandon.
    if args.dry_run:
        return _dry_run(args, studies_root)

    submitted = workflow.submit(
        Path(args.study),
        studies_root=studies_root,
        ncpus=args.ncpus,
        verify_input=not args.no_verify,
        check_input=not args.no_check,
    )
    if submitted.study_dir != workflow.study_dir_of(Path(args.study)).resolve():
        print(f"staged study into {submitted.study_dir}")
    print(f"generated {submitted.input_file.relative_to(submitted.study_dir)}")
    if not args.no_verify:
        print("round-trip verified against the pinned pyhit")
    if not args.no_check:
        print("input accepted by MOOSE (--check-input)")
    print(f"solving in {submitted.run_dir.name} (job {submitted.job_id})")

    status = _follow(submitted, quiet=args.quiet)

    summary = report_mod.summarise(submitted.run_dir)
    print()
    print(report_mod.format_report(summary))

    if status.state is not JobState.FINISHED or not summary.ok:
        print()
        print(f"see {submitted.log_path()}", file=sys.stderr)
        return 1
    return 0


def _dry_run(args: argparse.Namespace, studies_root: Path) -> int:
    """Generate and verify without solving — the same steps, minus the container."""
    if not studies_root.is_dir():
        raise CliError(
            f"studies root does not exist: {studies_root}\n"
            f"Create it, or set {platform.STUDIES_ROOT_ENV}."
        )

    staged_dir = workflow.stage(Path(args.study), studies_root)
    platform.assert_runnable_study_path(staged_dir, studies_root)
    if staged_dir != workflow.study_dir_of(Path(args.study)).resolve():
        print(f"staged study into {staged_dir}")

    input_file = workflow.generate(staged_dir)
    print(f"generated {input_file.relative_to(staged_dir)}")

    if not args.no_verify:
        result = workflow.roundtrip_verify(staged_dir, input_file, studies_root)
        print(f"round-trip verified against the pinned pyhit (stable={result.stable})")

    print("--dry-run: not solving")
    return 0


def cmd_mesh(args: argparse.Namespace) -> int:
    """Convert a study's mesh and print the group names it offers.

    Worth having as its own command: section 2.4 makes group names the contract, and this
    is how a user checks what names a mesh actually carries before writing BCs against
    them — rather than finding out from a failed solve.
    """
    from .core.mesh.convert import group_names

    study_dir = workflow.study_dir_of(Path(args.study)).resolve()
    exodus = prepare_mesh(study_dir)
    if exodus is None:
        study = Study.load(study_dir)
        print(
            f"study '{study.name}' uses a {study.dim}D GeneratedMesh, so there is no mesh "
            f"to convert.\nboundaries: "
            f"{', '.join(study.available_boundaries() or ())}"
        )
        return 0

    print(f"mesh: {exodus}")
    names = group_names(exodus)
    for role in ("blocks", "sidesets", "nodesets"):
        listed = ", ".join(n for n in names[role] if n) or "<none>"
        print(f"  {role:9} {listed}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Everything short of solving: generate, advise, verify, and MOOSE's own input check."""
    studies_root = Path(args.studies_root) if args.studies_root else platform.studies_root()
    study_dir = workflow.study_dir_of(Path(args.study)).resolve()

    for line in _advisories(study_dir, studies_root):
        print(f"advice: {line}")

    input_file = workflow.check(study_dir, studies_root, verify_input=not args.no_verify)
    print(f"generated {input_file}")
    print("input accepted by MOOSE (--check-input)")
    return 0


def _advisories(study_dir: Path, studies_root: Path) -> list:
    """Plugin warnings plus syntax advisories. Advice only — never a reason to stop.

    The syntax half is skipped when the dump has not been fetched yet: fetching takes half
    a minute, and making a quick check wait for it would be a poor trade. MOOSE's own check
    still runs either way.
    """
    from .core import physics, syntax

    workflow.prepare_mesh(study_dir)
    study = Study.load(study_dir)
    plugins = physics.plugins_for(study.physics)
    found = [warning for plugin in plugins for warning in plugin.warnings(study)]
    try:
        loaded = syntax.load(studies_root, fetch_if_missing=False)
    except syntax.SyntaxUnavailable:
        return found
    return found + loaded.check_tree(hit_writer.build(study, plugins))


def cmd_syntax(args: argparse.Namespace) -> int:
    """Look things up in MOOSE's own description of its input syntax."""
    from .core import syntax

    studies_root = Path(args.studies_root) if args.studies_root else platform.studies_root()

    if args.action == "fetch":
        path = syntax.fetch(studies_root)
        loaded = syntax.read(path)
        print(f"fetched MOOSE's syntax into {path} ({len(loaded.top_blocks())} top-level blocks)")
        return 0

    loaded = syntax.load(studies_root)

    if args.action == "search":
        if not args.terms:
            raise CliError("`syntax search` needs something to search for")
        hits = loaded.search(" ".join(args.terms), limit=args.limit)
        if not hits:
            print("nothing found")
            return 1
        for hit in hits:
            print(hit.label)
            if hit.description:
                print(f"    {hit.description}")
        return 0

    # show <Block/Path> [Type]
    if not args.terms:
        print("top-level blocks:")
        for name in loaded.top_blocks():
            print(f"  {name}")
        return 0

    path = [part for part in args.terms[0].split("/") if part]
    type_name = args.terms[1] if len(args.terms) > 1 else None
    if loaded.node(path) is None:
        raise CliError(f"MOOSE has no block [{'/'.join(path)}]. Try `moosebridge syntax search`.")
    types = loaded.object_types(path)
    if type_name and type_name not in types:
        raise CliError(
            f"[{'/'.join(path)}] offers no type '{type_name}'. "
            f"Try `moosebridge syntax search {type_name}`."
        )

    print(f"[{'/'.join(path)}]" + (f"  type = {type_name}" if type_name else ""))
    if type_name:
        description = loaded.type_description(path, type_name)
        if description:
            print(f"  {description}")
    children = loaded.fixed_children(path)
    if children:
        print(f"  sub-blocks: {', '.join(children)}")
    if loaded.accepts_named_children(path):
        print("  takes named sub-blocks: [<name>]")
    if types and not type_name:
        print(f"  {len(types)} object types, e.g.: {', '.join(types[:12])}"
              + (" ..." if len(types) > 12 else ""))

    params = loaded.parameters(path, type_name)
    if params:
        print("  parameters:")
    for param in params.values():
        if param.name == "type" or (param.group and not args.all and not param.required):
            continue  # grouped (advanced) parameters are hidden unless --all
        marker = "*" if param.required else " "
        default = f" [{param.default}]" if param.default is not None else ""
        options = f"  one of: {' '.join(param.options)}" if param.options else ""
        print(f"   {marker} {param.name} ({param.kind}){default}{options}")
        if param.description:
            print(f"       {param.description}")
    if params:
        print("  (* = required" + ("" if args.all else "; --all shows advanced parameters") + ")")
    return 0


def cmd_templates(args: argparse.Namespace) -> int:
    from .core import templates

    for template in templates.list_templates():
        print(f"{template.name:24} {template.summary}")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    from .core import templates

    studies_root = Path(args.studies_root) if args.studies_root else platform.studies_root()
    target = templates.instantiate(args.template, args.name, studies_root)
    print(f"created {target} from template '{args.template}'")
    print(f"next: python3 -m moosebridge run {target}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    summary = report_mod.summarise(Path(args.run))
    print(report_mod.format_report(summary))
    return 0 if summary.ok else 1


def _follow(submitted: workflow.SubmittedRun, quiet: bool):
    """Wait for the job, echoing new log lines as section 7 describes.

    The dock does the same thing from a ``QTimer`` instead of a loop, against the same
    :class:`~moosebridge.core.workflow.SubmittedRun` — which is why it returns one.
    """
    log_path = submitted.log_path()
    position = 0
    try:
        while True:
            status = submitted.status()
            if not quiet and log_path.is_file():
                position = _echo_new(log_path, position)
            if status.state is not JobState.RUNNING:
                if not quiet and log_path.is_file():
                    _echo_new(log_path, position)
                return status
            time.sleep(0.4)
    except KeyboardInterrupt:
        # Ctrl-C must stop MOOSE, not just this loop — otherwise the container solves on
        # with nobody watching it.
        submitted.cancel()
        raise


def _echo_new(log_path: Path, position: int) -> int:
    """Print whatever has been appended since *position*, returning the new position."""
    with open(log_path, "rb") as handle:
        handle.seek(position)
        chunk = handle.read()
        position = handle.tell()
    if chunk:
        sys.stdout.write(chunk.decode("utf-8", errors="replace"))
        sys.stdout.flush()
    return position


# -- entry point --------------------------------------------------------------------


def _positive_int(text: str) -> int:
    """argparse type for a count that must be at least 1.

    Rejected while parsing, so a bad value cannot get as far as staging a study and
    creating a ``runs/<ts>/`` folder that nothing will ever solve in.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moosebridge",
        description="SALOME to MOOSE bridge: study.json -> .i -> solve -> results.",
    )
    parser.add_argument("--version", action="version", version=f"moosebridge {__version__}")
    subs = parser.add_subparsers(dest="command", required=True)

    gen = subs.add_parser("gen", help="generate input/case.i from study.json")
    gen.add_argument("study", help="study folder, or a path to study.json")
    gen.add_argument("--show", action="store_true", help="print the generated input")
    gen.set_defaults(func=cmd_gen)

    run = subs.add_parser("run", help="generate, verify and solve a study")
    run.add_argument("study", help="study folder, or a path to study.json")
    run.add_argument(
        "--ncpus", type=_positive_int, default=1, help="MPI ranks (default 1; >1 is untested)"
    )
    run.add_argument("--studies-root", help=f"override ${platform.STUDIES_ROOT_ENV}")
    run.add_argument("--dry-run", action="store_true", help="generate and verify, do not solve")
    run.add_argument("--no-verify", action="store_true", help="skip the pyhit round-trip")
    run.add_argument("--quiet", action="store_true", help="do not echo the MOOSE log")
    run.add_argument(
        "--no-check", action="store_true", help="skip MOOSE's own input check before solving"
    )
    run.set_defaults(func=cmd_run)

    check = subs.add_parser(
        "check", help="generate, verify and run MOOSE's input check, without solving"
    )
    check.add_argument("study", help="study folder, or a path to study.json")
    check.add_argument("--studies-root", help=f"override ${platform.STUDIES_ROOT_ENV}")
    check.add_argument("--no-verify", action="store_true", help="skip the pyhit round-trip")
    check.set_defaults(func=cmd_check)

    syn = subs.add_parser(
        "syntax", help="look up blocks, objects and parameters in MOOSE's own syntax"
    )
    syn.add_argument("action", choices=["fetch", "search", "show"])
    syn.add_argument("terms", nargs="*", help="search text, or <Block/Path> [Type] for show")
    syn.add_argument("--limit", type=_positive_int, default=30, help="most results to list")
    syn.add_argument("--all", action="store_true", help="show advanced parameters too")
    syn.add_argument("--studies-root", help=f"override ${platform.STUDIES_ROOT_ENV}")
    syn.set_defaults(func=cmd_syntax)

    tpl = subs.add_parser("templates", help="list the ready-made studies")
    tpl.set_defaults(func=cmd_templates)

    new = subs.add_parser("new", help="create a study from a template")
    new.add_argument("template", help="a name from `moosebridge templates`")
    new.add_argument("name", help="name of the new study (its folder under the studies root)")
    new.add_argument("--studies-root", help=f"override ${platform.STUDIES_ROOT_ENV}")
    new.set_defaults(func=cmd_new)

    mesh = subs.add_parser(
        "mesh", help="convert the study's mesh and list the group names it offers"
    )
    mesh.add_argument("study", help="study folder, or a path to study.json")
    mesh.set_defaults(func=cmd_mesh)

    rep = subs.add_parser("report", help="summarise an existing runs/<ts>/ directory")
    rep.add_argument("run", help="path to a run directory")
    rep.set_defaults(func=cmd_report)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except (
        CliError,
        StudyError,
        platform.PlatformError,
        DockerRunnerError,
        ResultsError,
        SyntaxUnavailable,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (mesh_convert.ConversionError, mesh_export.MeshExportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except elements.UnsupportedElementError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except (hit_writer.InputGenError, verify.VerificationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
