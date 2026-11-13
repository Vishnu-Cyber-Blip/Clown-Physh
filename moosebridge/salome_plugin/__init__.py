"""SALOME plugin registration (CLAUDE.md section 3).

Registered through ``salome_pluginsmanager``, which SALOME imports while the session is
still assembling itself. Two consequences shape this file:

1. **Importing this package must be cheap and safe.** No Qt, no SMESH, no ParaVis at
   module scope — a plugin that raises during registration can take the menu with it. The
   dock is imported inside the callback, so a broken dock is a broken menu entry rather
   than a broken SALOME.
2. **The registration function must exist even when the import fails**, so the user gets a
   message in the GUI rather than silence.

Section 2.1's boundary is enforced the other way round here: this package may import
``salome``/``SMESH``/``SalomePyQt``/``qtsalome``, and ``core`` may not. Two modules in this
package — ``study_builder`` and ``controller`` — nonetheless import none of them, because
they hold the logic that has to be testable without a GUI.
"""

from __future__ import annotations

MENU_ENTRY = "MOOSE Bridge"
TOOLTIP = "Set up, run and post-process a MOOSE study on the active SMESH mesh"


def show_dock(context=None) -> None:
    """Open the dock. The signature is what ``salome_pluginsmanager`` calls with."""
    from .dock import show

    show()


def register() -> bool:
    """Add the plugin's entry to SALOME's Tools > Plugins menu.

    Returns False rather than raising whenever there is no menu to add to. There are
    **two** distinct ways that happens, and only the first is obvious:

    1. **No SALOME at all** — `salome_pluginsmanager` is not importable. The normal case on
       a bare interpreter, where the test suite imports this package to assert the
       SALOME-free modules stayed SALOME-free.
    2. **SALOME, but no GUI** — the module imports fine inside `./salome shell`, and its
       module-level `current_plugins_manager` is `None`, because that singleton is only
       built by the desktop. `AddFunction` then fails with
       `AttributeError: 'NoneType' object has no attribute 'AddFunction'`.

    The second was found by running this inside `salome shell` (measured, not predicted) —
    before the fix it raised, which would have taken the Plugins menu down with it in any
    session where the import order differed. Catching only `ImportError` is not enough.
    """
    try:
        import salome_pluginsmanager
    except ImportError:
        return False

    try:
        salome_pluginsmanager.AddFunction(MENU_ENTRY, TOOLTIP, show_dock)
    except AttributeError:
        # Importable but uninitialised: a non-GUI session. Nothing to register into.
        return False
    return True
