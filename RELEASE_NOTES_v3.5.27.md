# RDNA 4 Sweet-Spot Tuner v3.5.27

### Smarter VRAM ECC Protection, Thermal Hardening, RT-Shader Race Fix & First Real-Hardware Linux Fixes (Windows + Linux)
- **VRAM ECC Retry-Jitter Guard (`smart_engine.py`, thanks `u/NumbaWanAndDone`):** When a VRAM clock dips in bandwidth and bounces back wildly on retry (classic GDDR6 ECC retry jitter, e.g. `691.8` vs `700.7 GB/s`), the tuner no longer treats that step as clean — it stops and bisects safely below it to prevent full-fill black screens. Collapses/crashes during full-fill confirmation now also save a hard memory edge and back off **25 MHz** (instead of 10 MHz).
- **Fan Ramp-Up Thermal Grace Window & Cooldown Settle (`smart_engine.py`, `autotuner.py`, `autotuner_linux.py`, thanks `u/yaagocruuz1`):** Added a **6-second fan ramp-up grace window** (`94–99 °C`) across Vulkan, OpenGL, and Linux EGL so Zero-RPM and external fan curves (like FanControl) have time to spin up on sudden full-load jumps, while keeping an immediate **`100 °C`** hard cutoff (10 °C below RDNA 4 TjMax). Cooldown gates now require consecutive cool samples so a brief dip on a heat-soaked heatsink does not immediately re-trip.
- **Automatic Hardening Thermal Power-Limit Step-Down (Windows + Linux, thanks `u/yaagocruuz1`):** On automatic power limit, if hardening still hits the 94 °C hotspot limit after boosting fans (e.g. compact coolers on **Max FPS + Safest**), the tuner now steps the power limit down in **5 %** increments until the cooler holds it instead of aborting a 25-minute run with `TOO HOT TO VERIFY`.
- **Race-Free `GLSL_RT_BVH_SHADER` Ping-Pong Fix (`autotuner.py`, thanks `Kad-ffs` / GitLab Issue `#1`):** Eliminated the remaining cross-workgroup data race in the divergent RT shader using separate `readonly` / `writeonly` ping-pong SSBOs so healthy GPUs at stock never report false `Deterministic ALU bit-flip` failures; added hex/bit-diff diagnostics on mismatch.
- **First Real-Hardware Linux Verification & Fixes (`smart_engine.py`, `linux_sysfs_bridge.py`, `autotuner_linux.py`, verified on RX 9070 XT / CachyOS):**
  - Automatic **0.5× VRAM step/reserve scaling** for Linux's real GDDR6 clock (`1259 MHz` vs Windows `2518 MHz` effective) so steps (`12`/`2 MHz`), reserves (`25`/`12`/`5 MHz`), hang margins, and self-healing deltas match Windows granularity.
  - Added Linux **hwmon `pwm1` fan boost** with automatic save/restore and accurate `TOO HOT TO VERIFY` wording.
  - Added `pp_od_clk_voltage` `mclk_cur` **readback + retry** in `set_vram()` so a silent drop right after an `amdgpu` reset cannot leave the VRAM soak running at stock clocks.
  - Increased Linux EGL `vram_ecc` warm-up trials (`7` trials, `[3:]`), added cooldown settling to Linux `ab_compute`, and cleaned up the `Max clock` summary line when offset is `0`.
- **Fan-Boost Reset Bug Fix (`autotuner.py`):** A mid-round driver reset during a fan-boosted hardening round no longer overwrites the 100 % fan boost back to the user's normal fan curve.
- **`VRAM only` Multi-GPU Sync, Crash Marker & Fast-Fail ECC Check (`smart_engine.py`):** Passes `--pci-bus` to `rdna4_stress`, writes a `card_profile.json` `probe` marker during the long VRAM test, and stops early when hot bandwidth drops `> 1.0 %` (instead of waiting out the remaining minutes before stepping down).
- **Expanded Pre-Flight Tool Detection (`preflight.py`):** Now also flags `RadeonTuner`, `MoreClockTool`, `MorePowerTool`, `CapFrameX`, `CoreCtrl`, and `LACT` before tuning starts.

### Checksums & VirusTotal
- **VirusTotal:** `<add VirusTotal link>`
- **SHA-256:** `<paste release/SHA256SUMS.txt>`
