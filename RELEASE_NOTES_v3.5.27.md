# RDNA 4 Sweet-Spot Tuner v3.5.27

### Smarter VRAM ECC Protection, Thermal Hardening & Engine Optimizations (Windows + Linux)
- **VRAM ECC Retry-Jitter Guard (`smart_engine.py`, thanks `u/NumbaWanAndDone`):** When a VRAM clock dips in bandwidth and bounces back wildly on repeat (classic GDDR6 ECC retry jitter, e.g. `691.8` vs `700.7 GB/s`), the tuner no longer treats that step as clean — it stops and bisects safely below it to prevent full-fill black screens. Collapses/crashes during full-fill confirmation now also save a hard memory edge and back off **25 MHz** (instead of 10 MHz).
- **Fan Ramp-Up Thermal Grace Window (`smart_engine.py`, thanks `u/yaagocruuz1`):** Added a **6-second fan ramp-up grace window** (`94–99 °C`) so Zero-RPM and external fan curves (like FanControl) have time to spin up on sudden full-load jumps, while keeping an immediate **`100 °C`** hard cutoff (10 °C below RDNA 4 TjMax).
- **Automatic Hardening Thermal Power-Limit Step-Down (Windows + Linux, thanks `u/yaagocruuz1`):** On automatic power limit, if hardening still hits the 94 °C hotspot limit after boosting fans (e.g. compact coolers on **Max FPS + Safest**), the tuner now steps the power limit down in **5 %** increments until the cooler holds it instead of aborting a 25-minute run with `TOO HOT TO VERIFY`.
- **Fan-Boost Reset Bug Fix (`autotuner.py`):** A mid-round driver reset during a fan-boosted hardening round no longer overwrites the 100 % fan boost back to the user's normal fan curve.
- **`VRAM only` Multi-GPU Sync, Crash Marker & Fast-Fail ECC Check (`smart_engine.py`):** Passes `--pci-bus` to `rdna4_stress`, writes a `card_profile.json` `probe` marker during the long VRAM test, and stops early when hot bandwidth drops `> 1.0 %` (instead of waiting out the remaining minutes before stepping down).
- **Expanded Pre-Flight Tool Detection (`preflight.py`):** Now also flags `RadeonTuner`, `MoreClockTool`, `MorePowerTool`, `CapFrameX`, `CoreCtrl`, and `LACT` before tuning starts.

### Checksums & VirusTotal
- **VirusTotal:** `<add VirusTotal link>`
- **SHA-256:** `<paste release/SHA256SUMS.txt>`
