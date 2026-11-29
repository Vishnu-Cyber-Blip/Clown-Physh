# Installing MOOSE and SALOME for Clown Physh

This guide sets up everything Clown Physh needs, in four parts:
1. a Linux environment
2. Docker, with the pinned MOOSE image
3. SALOME 9.16
4. the bridge's Python packages

Every command here was run on the reference machine; the exact versions are recorded in
[env/VERSIONS.md](../env/VERSIONS.md).

When you're done, continue with the **[user manual](MANUAL.md)**.

| You need | Minimum | Recommended |
|---|---|---|
| OS | Ubuntu 24.04, native or under WSL2 on Windows 10/11 | Windows 11 + WSL2, or native Ubuntu 24.04 |
| RAM | 8 GB | 16 GB (CFD and large 3-D meshes) |
| Disk | ~25 GB free (SALOME 7 GB, MOOSE image 8 GB, studies) | 50 GB, on a fast drive |
| CPU | 4 cores | 8+ cores for MPI runs |

> **Why Linux?** MOOSE runs only on Linux in practice. On Windows everything lives inside
> WSL2: SALOME's window appears on your Windows desktop through WSLg, and MOOSE runs in
> Docker.

---

## 1. Linux environment

### Native Ubuntu 24.04
Skip to [section 2](#2-docker-and-the-moose-image).

### Windows: WSL2 + Ubuntu 24.04
In an **administrator** PowerShell:

```powershell
wsl --install -d Ubuntu-24.04
```

Reboot when asked, open *Ubuntu* from the Start menu, and create your Linux user.

**Give WSL enough memory.** Create `C:\Users\<you>\.wslconfig`:

```ini
[wsl2]
memory=10GB         # about 2/3 of your RAM
swap=8GB
swapFile=D:\\wsl\\swap.vhdx   # optional: keep swap off C:
```

Then run `wsl --shutdown` and reopen Ubuntu.

**Check the graphics bridge (WSLg)**, which SALOME's window needs:

```bash
echo $DISPLAY $WAYLAND_DISPLAY     # expect  :0 wayland-0
```

> **Short on space on C:?** You can move the distro to another drive with
> `wsl --export` / `wsl --import`. Do this before installing SALOME.

---

## 2. Docker and the MOOSE image

Clown Physh runs MOOSE inside the official `idaholab/moose` container, so there is no
multi-hour compile.

### Install Docker
- **Windows:** install [Docker Desktop](https://www.docker.com/products/docker-desktop/).
  Then go to *Settings → Resources → WSL integration* and enable your Ubuntu distro.
- **Native Ubuntu:** install Docker Engine from
  [docs.docker.com](https://docs.docker.com/engine/install/ubuntu/), then
  `sudo usermod -aG docker $USER` and log out and back in. Read [SAFETY.md](../SAFETY.md)
  first: membership of the `docker` group is root-equivalent.

Check that it answers:
```bash
docker version --format '{{.Server.Version}}'
```

> ⚠️ **One daemon only.** If you use Docker Desktop, do **not** also install Ubuntu's
> `docker.io` package. After a reboot it can take over the socket with an *empty* image
> store, so a solve starts an 8 GB download instead of running.

### Pull MOOSE, pinned by digest
```bash
docker pull idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452
```

This is about 8 GB. Always use the **digest**, never `:latest`: a moving solver can silently
stop matching the inputs Clown Physh generates.

### Smoke test
The image's entrypoint takes **one string**, so keep the quotes:
```bash
docker run --rm idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452 \
  'source /environment; moose-opt --version'
```
Expect a version line ending in `g167ee97da2`.

> **Using a newer MOOSE?** Pull it by digest, then change `MOOSE_IMAGE` in
> `moosebridge/core/platform.py`. Run the integration tests (`pytest -m docker`) and
> record the new pin in `env/VERSIONS.md`.

---

## 3. SALOME 9.16

### Download
SALOME's binaries are behind a short form on
[salome-platform.org/downloads](https://www.salome-platform.org/?page_id=2430), where you
accept the terms. Choose **SALOME → 9.16.0 → Ubuntu 24**. You get
`SALOME-9.16.0-native-UB24.04-SRC.tar.gz` (about 3.6 GB).

### Install
From the cloned Clown Physh folder, inside Ubuntu:

```bash
# Unpack to ~/salome. Keep it on Linux's own filesystem: /mnt/c or /mnt/d is very slow
# for SALOME's ~95,000 small files.
bash env/install_salome.sh /mnt/c/Users/<you>/Downloads/SALOME-9.16.0-native-UB24.04-SRC.tar.gz

# The ~90 system libraries SALOME needs, plus the bridge's Python packages.
sudo bash env/install_prereqs.sh
```

`install_prereqs.sh` uses SALOME's own dependency list (`sat --check_system`), with the
gaps filled in from an `ldd` sweep. It installs only from `apt`; it never uses `pip`.

### First launch
```bash
cd ~/salome/SALOME-9.16.0-native-UB24.04-SRC
./salome
```
The SALOME window should open. Switch to **ParaVis** from the module toolbar to confirm
that the post-processor loads.

If the window is black or fails to open, try `./mesa_salome`, which uses software OpenGL.

---

## 4. The bridge's Python packages

The native SALOME build uses the **system Python 3.12**. Clown Physh needs `numpy`,
`meshio`, `jinja2`, `jsonschema`, `netCDF4` and `h5py`, and `install_prereqs.sh` installs
them from apt (`python3-meshio`, `python3-netcdf4`, …). If `session_check.sh` reports one
missing, install it the same way, e.g. `sudo apt install python3-h5py`.

> ⚠️ **Don't `pip install` into this Python.** SALOME depends on apt's `numpy` and `PyQt5`,
> and upgrading them can break SALOME. Ubuntu 24.04 blocks careless `pip` anyway (PEP 668).

---

## 5. Check everything

```bash
bash env/session_check.sh
```

It checks:
- the bridge's imports
- which Docker daemon owns the socket
- that the pinned MOOSE image is present
- the SALOME install
- the studies folder
- the SALOME plugin

Run it after every reboot.

Then the end-to-end smoke test:

```bash
python3 -m moosebridge run tests/examples/01_plate_conduction
```

It should finish with `T_max = 500`, `T_min = 300`. Head on to the
**[user manual](MANUAL.md)**.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| A solve starts downloading 8 GB after a reboot | The wrong Docker daemon owns the socket. Start Docker Desktop; remove or disable `docker.io`. |
| `moose-opt` prints its usage text and does nothing | The command reached the container as several words. It must be **one quoted string**. |
| `moose-opt: command not found` in the container | Add `source /environment;` before the command. |
| `import salome` fails with a missing `libboost_…` | Rerun `sudo bash env/install_prereqs.sh`; Boost is in its gap-fill list. |
| SALOME window doesn't appear (WSL) | `echo $DISPLAY` must print `:0`. Update WSL (`wsl --update`), then `wsl --shutdown`. |
| A large run is killed or the PC grinds | Out of memory. Raise `memory=` in `.wslconfig`, or lower `--ncpus`. |
| A mesh exported from SALOME won't read outside SALOME | Use the dock's *Export mesh to the study*, which writes MED 4.1. SALOME's default MED version isn't readable by the system libraries. |
