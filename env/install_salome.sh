#!/usr/bin/env bash
# Unpack a SALOME binary release inside the WSL2 Ubuntu distro and verify it launches.
#
# The archive itself must be downloaded by hand: salome-platform.org gates it behind a
# form that requires accepting the terms of use and passing a reCAPTCHA (see
# env/VERSIONS.md). Download SALOME / 9.16.0 / "Ubuntu 24", then point this script at it.
#
#   Usage:  ./install_salome.sh /mnt/d/downloads/SALOME-9.16.0-*.tar.gz [target_dir]
#
# Default target is ~/salome — deliberately on the distro's ext4 filesystem, NOT under
# /mnt/d. SALOME is tens of thousands of small files and /mnt/d is drvfs: Phase 0 measured
# ~187 KB/s there for many-small-file writes. ext4 inside the distro is physically on D:
# anyway (D:\wsl\Ubuntu\ext4.vhdx), so this costs no space on C:.

set -euo pipefail

ARCHIVE="${1:-}"
TARGET="${2:-$HOME/salome}"

if [[ -z "$ARCHIVE" ]]; then
    echo "error: no archive given" >&2
    sed -n '8,10p' "$0" >&2
    exit 2
fi

if [[ ! -f "$ARCHIVE" ]]; then
    echo "error: archive not found: $ARCHIVE" >&2
    exit 2
fi

echo "== archive =="
ls -lh "$ARCHIVE"
echo

echo "== free space on target filesystem =="
mkdir -p "$TARGET"
df -h "$TARGET" | tail -1
echo

echo "== unpacking to $TARGET (this takes a while: many small files) =="
tar -xzf "$ARCHIVE" -C "$TARGET" --strip-components=0
echo "done"
echo

# The release unpacks into a single versioned directory; find it.
SALOME_DIR="$(find "$TARGET" -maxdepth 1 -type d -name 'SALOME*' | head -1)"
if [[ -z "$SALOME_DIR" ]]; then
    echo "error: could not find an unpacked SALOME* directory under $TARGET" >&2
    exit 1
fi
echo "== unpacked into: $SALOME_DIR =="
ls "$SALOME_DIR" | head -20
echo

# CLAUDE.md section 5 forbids guessing install steps. The release ships its own README with
# the authoritative prerequisite list for the distro; surface it rather than inventing one.
echo "== README (authoritative prerequisites — read before installing packages) =="
find "$SALOME_DIR" -maxdepth 1 -iname 'README*' -exec echo '--- {} ---' \; -exec head -60 {} \;
echo

echo "== next steps =="
cat <<EOF
1. Read the README above and install any prerequisites it names (apt).
2. Launch once to confirm GUI + ParaVis under WSLg:
       cd "$SALOME_DIR" && ./salome
3. Record the version and bundled Python in env/VERSIONS.md:
       cd "$SALOME_DIR" && ./salome shell -- python -c "import sys; print(sys.version)"
4. Install the bridge dependencies into SALOME's own Python:
       ./salome shell -- python -m pip install meshio jinja2
   Do NOT upgrade numpy or PyQt — SALOME ships those (CLAUDE.md section 8).
EOF
