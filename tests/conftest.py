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
FIXTURES = REPO_ROOT / "tests" / "fixtures"


@pytest.fixture(scope="session")
def examples_dir() -> Path:
    return EXAMPLES


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """MED files exported by real SMESH — see tests/fixtures/make_med_fixtures.py."""
    return FIXTURES


@pytest.fixture
def smesh_study_dir(tmp_path) -> Path:
    """A writable copy of the Phase 2 example, mesh deliberately *unconverted*.

    A copy rather than the repo folder itself because converting writes `mesh/plate.e` and
    its sidecar next to the MED, and tests must not leave artefacts in the repo.

    The generated files are then removed from the copy, so this fixture means the same
    thing whether or not someone has run `moosebridge mesh` in the repo. They are
    gitignored, so a clean clone would not have them — a test must not pass or fail on
    that difference.
    """
    target = tmp_path / "04_plate_from_smesh"
    shutil.copytree(EXAMPLES / "04_plate_from_smesh", target)
    for generated in list(target.glob("mesh/*.e")) + list(target.glob("mesh/*.groups.json")):
        generated.unlink()
    return target


@pytest.fixture
def smesh_study(smesh_study_dir) -> Study:
    """The same study with its mesh already converted, so group names are known."""
    from moosebridge.core.mesh.convert import ensure_exodus

    study = Study.load(smesh_study_dir)
    ensure_exodus(study.mesh_file(), study.mesh_exodus())
    return Study.load(smesh_study_dir)


@pytest.fixture
def plate_study() -> Study:
    return Study.load(EXAMPLES / "01_plate_conduction")


@pytest.fixture
def beam_study() -> Study:
    return Study.load(EXAMPLES / "02_cantilever_beam")


@pytest.fixture(scope="session")
def docker_ready() -> bool:
    """A daemon answers *and* it holds the pinned image.

    Both halves matter. On 2026-11-13 a daemon answered that had an empty image store
    (apt's `docker.io` had taken the socket because Docker Desktop was not running), and
    the docker-marked tests began pulling 8 GB rather than skipping. Checking the image
    makes that a skip, which is what "this host cannot run these tests" should look like.
    """
    return platform.docker_available() and platform.pinned_image_available()


@pytest.fixture(autouse=True)
def _require_docker(request, docker_ready):
    """Skip ``@pytest.mark.docker`` tests when the pinned solver is not available."""
    if request.node.get_closest_marker("docker") and not docker_ready:
        pytest.skip(
            "no docker daemon holding the pinned MOOSE image (see env/VERSIONS.md). "
            "If a daemon is running, check it is Docker Desktop's and not apt's."
        )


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

    # A file-mesh study is nothing without its mesh, and the studies root is the only
    # directory the container can see — the same reason cli.stage() copies it (Phase 2).
    # The MED only: the .e is regenerated inside the staged folder, so a stale one cannot
    # be the thing under test.
    source_mesh = example / "mesh"
    if source_mesh.is_dir():
        (target / "mesh").mkdir()
        for med in sorted(source_mesh.glob("*.med")):
            shutil.copyfile(med, target / "mesh" / med.name)

    try:
        yield target
    finally:
        shutil.rmtree(target, ignore_errors=True)
