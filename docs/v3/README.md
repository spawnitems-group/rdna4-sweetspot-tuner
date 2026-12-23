# RDNA 4 Sweet-Spot Tuner

**Official repository** created and maintained by **Patrik Mozejko (SpawnItems)** · [spawnitems-group.gitlab.io](https://spawnitems-group.gitlab.io) · [GitLab](https://gitlab.com/spawnitems-group/sweetspot-tuner) · [GitHub Mirror](https://github.com/spawnitems-group/rdna4-sweetspot-tuner) · MIT License

> **Note:** Official releases are published **only** on GitLab (`spawnitems-group/sweetspot-tuner`) and the official GitHub mirror (`spawnitems-group/rdna4-sweetspot-tuner`). Beware of outdated third-party forks.

Automatic undervolt, VRAM clock and power-limit tuning built primarily for **AMD Radeon RX 9070 XT** (also supports **RX 9070** and **RX 9060 XT** on Windows) – Windows desktop app (Dark Mode default + Light Mode toggle) and Linux command line (**Linux: experimental**, first real RX 9070 XT / CachyOS hardware logs verified in v3.5.27 – more logs welcome). **Experimental:** RDNA 2/3 (RX 6000 / RX 7000, no user report yet) – Windows: *More options → Older cards: RX 6000 / 7000*, Linux: `--experimental-legacy`. Voltage is absolute on these cards (stock + offset); the VRAM search stays inside the driver's limits.

**No dependencies.** Everything the tuner needs ships in the download or comes with Windows / Linux and the AMD driver. No games, no extra tools, no installers. ROCm + PyTorch are an *optional* extra test.

## In 60 seconds

Your card gets more voltage than it needs. The tuner finds the lowest voltage at which **every result is still computed correctly**, adds a safety margin, tests everything hot – and keeps the values safe afterwards (crash detection, cold-start check, self-healing). Same speed, less power, heat and noise.

1. Download and extract the release ZIP, double-click `CREATE_DESKTOP_SHORTCUT.bat` once.
2. Start the tuner, leave the recommended choices, press **Start**, don't use the PC for ~20 minutes.
3. Done. **Back to factory** undoes everything.

📖 **[Short guide](docs/QUICKSTART.md)** · **[Kurzanleitung (Deutsch)](docs/QUICKSTART_DE.md)** · **[Problems & answers](docs/FAQ.md)** · in the app: **? Help** or **F1**

Everything below is the technical detail.

---

## How it finds stable values (v3.5.34)

Most tuners wait for a crash. This one **counts wrong results**. Its own test engine `rdna4_stress` (Vulkan, ships with the tuner) computes things whose result is known bit for bit and checks every result on a different part of the GPU. The first wrong bit marks the edge – usually seconds after a value becomes unstable, long before a game would crash.

The tests cover what crashes games and AI apps:

| Test | What it catches |
|---|---|
| **Boost trap** | light load lets the GPU jump to its highest clock (3.4+ GHz) – menus and cutscenes crash exactly there |
| **Variable-load sweep (`varload`)** | OCCT-style 15–100 % stepped graphics + compute ramp across mid-curve V/F boost bins, bit-verified |
| **Deep idle jump (`idlejump`)** | true 0.7–2.0 s idle P-state drops followed by a light menu frame and sudden heavy burst (Alt-Tab / UE5 menus) |
| **Load jumps + shader-compile stutter** | idle → full load in < 1 ms, many tiny jobs with micro pauses (Unreal Engine style) |
| **Resonance sweep** | load switched on/off 5–500 times per second; the power delivery droops most at its resonance |
| **Graphics pipeline (games)** | an "explosion" of textured, blended particles rendered twice and compared bit by bit – light frames at high clock, then sudden heavy frames, like a game scene |
| **FP16 GEMM from VRAM** | a real matrix multiply like PyTorch (768² with sync + 2 ms pauses, 4096² after load jumps) – the exact pattern of AI apps |
| **FP16 matrix (AI load)** | FP16 matrix chains like PyTorch / ComfyUI / LLMs, on the matrix cores (WMMA) when the driver offers them – at partial load with 2 ms gaps and after load jumps; this is where AI and video work fail first |
| **Hardware ray tracing** | real ray queries through a 300 000-triangle scene, results checked bit for bit |
| **VRAM pattern test** | up to 90 % of the graphics memory filled with test patterns while the chips are hot, plus PCIe round trips |
| **Steady full load** | classic heat soak |

### Stability check and fan curve (no tuning)
The source version of **Stability check** tests stock, tuned or custom values. A two to four minute run gives a partial report. A full result requires at least five minutes, all seven required stages and a verified return to the captured settings. Warmup and cooldown take additional time. Check the report under `stability_reports` for actual coverage and readback. The optional AI probe has its own status. On Linux use `sudo python3 autotuner_linux.py --check stock`. Linux memory clocks may be half the value shown by Adrenalin.

A full test requires the matching rebuilt bridge. Missing settings needed for restoration will stop the check. Keep other tuning tools closed. If restoration fails, check the driver settings before further load. [Implementation and test limits (German)](docs/P0_RDNA4.md)

### The search
Every phase is tested **hot** – before *and during* the tests: before the voltage search, the VRAM search, each hardening round and the VRAM-only test the card is preheated with graphics load at the power limit until its hotspot stops rising (the log shows the temperatures), and during the tests every light load (boost trap, load jumps, AI cycles …) is interleaved with full graphics load, so the chip stays hot while it is checked. Silicon and GDDR6 fail first when hot – a value found on a cold card is not stable after an hour of gaming.

1. **Pre-flight:** lists programs that falsify the results (overlays, recorders, browsers, other tuning tools, AI apps) and closes them after you confirm.
2. **Self-check at factory settings:** the tests must be error-free before anything is changed.
3. **Boost-clock cap** (optional, off by default – More options → "Trim the top boost clock"): trims the highest light-load boost bin for the rare game that crashes in menus/cutscenes.
4. **Voltage:** 20 mV steps until the first wrong result, then bisection to 2 mV, a 3× longer confirmation, then the **focused FP16 matrix tests** (AI cycles, matrix cores, GEMM – hot) in 5 mV steps until clean. On the author's card these find the real edge ~30 mV above the point where the general screen still passed.
5. **VRAM clock (on the hot card, core held near its final value – the memory edge depends on the core voltage):** 25 MHz steps with pattern errors + bandwidth knee (bandwidth timed on the GPU, every drop measured twice), then 5 MHz, preset reserve (Stable −50 / Standard −25 / Aggressive −10 MHz), confirmed at near-full memory, then a **hot VRAM soak** (1-minute blocks): any wrong word or a bandwidth drop > 1 % (error-correction retries) → 25 MHz lower until clean. If the memory had to be searched with the core at factory voltage (the undervolted core failed the graphics load between the memory patterns), the **final voltage + memory combination gets its own hot soak** before the hardening (v3.5.10). If the soak shows wrong results **even at the factory memory clock**, the undervolt is to blame: the core voltage goes up in 5 mV steps until the soak is clean, and the final voltage never goes below that; the memory is then searched again with that voltage. Wrong results only in the graphics load (memory patterns clean) come from the undervolted core, not the memory – at any memory clock, in the bisection, the full-fill check and the hot soak: the same clock is re-tested with 10 mV more core voltage (Performance up to 2×, Balanced / Efficiency 1×), and the final voltage only keeps that floor if the memory ends overclocked (v3.5.12). The core is held 16 mV above the first-pass edge + reserve during the memory search.
6. **Goal optimizer – power limit + max clock** (Auto, v3.5.12): the tuner measures speed and power on a small grid of power limit × max-clock offset under a realistic cross load (core + VRAM, 2 × 6 s per point). It keeps only the Pareto-optimal points (nothing else is faster *and* uses less power) and picks the best one for your **Goal**. Each goal uses its own metric: *Max FPS* = maximum speed, *Balanced* = best energy-delay product (speed² per watt, the standard metric for DVFS tuning), *Quiet & cool* = best speed per watt (least energy per frame). Points within the measurement noise go to the lower-power option (Balanced: the faster one). A changed max clock is re-checked by step 7 (voltage edge, may only move up) and by the hardening incl. cold boost.
7. **Voltage re-check** at the final memory clock and power limit – all three values are tuned together.
8. **AI probe** (only with optional ROCm + PyTorch): PyTorch's small FP16 matrix multiply – the one AI kernel that fails first under undervolt – runs ~400×/s near the edge and in every hardening round. A measured AI edge gets a small reserve (Stable +10 / Standard +5 / Aggressive +0 mV). **Without ROCm** the result gets +36 / +24 / +12 mV more over the FP16 matrix edge (calibrated on the author's card, where PyTorch still failed 12 mV above it), and if no error was found down to the preset floor at all, +35 / +25 / +10 mV.
9. **Preset reserve + hardening:** optional AI soak first (fail-fast), full test suite hot (Stable: 2 × 4 min), cold boost test. One wrong result → back off and repeat (twice as far in the first two rounds); the card profile remembers how much extra margin your card needed. If nothing stays error-free: **NOT STABLE**, factory values, nothing is saved.

