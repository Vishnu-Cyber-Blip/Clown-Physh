"""Steady thermo-mechanical coupling: conduction drives thermal expansion (Phase 4).

One MOOSE input solves temperature and displacement together. The temperature field comes
from the heat-conduction kernel; the mechanics sees it through a thermal-expansion
*eigenstrain*, so a temperature change strains the material without any load being applied
(decision D13: a single input rather than MultiApps).

This plugin is a **composite**. It does not re-implement either physics — it builds a
:class:`~.heat_transfer.HeatTransfer` and a :class:`~.solid_mechanics.SolidMechanics` from
its own settings, merges what they emit, and adds only the three things that couple them.
A fix to either physics therefore reaches the coupled case without being made twice.

The coupling was measured in the pinned container, not recalled, because two of its three
parts fail quietly when left out:

* ``ComputeThermalExpansionEigenstrain`` in ``[Materials]`` — computes the eigenstrain from
  ``temperature``, ``thermal_expansion_coeff`` and ``stress_free_temperature``.
* ``eigenstrain_names`` on the ``QuasiStatic`` action — **without it the material above is
  ignored without a word**: the solve converges and every displacement is zero.
* ``temperature = <variable>`` on the same action — without it MOOSE warns "Missing coupled
  variables {T}" and the Newton solve stops with ``DIVERGED_LINE_SEARCH``, because the
  Jacobian has no temperature-to-displacement block.

``automatic_eigenstrain_names = true`` was tried in place of the explicit list and
diverged in this snapshot even with ``temperature`` set, so the explicit list is used.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..inputgen.hit_writer import merge_mappings
from ..study import Study, material_value
from .base import FormField, PhysicsPlugin
from .heat_transfer import HeatTransfer
from .solid_mechanics import SolidMechanics

#: The name linking the eigenstrain material to the mechanics action. Any name works as
#: long as both sides use the same one.
EIGENSTRAIN_NAME = "thermal_eigenstrain"

#: Settings handed on to each half. Everything else belongs to this plugin alone.
_HEAT_KEYS = ("variable", "initial_condition", "material", "boundaries")
_SOLID_KEYS = ("strain", "generate_output", "action_name", "material")


class ThermoMechanical(PhysicsPlugin):
    """Steady conduction plus quasi-static elasticity, linked by thermal expansion."""

    name = "thermo_mechanical"
    label = "Thermo-mechanical (thermal expansion)"

    @classmethod
    def form(cls) -> List[FormField]:
        """Both halves' forms, then the two inputs the coupling itself needs.

        Built from the halves rather than restated, for the same reason the HIT is: a
        field added to either physics shows up here without being added twice.
        """
        fields: List[FormField] = []
        for entry in HeatTransfer.form() + SolidMechanics.form():
            if entry.key not in [f.key for f in fields]:
                fields.append(entry)
        fields.append(FormField(
            "stress_free_temperature", "Stress-free temperature", "real", 300.0, "K",
            tooltip="The temperature at which the body has no thermal strain. Expansion "
            "is measured from it."))
        fields.append(FormField(
            "thermal_expansion_coefficient", "Thermal expansion coefficient", "real",
            1.2e-05, "1/K", "material"))
        return fields

    def variables_for(self, dim: int) -> List[str]:
        return self.heat.variables_for(dim) + self.solid.variables_for(dim)

    def bc_units(self, variable: str, kind: str) -> str:
        half = self.heat if variable == self.heat.variable else self.solid
        return half.bc_units(variable, kind)

    def default_postprocessors(self, dim: int) -> List[Dict[str, Any]]:
        return self.heat.default_postprocessors(dim) + self.solid.default_postprocessors(dim)

    def __init__(self, settings: Optional[Mapping[str, Any]] = None) -> None:
        super().__init__(settings)
        self.heat = HeatTransfer({k: self.settings[k] for k in _HEAT_KEYS if k in self.settings})
        solid_settings: Dict[str, Any] = {
            k: self.settings[k] for k in _SOLID_KEYS if k in self.settings
        }
        # The two halves of the coupling that live on the mechanics action.
        solid_settings["eigenstrain_names"] = [EIGENSTRAIN_NAME]
        solid_settings["temperature"] = self.heat.variable
        self.solid = SolidMechanics(solid_settings)

    # -- PhysicsPlugin ----------------------------------------------------------------

    def fields(self, study: Any = None) -> List[str]:
        return self.heat.fields(study) + self.solid.fields(study)

    def required_groups(self) -> Sequence[str]:
        return self.heat.required_groups()

    def to_hit(self, study: Study) -> Dict[str, Any]:
        material = study.material(self.settings.get("material"))

        expansion: Dict[str, Any] = {
            "type": "ComputeThermalExpansionEigenstrain",
            "temperature": self.heat.variable,
            "thermal_expansion_coeff": material_value(material, "thermal_expansion_coefficient"),
            "stress_free_temperature": float(self.settings["stress_free_temperature"]),
            "eigenstrain_name": EIGENSTRAIN_NAME,
        }
        if "block" in material:
            expansion["block"] = material["block"]

        tree: Dict[str, Any] = {}
        merge_mappings(tree, self.heat.to_hit(study), "heat_transfer")
        merge_mappings(tree, self.solid.to_hit(study), "solid_mechanics")
        merge_mappings(
            tree,
            {"Materials": {f"{material['name']}_thermal_expansion": expansion}},
            "thermal expansion",
        )
        return tree

    def validate(self, study: Study) -> List[str]:
        # Each half checks its own boundary conditions (they filter by variable), and both
        # check the things they share — the executioner, the material's blocks — so the
        # shared findings arrive twice and are reported once.
        problems: List[str] = []
        for problem in self.heat.validate(study) + self.solid.validate(study):
            if problem not in problems:
                problems.append(problem)

        reference = self.settings.get("stress_free_temperature")
        if reference is None:
            problems.append(
                "thermo_mechanical needs 'stress_free_temperature': the temperature at "
                "which the body has no thermal strain. Expansion is measured from it, so "
                "there is no sensible default."
            )
        elif isinstance(reference, bool) or not isinstance(reference, (int, float)):
            problems.append(
                f"stress_free_temperature must be a number, got {reference!r}"
            )

        # FINITE strain needs nothing extra here: the mechanics half already pairs it with
        # ComputeFiniteStrainElasticStress, and the same eigenstrain material feeds both
        # formulations. Measured in the pinned container on example 03 — it converges in
        # three nonlinear iterations with disp_x_max = 1.2099e-3 (SMALL gives 1.2085e-3).

        try:
            material = study.material(self.settings.get("material"))
            if material_value(material, "thermal_expansion_coefficient") < 0.0:
                problems.append(
                    f"material '{material['name']}' has thermal_expansion_coefficient < 0"
                )
        except Exception as exc:  # StudyError: no such material, or the property is absent
            text = str(exc)
            if text not in problems:
                problems.append(text)

        return problems

    def warnings(self, study: Study) -> List[str]:
        """Advisories from both halves — the one-boundary-condition warning included."""
        return self.heat.warnings(study) + self.solid.warnings(study)
