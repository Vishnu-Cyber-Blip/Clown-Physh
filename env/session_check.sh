#!/usr/bin/env bash
# Is this machine ready to run the bridge? Run it after every reboot.
#
#   bash env/session_check.sh
#
# Exists because two of these checks have failed in practice after a reboot, and both fail
# in ways that do not look like failures:
#
#   * Docker Desktop does not auto-start, and the distro's apt `docker.io` daemon is
#     systemd-enabled, so it takes /var/run/docker.sock with an EMPTY image store. A
#     daemon answers, so everything looks fine, and a solve starts an 8 GB pull instead.
#     The two are told apart by server version: Desktop 28.3.0, apt 29.1.3.
#   * /tmp is cleared, which matters only for scratch scripts, but the plugin loader lives
#     in ~/.config and does survive.
#
# See docs/quick-facts.md ("Two docker daemons compete for the socket after a reboot").

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIN="sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452"
SALOME_HOME="${SALOME_HOME:-$HOME/salome/SALOME-9.16.0-native-UB24.04-SRC}"
STUDIES_ROOT="${MOOSEBRIDGE_STUDIES_ROOT:-/mnt/d/studies}"

#: Docker Desktop's daemon. Anything else means the wrong daemon owns the socket.
WANTED_DOCKER_SERVER="28.3.0"

ok=0
bad=0
pass() { printf '  [ OK ] %s\n' "$1"; ok=$((ok + 1)); }
fail() { printf '  [FAIL] %s\n' "$1"; bad=$((bad + 1)); }
hint() { printf '         -> %s\n' "$1"; }

echo "=== 1. bridge dependencies on SALOME's interpreter ==="
if (cd "$REPO" && python3 -c "import meshio, netCDF4, h5py, numpy, jsonschema, jinja2") 2>/dev/null; then
    pass "meshio / netCDF4 / h5py / numpy / jsonschema / jinja2 import"
else
    fail "a bridge dependency does not import"
    hint "these come from apt, not pip (decision D4). Check python3-meshio, python3-netcdf4."
fi

echo
echo "=== 2. which docker daemon owns the socket ==="
server="$(docker version --format '{{.Server.Version}}' 2>/dev/null)"
if [ -z "$server" ]; then
    fail "no docker daemon is answering"
    hint "start Docker Desktop"
elif [ "$server" = "$WANTED_DOCKER_SERVER" ]; then
    pass "Docker Desktop's daemon ($server)"
else
    fail "daemon is $server, not Docker Desktop's $WANTED_DOCKER_SERVER"
    hint "this is almost certainly apt's dockerd, which has an empty image store"
    hint "start Docker Desktop, then re-run this check"
fi

echo
echo "=== 3. the pinned MOOSE image, by digest ==="
if docker image inspect "idaholab/moose@$PIN" --format '{{.Id}}' >/dev/null 2>&1; then
    pass "pinned image present (a solve will not start a download)"
else
    fail "the pinned image is NOT in the answering daemon's store"
    hint "solving now would pull 8 GB; fix check 2 first"
fi

echo
echo "=== 4. studies root ==="
if [ -d "$STUDIES_ROOT" ]; then
    pass "$STUDIES_ROOT exists"
else
    fail "$STUDIES_ROOT is missing"
    hint "mkdir -p $STUDIES_ROOT  (must be under /mnt/d — decision D3)"
fi

echo
echo "=== 5. SALOME ==="
if [ -x "$SALOME_HOME/salome" ]; then
    pass "launcher present at $SALOME_HOME"
else
    fail "no SALOME launcher at $SALOME_HOME"
    hint "set SALOME_HOME, or see env/install_salome.sh"
fi

echo
echo "=== 6. the dock plugin ==="
# The filename is fixed by SALOME: the user-directory lookup is an exact
# os.path.isfile(dir + "/salome_plugins.py"). Any other name is silently never loaded,
# which is exactly how this was broken once already. Check the name AND the contents, so a
# foreign file occupying that single slot is reported rather than counted as success.
PLUGIN_FILE="$HOME/.config/salome/Plugins/salome_plugins.py"
if [ ! -f "$PLUGIN_FILE" ]; then
    fail "no $PLUGIN_FILE"
    hint "bash env/install_plugin.sh"
elif grep -q "moosebridge-dock-loader" "$PLUGIN_FILE"; then
    pass "plugin loader registered as salome_plugins.py"
else
    fail "$PLUGIN_FILE exists but is not the moosebridge loader"
    hint "something else owns SALOME's single general-plugins slot"
    hint "see env/install_plugin.sh for how to merge or use SALOME_PLUGINS_PATH"
fi

if [ -f "$HOME/.config/salome/Plugins/moosebridge_salome_plugins.py" ]; then
    fail "a stale moosebridge_salome_plugins.py is present"
    hint "SALOME never loads that name; re-run bash env/install_plugin.sh to clear it"
fi

echo
echo "======================================================"
printf '  %d passed, %d failed\n' "$ok" "$bad"
if [ "$bad" -eq 0 ]; then
    echo
    echo "  Ready. Next:"
    echo "    python3 -m moosebridge run tests/examples/05_plate_from_dock   # headless"
    echo "    cd $SALOME_HOME && ./salome                                    # the GUI"
fi
echo "======================================================"

exit $([ "$bad" -eq 0 ] && echo 0 || echo 1)
