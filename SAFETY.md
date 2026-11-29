# Safety notes

Clown Physh is engineering software. Please read these four points before relying on it.

### 1. Simulation results are not certification
Clown Physh passes MOOSE's results through as they are. It checks that the **plumbing** is
right (the mesh, the group names, the input files), not that the **physics answer** is
right.

A converged run can still be wrong, because of:
- a coarse mesh
- the wrong material data
- a missing load
- a turbulence model used outside its range

So:
- check mesh sensitivity and convergence
- compare with hand calculations or test data where you can
- have a qualified engineer review anything that matters

**Never use a simulation alone to sign off a structure, vehicle, pressure system or anything
else that could hurt someone if it fails.**

### 2. Docker access is root access
Anyone in the `docker` group, or running Docker Desktop, can control the whole machine
through Docker. Give that access only to people who already have administrator rights.

Clown Physh runs one image, `idaholab/moose`, **pinned by digest**. Don't replace it with an
image from a source you don't trust.

### 3. Studies and plugins can carry code
Physics plugins are Python files that Clown Physh loads automatically. A study can also set
arbitrary MOOSE options, including MultiApps that run further inputs.

Treat a study folder or plugin from someone else the way you would treat a script they sent
you: **run only what comes from people you trust**, and read it first.

### 4. Big runs can use a lot of memory and CPU
3-D CFD and large structural models can use many gigabytes of RAM and keep every core busy
for hours. That can make the PC unresponsive or get processes killed. To stay safe:
- set `--ncpus` below your physical core count
- keep a memory limit in `.wslconfig`
- **save your SALOME study before pressing Run**

---

Found a security problem in Clown Physh itself? Please report it privately through
GitHub's *Security → Report a vulnerability* page rather than in a public issue.
