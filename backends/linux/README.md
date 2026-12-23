# Linux hardware control

Use the desktop app or CLI as your normal user. Read-only monitoring needs the amdgpu DRM and hwmon interfaces. The simulator needs neither a GPU nor a system service.

Hardware tuning needs Python 3.10+ at `/usr/bin/python3`, the bundled Vulkan verifier built with `sh build_linux.sh`, systemd, the system journal, Polkit with `/usr/bin/pkcheck` and an authentication agent in the active local desktop session. The user interface additionally needs Tk. The worker runs on demand and has no network listener.

## Before tuning

1. Run `python3 sweetspot.py --list` and `python3 sweetspot.py status`. If multiple cards appear, pass `--gpu` with the exact ID returned by the first command. Check the detected model and PCI bus.
2. Check `cat /sys/module/amdgpu/parameters/ppfeaturemask`. The [kernel OverDrive flag](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/amd/include/amd_shared.h) is bit 14. If disabled, the device notes show the current mask ORed with `0x4000`. If you choose to enable OverDrive, add that exact `amdgpu.ppfeaturemask=...` argument to your distribution's kernel command line and reboot. Preserve the other bits. Remove the added argument to undo the change. The tuner never edits your bootloader.
3. Recheck `status`. A mask alone gives no proof of usable controls. The kernel must also expose `pp_od_clk_voltage` with readable values and limits. Close other tuners and disable conflicting boot profiles. Keep a backup of any existing custom settings.

## Guided setup

Extract the complete archive to a private, trusted directory. Launch `./SweetSpot.sh` as your desktop user. The setup button appears if the system socket is missing. To open just the assistant, run `./SweetSpot.sh --setup`. Check the listed prerequisites, review the target directories and confirm installation in the system's Polkit dialog. This runs the bundled setup helper with administrator rights. Only approve a package you trust. The wizard never edits your bootloader or downloads packages. The desktop and graphics tests run as your normal user.

The helper only accepts the fixed files in `backends/linux/setup.py`. It refuses writable or symlinked installation targets, group/world-writable package paths and conflicting installed files. It enables the socket and checks whether it is active. On failure it attempts to restore socket state and remove files created by the current attempt. Empty directories can remain. Check reported errors manually. For an update of different files, close all tuning sessions and follow the manual procedure below.

The optional per-user login entry in the XDG autostart directory opens the app and runs a check before retaining a profile. This is separate from the system socket. Polkit authentication is still required. Custom fan curves are session-only because a new connection cannot read the previous fan mode. Disable login in the app before moving it. Some desktop environments ignore XDG autostart entries.

## Install the worker for hardware tuning

Use a trusted, inspected source tree. Run the following from the repository root on a system where `/usr/local/lib` and the destination paths are controlled exclusively by root. Stop existing tuning sessions before updating. Install the same version for both client and service.

```sh
set -e
base=/usr/local/lib/sweetspot-amdgpu
sudo install -d -o root -g root -m 0755 "$base" "$base/backends" "$base/backends/linux" "$base/capabilities" "$base/profiles"
for f in backends/__init__.py capabilities/__init__.py profiles/__init__.py backends/linux/__init__.py backends/linux/amdgpu.py backends/linux/health.py backends/linux/ipc.py backends/linux/worker.py
do
    sudo install -o root -g root -m 0644 "$f" "$base/$f"
done
sudo install -o root -g root -m 0644 backends/linux/org.spawnitems.sweetspot.policy /usr/share/polkit-1/actions/
sudo install -o root -g root -m 0644 backends/linux/sweetspot-amdgpu.socket backends/linux/sweetspot-amdgpu@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now sweetspot-amdgpu.socket
systemctl status sweetspot-amdgpu.socket --no-pager
```

Run `python3 sweetspot.py` from the repository as a normal user. Each tuning session or reset requests administrator authentication through Polkit. Only an active local user can authenticate. An unavailable authentication agent, a cancelled prompt or denied access stops the operation. Check `pkaction --action-id org.spawnitems.sweetspot.tune` and `journalctl -b -u 'sweetspot-amdgpu@*'` for setup problems. After closing all clients, `sudo systemctl disable --now sweetspot-amdgpu.socket` disables future connections.

## Scope of verification

- The [kernel interfaces](https://docs.kernel.org/gpu/amdgpu/thermal.html) use native memory-controller MHz. Common GDDR6 Windows values can be twice as high. Never double the Linux number in this tool. SCLK is absolute or an offset according to the reported model. Absolute factory clocks are unknown until a user-requested reset. Before that, the search starts from the current clocks. An existing overclock can already be unstable.
- Some RDNA 2 firmware exposes an offset value without a range. Those systems have voltage changes disabled. The app can still use independently verified controls. Power caps are rounded to the nearest whole watt because the kernel converts microWatts to whole watts. Caps that cannot round-trip to a percentage stay untouched during tuning.
- A manual fan curve needs `gpu_od/fan_ctrl/fan_curve` with all points and bounds. Firmware mode is write-only. The editor becomes available after an **explicit factory reset in the same connected GUI session**, which also clears existing custom OverDrive settings. Restoring the original automatic curve uses the firmware reset command. The first reset verifies reported offsets, table shape, power cap and returned points. There is no independent firmware readback for the automatic/manual mode or previously unknown factory clocks.
- Hotspot is required. Memory temperature and [UMC error counters](https://docs.kernel.org/gpu/amdgpu/ras.html) are shown if available. Missing counters cannot establish error-free ECC operation. A GPU fault, missing journal coverage or failed readback aborts validation. Kernel messages without an unambiguous PCI address can abort a run on another GPU too.
- The [socket-activated worker](https://www.freedesktop.org/software/systemd/man/latest/systemd.socket.html) authenticates the peer using [Polkit's PID, start time and UID form](https://polkit.pages.freedesktop.org/polkit/pkcheck.1.html). It accepts bounded requests for the selected hardware only. No user-supplied scripts, paths or executable names are accepted. The worker releases its system-wide device lock immediately after verified rollback or factory reset. A subsequent operation requires fresh authorization. Idle sockets expire after 15 minutes. The next session reconnects on demand and drops any prior assumptions about factory clocks or fan mode. Interrupted writes are never replayed.
- The worker writes its private, per-boot device journal in `/run/sweetspot-amdgpu` before applying changes. A disconnected client or 20 seconds without a request while settings are active triggers rollback. A terminated worker can attempt recovery once on the next authorized connection during the same boot. After an interrupted restoration, check the device and use the explicit factory reset if needed. A kernel hang, power loss or system crash can prevent immediate restoration. No untested profile is replayed at boot.
