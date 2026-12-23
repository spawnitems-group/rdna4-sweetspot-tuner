"""Smart search engine of the RDNA 4 Sweet-Spot Tuner – shared by Windows (autotuner.py) and Linux (autotuner_linux.py).

Idea in one sentence: instead of waiting for a crash, the native test tool `rdna4_stress` counts WRONG RESULTS
(mirror-verified compute, hardware ray tracing and VRAM patterns). The first wrong bit marks the edge, so the search is
fast and precise, and the final values are proven with zero errors under every load pattern.
Since engine 1.1 the screen also runs FP16 matrix chains (WMMA matrix cores when the driver offers them) at partial
load and after load jumps – the pattern that AI / video work stresses first.

Search order (coordinate search – each value is found where the others are already close to final):
  0. Self-check at factory settings (the test itself must be error-free on this system).
  1. Boost-clock cap (Stable/Standard): trims the highest light-load boost bin, where undervolts fail in games.
  2. Core voltage: staircase (20 mV) until the first error, then bisection to 2 mV.
  3. VRAM clock: 25 MHz steps (pattern errors + bandwidth knee), then 5 MHz bisection.
  4. Power limit: goal-aware search (existing auto_power_limit of each platform).
  5. Core voltage refined at the final VRAM clock + power limit, 2 mV steps.
  6. Preset reserve, then hardening: optional AI soak first (fail-fast), full suite (hot) x N, cold boost test.
     Any error -> back off and repeat. Budget exhausted -> NOT STABLE (factory values, nothing persisted).

The platform object (`p`) supplies the hardware access; see REQUIRED_PLATFORM_METHODS below.
"""
import os
import time

from engine_common import (  # noqa: F401  (re-exported: smart_engine.PRESETS, smart_engine.tool_path, ...)
    ENGINE_VERSION,
    REQUIRED_PLATFORM_METHODS,
    PRESETS,
    MAX_HOTSPOT_C,
    HARD_HOTSPOT_C,
    FAN_RAMP_GRACE_S,
    PREHEAT_PLATEAU_C,
    PREHEAT_HOT_C,
    VRAM_STEP_S,
    VRAM_SOAK_DROP_PCT,
    STAIR_MV,
    COLLAPSE_ERRORS,
    STALL_FACTOR,
    HANG_UV_MIN_MV,
    stage_estimates,
    estimate_seconds,
    tool_path,
    manual_vram_test,
    AI_EDGE_RESERVE_MV,
    NO_AI_EXTRA_MV,
    NO_AI_PACK_EXTRA_MV,
    NAVI44_GAME_RESERVE_MV,
    game_reserve_mv,
)
from engine_runner import EngineRunnerMixin
from engine_voltage import EngineVoltageMixin
from engine_vram import EngineVramMixin
from engine_harden import EngineHardenMixin
from engine_power import EnginePowerMixin


