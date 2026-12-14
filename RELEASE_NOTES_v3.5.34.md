# RDNA 4 Sweet-Spot Tuner v3.5.34

**Download:** `<add download link>`

### Crash-free ADLX legacy mode, OCCT-style variable-load & deep idle-jump tests, clock-stretching check, and hardened Windows/Linux boot checks
- **Crash-free ADLX bridge on older / AI AMD drivers (`rdna4_adlx_bridge.cpp`, `autotuner.py`, `app_ui.py`):** fixed a reproducible `amdadlx64.dll` access violation (`0xC0000005` / heap corruption `0xC0000374`) caused by unloading and reloading ADLX in the same process when falling back to legacy-driver mode. The bridge now re-execs a clean `--adlx-legacy` child process, caches legacy mode across subsequent calls, retries transient bridge hiccups once, and validates all integer CLI arguments cleanly.
- **New `rdna4_stress 1.8.6` test modes (`rdna4_stress.cpp`, `engine_runner.py`, `engine_voltage.py`, `engine_harden.py`):**
  - **`varload` (3D Adaptive variable-load sweep):** sweeps smoothly across 8 V/F operating tiers (`15 % → 100 % → 50 %` graphics + compute load) with bit-exact mirror verification to expose mid-curve boost instability (`screen`, `suite`, `selfcheck`, Stability Check).
  - **`idlejump` (deep idle → menu/heavy wake-up):** drops into real 0.7–2.0 s idle P-states (exempt from `--hot`) before firing a light menu frame + sudden heavy burst + GEMM (Hardening, Stability Check, Windows & Linux Cold-Boot Checks).
- **Silent GPU clock-stretching detection (`autotuner.py`, `autotuner_linux.py`):** the same-temperature A/B comparison now monitors effective `GFLOPS/GHz` and warns if real throughput drops `> 2.5 %` while reported clocks remain near stock.
- **Engine accuracy & thermal polish (`engine_voltage.py`, `engine_vram.py`, `engine_power.py`):** distinguishes real driver range rejections from transient bridge failures in `screen()`; `matrix_pack()` never treats a failed apply as clean; `vram_hot_soak()` logs the actual block count; `search_vram()` keeps a `+4 mV` core-floor safety margin after repeated `gfx`-only hits; Goal Optimizer cools to `65 °C` before its reference grid.
- **Hardened Windows logon script & Linux cold-boot parity (`windows_logon_script.py`, `autotuner_linux.py`, `preflight.py`):** Windows logon verifies every bridge call with retry (`Invoke-Bridge`), postpones the cold-boot check if a game already holds `> 1500 MB` VRAM, and heals core-only when only `gfx` failed inside `vram`; Linux systemd persistence now runs the same cold-boot check (`hotspot ≤ 50 °C`, targeted heal, 3-fail factory fallback); pre-flight also flags `llama-server`, `koboldcpp`, `FanControl`, and `HWiNFO`.

### Checksums & VirusTotal
- **VirusTotal:** `<add VirusTotal link>`
- **SHA-256:** `<paste release/SHA256SUMS.txt>`
