"""Constants and helpers of the smart engine (split out of smart_engine.py in v3.5.33, values unchanged)."""
import json
import os
import subprocess
import time

ENGINE_VERSION = "1.8"   # bump whenever the screen changes: card-profile hints are only reused with the same version

# Platform contract – autotuner.py and autotuner_linux.py both implement these:
REQUIRED_PLATFORM_METHODS = (
    "log",                  # log(msg)
    "smart_apply",          # smart_apply(uv_mv, vram_mhz|None, clock_cap|None) -> bool  (power limit is kept by the platform)
    "smart_reset",          # smart_reset() -> factory values, then the platform re-applies its power limit if any
    "smart_status",         # smart_status() -> {"power_w", "gpu_mhz", "hotspot_c"} (missing keys allowed)
    "smart_driver_reset_since",  # smart_driver_reset_since(epoch_seconds) -> bool (TDR / amdgpu GPU reset seen)
    "smart_clock_cap_info",  # -> {"supported": bool, "mode": "offset"|"absolute", "min", "max", "default"} or {}
    "smart_set_power",      # smart_set_power(pct) -> bool; the platform remembers it and re-applies it after resets
    "smart_measure",        # smart_measure(seconds) -> {"ok", "gflops", "power_w", "clock_mhz"} under a realistic 3D-like cross load
    "smart_ai_soak",        # smart_ai_soak(seconds) -> ("pass"|"fail"|"skip"|"thermal", text)
    "smart_cooldown",       # smart_cooldown(target_c, max_wait_s) – idle until the hotspot is below target_c
    "smart_progress",       # smart_progress(remaining_s, stage) – remaining time of the whole engine run (for a smooth bar)
)

# Preset tuning of the engine. Keys match SAFETY_PROFILES ("rock_solid" is shown as "Stable").
PRESETS = {
    "rock_solid": {"label": "Stable", "screen_s": 12, "confirm_s": 240, "confirm_runs": 2, "uv_guard": 20,
                   "vram_guard": 75, "vram_fill": 90, "vram_soak_min": 3, "preheat_s": 120, "clock_cap": -100, "cold_boost_s": 20, "ai_s": 120,
                   "rounds": 8, "backoff_mv": 6, "refine_step": 2},
    "balanced": {"label": "Standard", "screen_s": 9, "confirm_s": 120, "confirm_runs": 1, "uv_guard": 12,
                 "vram_guard": 50, "vram_fill": 85, "vram_soak_min": 2, "preheat_s": 90, "clock_cap": -50, "cold_boost_s": 15, "ai_s": 60,
                 "rounds": 8, "backoff_mv": 5, "refine_step": 2},
    "aggressive": {"label": "Aggressive", "screen_s": 7, "confirm_s": 60, "confirm_runs": 1, "uv_guard": 5,
                   "vram_guard": 25, "vram_fill": 80, "vram_soak_min": 1, "preheat_s": 60, "clock_cap": 0, "cold_boost_s": 10, "ai_s": 0,
                   "rounds": 6, "backoff_mv": 4, "refine_step": 2},
}
# v3.5.31 (owner PC 2026-12-08 20:06: blue screen 0x116 VIDEO_TDR_FAILURE during a COLD boot, before sign-in, at
# -57 mV / 2793 MHz VRAM; 2768 / 2743 MHz had run for days): the AMD driver restores the tuned values itself at boot,
# so the memory clock must also hold cold, at idle and through the boot-time clock switches - the tuner can only test
# it hot. Every preset's VRAM reserve is +25 MHz larger (Stable 75, Standard 50, Aggressive 25 MHz below the hot edge).
MAX_HOTSPOT_C = 94.0
# v3.5.27 (Reddit yaagocruuz1, compact RX 9070 XT Reaper / Zero-RPM & FanControl ramp-up): brief 2-3 s spikes
# at the start of a sudden full-load test happen before fans finish spinning up. Allow a 6 s ramp-up grace window
# at 94-99 °C (5 consecutive hits ~3.5 s), steady-state 3 hits (~2.0 s), while keeping an immediate hard cutoff
# at HARD_HOTSPOT_C (100 °C, 2 hits ~1.4 s — still 10 °C below RDNA 4 TjMax).
HARD_HOTSPOT_C = 100.0
FAN_RAMP_GRACE_S = 6.0
# v3.5.8 "hot testing" (owner 23:22: components must be hot for the whole test, zero VRAM errors for users). Real log
# 23:03: the VRAM steps ran at ~45 W with a cold card, and the warm bandwidth then fell 665 -> 656 GB/s at the edge
# found cold. Every phase is now preheated to the thermal plateau and the VRAM test heats continuously (rdna4_stress 1.8).
PREHEAT_PLATEAU_C = 1.0      # rise per 10 s chunk below this = plateau reached
PREHEAT_HOT_C = 86.0         # or the hotspot is already this hot
VRAM_STEP_S = 8              # VRAM search step (was 5 s): long enough for a hot, settled bandwidth number
VRAM_SOAK_DROP_PCT = 1.0     # hot VRAM soak: a bandwidth drop above this = GDDR error-correction retries -> lower clock
STAIR_MV = 20
# v3.5.20 (Reddit, AriGrandeisQT, RX 9070 XT, v3.5.19 Balanced / Maximum: "computer restarting a few minutes after the
# software is working on it"): the 8 s VRAM step at 2818 MHz took 75 s and returned 1,812,326 wrong results, all counted
# in the graphics heater (which reads its data from the same VRAM). The engine took that as "core voltage x memory clock"
# and bisected right next to it (2803 MHz) -> Windows rebooted. A count this large or a test that stalls is a collapse of
# the memory / driver, never a marginal undervolt: reset at once, no probing next to it, remember it as unsafe.
COLLAPSE_ERRORS = 10000      # wrong results in one test from which on it counts as a collapse
STALL_FACTOR = 3.0           # a test running longer than 3x its length + 20 s = the GPU stalled
# v3.5.21 (Reddit, AriGrandeisQT, v3.5.20 log 2026-11-30 20:15: the whole PC restarted at the -40 mV step, the same card
# had run clean down to -135 mV the day before; his v3.5.19 run with memory OC off then ended at 0 mV): a restart that
# close to the factory voltage is not an undervolt edge – it points to the power supply (protection trips on the test's
# load jumps) or the system. Before, every such restart became a permanent "voltage search stops at X+10 mV" in
# card_profile.json, and a few random restarts ratcheted the result towards 0 mV.
HANG_UV_MIN_MV = -45         # restarts at -44 mV or milder (e.g. the -20 / -40 mV staircase steps) are not stored as a voltage edge


