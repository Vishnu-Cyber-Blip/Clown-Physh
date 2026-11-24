# 06 — the test block: one mesh, every simulation

A single SALOME mesh on which every kind of simulation the bridge reaches can be run and
looked at: steady heat, structural, thermo-mechanical, transient heat and fluid flow.

## The mesh

A 1.0 × 0.2 × 0.2 m box of 20 × 4 × 4 hexahedra (525 nodes, 320 elements), built in SALOME
by [`make_mesh.py`](make_mesh.py). **Every face is named**, which is what lets one mesh
serve all five studies:

| Group | Kind | Where | Becomes in MOOSE |
|---|---|---|---|
| `block` | volume | the whole box | element block |
| `left` / `right` | face | x = 0 / x = 1.0 | boundary |
| `bottom` / `top` | face | y = 0 / y = 0.2 | boundary |
| `back` / `front` | face | z = 0 / z = 0.2 | boundary |
| `anchor` | node | the corner at the origin | boundary (nodeset) |

The face names are the ones MOOSE's own built-in mesh uses for a box, so templates and
examples written for that mesh run on this one without renaming anything.

## The five cases

| Case | What happens | Look at | Measured result |
|---|---|---|---|
| `heat` | `left` held at 300 K, `right` at 500 K | `T` | `T_avg = 400` |
| `structural` | clamped at `left`, 1 MPa pulling `right` downward | `disp_y`, `vonmises_stress` | tip drops 0.465 mm |
| `thermal_expansion` | 300 K to 500 K, free to grow | `disp_x`, `T` | lengthens 1.233 mm |
| `transient_heat` | starts at 300 K, `left` raised to 500 K, 20 steps of 1000 s | `T` over time | `T_avg = 392.07` at the end |
| `duct_flow` | inflow of 1 at `left`, outflow at `right`, the other four faces are walls | `vel_x`, `pressure` | centre speeds up to 1.636 |

## Route A — command line (quickest)

In the WSL `Ubuntu` terminal, with Docker Desktop running:

```bash
cd "/mnt/d/Projects/Leap Of Faith/Clown Physh"
bash env/session_check.sh                                  # 6 checks, all should pass

python3 tests/examples/06_test_block/setup_cases.py        # creates the five studies
python3 -m moosebridge mesh /mnt/d/studies/block_heat      # lists the mesh's group names

python3 -m moosebridge run /mnt/d/studies/block_heat
python3 -m moosebridge run /mnt/d/studies/block_structural
python3 -m moosebridge run /mnt/d/studies/block_thermal_expansion
python3 -m moosebridge run /mnt/d/studies/block_transient_heat
python3 -m moosebridge run /mnt/d/studies/block_duct_flow
```

Each run prints its result table and writes into
`/mnt/d/studies/block_<case>/runs/<timestamp>/`:

```
case.i         the input that was solved
case_out.e     the result — this is the file to open in ParaVis
case_out.csv   the numbers in the table
moose.log      the solver's output
```

