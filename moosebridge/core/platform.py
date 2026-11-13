"""Paths, executables and host detection (CLAUDE.md section 3).

Section 2.5 wants all path handling in one place. Per decision D3 that job is almost
empty: studies live under a single root which is bind-mounted into the MOOSE container at
the *identical* path, so a path is valid on both sides and there is deliberately **no**
Windows/WSL translation here. If that ever stops being true, it changes here and nowhere
else.

The studies root must also be free of spaces — see docs/container-contract.md section 3.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import Optional

#: The pinned MOOSE image. Always by digest, never ``:latest`` — a moved solver can
#: silently stop matching generated input (env/VERSIONS.md).
MOOSE_IMAGE = (
    "idaholab/moose@sha256:"
    "47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452"
)

#: Where studies live, and the path the container sees (D3).
DEFAULT_STUDIES_ROOT = PurePosixPath("/mnt/d/studies")

#: Override for tests and for hosts laid out differently.
STUDIES_ROOT_ENV = "MOOSEBRIDGE_STUDIES_ROOT"

#: Fallback when the host has no POSIX uid (e.g. core imported on Windows for unit tests).
_FALLBACK_CONTAINER_USER = "1000:1000"


class PlatformError(RuntimeError):
    """The host cannot run a study as configured."""


def studies_root() -> Path:
    """Root directory holding every study, bind-mounted into the container as itself."""
    override = os.environ.get(STUDIES_ROOT_ENV)
    return Path(override) if override else Path(str(DEFAULT_STUDIES_ROOT))


def container_user() -> str:
    """``uid:gid`` for ``docker run --user``, so outputs are not owned by root.

    Required by docs/container-contract.md section 3. On a host without POSIX ids we fall
    back to the WSL user's well-known 1000:1000 rather than failing at import time.
    """
    getuid = getattr(os, "getuid", None)
    getgid = getattr(os, "getgid", None)
    if getuid is None or getgid is None:
        return _FALLBACK_CONTAINER_USER
    return f"{getuid()}:{getgid()}"


def is_wsl() -> bool:
    """True when running inside a WSL distro."""
    if os.name != "posix":
        return False
    if "microsoft" in os.uname().release.lower():
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def docker_executable() -> Optional[str]:
    """Path to the ``docker`` client, or None.

    Inside the WSL ``Ubuntu`` distro this resolves to apt's ``/usr/bin/docker``, which
    talks to Docker Desktop's daemon over ``/var/run/docker.sock``. Both are fine.
    """
    return shutil.which("docker")


def docker_available() -> bool:
    """True when a docker client is present *and* some daemon answers.

    Deliberately says nothing about *which* daemon. See :func:`pinned_image_available`
    for why that distinction turned out to matter.
    """
    exe = docker_executable()
    if exe is None:
        return False
    try:
        completed = subprocess.run(
            [exe, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and bool(completed.stdout.strip())


def pinned_image_available(image: str = MOOSE_IMAGE) -> bool:
    """True when the **pinned** image is already in the answering daemon's local store.

    ``docker_available()`` alone is not enough, and this was learned the hard way on
    2026-11-13. After a reboot Docker Desktop had not started, but the Ubuntu distro's
    apt-installed ``docker.io`` daemon is systemd-enabled, so it started and took
    ``/var/run/docker.sock`` — with a **completely empty image store**. A daemon answered,
    so ``docker_available()`` returned True, and the run proceeded to pull 8 GB from a
    daemon that was never the right one. Nothing errored; it just quietly began a very
    long download.

    That is precisely the failure mode CLAUDE.md section 8 is about: plausible behaviour
    instead of an error. Checking the image is present locally turns it into an immediate,
    actionable message.

    ``image inspect`` is used rather than ``images``, because it matches by digest and so
    cannot be satisfied by a same-named image that has moved (env/VERSIONS.md: always pin
    by digest, never ``:latest``).
    """
    exe = docker_executable()
    if exe is None:
        return False
    try:
        completed = subprocess.run(
            [exe, "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0 and bool(completed.stdout.strip())


def assert_solver_available(image: str = MOOSE_IMAGE) -> None:
    """Raise unless a daemon answers *and* it holds the pinned image.

    Two separate failures with two separate fixes, so they get two separate messages
    rather than one vague one.
    """
    if not docker_available():
        raise PlatformError(
            "no usable docker client. Decision D1 makes the container the primary "
            "runner; check that Docker Desktop is running and WSL integration is on."
        )

    if not pinned_image_available(image):
        raise PlatformError(
            f"a docker daemon is answering, but it does not have the pinned image:\n"
            f"  {image}\n\n"
            f"Solving would start an 8 GB pull rather than using the verified solver.\n"
            f"The usual cause on this host: Docker Desktop is not running, so the "
            f"distro's apt `docker.io` daemon (systemd-enabled) has taken "
            f"/var/run/docker.sock with an empty image store. Start Docker Desktop and "
            f"retry.\n"
            f"Check which daemon answers with: docker version --format "
            f"'{{{{.Server.Version}}}}'  (Desktop reports 28.3.0 here)."
        )


def assert_runnable_study_path(study_dir: Path, root: Optional[Path] = None) -> Path:
    """Check *study_dir* can be mounted and solved, returning it resolved.

    Two conditions, both from docs/container-contract.md section 3:

    1. It must sit under the studies root, because that is the only directory bind-mounted
       into the container. Docker Desktop's daemon runs in its own WSL VM and cannot see
       the distro's ``/home``, so an arbitrary path would fail at mount time.
    2. It must contain no spaces. The MOOSE command reaches the container as a single
       string consumed by ``bash -l -c``, so a space in a path there would split it.
    """
    root = (root or studies_root()).resolve()
    resolved = Path(study_dir).resolve()

    if " " in str(resolved):
        raise PlatformError(
            f"study path contains a space: {resolved}\n"
            "The container command is one string parsed by `bash -l -c`; keep the studies "
            "root space-free (docs/container-contract.md section 3)."
        )

    try:
        resolved.relative_to(root)
    except ValueError:
        raise PlatformError(
            f"study is outside the studies root\n  study: {resolved}\n  root:  {root}\n"
            f"Only the root is bind-mounted into the container. Move the study, or set "
            f"{STUDIES_ROOT_ENV}."
        ) from None

    return resolved