def stage_estimates(cfg, vram_oc, power_mode):
    """Seconds per stage (preset durations + ~4 s per tool call for start-up, calibration and telemetry)."""
    c, o = cfg, 4.0
    return {"selfcheck": 20 + o + 6 + o + (30 if c["ai_s"] else 0),
            "clock_cap": 2,
            "voltage": c["preheat_s"] * 0.6 + 8 * (c["screen_s"] + o) + 3 * c["screen_s"] + o,
            "vram": (c["preheat_s"] * 0.6 + 13 * (VRAM_STEP_S + o) + 2 * (20 + o) + c["vram_soak_min"] * 64) if vram_oc else 0,
            "power": (20 + 10 * (2 * 6 + 3)) if power_mode == "auto" else 0,    # v3.5.12 goal optimizer: ~8 grid + 2 refine points
            "refine": 5 * (c["screen_s"] + o) + 3 * c["screen_s"] + o + (25 if c["ai_s"] else 0),
            "harden": c["preheat_s"] * 0.3 + c["confirm_runs"] * (c["confirm_s"] + 5) + 15 + c["cold_boost_s"] + 12 + o + (c["ai_s"] + 10 + 40 if c["ai_s"] else 0)}   # + idlejump + AI probe (15-60 s)


def estimate_seconds(safety_mode, vram_oc=True, power_mode="off"):
    return sum(stage_estimates(PRESETS.get(safety_mode, PRESETS["balanced"]), vram_oc, power_mode).values())


def tool_path(work_dir):
    p = os.path.join(work_dir, "rdna4_stress.exe" if os.name == "nt" else "rdna4_stress")
    return p if os.path.isfile(p) else None


def manual_vram_test(work_dir, minutes, log, reset_since=None, stop=None, fill=85, strict_bw=False, extra_args=None):
    """Manual VRAM test (Reddit request): only the VRAM pattern test at the CURRENT settings, for a chosen time, in
    1-minute blocks. Reports pattern errors, driver resets and the GPU-timed bandwidth per minute – a falling bandwidth
    means GDDR6 error correction (retries) or memory retraining, which also causes the big transients that end in
    driver timeouts. Settings are not changed. Returns True if clean."""
    tool = tool_path(work_dir)
    if not tool:
        log("[X] rdna4_stress not found next to the program – run Build_Windows.bat / build_linux.sh.")
        return False
    minutes = max(1, int(minutes))
    log(f"VRAM test: {minutes} min at the current settings, {fill} % of the free VRAM, pattern test + GPU-timed bandwidth per minute...")
    t0, bws, ok = time.time(), [], True
    for m in range(1, minutes + 1):
        if stop is not None and stop.is_set():
            log("Stopped."); break
        try:
            cmd = [tool, "--test", "vram", "--seconds", "60", "--fill", str(fill), "--quiet"] + [str(a) for a in (extra_args or [])]
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=200,
                               creationflags=0x08000000 if os.name == "nt" else 0)
            d = json.loads((p.stdout.strip().splitlines() or ["{}"])[-1])
        except Exception as e:
            log(f"[X] Minute {m}: test did not finish ({e}) – driver hang/reset = VRAM or voltage unstable."); ok = False; break
        bw, err = float(d.get("vram_gbps") or 0), int(d.get("errors") or 0)
        if bw:
            bws.append(bw)
        drop = (bws[0] - bw) / bws[0] * 100 if bws and bw else 0.0
        log(f"Minute {m}/{minutes}: {'[X] ' + str(err) + ' pattern errors' if err else 'no errors'} | {bw:.1f} GB/s"
            + (f" ({-drop:+.1f} % vs. minute 1)" if m > 1 and bw else "") + (f" | PCIe errors {d.get('pcie_errors')}" if d.get("pcie_errors") else ""))
        if err or d.get("device_lost") or d.get("hang"):
            ok = False; break
        if strict_bw and m >= 2 and bw and bws and drop > VRAM_SOAK_DROP_PCT:
            log(f"[X] Minute {m}: bandwidth fell by {drop:.1f} % vs. minute 1 (GDDR6 ECC retries) – stopping early.")
            ok = False; break
        if reset_since is not None:
            try:
                if reset_since(t0):
                    log("[X] Windows/Linux logged a GPU driver reset during the test."); ok = False; break
            except Exception:
                pass
    if bws and ok:
        spread = (max(bws) - min(bws)) / max(bws) * 100
        if strict_bw and (bws[0] - min(bws)) / bws[0] * 100 > VRAM_SOAK_DROP_PCT:
            log(f"[X] Bandwidth fell by {(bws[0] - min(bws)) / bws[0] * 100:.1f} % while the memory got hot – GDDR6 error-correction "
                "retries (the data was repaired, but this is the edge where games stutter and drivers time out).")
            ok = False
        elif (bws[0] - min(bws)) / bws[0] * 100 > 1.5:
            log(f"[!] Bandwidth fell by {(bws[0] - min(bws)) / bws[0] * 100:.1f} % during the test (no wrong data) – typical for GDDR6 "
                "error-correction retries or retraining when the memory gets warm. Lower the VRAM clock by 25 MHz and test again.")
        else:
            log(f"[OK] VRAM clean for {len(bws)} min, bandwidth stable ({min(bws):.1f}–{max(bws):.1f} GB/s, spread {spread:.1f} %).")
    return ok