class SmartEngine(EngineRunnerMixin, EngineVoltageMixin, EngineVramMixin, EngineHardenMixin, EnginePowerMixin):
    def __init__(self, platform, work_dir, safety_mode, vram_oc=True, use_clock_cap=True,
                 base_vram=2500, vram_max_offset=300, uv_floor=-125, gpu_name="GPU",
                 power_mode="off", goal_cfg=None, manual_power=0, pci_bus=None):
        missing = [m for m in REQUIRED_PLATFORM_METHODS if not hasattr(platform, m)]
        if missing:
            raise RuntimeError("platform lacks " + ", ".join(missing))
        self.p = platform
        self.work_dir = work_dir
        self.tool = tool_path(work_dir)
        self.cfg = dict(PRESETS.get(safety_mode, PRESETS["balanced"]))
        self.mode = safety_mode
        self.vram_oc = vram_oc
        self.use_clock_cap = use_clock_cap
        self.base_vram = int(base_vram)
        # v3.5.27 (real Linux RX 9070 XT logs): Linux amdgpu reports the real GDDR6 clock (half of Windows
        # Adrenalin's effective clock, e.g. 1259 MHz vs 2518 MHz). Scale all VRAM search steps, reserves,
        # hang margins and back-offs by 0.5x on real-clock GPUs so Linux matches Windows granularity.
        self._vram_scale = 0.5 if 0 < self.base_vram < 1800 else 1.0
        self.vram_max = int(base_vram) + int(vram_max_offset)
        self.uv_floor = int(uv_floor)
        self.gpu_name = gpu_name
        raw_bus = pci_bus if pci_bus is not None else getattr(platform, "pci_bus", None)
        try:
            self.pci_bus = int(raw_bus) if raw_bus is not None and int(raw_bus) >= 0 else None
        except Exception:
            self.pci_bus = None
        self.rt_ok = True
        self.mat_args = []           # [] = matrix cores if available, ["--mat-f16"] or ["--no-mat"] after a factory failure
        self.mat_mode = "?"
        self.diag_left = 2           # AI-soak failures that get a native cross-check (is rdna4_stress blind there?)
        self.uv = 0
        self.vram = int(base_vram)
        self.cap = None              # value passed to the bridge (offset or absolute), None = driver default
        self.cap_mhz = 0             # cap expressed as offset for the log
        self.stop = getattr(platform, "stop_event", None)
        self.profile_file = os.path.join(work_dir, "card_profile.json")
        self.result = {}
        self.power_mode = power_mode
        self.goal = goal_cfg or {"label": "Balanced", "pl_mode": "down", "pl_max_pct": 0, "pl_floor_pct": -10, "pl_max_loss": 0.01}
        self.power = int(manual_power) if power_mode == "manual" else 0
        self.pl_result = None

    # ------------------------------------------------------------------------------------------ progress
    # The bar must run smoothly and end exactly at the end. The engine therefore keeps a time plan: every stage has
    # an estimate (from the preset durations + measured tool overhead); remaining = future stages + what is left of
    # the current one. The UI interpolates elapsed / (elapsed + remaining) every 100 ms and never moves backwards.
    def plan(self):
        est = stage_estimates(self.cfg, self.vram_oc, self.power_mode)
        self.stages = ["selfcheck", "clock_cap", "voltage", "vram", "power", "refine", "harden"]
        self.est = est
        self.stage = None
        self.stage_t0 = time.time()

    def enter(self, stage, extra_s=0.0):
        self.stage = stage
        self.stage_t0 = time.time()
        if extra_s:
            self.est[stage] = self.est.get(stage, 0) + extra_s
        self.report()

    def remaining(self):
        if not getattr(self, "stages", None):
            return 0.0
        rem, after = 0.0, self.stage is None
        for s in self.stages:
            if after:
                rem += self.est.get(s, 0)
            elif s == self.stage:
                spent = time.time() - self.stage_t0
                est = self.est.get(s, 0)
                # v3.5.9: a stage that overruns its estimate (retries, back-off) keeps a moving rest instead of 0
                rem += max(est - spent, 0.25 * spent)      # continuous: from 80 % of the estimate on, +25 % of the time spent
                after = True
        return rem

    def report(self):
        try:
            self.p.smart_progress(self.remaining(), self.stage or "")
        except Exception:
            pass

    # ------------------------------------------------------------------------------------------ helpers
    def stopped(self):
        return bool(self.stop is not None and self.stop.is_set())

    def log(self, msg):
        self.p.log(msg)

    def _vstep(self, mhz):
        """Scale an effective-MHz VRAM delta (step, reserve, back-off) to the platform's clock domain."""
        return max(1, int(round(int(mhz) * self._vram_scale)))

    def apply(self, uv=None, vram=None):
        if uv is not None:
            self.uv = int(uv)
        if vram is not None:
            self.vram = int(vram)
        # v3.5.20: the crash in AriGrandeisQT's log came AFTER a test had ended (its marker already removed) – mark the
        # values from the moment they are applied, run() replaces / removes the marker, search() removes a leftover one.
        if (self.vram_oc and self.vram and self.vram > self.base_vram) or (self.uv or 0) < 0:
            self.save_profile(probe={"uv": int(self.uv or 0), "vram": int(self.vram or 0) if self.vram_oc else 0,
                                     "test": "applied (between tests)", "t": time.strftime("%Y-%m-%d %H:%M"),
                                     "ts": int(time.time())})
        self._apply_confirmed = False
        self._apply_confirmed = self.p.smart_apply(self.uv, self.vram if self.vram_oc else None, self.cap) is True
        return self._apply_confirmed

    def run(self, test, seconds, extra=None, label=None, hot=True):
        """v3.5.12 (Reddit, Fphreaky: "screen goes blank and only a restart salvages things" at the first memory step past
        the edge): some cards do not report wrong results past their memory / voltage edge – the driver dies and Windows
        cannot recover (black screen, reboot). Then the next run hung at exactly the same step again. A marker with the
        values under test is written to the card profile before every test and removed after it; a marker left over at
        the next start = that test killed the system (see hang_guard())."""
        if not getattr(self, "_apply_confirmed", True):
            return {"verdict": "unusable", "note": "previous write not confirmed"}
        mark = (self.vram_oc and self.vram and self.vram > self.base_vram) or (self.uv or 0) < 0
        if mark:
            self.save_profile(probe={"uv": int(self.uv or 0), "vram": int(self.vram or 0) if self.vram_oc else 0,
                                     "test": test, "t": time.strftime("%Y-%m-%d %H:%M"), "ts": int(time.time())})
        try:
            return self._run(test, seconds, extra, label, hot)
        finally:
            if mark:
                self.save_profile(probe=None)

    # ------------------------------------------------------------------------------------------ main entry
    def search(self):
        """Returns {"uv", "vram", "cap", "cap_mhz"} or None (not stable / stopped / unusable -> 'reason')."""
        try:
            return self._search()
        finally:
            # v3.5.20: apply() marks values from the moment they are set – the run reached its end, so no leftover marker
            if self.load_profile().get("probe"):
                self.save_profile(probe=None)

    def _search(self):
        if not self.tool:
            self.result = {"reason": "no_tool"}
            return None
        self.hang_guard()
        self.plan()
        self.enter("selfcheck")
        ok = self.selfcheck()
        if ok == "aborted" or self.stopped():
            self.result = {"reason": "stopped"}
            return None
        if ok == "too_hot":
            self.result = {"reason": "too_hot"}
            return None
        if ok is None:
            self.result = {"reason": "unusable"}
            return None
        if not ok:
            self.result = {"reason": "factory_unstable"}
            return None
        if int(getattr(self, "vram_only_min", 0) or 0) > 0:
            return self.vram_only()
        cfg = self.cfg
        self.log(f"Smart search ({cfg['label']}): screen {cfg['screen_s']} s per step | reserve +{cfg['uv_guard']} mV / "
                 f"-{self._vstep(cfg['vram_guard'])} MHz | hardening {cfg['confirm_runs']}x{cfg['confirm_s']} s"
                 f"{' + AI soak %d s' % cfg['ai_s'] if cfg['ai_s'] else ''}")
        self.enter("clock_cap")
        if getattr(self, "boost_limit_stock", False):
            m = self.p.smart_measure(6)               # stock clock under the same load as later (factory values applied)
            self.stock_clk = int(m.get("clock_mhz") or 0)
            self.log(f"Boost limit = stock: stock clock under load {self.stock_clk} MHz – the tuned card will not boost higher.")
        self.setup_clock_cap()
        # 2. voltage
        self.enter("voltage")
        self.log("Step 1/4: core voltage – staircase until the first wrong result, then bisection...")
        self.apply(0, self.base_vram)
        pr_uv = self.preheat("voltage search")
        if pr_uv.get("verdict") == "aborted" or self.stopped():
            self.result = {"reason": "stopped"}
            return None
        b = self.search_uv(0)
        if b is None or self.stopped():
            self.result = {"reason": "stopped" if self.stopped() else "unusable"}
            return None
        self.log(f"[OK] Error-free voltage edge: {b} mV.")
        self.uv = b
        # 3. VRAM
        self.enter("vram")
        self.log("Step 2/4: VRAM clock...")
        vram = self.search_vram()
        self.vram = vram
        if self.stopped():
            self.result = {"reason": "stopped"}
            return None
        # v3.5.11 (owner log 12:22-12:27): the memory search ran with the core at 0 mV (fallback) and found 2858 MHz;
        # the power step then applied -75 mV + 2858 MHz and the measurement hung the driver. Check that combination with
        # the protected hot soak FIRST (subprocess with timeout), before any in-process measurement runs on it.
        if getattr(self, "vram_core_fallback", False) and self.vram_oc and vram > self.base_vram:
            hold, vram = self.combo_soak(min(0, b + 10), vram)
            if hold > min(0, b + 10):
                self.core_soak_min = max(getattr(self, "core_soak_min", -999), hold)
            self.vram = vram
        # 4. power limit (goal-aware) at the current values (+10 mV core headroom)
        self.apply(max(min(0, b + 10), self.core_floor(vram) or -999), vram)
        self.enter("power")
        self.log("Step 3/4: power limit + max clock for the goal...")
        self.search_power()
        if self.stopped():
            self.result = {"reason": "stopped"}
            return None
        # 5. refine the voltage at the final memory clock and power limit
        self.enter("refine")
        self.log("Step 4/4: re-checking the voltage edge at the final VRAM clock, power limit and max clock (2 mV steps)...")
        start = min(0, b + 8)
        b2 = self.search_uv(start, refine=True)
        if self.stopped():
            self.result = {"reason": "stopped"}
            return None
        if b2 is None:
            b2 = b
        if b2 < b:
            # v3.5.9 (Reddit, staticm00nlight: -108 mV with -17 % PL crashed the Stellar Blade demo): with a lower power
            # limit the test load runs at lower clocks, so the edge LOOKS deeper. In a game the card still boosts to full
            # clock in light scenes at that voltage. The re-check may only move the edge UP (safer), never down.
            self.log(f"    -> re-check reached {b2} mV with the final memory clock / power limit – keeping the first edge ({b} mV): "
                     + ("a lower power limit must not buy a deeper undervolt (games boost higher)." if (self.power or 0) < 0
                        else "the re-check may only make the result safer, never deeper."))
            b2 = b
        elif b2 != b:
            self.log(f"    -> edge moved {b} -> {b2} mV with the final memory clock / power limit.")
        self.save_profile(uv_limit=b2, uv_engine=ENGINE_VERSION)
        final_uv = min(0, b2 + int(cfg["uv_guard"]))
        self.log(f"Preset reserve: {b2} mV + {cfg['uv_guard']} mV = {final_uv} mV | VRAM {vram} MHz.")
        # card profile: if hardening had to add extra millivolts last time (same engine + preset), start closer to it
        prof = self.load_profile()
        # own version key per learned value: v3.5.2 stamped "engine" before reading it and reused a 1.1 value (bug)
        learned = prof.get("harden_extra") if prof.get("harden_engine") == ENGINE_VERSION and prof.get("preset") == self.mode else None
        # Log 2026-11-23 14:39: the +30 mV learned in the run BEFORE the FP16 matrix pack existed was added on top of
        # the new, already corrected edge (-76 -> -64 -> -38 mV, +1.3 % efficiency only). With the AI soak the AI edge
        # probe measures the real edge anyway – the shortcut is only used without an AI judge.
        pre_used, pack_add = 0, 0
        if not self.cfg.get("ai_s") and b2 > self.uv_floor + 2:
            add = pack_add = NO_AI_PACK_EXTRA_MV.get(self.mode, 12)
            final_uv = min(0, final_uv + add)
            self.log(f"No AI soak available: +{add} mV extra over the FP16 matrix edge = {final_uv} mV (on the author's card "
                     "PyTorch found errors 12 mV above that edge, and a user's game crashed 24 mV above it; with the AI test "
                     "set up, the edge is measured instead).")
            pre = min(30, max(0, int(learned or 0) - 4))   # v3.5.9: first run without card profile -> learned is None (Reddit crash)
            pre_used = pre
            if pre:
                final_uv = min(0, final_uv + pre)
                self.log(f"Card profile: hardening needed +{learned} mV last time -> starting it at {final_uv} mV "
                         f"(+{pre} mV, 4 mV deeper than last time's result).")
        # Safety net (v3.5.7): the native tests found NO error down to the preset floor and there is no AI judge. Real logs
        # (RX 9070 XT, 4 runs): native clean to -125 mV, AI soak wrong results down to -93 mV. A floor reached without
        # any error is no edge – keep a calibrated extra reserve until the native tests see the AI edge themselves.
        if not self.cfg.get("ai_s") and b2 <= self.uv_floor + 2 and not pre_used:
            extra = NO_AI_EXTRA_MV.get(self.mode, 30)
            final_uv = min(0, final_uv + extra)
            self.log(f"[!] No wrong result down to the preset floor ({self.uv_floor} mV) and no AI soak available -> "
                     f"+{extra} mV extra reserve = {final_uv} mV. On the author's card AI apps produced wrong results "
                     "~35 mV above the floor. With the optional ROCm + PyTorch probe the edge is measured and only a small reserve is needed.")
        floor_core = self.core_floor(vram)
        if floor_core is not None and final_uv < floor_core:
            self.log(f"Combined memory + graphics load needed at least {floor_core} mV -> final voltage {final_uv} -> {floor_core} mV.")
            final_uv = floor_core
        final_uv = self.ai_edge_probe(final_uv)
        if self.stopped():
            self.result = {"reason": "stopped"}
            return None
        game_add = game_reserve_mv(self.mode, self.gpu_name) if final_uv < 0 else 0
        if game_add:
            before = final_uv
            final_uv = min(0, final_uv + game_add)
            self.log(f"Game reserve (RX 9060 XT, {cfg['label']}): {before} mV + {game_add} mV = {final_uv} mV – on a user's "
                     "RX 9060 XT Unreal Engine 5 games needed 20 mV more than the tested edge + Standard reserve.")
        self.limit_boost_to_stock(final_uv, vram)
        # v3.5.11 (owner logs 11:12 Standard vs 12:45 Maximum): Standard ended at -67 mV although its hot VRAM soak only
        # ran with the core at -65 mV; Maximum then showed that this card fails the same combined load at -67 mV. Any final
        # voltage deeper than the deepest soaked core gets the soak at the final values too (also at the factory clock).
        soaked = getattr(self, "soaked_core", None)
        combo = (bool(getattr(self, "vram_core_fallback", False)) and self.vram_oc and vram > self.base_vram) or \
            (soaked is not None and final_uv < soaked)
        self.enter("harden", extra_s=(int(self.cfg.get("vram_soak_min", 1)) + 1) * 64 if combo else 0)
        if combo:
            final_uv, vram = self.combo_soak(final_uv, vram)
        start_hard = final_uv
        res = self.harden(final_uv, vram)
        if res is None:
            self.result = {"reason": "stopped" if self.stopped() else ("too_hot" if getattr(self, "too_hot", False) else "not_stable")}
            return None
        if getattr(self, "_harden_fans", False):      # v3.5.19: only when the HARDENING needed the boost (not the goal grid)
            self.log("[i] The hardening passed with the fans at full speed (the normal fan curve reached the hotspot limit). "
                     "In long, heavy games keep an eye on the hotspot; better airflow or Quiet & cool gives more margin.")
        self.result = {"uv": res[0], "vram": res[1], "cap": self.cap, "cap_mhz": self.cap_mhz,
                       "edge_uv": b2, "rt": self.rt_ok, "power": self.power, "pl_result": self.pl_result}
        # learned extra = how far above "edge + reserve" the result had to be. If the hardening passed right away at a
        # value that was already shifted up, the real need may be smaller -> 4 mV less next time (no ratchet upwards;
        # the old formula stored the shift itself and grew with every run).
        base = min(0, b2 + int(cfg["uv_guard"]) + pack_add + game_add)
        need = res[0] - start_hard
        learned_new = (start_hard - base) + need if need > 0 else max(0, (start_hard - base) - 4)
        self.save_profile(final_uv=res[0], final_vram=res[1], harden_engine=ENGINE_VERSION, preset=self.mode,
                          harden_extra=max(0, int(learned_new)))
        self.stage = None
        self.stages = []
        self.report()
        return self.result