From Windows the same folder is `D:\studies\block_<case>\runs\<timestamp>\`.

## Route B — from SALOME, with the dock

```bash
cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
./salome
```

1. **Build the mesh.** *File ▸ Load Script…* and choose
   `/mnt/d/Projects/Leap Of Faith/Clown Physh/tests/examples/06_test_block/make_mesh.py`.
   A `block` appears under Geometry and under Mesh in the Object Browser.
2. **Look at the mesh.** Activate the **Mesh** module, right-click `block` under Mesh ▸
   *Show*. Expand it to see the groups; right-click a group ▸ *Show Only* to see which
   face it is.
3. **Open the dock.** *Tools ▸ Plugins ▸ MOOSE Bridge*.
4. **Mesh & Physics tab.** Give the study a name (no spaces). Press *Refresh*, pick
   `block`. Choose a **Physics**. Press **Export mesh to the study**.
5. Then, depending on the physics:

   **Heat conduction**
   - *Materials*: block `block`; leave the steel defaults.
   - *BCs*: variable `T`, boundary `left`, value `300`, **Add**. Then boundary `right`,
     value `500`, **Add**. The table must show two rows.

   **Solid mechanics**
   - *Materials*: block `block`.
   - *BCs*: add three fixed values of `0` on `left`, one each for `disp_x`, `disp_y`,
     `disp_z`. Then variable `disp_y`, kind *Flux / traction*, boundary `right`, value
     `-1e6`, **Add**.

   **Thermo-mechanical**
   - *Materials*: block `block`.
   - *BCs*: `T` = 300 on `left`, `T` = 500 on `right`, `disp_x` = 0 on `left`,
     `disp_y` = 0 on `bottom`, `disp_z` = 0 on `back`.

   **Fluid flow** (no guided form — it goes through the Advanced tab)
   - *Advanced* tab: choose `duct_flow` in the template box, **Load template**. The
     Physics selector on the first tab switches to "None — Advanced tab only".
   - Leave the *BCs* tab empty: the flow block names its own inlet, outlet and walls.

   **Transient heat**
   - *Advanced* tab: load the `transient_heat` template.
   - *BCs*: variable `T` = 500 on `left`, `T` = 300 on `right`.
6. **Run tab.** *Validate*, then *Run*. The log scrolls in the panel; the result table
   appears in the status line when it finishes. On the Advanced tab, *Check input with
   MOOSE* gives MOOSE's verdict in a few seconds without solving.
7. **Open results in ParaVis** on the Run tab.

## Viewing a result in ParaVis

Either press **Open results in ParaVis** in the dock, or open a result by hand. All five
are already solved, so there is a `case_out.e` in each `block_<case>/runs/` folder now.

1. Activate the **ParaVis** module (the toolbar icon with coloured bars, or the module
   list). Do this first: ParaVis's own open command only appears while it is active.
2. **File ▸ Open ParaView File…** — *not* the plain *File ▸ Open…*. That one opens saved
   SALOME studies and asks for an `.hdf` file; it cannot open a result.
   - Browse to `/mnt/d/studies/block_<case>/runs/<timestamp>/case_out.e`. SALOME runs
     inside WSL, so use this Linux path, not `D:\studies\...`.
   - If `case_out.e` is not listed, set *Files of type* to *All Files* (or the Exodus II
     entry).
   - If ParaVis asks which reader to use, choose the Exodus II reader.
   - Press **Apply** in the Properties panel (bottom left).

   Or, from the Python console at the bottom of the window (with ParaVis active):

   ```python
   from pvsimple import *
   r = OpenDataFile("/mnt/d/studies/block_heat/runs/<timestamp>/case_out.e")
   Show(r); Render()
   ```

   The dock's **Open results in ParaVis** button does all of this for the run it just
   finished, including step 3.
3. **Go to the last time step.** In the time controls at the top, press the
   **last frame** button (▶| at the right end). A steady run stores the starting state
   first and the solution second; without this step every plate looks uniform.
4. **Choose what to colour by.** In the toolbar drop-down that reads *Solid Color* (or a
   field name), pick the field:

   | Case | Field | What you should see |
   |---|---|---|
   | `heat` | `T` | blue at `left` (300) to red at `right` (500), an even gradient |
   | `structural` | `disp_y`, or `vonmises_stress` | most deflection at the free end; most stress at the clamp |
   | `thermal_expansion` | `disp_x` | zero at `left`, growing to 1.23 mm at `right` |
   | `transient_heat` | `T` | see step 6 |
   | `duct_flow` | `vel_x`, or `pressure` | slow at the walls, fastest down the middle; pressure falling from inlet to outlet |

   If the colours look flat, press **Rescale to Data Range** (the button with a double
   arrow, next to the colour drop-down).
5. **See the deformation** (`structural`, `thermal_expansion`): *Filters ▸ Alphabetical ▸
   Warp By Vector*, set *Vectors* to `disp_`, set *Scale Factor* to about `100`, **Apply**.
   The beam bends, or the bar lengthens, visibly.
6. **Play the transient** (`transient_heat`): press **first frame**, then **Play**. The
   hot front moves in from `left` over 21 frames.
7. **Look inside the duct** (`duct_flow`): *Filters ▸ Alphabetical ▸ Slice*, normal along
   Z, **Apply**, colour by `vel_x`. The parabola-like profile across the duct shows on the
   cut. For arrows: *Filters ▸ Alphabetical ▸ Cell Data to Point Data*, then *Glyph* with
   orientation `vel_`.

`vel_x`, `vel_y`, `vel_z` and `pressure` are stored per element (finite volume), which is
why they appear with a cell icon rather than a point icon in the drop-down.

## What is in this folder

```
make_mesh.py        builds the geometry, mesh and groups in SALOME
mesh/block.med      the exported mesh, tracked so everything runs without opening SALOME
cases/<name>/       the five study definitions
setup_cases.py      turns the cases into runnable studies under the studies root
```

`tests/integration/test_test_block.py` solves all five in the container and checks the
mesh's group names survive and land on the right faces.
