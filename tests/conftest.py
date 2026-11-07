"""Shared fixtures.

The package itself is importable via pyproject's ``pythonpath = ["."]`` — see decision D4
for why there is no editable install to rely on.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from moosebridge.core import platform
from moosebridge.core.study import STUDY_FILENAME, Study

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "tests" / "examples"


@pytest.fixture(scope="session")
def examples_dir() -> Path:
    return EXAMPLES


@pytest.fixture
def plate_study() -> Study:
    return Study.load(EXAMPLES / "01_plate_conduction")


@pytest.fixture
def beam_study() -> Study:
    return Study.load(EXAMPLES / "02_cantilever_beam")


@pytest.fixture(scope="session")
def docker_ready() -> bool:
    return platform.docker_available()


@pytest.fixture(autouse=True)
def _require_docker(request, docker_ready):
    """Skip ``@pytest.mark.docker`` tests when no daemon answers."""
    if request.node.get_closest_marker("docker") and not docker_ready:
        pytest.skip("no usable docker client/daemon (see env/VERSIONS.md)")


@pytest.fixture(scope="session")
def studies_root() -> Path:
    """The real studies root, skipping if this host has none.

    Must be the real root rather than ``tmp_path``: it is the only directory bind-mounted
    into the container, and Docker Desktop's daemon cannot see the distro's ``/home``
    (decision D3).
    """
    root = platform.studies_root()
    if not root.is_dir():
        pytest.skip(f"studies root {root} does not exist on this host")
    return root


@pytest.fixture
def staged_study(request, studies_root):
    """Copy an example study into the studies root under a test-only name, then clean up.

    Usage::

        @pytest.mark.parametrize("staged_study", ["01_plate_conduction"], indirect=True)
    """
    example = EXAMPLES / request.param
    target = studies_root / f"_test_{request.param}"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copyfile(example / STUDY_FILENAME, target / STUDY_FILENAME)
    try:
        yield target
    finally:
        shutil.rmtree(target, ignore_errors=True)
