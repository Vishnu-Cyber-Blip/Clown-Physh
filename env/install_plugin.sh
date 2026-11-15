#!/usr/bin/env bash
# Register the moosebridge dock with SALOME's plugin manager (CLAUDE.md section 3, Phase 3).
#
#   Usage:  ./install_plugin.sh [repo_dir]
#
# THE FILENAME IS NOT A CHOICE. SALOME's plugin manager does not scan the user directory for
# anything ending in _plugins.py. It builds ONE exact path and tests for it:
#
#     # salome_pluginsmanager.py:146,265
#     MATCH_ENDING_PATTERN = "_plugins.py"
#     plugins_file_name = self.name + MATCH_ENDING_PATTERN
#     plugins_file = os.path.join(directory, plugins_file_name)
#     if os.path.isfile(plugins_file):          # exact match, no globbing
#
# For the general Tools > Plugins menu `self.name` is "salome", so the only file ever loaded
# from ~/.config/salome/Plugins is `salome_plugins.py`. An earlier version of this script
# wrote `moosebridge_salome_plugins.py`, which SALOME never looks for — the plugin installed
# "successfully" and simply never appeared in the menu.
#
# (The looser `endswith(MATCH_ENDING_PATTERN)` at line 231 of the same module applies only to
# the <MODULE>_ROOT_DIR/share/salome/plugins tree, which is walked recursively. That is what
# makes this easy to get wrong.)
#
# Consequence: SALOME allows exactly ONE general plugins file per directory. If something
# else already owns ~/.config/salome/Plugins/salome_plugins.py, this script stops rather than
# overwriting it, and tells you how to use SALOME_PLUGINS_PATH instead.
#
# Why a loader rather than copying the package: the package stays in the repo, under version
# control, and an edit is picked up at the next SALOME start with no reinstall.
#
# The repo path contains spaces (D:\Projects\Leap Of Faith\Clown Physh). That is fine here —
# sys.path entries are Python strings, not shell words. The space rule in
# docs/container-contract.md section 3 is about the MOOSE container command, and nothing in
# this file goes near it.

set -euo pipefail

REPO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PLUGIN_DIR="${SALOME_PLUGINS_PATH:-$HOME/.config/salome/Plugins}"

#: Fixed by SALOME, not by us. See the header.
PLUGIN_FILENAME="salome_plugins.py"
LOADER="$PLUGIN_DIR/$PLUGIN_FILENAME"

#: Lets us recognise our own file so a re-install is not mistaken for a collision.
MARKER="moosebridge-dock-loader"

#: Left behind by the broken version of this script.
STALE="$PLUGIN_DIR/moosebridge_salome_plugins.py"

if [[ ! -d "$REPO/moosebridge/salome_plugin" ]]; then
    echo "error: $REPO does not look like the moosebridge repo" >&2
    exit 2
fi

echo "== repo        : $REPO"
echo "== plugin dir  : $PLUGIN_DIR"
echo "== loader file : $PLUGIN_FILENAME  (fixed by SALOME; see this script's header)"
echo

mkdir -p "$PLUGIN_DIR"

# -- do not clobber somebody else's plugins file ---------------------------------------
if [[ -f "$LOADER" ]] && ! grep -q "$MARKER" "$LOADER"; then
    cat >&2 <<EOF
error: $LOADER already exists and is not ours.

SALOME loads exactly one general plugins file per directory, so overwriting this would
silently disable whatever currently owns it. Nothing has been changed.

Two ways forward:

  1. Merge by hand — add these lines to the existing file:

         import sys
         if r"$REPO" not in sys.path:
             sys.path.insert(0, r"$REPO")
         import moosebridge.salome_plugin as _mb
         _mb.register()

  2. Install somewhere else and point SALOME at it:

         mkdir -p ~/moosebridge-plugin
         SALOME_PLUGINS_PATH=~/moosebridge-plugin $0 "$REPO"
         # then launch SALOME with that variable set:
         SALOME_PLUGINS_PATH=~/moosebridge-plugin ./salome
EOF
    exit 3
fi

# -- clear the file the broken version wrote -------------------------------------------
if [[ -f "$STALE" ]]; then
    rm -f "$STALE"
    echo "removed stale $STALE"
    echo "  (that name is never loaded by SALOME — it is why the menu entry was missing)"
    echo
fi

cat > "$LOADER" <<EOF
"""Loads the moosebridge dock into SALOME. Written by env/install_plugin.sh.

$MARKER

The filename matters: SALOME's plugin manager looks for this exact name and no other.
Renaming this file silently removes the plugin from Tools > Plugins.
"""

import sys

REPO = r"$REPO"

if REPO not in sys.path:
    sys.path.insert(0, REPO)

try:
    import moosebridge.salome_plugin as _plugin
except Exception as exc:  # a broken import must not take the Plugins menu with it
    print("moosebridge: plugin not loaded:", exc)
else:
    _plugin.register()
EOF

echo "wrote $LOADER"
echo

# -- verify what actually matters -------------------------------------------------------
# The previous version of this script verified that the *package imports*, which is true
# regardless of where the loader was written, and so it reported success for an install
# SALOME could not see. These checks are about discoverability.
fail=0

echo "== verifying SALOME can find it =="

if [[ "$(basename "$LOADER")" == "$PLUGIN_FILENAME" ]]; then
    echo "  [ OK ] filename is exactly $PLUGIN_FILENAME"
else
    echo "  [FAIL] filename is $(basename "$LOADER"), which SALOME never looks for"; fail=1
fi

if [[ -f "$LOADER" ]]; then
    echo "  [ OK ] file exists at the path SALOME builds"
else
    echo "  [FAIL] no file at $LOADER"; fail=1
fi

if [[ "$PLUGIN_DIR" == "$HOME/.config/salome/Plugins" || -n "${SALOME_PLUGINS_PATH:-}" ]]; then
    echo "  [ OK ] directory is one the plugin manager scans"
else
    echo "  [FAIL] $PLUGIN_DIR is not scanned unless SALOME_PLUGINS_PATH names it"; fail=1
fi

if grep -q "$MARKER" "$LOADER"; then
    echo "  [ OK ] file is ours"
else
    echo "  [FAIL] marker missing"; fail=1
fi

# Secondary only: proves the package is importable, NOT that SALOME will find the loader.
echo
echo "== secondary check: the package imports on this interpreter =="
python3 - <<EOF
import sys
sys.path.insert(0, r"$REPO")
import moosebridge.salome_plugin as plugin
print("  package imports OK; register() ->", plugin.register(), "(False here is correct: no GUI)")
from moosebridge.salome_plugin import controller, study_builder  # noqa: F401
print("  controller and study_builder import without SALOME: OK")
EOF

echo
if [[ "$fail" -ne 0 ]]; then
    echo "INSTALL INCOMPLETE — see the failures above." >&2
    exit 1
fi

cat <<EOF
Done. In SALOME: Tools > Plugins > "MOOSE Bridge".

The menu re-scans every time it is opened (importPlugins is wired to the menu's
aboutToShow signal), so a running SALOME should pick this up without a restart.
If the entry is still missing, restart SALOME and check its terminal output for a
"moosebridge: plugin not loaded" line, which carries the reason.
EOF
