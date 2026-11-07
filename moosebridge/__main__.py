"""Enables ``python3 -m moosebridge ...``.

The ``moosebridge`` console script declared in pyproject.toml needs an install, and
Ubuntu 24.04's PEP 668 marker blocks ``pip install -e .`` into the system interpreter that
SALOME uses (decision D4). Running as a module needs no install at all.
"""

from .cli import main

raise SystemExit(main())
