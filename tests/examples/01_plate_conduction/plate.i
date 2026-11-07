# Phase 0 smoke test — framework-only objects, no module/test dependencies.
# Proves: container solves, writes Exodus + CSV to the bind-mounted path,
# and output is owned by the host user.

[Mesh]
  type = GeneratedMesh
  dim = 2
  nx = 10
  ny = 10
[]

[Variables]
  [T]
  []
[]

[Kernels]
  [diff]
    type = Diffusion
    variable = T
  []
[]

[BCs]
  [left]
    type = DirichletBC
    variable = T
    boundary = left
    value = 100
  []
  [right]
    type = DirichletBC
    variable = T
    boundary = right
    value = 0
  []
[]

[Executioner]
  type = Steady
  solve_type = NEWTON
  petsc_options_iname = '-pc_type'
  petsc_options_value = 'lu'
[]

[Postprocessors]
  [T_max]
    type = NodalExtremeValue
    variable = T
    value_type = max
  []
[]

[Outputs]
  exodus = true
  csv = true
[]