### Presets
| Stability (app name) | Reserve | Hardening | Meant for |
|---|---|---|---|
| **Safest** (Stable) | +20 mV, −75 MHz VRAM, 3 min hot VRAM soak | 2 × 4 min + cold boost (+ AI) | daily gaming and AI – zero errors in every test |
| **Standard** | +12 mV, −50 MHz VRAM, 2 min hot VRAM soak | 2 min + cold boost (+ AI) | recommended sweet spot |
| **Maximum** (Aggressive) | +5 mV, −25 MHz VRAM, 2 min hot VRAM soak | 1 min + cold boost | benchmarks – rare instability is possible |

| Goal | Picks the point with … | Power limit tried | Max clock tried | Speed |
|---|---|---|---|---|
| **Max FPS** (Performance) | maximum speed | 0, +5, +10 % | 0, +100, +200 MHz (only without the preset's clock cap / "boost limit = stock") | faster, more power |
| **Balanced** | best speed² per watt | 0, −5, −10, −15 % | 0, −100 MHz | max 3 % slower |
| **Quiet & cool** (Efficiency) | best speed per watt | 0, −10, −20, −30 % | 0, −200, −400 MHz | max 10 % slower, much less power/heat/noise |

Author's RX 9070 XT (v3.5.12, Standard, AI soak on): **Max FPS** picked +200 MHz → +2.4 % speed in the mixed load (−58 mV, 2793 MHz); **Quiet & cool** picked −30 % / −300 MHz → **266 → 177 W (−33 %) at −4.9 % compute**, +43 % efficiency (same temperature, back to back). Real numbers depend on the card and the game.

### After tuning – safety nets
* **ADLX crash-free legacy mode, OCCT-style `varload` + `idlejump`, clock-stretching check & Linux cold-boot parity (v3.5.34):** fixed an `amdadlx64.dll` access violation (`0xC0000005` / heap corruption) on mixed/older AMD drivers by re-execing `--adlx-legacy` cleanly instead of reloading the DLL in-process, with bridge retry and honest range-rejection vs. crash detection; `rdna4_stress 1.8.6` adds `varload` (15–100 % V/F curve sweep) and `idlejump` (deep idle → menu/heavy wake-up, integrated into hardening, stability check, and cold-boot checks); same-temperature A/B comparison flags silent GPU clock stretching; the Windows logon script verifies every bridge call (`Invoke-Bridge`), skips the cold-boot check if a game already holds > 1.5 GB VRAM, and applies targeted core-only healing when VRAM patterns are clean; Linux systemd persistence now includes the same cold-boot check; pre-flight also flags `llama-server`, `koboldcpp`, `FanControl`, and `HWiNFO`.
* **Help in the app, Linux self-check, cleaner code (v3.5.33):** a **? Help** button (and F1) with the 3-step quick start – shown once on the very first start – plus links to the [short guide](docs/QUICKSTART.md) and [problems & answers](docs/FAQ.md). Linux: `python3 autotuner_linux.py --diagnose` checks driver, OverDrive (`ppfeaturemask`), sensors, power / fan control, test engine and Vulkan without changing anything, and names the fix for every problem (no user or host names – safe to paste). The search engine is split into focused modules (`engine_*.py`), Windows and Linux share one copy of the OpenGL shaders, and GitLab CI now runs a code check (ruff), the tests on Python 3.10–3.13, 18 Linux bridge tests against a simulated amdgpu sysfs and a full simulated tuning run for every preset.
* Values are re-applied silently at every logon (Windows task / Linux systemd service). Since v3.5.30 the files that run with admin / root rights live in folders only administrators can change: Windows `C:\Program Files\SpawnItems\RDNA4 SweetSpot Tuner\` (script + bridge; your values and `watchdog.log` stay in the tuner folder), Linux `/var/lib/rdna4-sweetspot/` (script, values, `watchdog_linux.log`).
* **Startup interruption** leaves a marker. The next launch attempts a checked reset and pauses auto-apply. Check the watchdog log before using the profile again.
* **Self-healing:** if Windows (event 4101, or since v3.5.31 a GPU blue screen 0x116 / 0x117 / 0x141) or Linux (amdgpu reset in the kernel log) reports a driver reset, the next start applies safer values (+10 mV, −15 MHz VRAM) and tells you. Logged in `watchdog.log`.
* **Back to factory** requests a reset and removes the startup task. A partial failure requires attention.
* **Your last result** is shown again when you reopen the app (until you press "Back to factory"). The before/after numbers are measured back to back at the same temperature.
* A **card profile** remembers your GPU's edge, so the next run (e.g. after a driver update) starts closer and finishes faster.
* **Dark Mode default + Light Mode toggle (v3.5.25):** Precision dark surface ladder matching `spawnitems-group.gitlab.io` with synced Windows titlebars and instant header toggle (persisted in `ui_settings.json`). Crash markers in `card_profile.json` are now written atomically (`fsync` + `os.replace`) so sudden reboots never corrupt learned limits.
* **Automatic iGPU skip & Multi-GPU selector (v3.5.26):** Enabled integrated GPUs (e.g. AM5 Ryzen `AMD Radeon(TM) Graphics`) are now automatically ignored when a discrete Radeon card is present, fixing GPU detection, AI-pack setup, driver-version checks and HIP/PyTorch device selection. Systems with **2+ discrete AMD GPUs** get a GPU switcher (header chip + *More options*) synchronized across ADLX, Vulkan (`rdna4_stress`), HIP (`rdna4_aiprobe`), PyTorch (`ai_stress.py`), logon scripts and `card_profile.json` via PCI bus ID. Linux: `--list-gpus` and `--gpu <card|bus:N|slot>`.
* **Values per driver (v3.5.32, Windows):** switching between AMD drivers the tuner already knows on this PC restores that driver's own values at the next sign-in; only an unknown driver gets the safer values (+15 mV, −25 MHz VRAM) and a message. The Windows-start script updates itself when you open the new version – no re-tuning needed.
* **Cold-boot check** requires valid results from boost, idle jump, VRAM and graphics burst on the selected GPU. Tool failures pause auto-apply and leave the tuning targets unchanged. Three confirmed hardware failures request a reset and block reapplication. Check the watchdog log for the result.
* **SpawnItems logo + desktop shortcut (v3.5.32):** the app shows the SpawnItems logo in title bar, taskbar and Alt+Tab (no more Tk feather), all four exes carry it plus version information; `CREATE_DESKTOP_SHORTCUT.bat` makes desktop and Start-menu shortcuts. GitLab CI runs the unit tests on every push and builds the Windows exes for each release tag.
* **No more driver crashes at boot (v3.5.31):** the AMD driver restores the tuned values itself at boot, before sign-in – a memory clock that only holds hot can then crash the PC (blue screen 0x116). Every preset now keeps 25 MHz more VRAM reserve (Safest 75 / Standard 50 / Maximum 25 MHz below the hot edge), a failed soak at the final values adds the full preset voltage reserve instead of 5 mV, and the sign-in self-healing also reacts to GPU blue screens, not only to driver resets.
* **Safety & robustness fixes (v3.5.30):** the thermal guard no longer re-uses the last reading of a stalled or exited telemetry stream (falls back to a direct read), the Linux boot service had an ordering cycle (`After=` + `WantedBy=multi-user.target`) that could make systemd skip it, logon task / boot service no longer run files from a user-writable folder, the AI test pack is checked against the SHA-256 list of AMD's wheels (and before every use), state and value files are written crash-safe, the header shows the selected card, and the tests no longer touch your real log / state files. **The native AI test (`rdna4_aiprobe`) now compares every single hipBLASLt result** – before, only the last one of each batch was checked (about 1 in 24 in the 768 phase, ~0.1 % in the 4096 bursts). The stress engine (`rdna4_stress 1.8.5`) uses spec-correct Vulkan barriers.
* **Persistent 150 ms ADLX Telemetry Stream, High-Boost Engines & Instant Stop Handling (v3.5.29):** Replaced repeated `rdna4_adlx_bridge --status` process spawns with a single zero-spawn persistent `--monitor` telemetry stream (`150 ms` cadence) across Vulkan, OpenGL and AI tests (~0 % CPU overhead, no micro-stutters, captures short 0.45 s boost spikes, `< 0.5 s` hard thermal cutoff); upgraded `rdna4_aiprobe` (30× faster 4096 init, `1.5 s` heavy `4096` bursts every `3 s`, batched `768` matmuls – note: only the last result of each batch was compared, fixed in v3.5.30), `rdna4_stress 1.8.4` (batched `gemm`/`mat`/`trans` + periodic 4096 boost pulses), and `ai_stress.py` (fixed Windows 15.6 ms sleep-idle trap); `ai_edge_probe()` now uses native `rdna4_aiprobe` when installed (saving ~45–90 s of repeated PyTorch imports); filtered idle startup readings out of `pwr_avg` / `_clock_note` with RX 9060 XT-safe relative power scaling; fixed instant clean aborts across `selfcheck`, `ai_precheck`, `preheat`, `cooldown_gate`, `search_vram`, and `search_power`, plus the `gemmsmall` self-check exclusion typo.
* **Full-Boost AI Pre-Check, 0-Cycle Fix & UI/UX Hardening (v3.5.28):** `ai_stress.py` now starts its timer after PyTorch/VRAM setup and guarantees ≥ 1 complete cycle (no more `0 cycles` on short pre-checks); `rdna4_aiprobe` starts its loop timer after init and batches `768×768` matmuls alongside `0.35 s` `4096×4096` bursts so the GPU boosts cleanly (verified live on RX 9070 XT: `3032 MHz` / `31,897` runs in 8 s vs `1689 MHz` / `1,657` previously) with `0.5 s` AI telemetry polling and accurate WMMA power-limit clock notes; **UI/UX & Safety:** safe window-close confirmation during active runs, fixed Dark-Mode Stop hover contrast, full keyboard navigation on all segmented controls, centered popups, `select_power()` ETA sync, `Only tune the memory` auto-enables VRAM OC, race-free AI popup status, Linux `Ctrl+C` GPU/fan reset + `fsync` boot canary, suppressed CMD flashes in `ai_python_finder.py`, and 100 % synced translations across all 9 languages (290 keys, 0 dead / 0 missing).
* **Smarter VRAM ECC, Thermal, RT-Shader & Linux Hardware Fixes (v3.5.27):** Wild VRAM bandwidth jitter on repeat measurements (GDDR6 ECC retries) now stops cleanly below that clock instead of accepting the step; full-fill VRAM collapses save a hard edge and back off 25 MHz; a 6 s fan ramp-up grace window avoids false thermal stops on Zero-RPM / FanControl cards (Vulkan + OpenGL/EGL) while keeping an instant 100 °C hard cutoff; if hardening still hits 94 °C on auto power limit (e.g. compact coolers on Max FPS + Safest), the power limit steps down by 5 % until the cooler holds it instead of aborting with "Too hot to verify"; fan-boost now survives mid-round driver resets; `VRAM only` syncs `--pci-bus`, writes crash markers, and fails fast on hot ECC drops; pre-flight also flags RadeonTuner, MoreClockTool, CapFrameX, CoreCtrl, and LACT; **GitLab Issue #1:** eliminated the remaining cross-workgroup data race in `GLSL_RT_BVH_SHADER` via race-free ping-pong buffers; **Linux real-hardware fixes (RX 9070 XT / CachyOS):** automatic 0.5× VRAM step/reserve scaling for Linux's real memory clock (`1259 MHz` vs Windows `2518 MHz`), hwmon `pwm1` fan boost with save/restore, `pp_od_clk_voltage` readback + retry after driver resets, multi-sample cooldown settling, and cleaner EGL VRAM warm-up trials.
* **Precise AI test for everybody (v3.5.15):** the "Set up the precise AI test" button downloads the needed parts of AMD's official ROCm 10.2 wheels (HIP runtime + hipBLASLt + FP16 kernels for your GPU, ~75 MB, from `stable.repo.amd.com`) into `ai_pack\`; `rdna4_aiprobe` runs PyTorch's 768×768 FP16 matmul kernel natively and compares every result bit for bit. No Python / PyTorch / ROCm install; a ROCm PyTorch on the PC is still preferred. Linux: `python3 autotuner_linux.py --ai-pack-install` (experimental).
* **AI test with FP8 and INT8 (v3.5.16):** besides FP16 the AI test pack also runs FP8 (E4M3 → FP16) and INT8 (→ INT32) matrices on the RDNA 4 matrix cores – the paths ComfyUI uses for FP8 / INT8 checkpoints (~90 MB download). With a ROCm PyTorch on the PC both run. Tuned values are outside AMD's factory settings – AMD's warranty does not cover damage caused by that.
* **10 languages (v3.5.15):** English, German, Spanish, French, Portuguese, Ukrainian, Chinese (Simplified), Japanese, Hindi, Arabic – globe button in the header; default = Windows display language. The technical log stays English.
* **Mouse-over help (v3.5.15):** every button, option and value explains itself on hover.
* **Black screen during tuning? Just start again (v3.5.22):** some cards don't report errors past their memory edge – the screen stays black and only the power button helps. The tuner remembers the value under test and stays 25 MHz below it in the next run; since v3.5.22 the app also tells you so on the next start.
* **Random restarts don't ruin the result (v3.5.21):** a PC restart during a test at a mild offset (−44 mV or less) is no longer stored as a voltage limit – it usually means the power supply switched off on fast load jumps, or the system is unstable (check *Stability check → Factory*). The log shows what Windows recorded (power-off without blue screen, blue-screen code, WHEA, driver reset) and points to the power supply after repeated restarts.
* **No reboot at the memory edge (v3.5.20):** when the graphics memory collapses at a clock (millions of wrong results or a stalled test), the card is reset at once, the memory search ends at the last clean clock and that clock is remembered as unsafe in `card_profile.json` – the tuner no longer blames the core voltage and tests right next to the edge (that rebooted a user's PC). Games crash with **Maximum**? Use **Standard** (+12 mV instead of +5 mV reserve); if they crash in menus / cutscenes, also switch on *More options → Trim the top boost clock*.
* **Quiet & cool works on hot cards (v3.5.19):** if the card reaches the 94 °C hotspot limit already at the factory power limit (even with the fans at full speed), the goal optimizer no longer keeps 0 % – it measures the lower power limits of the goal and takes the first one that stays below the limit (Balanced / Quiet & cool). A hot reading at one grid point no longer ends the grid. Note: a negative voltage offset is an **undervolt**, not an overclock – at the same power limit the card turns the saved power into a little more clock; heat and noise only drop with a lower power limit / max clock (the summary file now says this too).
* **RX 9060 XT: little game headroom is normal (v3.5.23):** a user's RX 9060 XT crashed in Unreal Engine 5 menus / on Alt-Tab already at −20 mV – also with −400 MHz max clock – and ran fine at −10 mV; the tuner's result (−1 mV) matched. The game reserve stays. The power savings next to the power limit are now marked when they were measured at a deeper undervolt than the final value – the same-temperature comparison is the real result.
* **RX 9060 XT game reserve (v3.5.19):** on a user's RX 9060 XT Unreal Engine 5 games crashed at the tuned −50 mV (and −40 mV) and were stable at −30 mV. RX 9060 XT results now keep +20 mV more on Standard (+10 Maximum, +5 Safest). If a game still crashes: raise the voltage offset in 10 mV steps.
* **Hot steps are repeated, not misjudged (v3.5.19):** a hotspot stop in the voltage staircase / bisection cools down and repeats the step once instead of ending the search early or counting heat as a wrong result.
* **Thermal confirmation & self-check retry (v3.5.18):** hitting the 94 °C hotspot limit during the 3× voltage confirmation cools down and retries instead of raising voltage as an instability; an empty `exit 0` self-check retries once before falling back to classic search; aborted runs point to archived values in `history/`; the result card links directly to the fan curve editor.
* **Hot self-check handled safely (v3.5.14):** if the card reaches 94 °C already in the self-check at factory settings, it cools down and the check repeats with full fans; still too hot → "TOO HOT TO VERIFY". The tuner never falls back to the crash-only classic search because of heat, and the classic search (only used if the stress tool is unavailable) is limited to −55 / −65 / −75 mV.
* **Too hot is not unstable (v3.5.13):** if the hotspot reaches the tuner's limit (94 °C) in the final check, the card cools down and the round is repeated with the fans at full speed (your curve is restored afterwards). Still too hot → "TOO HOT TO VERIFY" instead of "NOT STABLE" – improve airflow or pick Quiet & cool.
* **Black-screen memory (v3.5.12):** before every test the values under test are noted in the card profile and removed afterwards. If a run ends *inside* a test (black screen, hard hang, restart), the next run treats those values as unsafe: the memory search stops 25 MHz below that clock (and the preset reserve comes on top), or the voltage search stays 10 mV above that voltage. Delete `card_profile.json` to forget it.

---

## Quick start (Windows)
1. Download the release ZIP from **Releases** and extract the whole folder (keep `_internal`, `rdna4_stress.exe` and `rdna4_adlx_bridge.exe` next to the tuner). Compare the checksums with `SHA256SUMS.txt` in the release; every release links a VirusTotal scan.
2. Double-click **`CREATE_DESKTOP_SHORTCUT.bat`** once (v3.5.32): it puts "RDNA 4 Sweet-Spot Tuner" with the SpawnItems logo on your desktop and in the Start menu. From then on start the tuner there – the folder itself can live anywhere (if you move it later, run the file again and re-run the tuner once). Or run `RX9070XT_SweetSpot_Tuner.exe` directly; Windows asks for **administrator** rights either way.
3. Choose **Goal** and **Stability**, click **Start tuning**. Stable takes about 20 minutes, Standard about 12, Aggressive about 9. The progress bar is time-planned and runs smoothly to 100 %.

## Quick start (Linux) – experimental

The Linux version follows every Windows change and was verified on real **RX 9070 XT** hardware (CachyOS / Mesa RADV) in v3.5.27. Please keep sharing your `tuner_debug_linux.log` (GitLab issue or Reddit) across more distributions and kernels.

```sh
sh build_linux.sh                            # builds rdna4_stress (needs g++), Vulkan runtime: Mesa RADV
sudo python3 autotuner_linux.py --preset stable --goal balanced
```
Needs `amdgpu.ppfeaturemask=0xffffffff`. Not sure your system is ready? `python3 autotuner_linux.py --diagnose` (no sudo needed) checks everything and tells you how to fix each problem. Options: `--diagnose`, `--list-gpus`, `--gpu <card|bus:N|slot>`, `--preset stable|standard|aggressive`, `--goal performance|balanced|efficiency`, `--power auto|off|manual --power-limit N`, `--no-clock-cap`, `--classic`, `--yes`, `--no-persist`, `--experimental-legacy`, `--reset` (back to factory + remove the boot service).

## Building from source
* **Windows:** `Build_Windows.bat` (Visual Studio Build Tools for the two small C++ helpers, Python + PyInstaller for the app). Without MSVC the prebuilt helpers are kept. Since v3.5.9 the app is built as a folder (`RX9070XT_SweetSpot_Tuner.exe` + `_internal`), never UPX-packed, with version information – self-extracting one-file exes are a common false-positive trigger for antivirus heuristics. Optional code signing: a local `sign_config.bat` (not in git) that sets `SIGN_CMD`.
* **Antivirus warning?** Some scanners (e.g. Malwarebytes "Malware.AI") flag new, unsigned tools that need admin rights and change GPU settings. The source is public, the release has SHA-256 checksums and a VirusTotal link, and you can run the app straight from source: `python app_ui.py` as administrator (or `Start_Tuner.bat` in the source folder).
* **Linux:** `build_linux.sh`.
* **Shaders** (only when you change `shaders/*.comp`): `python shaders/compile_shaders.py` (needs `glslangValidator`) regenerates `rdna4_stress_spirv.h`.
* **Offline engine test** (no GPU needed): `python3 tests/run_sim.py balanced 1` simulates a card and runs the full search (deterministic for a given seed).
* **Checks before a commit:** `verify.ps1` (Windows) or `ruff check . && python3 -m unittest discover -s tests` – the same as GitLab CI.

## Files
| File | Purpose |
|---|---|
| `app_ui.py` | Windows app (tkinter) |
| `autotuner.py` / `autotuner_linux.py` | hardware access + classic fallback search (Windows / Linux) |
| `smart_engine.py` | the shared search algorithm (both platforms); its parts: `engine_runner.py` (running tests, crash guard), `engine_voltage.py` (voltage search, stability check), `engine_vram.py` (memory), `engine_harden.py` (final safety test, AI probe), `engine_power.py` (goal optimizer), `engine_common.py` (presets, limits) |
| `gl_shaders.py`, `windows_logon_script.py` | OpenGL test shaders (Windows + Linux), the Windows sign-in script |
| `check_report.py`, `ui_checks.py` | stability report file, checks of typed-in values |
| `rdna4_stress.cpp`, `shaders/` | the test engine (Vulkan compute + ray queries) |
| `preflight.py` | finds and closes interfering programs |
| `rdna4_adlx_bridge.cpp` / `linux_sysfs_bridge.py` | driver access (AMD ADLX / amdgpu sysfs) |
| `ai_stress.py` | optional AI soak (ROCm + PyTorch) |
| `CREATE_DESKTOP_SHORTCUT.bat` | desktop + Start-menu shortcut with the logo |
| `assets/` | SpawnItems logo (`spawnitems.ico`, `spawnitems_256.png`) |
| `.gitlab-ci.yml`, `pyproject.toml` | CI: code check (ruff), unit tests on Python 3.10–3.13, simulated tuning run, Windows build, (prepared) code signing |
| `docs/QUICKSTART.md`, `docs/QUICKSTART_DE.md`, `docs/FAQ.md` | short guide (English / German), problems & answers |

## Code signing policy

Planned: free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).

* The Windows files of every release (`RX9070XT_SweetSpot_Tuner.exe`, `rdna4_adlx_bridge.exe`, `rdna4_stress.exe`, `rdna4_aiprobe.exe`) are built from this repository by GitLab CI and signed only after a manual approval. *Status: applied for at SignPath Foundation on 2026-12-09, waiting for approval. Until it is approved, releases are unsigned and come with SHA-256 checksums and a VirusTotal link.*
* Committers and reviewers: members of the [spawnitems-group](https://gitlab.com/spawnitems-group) GitLab group.
* Approvers: the project owner.

### Privacy policy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it. The only network access is the optional AI test download (AMD's ROCm wheels from `repo.amd.com`), started by the user with "Set up AI test".

Full release notes: [CHANGELOG.md](CHANGELOG.md).
