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
from .study_builder import NO_PHYSICS, BCForm, FormState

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
        """Six tabs over one controller."""

        #: Name offered before any boundary has been chosen.
        SUGGESTED_BC_NAME = "hot"

        #: The BC table's columns. Everything a BCForm needs is a column, so the table —
        #: not the entry fields above it — is the record of what will be saved.
        BC_COLUMNS = ("name", "variable", "kind", "boundary", "value", "units")

        def __init__(self, parent=None):
            super().__init__(TITLE, parent)
            self.setObjectName(OBJECT_NAME)
            # background=True: Run and Cancel do their slow part off the Qt event loop,
            # so the panel keeps repainting — and the log keeps scrolling — meanwhile (G4).
            self.controller = DockController(
                FormState(), studies_root=studies_root, background=True
            )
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
            self.tabs.addTab(self._advanced_tab(), "Advanced")
            self.tabs.addTab(self._run_tab(), "Run")
            layout.addWidget(self.tabs)

            self.status = qt.QLabel("pick an SMESH mesh to begin", container)
            self.status.setWordWrap(True)
            layout.addWidget(self.status)

            # After every tab exists: the plugin-driven fields live on two of them, and
            # the BC variable selector on a third.
            self._fields = {}
            self._rebuild_fields()
            self._refresh_bc_variables()
            self.physics_combo.currentIndexChanged.connect(self._on_physics_changed)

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
            name_row = qt.QHBoxLayout()
            name_row.addWidget(self.name_edit, 1)
            self.new_study_button = qt.QPushButton("New study")
            self.new_study_button.setToolTip(
                "Start a separate study under a new name. The name is fixed once the mesh "
                "has been exported, because the study's folder is named after it."
            )
            self.new_study_button.clicked.connect(self._on_new_study)
            name_row.addWidget(self.new_study_button)
            form.addRow("Study name", name_row)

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

            # The physics selector is filled from the plugin registry, and the fields under
            # it from the chosen plugin's own form() — nothing here names a physics. A
            # plugin added to core/physics/ shows up with no change to this file (D15).
            self.physics_combo = qt.QComboBox()
            for name, label in self.controller.physics_choices():
                self.physics_combo.addItem(label, name)
            # For physics that has no plugin: the whole problem is then written on the
            # Advanced tab, in MOOSE's own blocks.
            self.physics_combo.addItem("None — Advanced tab only", NO_PHYSICS)
            form.addRow("Physics", self.physics_combo)

            physics_box = qt.QGroupBox("Physics settings")
            self.physics_form = qt.QFormLayout(physics_box)
            form.addRow(physics_box)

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

            # Which properties appear depends on the physics: the plugin's form() lists
            # them, with units. Plain text fields rather than spin boxes, because a spin
            # box cannot hold both 2.1e11 Pa and 1.2e-05 1/K sensibly.
            properties_box = qt.QGroupBox("Properties")
            self.material_form = qt.QFormLayout(properties_box)
            form.addRow(properties_box)

            return page

        def _rebuild_fields(self) -> None:
            """Rebuild the Physics and Materials forms from the selected plugin's form().

            Values already typed are carried over for every field the new physics also
            has, so switching from heat to thermo-mechanical keeps the conductivity.
            """
            kept = self._field_values()
            for layout in (self.physics_form, self.material_form):
                while layout.rowCount():
                    layout.removeRow(0)
            self._fields = {}

            for entry in self.controller.form_fields(self.physics_combo.currentData()):
                if entry.kind == "choice":
                    widget = qt.QComboBox()
                    widget.addItems(list(entry.choices))
                    widget.setCurrentText(str(kept.get(entry.key, entry.default)))
                else:
                    default = entry.default
                    shown = f"{default:g}" if isinstance(default, float) else str(default or "")
                    widget = qt.QLineEdit(str(kept.get(entry.key, shown)))
                if entry.tooltip:
                    widget.setToolTip(entry.tooltip)
                label = entry.label
                if entry.units and entry.units != "-":
                    label += f" [{entry.units}]"
                target = self.material_form if entry.target == "material" else self.physics_form
                target.addRow(label, widget)
                self._fields[entry.key] = widget

        def _field_values(self) -> dict:
            """What is currently typed into the plugin-driven fields, by field key."""
            values = {}
            for key, widget in getattr(self, "_fields", {}).items():
                text = widget.currentText() if hasattr(widget, "currentText") else widget.text()
                values[key] = text.strip()
            return values

        def _refresh_bc_variables(self) -> None:
            """Offer the variables the chosen physics solves for, in this mesh's dimension."""
            self._sync_form()
            choices = self.controller.bc_variable_choices()
            current = self.bc_variable.currentText()
            self.bc_variable.clear()
            self.bc_variable.addItems(choices)
            # Kept even when it is not among the offers: the box is editable, and a name
            # typed for an action-created variable must not vanish on the next refresh.
            if current and (current in choices or not choices):
                self.bc_variable.setCurrentText(current)

        @guarded
        def _on_physics_changed(self, _index: int) -> None:
            self._rebuild_fields()
            self._refresh_bc_variables()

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

            self.bc_table = qt.QTableWidget(0, len(self.BC_COLUMNS))
            self.bc_table.setHorizontalHeaderLabels(list(self.BC_COLUMNS))
            self.bc_table.horizontalHeader().setStretchLastSection(True)
            layout.addWidget(self.bc_table, 1)

            entry = qt.QWidget()
            form = qt.QFormLayout(entry)

            # Which variable, and which kind. With one physics there was one variable and
            # every condition was a fixed value; with solid mechanics there is one
            # displacement per direction, and a load is a Neumann condition.
            self.bc_variable = qt.QComboBox()
            # Editable: a MOOSE action written on the Advanced tab can create variables
            # the bridge cannot see (the Navier-Stokes block creates vel_x), so the list
            # is an offer, not a limit.
            self.bc_variable.setEditable(True)
            self.bc_variable.setToolTip(
                "The solution variable this condition acts on — offered from what the "
                "chosen physics solves for and from [Variables] on the Advanced tab."
            )
            form.addRow("Variable", self.bc_variable)

            self.bc_kind = qt.QComboBox()
            self.bc_kind.addItem("Fixed value (Dirichlet)", "dirichlet")
            self.bc_kind.addItem("Flux / traction (Neumann)", "neumann")
            form.addRow("Kind", self.bc_kind)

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

            self.bc_value = qt.QLineEdit("500")
            self.bc_value.setToolTip(
                "In SI units — shown in the table once added. Scientific notation is fine "
                "(a 1 MPa traction is -1e6)."
            )
            form.addRow("Value", self.bc_value)

            # Suggest a name from the boundary, so a user who never touches the name field
            # still ends up with distinct names rather than two called "hot".
            self.bc_boundary.currentTextChanged.connect(self._on_bc_boundary_changed)
            self.bc_variable.currentTextChanged.connect(self._on_bc_boundary_changed)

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
            # Connected to both the boundary and the variable selector, so the argument may
            # be either; read both from the widgets instead of trusting it.
            boundary = self.bc_boundary.currentText()
            variable = self.bc_variable.currentText()
            if not boundary:
                return
            current = self.bc_name.text().strip()
            if current and current != self._suggested_bc_name:
                return  # the user typed their own; leave it alone
            # With several variables one boundary carries several conditions (disp_x,
            # disp_y and disp_z all fixed on the clamped face), so the variable has to be
            # part of the name or the suggestions would collide.
            several = self.bc_variable.count() > 1
            suggestion = f"{boundary}_{variable}" if several and variable else f"{boundary}_bc"
            self._suggested_bc_name = suggestion
            self.bc_name.setText(suggestion)

        def _solver_tab(self):
            page = qt.QWidget()
            form = qt.QFormLayout(page)

            executioner = qt.QLineEdit("Steady")
            executioner.setReadOnly(True)
            executioner.setToolTip(
                "The guided physics here are steady-state. Time-dependent studies are "
                "written with verbatim blocks — see `moosebridge new transient_heat`."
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

            self.check_check = qt.QCheckBox("let MOOSE check the input before solving")
            self.check_check.setChecked(True)
            self.check_check.setToolTip(
                "Runs `moose-opt --check-input` first. A problem MOOSE finds is reported "
                "here in a few seconds instead of as a failed solve."
            )
            form.addRow(self.check_check)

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

        # -- the Advanced tab: any MOOSE block ---------------------------------------

        def _advanced_tab(self):
            """Search MOOSE's own syntax, fill a generated form, add the block.

            Everything decided here is decided in `advanced.py` and the controller; this
            method only lays out widgets. The parameter form is rebuilt from MOOSE's syntax
            dump for whichever object is picked, so no MOOSE object is named in this file.
            """
            page = qt.QWidget()
            layout = qt.QVBoxLayout(page)

            intro = qt.QLabel(
                "Any block MOOSE offers. Search, pick a result, fill in the form, add. "
                "Blocks here are merged after the guided physics; an [Executioner] added "
                "here replaces the Solver tab's."
            )
            intro.setWordWrap(True)
            layout.addWidget(intro)

            search_row = qt.QHBoxLayout()
            self.adv_search = qt.QLineEdit()
            self.adv_search.setPlaceholderText("search MOOSE: kernel, eigenstrain, Transient, …")
            search_button = qt.QPushButton("Search")
            self.adv_search.returnPressed.connect(self._on_adv_search)
            search_button.clicked.connect(self._on_adv_search)
            search_row.addWidget(self.adv_search, 1)
            search_row.addWidget(search_button)
            holder = qt.QWidget()
            holder.setLayout(search_row)
            layout.addWidget(holder)

            self.adv_results = qt.QListWidget()
            self.adv_results.setMaximumHeight(110)
            self.adv_results.currentRowChanged.connect(self._on_adv_picked)
            layout.addWidget(self.adv_results)

            self.adv_about = qt.QLabel("")
            self.adv_about.setWordWrap(True)
            layout.addWidget(self.adv_about)

            name_row = qt.QFormLayout()
            self.adv_name = qt.QLineEdit()
            self.adv_name.setToolTip("The new block's own name, e.g. [Kernels/<name>].")
            name_row.addRow("Block name", self.adv_name)
            self.adv_all = qt.QCheckBox("show every parameter")
            self.adv_all.stateChanged.connect(self._on_adv_picked)
            name_row.addRow(self.adv_all)
            holder = qt.QWidget()
            holder.setLayout(name_row)
            layout.addWidget(holder)

            scroll = qt.QScrollArea()
            scroll.setWidgetResizable(True)
            form_holder = qt.QWidget()
            self.adv_form = qt.QFormLayout(form_holder)
            scroll.setWidget(form_holder)
            layout.addWidget(scroll, 1)

            add = qt.QPushButton("Add this block to the study")
            add.clicked.connect(self._on_adv_add)
            layout.addWidget(add)

            self.adv_tree = qt.QTreeWidget()
            self.adv_tree.setHeaderLabels(["block", "type", "parameters"])
            self.adv_tree.setMaximumHeight(150)
            layout.addWidget(self.adv_tree)

            buttons = qt.QHBoxLayout()
            remove = qt.QPushButton("Remove selected")
            check = qt.QPushButton("Check input with MOOSE")
            check.setToolTip(
                "Saves the study and runs `moose-opt --check-input`: MOOSE builds the whole "
                "problem and reports the first thing it cannot accept, without solving."
            )
            remove.clicked.connect(self._on_adv_remove)
            check.clicked.connect(self._on_adv_check)
            buttons.addWidget(remove)
            buttons.addWidget(check, 1)
            holder = qt.QWidget()
            holder.setLayout(buttons)
            layout.addWidget(holder)

            template_row = qt.QHBoxLayout()
            self.adv_template = qt.QComboBox()
            for name, summary in self.controller.template_choices():
                self.adv_template.addItem(f"{name} — {summary}", name)
            load = qt.QPushButton("Load template")
            load.setToolTip("Replaces the blocks above with a ready-made, solved set.")
            load.clicked.connect(self._on_adv_template)
            template_row.addWidget(self.adv_template, 1)
            template_row.addWidget(load)
            holder = qt.QWidget()
            holder.setLayout(template_row)
            layout.addWidget(holder)

            self._adv_hits = []
            self._adv_fields = {}
            return page

        def _adv_refresh_tree(self) -> None:
            self.adv_tree.clear()
            parents = {}
            for row in self.controller.block_rows():
                item = qt.QTreeWidgetItem([row.path[-1], row.type, row.summary])
                item.setData(0, qt.Qt.UserRole, list(row.path))
                parent = parents.get(row.path[:-1])
                if parent is None:
                    self.adv_tree.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                parents[row.path] = item
            self.adv_tree.expandAll()

        @guarded
        def _on_adv_search(self) -> None:
            self.status.setText("reading MOOSE's syntax (the first time takes ~30 s)…")
            qt.QApplication.processEvents()
            result = self.controller.syntax_search(self.adv_search.text())
            self._adv_hits = result.data.get("hits", [])
            self.adv_results.clear()
            self.adv_results.addItems([hit.label for hit in self._adv_hits])
            self._report(result)

        @guarded
        def _on_adv_picked(self, _row: int = 0) -> None:
            """Build the parameter form for the picked object from MOOSE's own syntax."""
            from . import advanced

            while self.adv_form.rowCount():
                self.adv_form.removeRow(0)
            self._adv_fields = {}
            row = self.adv_results.currentRow()
            if not (0 <= row < len(self._adv_hits)):
                self.adv_about.setText("")
                return
            hit = self._adv_hits[row]
            self.adv_about.setText(hit.description)
            self.adv_name.setEnabled(advanced.needs_name(hit.path))

            self._sync_form()
            for entry in self.controller.object_form(hit.path, hit.type, self.adv_all.isChecked()):
                if entry.choices is not None:
                    widget = qt.QComboBox()
                    widget.setEditable(True)
                    widget.addItem("")
                    widget.addItems(list(entry.choices))
                else:
                    widget = qt.QLineEdit()
                    widget.setPlaceholderText(entry.placeholder)
                widget.setToolTip(entry.param.description)
                self.adv_form.addRow(("* " if entry.required else "") + entry.name, widget)
                self._adv_fields[entry.name] = widget

        @guarded
        def _on_adv_add(self) -> None:
            row = self.adv_results.currentRow()
            if not (0 <= row < len(self._adv_hits)):
                self.status.setText("search for an object and pick one first")
                return
            hit = self._adv_hits[row]
            values = {
                name: (w.currentText() if hasattr(w, "currentText") else w.text())
                for name, w in self._adv_fields.items()
            }
            self._sync_form()
            result = self.controller.add_block(
                hit.path, hit.type, self.adv_name.text(), values, self.adv_all.isChecked()
            )
            self._adv_refresh_tree()
            self._refresh_bc_variables()  # a new [Variables/<x>] is a new BC variable
            self._report(result)

        @guarded
        def _on_adv_remove(self) -> None:
            item = self.adv_tree.currentItem()
            if item is None:
                self.status.setText("select a block in the tree first")
                return
            result = self.controller.remove_block(item.data(0, qt.Qt.UserRole))
            self._adv_refresh_tree()
            self._refresh_bc_variables()
            self._report(result)

        @guarded
        def _on_adv_check(self) -> None:
            self._sync_form()
            self.status.setText("asking MOOSE to check the input…")
            qt.QApplication.processEvents()
            self._report(self.controller.check_input())

        @guarded
        def _on_adv_template(self) -> None:
            name = self.adv_template.currentData()
            if not name:
                self.status.setText("no template to load")
                return
            result = self.controller.load_template(name)
            if result.ok:
                index = self.physics_combo.findData(NO_PHYSICS)
                self.physics_combo.setCurrentIndex(index)
            self._adv_refresh_tree()
            self._refresh_bc_variables()
            self._report(result)

        # -- form state ------------------------------------------------------------

        def _sync_form(self) -> None:
            """Copy every widget's value into the controller's FormState.

            One direction only, called before any action. The widgets are the source of
            truth for what the user typed; the FormState is the source of truth for
            everything downstream.
            """
            form = self.controller.form
            form.name = self.name_edit.text().strip()
            form.physics_type = self.physics_combo.currentData()
            # Passed on as typed. Turning "2.1e11" into a number is the builder's job, so
            # a bad entry is reported by name through the same path as every other problem.
            form.values = self._field_values()
            form.material.name = self.material_name.text().strip() or "material"
            form.material.block = self.block_combo.currentText() or None
            form.solve_type = self.solve_combo.currentText()
            form.postprocessors = self.pp_check.isChecked()
            form.bcs = self._bcs_from_table()

        def _bcs_from_table(self) -> List[BCForm]:
            bcs: List[BCForm] = []
            for row in range(self.bc_table.rowCount()):
                cell = {
                    column: self.bc_table.item(row, index).text()
                    for index, column in enumerate(self.BC_COLUMNS)
                }
                bcs.append(
                    BCForm(
                        name=cell["name"],
                        boundary=cell["boundary"],
                        value=float(cell["value"]),
                        variable=cell["variable"],
                        units=cell["units"],
                        type=cell["kind"],
                    )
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
            self._refresh_bc_variables()  # the mesh's dimension decides the displacements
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
            self._refresh_bc_variables()
            self._report(result)

        @guarded
        def _on_export(self) -> None:
            self._sync_form()
            # Kept on the GUI thread: ExportMED is a call on the live SMESH object, and
            # SALOME's GUI objects are not something to drive from a worker thread.
            self.status.setText("exporting the mesh…")
            qt.QApplication.processEvents()
            result = self.controller.export_mesh()
            self._refresh_choices()
            self._lock_name()
            self._report(result)

        def _lock_name(self) -> None:
            """Fix the study name once its folder exists (audit G6)."""
            self.name_edit.setReadOnly(self.controller.has_study_folder())

        @guarded
        def _on_new_study(self) -> None:
            result = self.controller.new_study()
            self._lock_name()
            if result.ok:
                self.paravis_button.setEnabled(False)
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
            described = ", ".join(
                f"{bc.name}: {bc.variable} on {bc.boundary} = {bc.value:g} {bc.units}".rstrip()
                for bc in rows
            )
            return f"{len(rows)} BC{'s' if len(rows) != 1 else ''}: {described}"

        @guarded
        def _on_add_bc(self) -> None:
            boundary = self.bc_boundary.currentText()
            if not boundary:
                self.status.setText("no boundary to bind to — export the mesh first")
                return
            variable = self.bc_variable.currentText()
            if not variable:
                self.status.setText("no variable to act on — choose a physics first")
                return
            try:
                value = float(self.bc_value.text())
            except ValueError:
                self.status.setText(
                    f"the value '{self.bc_value.text()}' is not a number — nothing was added"
                )
                return
            name = self.bc_name.text().strip()
            if name in [bc.name for bc in self._bcs_from_table()]:
                # Caught here, where it can still be fixed by typing, rather than by
                # hit_writer after Run — a [BCs] block is keyed by name.
                self.status.setText(
                    f"a boundary condition named '{name}' is already in the table — "
                    "give this one a different name"
                )
                return
            kind = self.bc_kind.currentData()
            self._sync_form()
            units = self.controller.bc_units(variable, kind)

            row = self.bc_table.rowCount()
            self.bc_table.insertRow(row)
            for column, text in enumerate((name, variable, kind, boundary, repr(value), units)):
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
            self._lock_name()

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
                check_input=self.check_check.isChecked(),
            )
            self._report(result)
            for warning in result.warnings:
                self.log_view.appendPlainText(f"! {warning}")
            self._lock_name()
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
            if tick.get("preparing"):
                return  # the status line still says "preparing…" from Run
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
