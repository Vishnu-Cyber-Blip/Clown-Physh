"""Steady heat conduction.

Objects used here were confirmed registered in the pinned solver and confirmed to solve
(``HeatConduction`` kernel, ``HeatConductionMaterial``), rather than recalled. Note the
registered *syntax* name is ``HeatConduction`` even though the C++ class is
``HeatConductionKernel`` — the syntax name is what goes in the input file.

Phase 1 is steady only. ``[Executioner]`` is passed through from study.json verbatim, so
this plugin refuses a transient executioner rather than silently emitting a kernel set
with no time derivative.
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from ..study import Study, material_value
from .base import (
    FormField,
    PhysicsPlugin,
    check_boundaries,
    check_material_blocks,
    check_required_groups,
)


class HeatTransfer(PhysicsPlugin):
    """Steady conduction of a single temperature variable."""

    name = "heat_transfer"
    label = "Heat conduction (steady)"

    #: Defaults, overridable per study via the physics entry.
    DEFAULT_VARIABLE = "T"

    @classmethod
    def form(cls) -> List[FormField]:
        return [
            FormField("variable", "Temperature variable", "text", cls.DEFAULT_VARIABLE),
            FormField(
                "initial_condition", "Starting guess (not a BC)", "real", 300.0, "K",
                tooltip="Only where the solver starts from. A steady solve does not depend "
                "on it — every temperature that should hold in the result is a row on the "
                "BCs tab.",
            ),
            FormField("thermal_conductivity", "Thermal conductivity", "real", 45.0,
                      "W/(m*K)", "material"),
            FormField("specific_heat", "Specific heat", "real", 460.0, "J/(kg*K)", "material"),
            FormField("density", "Density", "real", 7850.0, "kg/m^3", "material"),
        ]

    def variables_for(self, dim: int) -> List[str]:
        return [self.variable]

    def bc_units(self, variable: str, kind: str) -> str:
        return "K" if kind == "dirichlet" else "W/m^2"

    def default_postprocessors(self, dim: int) -> List[Dict[str, Any]]:
        var = self.variable
        return [
            {"name": f"{var}_max", "type": "NodalExtremeValue", "variable": var,
             "value_type": "max"},
            {"name": f"{var}_min", "type": "NodalExtremeValue", "variable": var,
             "value_type": "min"},
        ]

    @property
    def variable(self) -> str:
        return str(self.settings.get("variable", self.DEFAULT_VARIABLE))

    def fields(self, study: Any = None) -> List[str]:
        return [self.variable]

    def required_groups(self) -> Sequence[str]:
        """Boundaries this physics needs by name.

        Taken from the study's ``physics`` entry when it names them. Phase 1 meshes are
        ``GeneratedMesh``, whose boundary names are fixed, so most studies leave this
        empty and rely on :meth:`validate`; declaring real named groups becomes
        meaningful in Phase 2 (decision D5).
        """
        declared = self.settings.get("boundaries", ())
        return tuple(declared)

    def to_hit(self, study: Study) -> Dict[str, Any]:
        var = self.variable
        material = study.material(self.settings.get("material"))

        variable_params: Dict[str, Any] = {}
        if "initial_condition" in self.settings:
            variable_params["initial_condition"] = self.settings["initial_condition"]

        material_params: Dict[str, Any] = {
            "type": "HeatConductionMaterial",
            "thermal_conductivity": material_value(material, "thermal_conductivity"),
            "specific_heat": material_value(material, "specific_heat"),
        }
        if "block" in material:
            material_params["block"] = material["block"]

        return {
            "Variables": {var: variable_params},
            "Kernels": {"heat_conduction": {"type": "HeatConduction", "variable": var}},
            "Materials": {material["name"]: material_params},
        }

    def validate(self, study: Study) -> List[str]:
        problems: List[str] = []
        var = self.variable

        executioner = str(study.executioner.get("type", ""))
        if executioner != "Steady":
            problems.append(
                f"executioner type is '{executioner}', but {self.name} supports only "
                "'Steady' in Phase 1. A transient conduction kernel set "
                "(HeatConductionTimeDerivative + density) is not implemented here, and "
                "emitting steady kernels under a Transient executioner would solve the "
                "wrong problem."
            )

        try:
            material = study.material(self.settings.get("material"))
        except Exception as exc:  # StudyError, surfaced as a validation problem
            problems.append(str(exc))
        else:
            for prop in ("thermal_conductivity", "specific_heat"):
                try:
                    if material_value(material, prop) <= 0.0:
                        problems.append(f"material '{material['name']}' has {prop} <= 0")
                except Exception as exc:
                    problems.append(str(exc))

        own_bcs = [bc for bc in study.bcs if bc.get("variable") == var]
        if not own_bcs:
            problems.append(
                f"no boundary condition acts on '{var}'; the problem would be singular"
            )
        if not any(bc.get("type") == "dirichlet" for bc in own_bcs):
            problems.append(
                f"'{var}' has no Dirichlet boundary condition; steady conduction with "
                "only flux conditions has no unique solution"
            )

        problems.extend(check_boundaries(study, own_bcs))
        problems.extend(check_required_groups(study, self.required_groups()))
        problems.extend(check_material_blocks(study))
        return problems

    def warnings(self, study: Study) -> List[str]:
        """Advisories about studies that are solvable but probably not what was meant.

        One case so far, and it is worth the machinery on its own.

        **A single Dirichlet boundary with no other condition gives a uniform field.**
        Steady conduction needs the temperature pinned somewhere, and with exactly one
        boundary held and no flux anywhere, the only solution is that value everywhere.
        It is well posed, it converges in one iteration, and `T_max == T_min`. Someone who
        meant to set up a gradient and forgot the second boundary gets a correct, useless
        answer with nothing anywhere saying so — which is what happened on the first GUI
        run (2026-11-15).

        This cannot be an error: a single-boundary study is legitimate.
        """
        advisories: List[str] = []
        var = self.variable
        own_bcs = [bc for bc in study.bcs if bc.get("variable") == var]
        dirichlet = [bc for bc in own_bcs if bc.get("type") == "dirichlet"]

        if len(own_bcs) == 1 and len(dirichlet) == 1:
            only = dirichlet[0]
            advisories.append(
                f"'{var}' has only one boundary condition — '{only.get('name')}' holding "
                f"{only.get('boundary')} at {only.get('value')}. Steady conduction with a "
                f"single Dirichlet boundary and no flux has one solution: {only.get('value')} "
                f"everywhere, so T_max will equal T_min. Add a second boundary condition if "
                f"you meant to produce a gradient."
            )

        return advisories
