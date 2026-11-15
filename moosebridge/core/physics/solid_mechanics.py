"""Quasi-static small-strain linear elasticity.

The action path and objects here were confirmed against the pinned solver:
``Physics/SolidMechanics/QuasiStatic`` (the modern path; ``Modules/TensorMechanics/Master``
still exists as the legacy alias), ``ComputeIsotropicElasticityTensor`` and
``ComputeLinearElasticStress``.

One trap worth knowing, because it costs a confusing error otherwise:
``displacements`` is required by **both** the common ``CommonSolidMechanicsAction`` and
each ``QuasiStaticSolidMechanicsPhysics`` subblock. Supplying it on only one of the two
fails. Emitting it in ``[GlobalParams]`` satisfies both at once, and is also what feeds
any other object that needs the displacement list.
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

#: Displacement variable names by dimension.
_DISPLACEMENTS = ("disp_x", "disp_y", "disp_z")

#: Stress material per strain formulation. The two must agree or MOOSE refuses the input.
STRESS_MATERIAL = {
    "SMALL": "ComputeLinearElasticStress",
    "FINITE": "ComputeFiniteStrainElasticStress",
}


class SolidMechanics(PhysicsPlugin):
    """Static stress analysis via the QuasiStatic solid mechanics action."""

    name = "solid_mechanics"
    label = "Solid mechanics (static)"

    DEFAULT_STRAIN = "SMALL"
    DEFAULT_OUTPUT = ("vonmises_stress",)

    @classmethod
    def form(cls) -> List[FormField]:
        return [
            FormField("strain", "Strain formulation", "choice", cls.DEFAULT_STRAIN,
                      choices=tuple(STRESS_MATERIAL),
                      tooltip="SMALL for small deformations; FINITE when rotations or "
                      "strains are large."),
            FormField("youngs_modulus", "Young's modulus", "real", 2.1e11, "Pa", "material"),
            FormField("poissons_ratio", "Poisson's ratio", "real", 0.3, "-", "material"),
        ]

    def variables_for(self, dim: int) -> List[str]:
        return self.displacements(dim)

    def bc_units(self, variable: str, kind: str) -> str:
        return "m" if kind == "dirichlet" else "Pa"

    def default_postprocessors(self, dim: int) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        for disp in self.displacements(dim):
            for value_type in ("max", "min"):
                found.append({"name": f"{disp}_{value_type}", "type": "NodalExtremeValue",
                              "variable": disp, "value_type": value_type})
        outputs = self.settings.get("generate_output", self.DEFAULT_OUTPUT)
        if "vonmises_stress" in outputs:
            found.append({"name": "vonmises_max", "type": "ElementExtremeValue",
                          "variable": "vonmises_stress", "value_type": "max"})
        return found

    def displacements(self, dim: int) -> List[str]:
        return list(_DISPLACEMENTS[:dim])

    def fields(self, study: Any = None) -> List[str]:
        """Solution variables: one displacement per spatial dimension of the study.

        Without a study there is no dimension to go on, so it falls back to the physics
        entry's own ``dim`` and then to 3D. It used to do only that, which gave a 2D study
        a ``disp_z`` it does not have (audit R8).
        """
        if study is not None:
            return self.displacements(study.dim)
        return self.displacements(int(self.settings.get("dim", 3)))

    def required_groups(self) -> Sequence[str]:
        """Boundaries this physics needs by name, when the study names them.

        As with heat transfer, Phase 1 studies normally leave this empty and rely on
        :meth:`validate`; named groups become meaningful in Phase 2 (decision D5).
        """
        return tuple(self.settings.get("boundaries", ()))

    def to_hit(self, study: Study) -> Dict[str, Any]:
        material = study.material(self.settings.get("material"))
        disps = self.displacements(study.dim)
        action = str(self.settings.get("action_name", "all"))

        action_params: Dict[str, Any] = {
            "strain": str(self.settings.get("strain", self.DEFAULT_STRAIN)),
            "add_variables": True,
            "generate_output": list(
                self.settings.get("generate_output", self.DEFAULT_OUTPUT)
            ),
        }
        if "block" in material:
            action_params["block"] = material["block"]

        # Coupling hooks, used by thermo_mechanical. Both are needed together, and each
        # fails in its own quiet way when missing (measured in the pinned container):
        #   * no `eigenstrain_names`  -> the eigenstrain material is silently ignored and
        #     the solve converges to zero displacement;
        #   * no `temperature`        -> the Jacobian lacks the temperature coupling, MOOSE
        #     warns "Missing coupled variables {T}" and the solve diverges in line search.
        eigenstrains = list(self.settings.get("eigenstrain_names", ()))
        if eigenstrains:
            action_params["eigenstrain_names"] = eigenstrains
        if self.settings.get("temperature"):
            action_params["temperature"] = str(self.settings["temperature"])

        elasticity: Dict[str, Any] = {
            "type": "ComputeIsotropicElasticityTensor",
            "youngs_modulus": material_value(material, "youngs_modulus"),
            "poissons_ratio": material_value(material, "poissons_ratio"),
        }
        # The stress material has to match the strain formulation. Pairing FINITE strain
        # with ComputeLinearElasticStress passes validation and round-trips, then stops in
        # the solver: "This linear elastic stress calculation only works for small
        # strains; use ComputeFiniteStrainElasticStress" (measured, audit R3).
        strain = str(self.settings.get("strain", self.DEFAULT_STRAIN))
        stress: Dict[str, Any] = {"type": STRESS_MATERIAL.get(strain, STRESS_MATERIAL["SMALL"])}
        if "block" in material:
            elasticity["block"] = material["block"]
            stress["block"] = material["block"]

        return {
            # Satisfies the common action and the subblock in one place — see module docs.
            "GlobalParams": {"displacements": disps},
            "Physics": {"SolidMechanics": {"QuasiStatic": {action: action_params}}},
            "Materials": {
                f"{material['name']}_elasticity": elasticity,
                f"{material['name']}_stress": stress,
            },
        }

    def validate(self, study: Study) -> List[str]:
        problems: List[str] = []
        disps = self.displacements(study.dim)

        executioner = str(study.executioner.get("type", ""))
        if executioner != "Steady":
            problems.append(
                f"executioner type is '{executioner}', but {self.name} supports only "
                "'Steady' in Phase 1. Dynamics needs the "
                "Physics/SolidMechanics/Dynamic action and inertia terms, which are not "
                "implemented here."
            )

        strain = str(self.settings.get("strain", self.DEFAULT_STRAIN))
        if strain not in STRESS_MATERIAL:
            problems.append(
                f"strain is '{strain}'; the QuasiStatic action accepts only SMALL or FINITE"
            )

        try:
            material = study.material(self.settings.get("material"))
        except Exception as exc:  # StudyError, surfaced as a validation problem
            problems.append(str(exc))
        else:
            try:
                if material_value(material, "youngs_modulus") <= 0.0:
                    problems.append(
                        f"material '{material['name']}' has youngs_modulus <= 0"
                    )
            except Exception as exc:
                problems.append(str(exc))
            try:
                nu = material_value(material, "poissons_ratio")
                if not -1.0 < nu < 0.5:
                    problems.append(
                        f"material '{material['name']}' has poissons_ratio {nu}, outside "
                        "the physically admissible range (-1, 0.5)"
                    )
            except Exception as exc:
                problems.append(str(exc))

        own_bcs = [bc for bc in study.bcs if bc.get("variable") in disps]
        constrained = {
            bc["variable"] for bc in own_bcs if bc.get("type") == "dirichlet"
        }
        missing = [d for d in disps if d not in constrained]
        if missing:
            problems.append(
                "no Dirichlet constraint on " + ", ".join(missing) + "; the body is free "
                "to translate and the stiffness matrix is singular"
            )

        problems.extend(check_boundaries(study, own_bcs))
        problems.extend(check_required_groups(study, self.required_groups()))
        problems.extend(check_material_blocks(study))
        return problems
