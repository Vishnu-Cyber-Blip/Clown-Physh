#!/usr/bin/env bash
# Register the moosebridge dock with SALOME's plugin manager (CLAUDE.md section 3, Phase 3).
#
#   Usage:  ./install_plugin.sh [repo_dir]
#
# SALOME discovers plugins by importing every salome_plugins.py it finds on
# SALOME_PLUGINS_PATH plus a few well-known directories. This script writes one small
# loader into the user-level directory; the loader puts the repo on sys.path and calls
# moosebridge.salome_plugin.register().
#
# Why a loader rather than copying the package: the package stays in the repo, under
# version control, and an edit is picked up by the next SALOME start with no reinstall.
#
# The repo path contains spaces (D:\Projects\Leap Of Faith\Clown Physh). That is fine here —
# sys.path entries are Python strings, not shell words. The space rule in
# docs/container-contract.md section 3 is about the MOOSE container command, which is a
# single string parsed by `bash -l -c`, and nothing in this file goes near it.

set -euo pipefail

REPO="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PLUGIN_DIR="${SALOME_PLUGINS_PATH:-$HOME/.config/salome/Plugins}"
LOADER="$PLUGIN_DIR/moosebridge_salome_plugins.py"

if [[ ! -d "$REPO/moosebridge/salome_plugin" ]]; then
    echo "error: $REPO does not look like the moosebridge repo" >&2
    exit 2
fi

echo "== repo        : $REPO"
echo "== plugin dir  : $PLUGIN_DIR"

mkdir -p "$PLUGIN_DIR"

cat > "$LOADER" <<EOF
"""Loads the moosebridge dock into SALOME. Written by env/install_plugin.sh."""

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

echo
echo "wrote $LOADER"
echo
echo "== verifying the loader imports on this interpreter =="
# Checks the path and the package, not SALOME itself: salome_pluginsmanager is absent
# here, and register() returns False for that rather than raising (see __init__.py).
python3 - <<EOF
import sys
sys.path.insert(0, r"$REPO")
import moosebridge.salome_plugin as plugin
print("  package imports OK; register() ->", plugin.register())
from moosebridge.salome_plugin import controller, study_builder  # noqa: F401
print("  controller and study_builder import without SALOME: OK")
EOF

echo
echo "Done. Start SALOME and look under Tools > Plugins > 'MOOSE Bridge'."
echo "If it is absent, run SALOME from a terminal and check its output for the"
echo "'moosebridge: plugin not loaded' line, which carries the reason."
