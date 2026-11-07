"""moosebridge — SALOME to MOOSE multiphysics workflow bridge.

``moosebridge.core`` imports and runs without SALOME (CLAUDE.md section 2.1); only
``moosebridge.salome_plugin`` may touch salome/GEOM/SMESH.
"""

#: Stamped into every generated .i header (section 7). Keep in step with pyproject.toml.
__version__ = "0.1.0"

__all__ = ["__version__"]