# Reserve after a MEASURED AI edge (ROCm probe found the first error and the first clean value): small, because the
# edge is known. Without the AI probe the native tests miss the HIP-only weak spot (2026-11-22 diagnosis: native clean
# to -125 mV, PyTorch 768 matmul wrong down to ~-85 mV on an RX 9070 XT) -> a larger extra reserve when the native
# search hits the preset floor without any error. Owner rule: Stable must never be unstable.
AI_EDGE_RESERVE_MV = {"rock_solid": 10, "balanced": 5, "aggressive": 0}
NO_AI_EXTRA_MV = {"rock_solid": 35, "balanced": 25, "aggressive": 10}
# Log 2026-11-23 15:37: FP16 matrix pack edge -94 mV, AI probe FAIL at -82 (= pack edge + 12 reserve), PASS at -77 / -72;
# the native diag at -82 did not see it. Without an AI judge the pack edge needs this much more than the preset reserve.
# v3.5.17 (Reddit staticm00nlight, v3.5.14 + v3.5.16, Efficiency/Standard, no AI test, RX 9070 XT running at 93-98 °C):
# FP16 matrix edge -110 mV + 12 + 12 = -86 mV failed Stellar Blade twice (-87 in v3.5.14); his older -62 mV run was
# game-stable. Without an AI judge the game edge can sit >24 mV above the pack edge -> doubled (provisional, collect logs).
NO_AI_PACK_EXTRA_MV = {"rock_solid": 36, "balanced": 24, "aggressive": 12}   # owner 21:44: +25 Standard until the graphics test (rdna4_stress gfx) is validated – Reddit game crashes on v3.4.8
# v3.5.19 game reserve (Reddit GreenManStrolling, RX 9060 XT, goal Balanced: the tuner gave -50 mV in v3.5.14 AND v3.5.17,
# Unreal Engine 5 games crashed at -50 and -40 mV, stable at -30 mV): the native tests (and the AI judge) measure compute
# / AI edges – on the smaller Navi 44 die UE5 (shader-compile bursts + sudden full load) needed 20 mV more than Standard
# gave. Applied on top of every other reserve, after the AI edge probe. Stable already keeps +20 mV more than Standard
# (+8 preset reserve, +12 without AI judge) -> only a small extra there. No such report for the RX 9070 (XT) so far.
# Provisional: collect logs; lower again when the graphics test catches the UE5 edge on its own.
# v3.5.23 (same user, v3.5.22 run: edge -57 -> result -1 mV): his own tests confirm it – Infinity Nikki (UE5) crashes in
# menus / on Alt-Tab at -50 mV even with -400 MHz max clock (so not the top boost clock), -20 mV unstable, -10 mV ok. The
# stacked reserve was right for this card; the FP16 edge (-57 / -74 / -86 in three runs) does not predict this light-load
# / transition failure. Kept as is.
NAVI44_GAME_RESERVE_MV = {"rock_solid": 5, "balanced": 20, "aggressive": 10}


def game_reserve_mv(mode, gpu_name):
    """Extra core-voltage reserve for games (UE5) in mV for a preset and GPU name (only the RX 9060 XT / Navi 44 so far)."""
    return NAVI44_GAME_RESERVE_MV.get(mode, 20) if "9060" in str(gpu_name or "") else 0
