"""The Qt dock panel: Physics / Materials / BCs / Solver / Run (CLAUDE.md section 3).

This module is as thin as a user interface can reasonably be. Every button is a one-line
call into :class:`~.controller.DockController`, and every form field maps to one attribute
of :class:`~.study_builder.FormState`. Nothing decides anything here.

That is a deliberate shape, not a style preference. Section 6 makes Phase 3's exit
criterion a GUI run, which cannot be asserted on in a test suite; keeping the logic one
layer down means the untested surface is reduced to "does this widget call that method",
and the methods themselves are covered like any other module.

**On importing Qt.** SALOME's shim is `qtsalome`, and it is not a package — the whole
module is `from PyQt5.Qt import *` inside a bare `try`. So every Qt class is a *flat*
attribute of it (`qtsalome.QDockWidget`), and there are **no** `QtCore`/`QtGui`/`QtWidgets`
submodules. Measured on 9.16, after an earlier version of this file tried
`from qtsalome import QtWidgets` and failed with ImportError. Because the shim swallows its
own import error, an empty `qtsalome` is also possible, so :func:`_qt` checks for a class
it needs rather than trusting the import.

PyQt5 here is apt's (decision D4), and section 8 forbids pip-ing over it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional

from .controller import DockController, Result
from .study_builder import BCForm, FormState

#: How often the Run tab checks on the solve, in milliseconds. Fast enough that the log
#: scrolls like a terminal, slow enough that polling costs nothing.
POLL_INTERVAL_MS = 400

OBJECT_NAME = "moosebridgeDock"
TITLE = "MOOSE Bridge"


class QtUnavailable(RuntimeError):
    """Qt is not usable in this session, so no dock can be built."""


def _qt():
    """SALOME's Qt namespace — a flat module, not a package.

    `qtsalome` wraps its `from PyQt5.Qt import *` in `try/except: pass`, so a failed PyQt5
    import leaves an importable but *empty* module rather than an error. Checking for a
    class we actually need turns that silent emptiness into a clear message.
    """
    import qtsalome

    if not hasattr(qtsalome, "QDockWidget"):
        raise QtUnavailable(
            "qtsalome imported but carries no Qt classes, which means its internal "
            "`from PyQt5.Qt import *` failed silently. Check that python3-pyqt5 is "
            "installed for the interpreter SALOME uses (decision D4: apt owns it — never "
            "pip over it)."
        )
    return qtsalome


# -- the dock --------------------------------------------------------------------------


def build(parent: Any = None, studies_root: Optional[Path] = None) -> Any:
    """Create the dock widget. Imported lazily so a Qt-less session can load this module."""
    qt = _qt()

    def guarded(method):
        """Wrap a slot so an exception becomes a status message instead of escaping.

        PyQt5 treats an exception that leaves a slot as fatal unless an excepthook says
        otherwise, so one unguarded ``float("abc")`` could take SALOME down with it. Extra
        signal arguments (``clicked`` sends a bool) are trimmed to what the slot accepts.
        """
        accepted = method.__code__.co_argcount - 1

        def slot(self, *args):
            try:
                return method(self, *args[:accepted])
            except Exception as exc:  # reported, never raised into the Qt event loop
                try:
                    self.status.setText(f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass
                return None

        slot.__name__ = method.__name__
        slot.__doc__ = method.__doc__
        return slot

    class MooseBridgeDock(qt.QDockWidget):
        """Five tabs over one controller."""

        #: Name offered before any boundary has been chosen.
        SUGGESTED_BC_NAME = "hot"

        def __init__(self, parent=None):
            super().__init__(TITLE, parent)
            self.setObjectName(OBJECT_NAME)
            self.controller = DockController(FormState(), studies_root=studies_root)
            self._meshes: List[Any] = []
            #: The last name this dock proposed. Lets `_on_bc_boundary_changed` tell an
            #: untouched suggestion from a name the user typed, and only replace the former.
            self._suggested_bc_name = self.SUGGESTED_BC_NAME
            self._timer = qt.QTimer(self)
            self._timer.setInterval(POLL_INTERVAL_MS)
            self._timer.timeout.connect(self._on_tick)

            container = qt.QWidget(self)
            layout = qt.QVBoxLayout(container)

            self.tabs = qt.QTabWidget(container)
            self.tabs.addTab(self._mesh_tab(), "Mesh && Physics")
            self.tabs.addTab(self._materials_tab(), "Materials")
            self.tabs.addTab(self._bcs_tab(), "BCs")
            self.tabs.addTab(self._solver_tab(), "Solver")
            self.tabs.addTab(self._run_tab(), "Run")
            layout.addWidget(self.tabs)

            self.status = qt.QLabel("pick an SMESH mesh to begin", container)
            self.status.setWordWrap(True)
            layout.addWidget(self.status)

            self.setWidget(container)

        # -- tabs ----------------------------------------------------------------

        def _mesh_tab(self):
            page = qt.QWidget()
            form = qt.QFormLayout(page)

            self.name_edit = qt.QLineEdit("gui_study")
            self.name_edit.setToolTip(
                "Becomes the study's folder name under the studies root. No spaces — the "
                "container command is a single string parsed by bash (D6)."
            )
            form.addRow("Study name", self.name_edit)

            picker = qt.QHBoxLayout()
            self.mesh_combo = qt.QComboBox()
            refresh = qt.QPushButton("Refresh")
            use_selected = qt.QPushButton("Use selected")
            refresh.clicked.connect(self._on_refresh_meshes)
            use_selected.clicked.connect(self._on_use_selected)
            picker.addWidget(self.mesh_combo, 1)
            picker.addWidget(refresh)
            picker.addWidget(use_selected)
            holder = qt.QWidget()
            holder.setLayout(picker)
            form.addRow("SMESH mesh", holder)

            self.mesh_combo.currentIndexChanged.connect(self._on_mesh_chosen)

            self.groups_view = qt.QPlainTextEdit()
            self.groups_view.setReadOnly(True)
            self.groups_view.setMaximumHeight(120)
            form.addRow("Groups", self.groups_view)

            self.variable_edit = qt.QLineEdit("T")
            form.addRow("Temperature variable", self.variable_edit)

            self.ic_spin = qt.QDoubleSpinBox()
            self.ic_spin.setRange(0.0, 1e9)
            self.ic_spin.setValue(300.0)
            self.ic_spin.setSuffix(" K")
            self.ic_spin.setToolTip(
                "Only where the solver starts from. A steady solve does not depend on it, "
                "so this is NOT the cold-side temperature — every temperature that should "
                "hold in the result is a row on the BCs tab."
            )
            # Named for what it does. As "Initial condition" it read like one end of the
            # temperature range, and three GUI studies in a row were set up with 300 K
            # here and a single 500 K boundary — which solves to 500 K everywhere.
            form.addRow("Starting guess (not a BC)", self.ic_spin)

            export = qt.QPushButton("Export mesh to the study")
            export.setToolTip(
                "SMESH -> MED 4.1 -> Exodus, group names preserved (decisions D7, D8)."
            )
            export.clicked.connect(self._on_export)
            form.addRow(export)

            return page

        def _materials_tab(self):
            page = qt.QWidget()
            form = qt.QFormLayout(page)

            self.material_name = qt.QLineEdit("steel")
            form.addRow("Name", self.material_name)

            self.block_combo = qt.QComboBox()
            self.block_combo.setToolTip(
                "Element block the material applies to — an SMESH group name carried "
                "through unchanged (section 2.4)."
            )
            form.addRow("Block", self.block_combo)

            self.k_spin = qt.QDoubleSpinBox()
            self.k_spin.setRange(1e-12, 1e9)
            self.k_spin.setDecimals(4)
            self.k_spin.setValue(45.0)
            self.k_spin.setSuffix(" W/(m*K)")
            form.addRow("Thermal conductivity", self.k_spin)

            self.cp_spin = qt.QDoubleSpinBox()
            self.cp_spin.setRange(1e-12, 1e9)
            self.cp_spin.setDecimals(4)
            self.cp_spin.setValue(460.0)
            self.cp_spin.setSuffix(" J/(kg*K)")
            form.addRow("Specific heat", self.cp_spin)

            self.rho_spin = qt.QDoubleSpinBox()
            self.rho_spin.setRange(1e-12, 1e9)
            self.rho_spin.setDecimals(4)
            self.rho_spin.setValue(7850.0)
            self.rho_spin.setSuffix(" kg/m^3")
            form.addRow("Density", self.rho_spin)

            return page

        def _bcs_tab(self):
            """One BC per row, entered through a labelled form.

            The first version of this tab put five unlabelled widgets on a single line. In
            a dock panel roughly 450 px wide that is ~80 px each, with nothing indicating
            that the row defines *one* boundary condition and must be used once per
            boundary. Three GUI attempts in a row produced single-BC studies as a result —
            which solve to a uniform field and look like a broken solver. The layout is the
            fix, not a note in the documentation.
            """
            page = qt.QWidget()
            layout = qt.QVBoxLayout(page)

            instruction = qt.QLabel(
                "One row per boundary. Most studies need at least two — add one, then "
                "change the boundary and value and add again."
            )
            instruction.setWordWrap(True)
            layout.addWidget(instruction)

            self.bc_table = qt.QTableWidget(0, 3)
            self.bc_table.setHorizontalHeaderLabels(["name", "boundary", "value (K)"])
            self.bc_table.horizontalHeader().setStretchLastSection(True)
            layout.addWidget(self.bc_table, 1)

            entry = qt.QWidget()
            form = qt.QFormLayout(entry)

            self.bc_boundary = qt.QComboBox()
            self.bc_boundary.setToolTip(
                "Only names the mesh really provides — read from the converter's sidecar, "
                "so a BC cannot name a boundary MOOSE will never see."
            )
            form.addRow("Boundary", self.bc_boundary)

            self.bc_name = qt.QLineEdit(self.SUGGESTED_BC_NAME)
            self.bc_name.setToolTip(
                "Must be unique. A MOOSE [BCs] block is keyed by name, so two conditions "
                "sharing one would collapse into a single entry."
            )
            form.addRow("Name", self.bc_name)

            self.bc_value = qt.QDoubleSpinBox()
            self.bc_value.setRange(-1e9, 1e9)
            self.bc_value.setValue(500.0)
            self.bc_value.setSuffix(" K")
            form.addRow("Value", self.bc_value)

            # Suggest a name from the boundary, so a user who never touches the name field
            # still ends up with distinct names rather than two called "hot".
            self.bc_boundary.currentTextChanged.connect(self._on_bc_boundary_changed)

            buttons = qt.QHBoxLayout()
            add = qt.QPushButton("Add this boundary condition")
            remove = qt.QPushButton("Remove selected")
            add.clicked.connect(self._on_add_bc)
            remove.clicked.connect(self._on_remove_bc)
            buttons.addWidget(add, 1)
            buttons.addWidget(remove)
            holder = qt.QWidget()
            holder.setLayout(buttons)

            layout.addWidget(entry)
            layout.addWidget(holder)

            return page

        @guarded
        def _on_bc_boundary_changed(self, boundary: str) -> None:
            """Propose a distinct name for the newly chosen boundary.

            Only overwrites a name the user has not edited — tracked by comparing against
            the last suggestion — so a deliberate name is never clobbered.
            """
            if not boundary:
                return
            current = self.bc_name.text().strip()
            if current and current != self._suggested_bc_name:
                return  # the user typed their own; leave it alone
            suggestion = f"{boundary}_bc"
            self._suggested_bc_name = suggestion
            self.bc_name.setText(suggestion)

        def _solver_tab(self):
            page = qt.QWidget()
            form = qt.QFormLayout(page)

            executioner = qt.QLineEdit("Steady")
            executioner.setReadOnly(True)
            executioner.setToolTip(
                "Phase 1's heat_transfer plugin accepts only Steady, and refuses anything "
                "else rather than emitting steady kernels under a transient executioner."
            )
            form.addRow("Executioner", executioner)

            self.solve_combo = qt.QComboBox()
            self.solve_combo.addItems(["NEWTON", "PJFNK"])
            form.addRow("Solve type", self.solve_combo)

            self.pp_check = qt.QCheckBox("max/min postprocessors")
            self.pp_check.setChecked(True)
            form.addRow(self.pp_check)

            self.ncpus_spin = qt.QSpinBox()
            self.ncpus_spin.setRange(1, 8)
            self.ncpus_spin.setValue(1)
            self.ncpus_spin.setToolTip(
                "More than 1 rank is wired but has never been run on this host — treat it "
                "as unverified (docs/quick-facts.md)."
            )
            form.addRow("MPI ranks", self.ncpus_spin)

            self.verify_check = qt.QCheckBox("round-trip verify with the pinned pyhit")
            self.verify_check.setChecked(True)
            form.addRow(self.verify_check)

            return page

        def _run_tab(self):
            page = qt.QWidget()
            layout = qt.QVBoxLayout(page)

            buttons = qt.QHBoxLayout()
            validate = qt.QPushButton("Validate")
            save = qt.QPushButton("Save study.json")
            run = self.run_button = qt.QPushButton("Run")
            self.cancel_button = qt.QPushButton("Cancel")
            self.cancel_button.setEnabled(False)
            validate.clicked.connect(self._on_validate)
            save.clicked.connect(self._on_save)
            run.clicked.connect(self._on_run)
            self.cancel_button.clicked.connect(self._on_cancel)
            for widget in (validate, save, run, self.cancel_button):
                buttons.addWidget(widget)
            holder = qt.QWidget()
            holder.setLayout(buttons)
            layout.addWidget(holder)

            self.log_view = qt.QPlainTextEdit()
            self.log_view.setReadOnly(True)
            self.log_view.setMaximumBlockCount(5000)
            layout.addWidget(self.log_view, 1)

            self.paravis_button = qt.QPushButton("Open results in ParaVis")
            self.paravis_button.setEnabled(False)
            self.paravis_button.clicked.connect(self._on_paravis)
            layout.addWidget(self.paravis_button)

            return page

        # -- form state ------------------------------------------------------------

        def _sync_form(self) -> None:
            """Copy every widget's value into the controller's FormState.

            One direction only, called before any action. The widgets are the source of
            truth for what the user typed; the FormState is the source of truth for
            everything downstream.
            """
            form = self.controller.form
            form.name = self.name_edit.text().strip()
            form.variable = self.variable_edit.text().strip() or "T"
            form.initial_condition = self.ic_spin.value()
            form.material.name = self.material_name.text().strip() or "material"
            form.material.block = self.block_combo.currentText() or None
            form.material.thermal_conductivity = self.k_spin.value()
            form.material.specific_heat = self.cp_spin.value()
            form.material.density = self.rho_spin.value()
            form.solve_type = self.solve_combo.currentText()
            form.postprocessors = self.pp_check.isChecked()
            form.bcs = self._bcs_from_table()

        def _bcs_from_table(self) -> List[BCForm]:
            bcs: List[BCForm] = []
            variable = self.variable_edit.text().strip() or "T"
            for row in range(self.bc_table.rowCount()):
                name = self.bc_table.item(row, 0).text()
                boundary = self.bc_table.item(row, 1).text()
                value = float(self.bc_table.item(row, 2).text())
                bcs.append(
                    BCForm(name=name, boundary=boundary, value=value, variable=variable)
                )
            return bcs

        def _refresh_choices(self) -> None:
            """Repopulate the block and boundary combos from the mesh."""
            boundaries = self.controller.boundary_choices()
            blocks = self.controller.block_choices()

            current = self.bc_boundary.currentText()
            self.bc_boundary.clear()
            self.bc_boundary.addItems(boundaries)
            if current in boundaries:
                self.bc_boundary.setCurrentText(current)

            current_block = self.block_combo.currentText()
            self.block_combo.clear()
            self.block_combo.addItems(blocks)
            if current_block in blocks:
                self.block_combo.setCurrentText(current_block)

        def _report(self, result: Result) -> None:
            self.status.setText(result.text or ("ok" if result.ok else "failed"))

        # -- slots -----------------------------------------------------------------

        @guarded
        def _on_refresh_meshes(self) -> None:
            from . import group_picker

            try:
                self._meshes = group_picker.meshes_in_study()
            except Exception as exc:
                self.status.setText(f"could not list meshes: {exc}")
                return
            self.mesh_combo.clear()
            self.mesh_combo.addItems([name for name, _ in self._meshes])
            if not self._meshes:
                self.status.setText("no SMESH meshes in this study")

        @guarded
        def _on_mesh_chosen(self, index: int) -> None:
            if not (0 <= index < len(self._meshes)):
                return
            result = self.controller.inspect_mesh(self._meshes[index][1])
            self.groups_view.setPlainText(result.text)
            self._refresh_choices()
            self._report(result)

        @guarded
        def _on_use_selected(self) -> None:
            from . import group_picker

            try:
                mesh = group_picker.selected_mesh()
            except Exception as exc:
                self.status.setText(f"could not read the selection: {exc}")
                return
            if mesh is None:
                self.status.setText("nothing usable is selected in the object browser")
                return
            result = self.controller.inspect_mesh(mesh)
            self.groups_view.setPlainText(result.text)
            self._refresh_choices()
            self._report(result)

        @guarded
        def _on_export(self) -> None:
            self._sync_form()
            result = self.controller.export_mesh()
            self._refresh_choices()
            self._report(result)

        def _bc_summary(self) -> str:
            """One line describing what is actually in the table.

            Read back from the table rather than from the input fields, so it reflects what
            will be saved. A boundary condition that was typed but never added does not
            appear here — which is the point: the first GUI run went out with one BC instead
            of two, and nothing on screen made that visible before the solve.
            """
            rows = self._bcs_from_table()
            if not rows:
                return "no boundary conditions yet — fill the row below and press Add"
            described = ", ".join(f"{bc.name} on {bc.boundary} = {bc.value:g} K" for bc in rows)
            return f"{len(rows)} BC{'s' if len(rows) != 1 else ''}: {described}"

        @guarded
        def _on_add_bc(self) -> None:
            boundary = self.bc_boundary.currentText()
            if not boundary:
                self.status.setText("no boundary to bind to — export the mesh first")
                return
            row = self.bc_table.rowCount()
            self.bc_table.insertRow(row)
            for column, text in enumerate(
                (self.bc_name.text(), boundary, str(self.bc_value.value()))
            ):
                item = qt.QTableWidgetItem(text)
                # Read-only: the table is a record of what was added. An edited cell is
                # never re-checked, and free text in the value column cannot be a number.
                item.setFlags(item.flags() & ~qt.Qt.ItemIsEditable)
                self.bc_table.setItem(row, column, item)
            self.status.setText(self._bc_summary())

        @guarded
        def _on_remove_bc(self) -> None:
            row = self.bc_table.currentRow()
            if row >= 0:
                self.bc_table.removeRow(row)
            self.status.setText(self._bc_summary())

        @guarded
        def _on_validate(self) -> None:
            self._sync_form()
            self._report(self.controller.validate())

        @guarded
        def _on_save(self) -> None:
            self._sync_form()
            self._report(self.controller.save())

        @guarded
        def _on_run(self) -> None:
            if self.controller.is_running():
                # Checked before the log is cleared, so a stray click cannot wipe the
                # output of the solve that is still going.
                self._report(self.controller.run())
                return
            self._sync_form()
            self.log_view.clear()
            result = self.controller.run(
                ncpus=self.ncpus_spin.value(),
                verify_input=self.verify_check.isChecked(),
            )
            self._report(result)
            for warning in result.warnings:
                self.log_view.appendPlainText(f"! {warning}")
            if result.ok:
                self.run_button.setEnabled(False)
                self.cancel_button.setEnabled(True)
                self.paravis_button.setEnabled(False)
                self._timer.start()

        @guarded
        def _on_cancel(self) -> None:
            self._report(self.controller.cancel())

        @guarded
        def _on_tick(self) -> None:
            tick = self.controller.poll()
            if tick["new_text"]:
                self.log_view.appendPlainText(tick["new_text"].rstrip("\n"))
            if tick["running"]:
                return

            self._timer.stop()
            self.cancel_button.setEnabled(False)
            self.run_button.setEnabled(True)
            summary = self.controller.summarise()
            self._report(summary)
            for warning in summary.warnings:
                self.log_view.appendPlainText(f"! {warning}")
            self.paravis_button.setEnabled(summary.data.get("exodus") is not None)

        @guarded
        def _on_paravis(self) -> None:
            self._report(self.controller.open_in_paravis())

    return MooseBridgeDock(parent)


# -- registration into SALOME's main window --------------------------------------------

_DOCK: Any = None


def show(studies_root: Optional[Path] = None) -> Any:
    """Create the dock if needed and show it, docked into SALOME's main window.

    Kept as a module-level singleton so invoking the plugin menu entry twice raises the
    existing panel rather than stacking a second copy of it.
    """
    global _DOCK

    qt = _qt()

    if _DOCK is None:
        main_window = _main_window()
        _DOCK = build(main_window, studies_root=studies_root)
        if main_window is not None:
            main_window.addDockWidget(qt.Qt.RightDockWidgetArea, _DOCK)

    _DOCK.show()
    _DOCK.raise_()
    return _DOCK


def _main_window() -> Any:
    """SALOME's main window, via SalomePyQt. None outside a GUI session."""
    try:
        import SalomePyQt

        return SalomePyQt.SalomePyQt().getDesktop()
    except Exception:
        return None
