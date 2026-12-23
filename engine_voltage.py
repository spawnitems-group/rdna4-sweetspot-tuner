"""Smart engine, part 2: boost-clock cap, core-voltage search and validation (split out of smart_engine.py in v3.5.33, code unchanged)."""
import time

from gpu_evidence import outcome

from engine_common import (  # noqa: F401
    ENGINE_VERSION,
    MAX_HOTSPOT_C,
    STAIR_MV,
)


class EngineVoltageMixin:
    def limit_boost_to_stock(self, uv, vram):
        """Option "never boost above stock" (Reddit: an undervolt raised the boost 3231 -> 3354 MHz and a game that
        already needed a downclock at stock crashed faster). Measures the tuned clock under the same load as at
        factory and lowers the max-frequency offset by the difference. Saves power and heat without extra clock risk."""
        stock = int(getattr(self, "stock_clk", 0) or 0)
        if not stock:
            return
        info = self.p.smart_clock_cap_info() or {}
        if not info.get("supported"):
            self.log("Boost limit = stock: the driver offers no max-frequency control – skipped.")
            return
        for _ in range(3):
            self.apply(uv, vram)
            m = self.p.smart_measure(6)
            clk = int(m.get("clock_mhz") or 0)
            over = clk - stock
            if not clk or over <= 15:
                self.log(f"Boost limit = stock: tuned clock {clk} MHz vs stock {stock} MHz – OK (cap {self.cap_mhz:+d} MHz).")
                return
            want = int(self.cap_mhz or 0) - int(round(over / 10.0) * 10)
            if info.get("mode") == "offset":
                val = max(int(info.get("min", want)), want)
            else:
                val = int(info.get("default", 0)) + want
                val = max(int(info.get("min", val)), min(int(info.get("max", val)), val))
            self.cap, self.cap_mhz = val, want
            self.log(f"Boost limit = stock: tuned clock {clk} MHz is {over} MHz above stock -> max-frequency offset {want:+d} MHz.")
        self.apply(uv, vram)

    def setup_clock_cap(self):
        want = int(self.cfg["clock_cap"])
        if not self.use_clock_cap or want == 0:
            self.log("Boost-clock cap: off (driver default).")
            return
        info = self.p.smart_clock_cap_info() or {}
        if not info.get("supported"):
            self.log("Boost-clock cap: not available on this GPU/driver – skipped.")
            return
        if info.get("mode") == "offset":
            val = max(int(info.get("min", want)), want)
        else:
            val = int(info.get("default", 0)) + want
            val = max(int(info.get("min", val)), min(int(info.get("max", val)), val))
        self.cap, self.cap_mhz = val, want
        self.apply()
        self.log(f"Boost-clock cap: {want:+d} MHz on the highest boost bin – light-load spikes (menus, cutscenes) are "
                 "where undervolts crash; this costs typically < 1 % fps.")

    def screen(self, uv, mult=1.0, cool_retry=True):
        if not self.apply(uv):
            # v3.5.34: distinguish a real driver range rejection ("below driver minimum") from a transient bridge
            # failure / crash (log 2026-12-12 17:21:05: ADLX crash at -106 mV was mislabeled as driver minimum!).
            if getattr(self.p, "last_apply_rejected", True):
                return {"verdict": "rejected", "note": "voltage rejected by the driver (below its minimum)"}
            err = getattr(self.p, "last_apply_error", "bridge error")
            self.log(f"    -> {uv} mV: driver bridge error ({err}) – resetting and retrying once...")
            self.p.smart_reset()
            if not self.apply(uv):
                if getattr(self.p, "last_apply_rejected", False):
                    return {"verdict": "rejected", "note": "voltage rejected by the driver (below its minimum)"}
                return {"verdict": "crash", "note": f"driver bridge error: {getattr(self.p, 'last_apply_error', err)}"}
        time.sleep(0.4)
        r = self.run("screen", self.cfg["screen_s"] * mult)
        if r["verdict"] == "thermal" and cool_retry and not self.stopped():
            # v3.5.19: a hotspot stop in the staircase / bisection is a cooling limit, not a wrong result. Before, it ended
            # the staircase (edge = last value, no bisection) or counted as "bad" in the bisection (edge too shallow).
            self.log(f"    -> {uv} mV: hotspot limit reached ({self.short(r)}) – cooling down and repeating this step once...")
            self.p.smart_cooldown(65.0, 60)
            self.apply(uv)
            time.sleep(0.4)
            r = self.run("screen", self.cfg["screen_s"] * mult)
        return r

    def search_uv(self, start=0, refine=False):
        """Staircase down until the first error, then bisection. Returns the deepest error-free offset."""
        cfg = self.cfg
        good = start
        bad = None
        step = cfg["refine_step"] if refine else STAIR_MV
        budget = 12 if refine else 40            # refine walks at most 24 mV further
        prof = self.load_profile()
        if not refine and prof.get("uv_limit") and prof["uv_limit"] < -30 and prof.get("uv_engine") == ENGINE_VERSION:
            hint = min(-10, int(prof["uv_limit"]) + 20)
            self.log(f"Card profile: last limit {prof['uv_limit']} mV -> starting the search at {hint} mV.")
            r = self.screen(hint)
            if r["verdict"] == "pass":
                good, step = hint, 10
            else:
                self.log(f"    -> {hint} mV: {self.short(r)} – profile outdated, searching from 0 mV.")
        while not self.stopped() and budget > 0:
            budget -= 1
            nxt = max(self.uv_floor, good - step)
            if nxt >= good:
                break
            r = self.screen(nxt)
            self.log(f"Voltage {nxt} mV: {'[OK] ' if r['verdict'] == 'pass' else '[X] '}{self.short(r)}")
            if r["verdict"] == "pass":
                good = nxt
                if nxt <= self.uv_floor:
                    self.log(f"    -> preset floor {self.uv_floor} mV reached without errors.")
                    break
                continue
            if r["verdict"] == "rejected":
                self.log(f"    -> driver minimum reached - {good} mV is the deepest value it accepts.")
                self.apply(good)
                break
            if r["verdict"] in ("unusable", "aborted"):
                return None
            if r["verdict"] == "thermal":
                self.log("[!] Hotspot limit reached – improve cooling / fan curve. Keeping the last good value.")
                break
            bad = nxt
            break
        # bisection between good and bad to 2 mV
        while bad is not None and good - bad > 2 and not self.stopped():
            mid = (good + bad) // 2
            if mid >= good:
                mid = good - 1
            r = self.screen(mid, mult=2.0)        # near the edge errors need longer (AI soak: −93 mV failed after ~35 s)
            self.log(f"Voltage {mid} mV: {'[OK] ' if r['verdict'] == 'pass' else '[X] '}{self.short(r)}")
            if r["verdict"] == "pass":
                good = mid
            elif r["verdict"] in ("aborted", "unusable"):
                break
            elif r["verdict"] == "thermal":
                self.log(f"[!] Hotspot limit reached again at {mid} mV – keeping {good} mV (cooling limit, not a voltage error).")
                break
            else:
                bad = mid
        # confirmation: a marginal value can pass once by luck
        hot_confirm_retried = False
        for _ in range(6):
            if self.stopped() or good >= 0:
                break
            r = self.screen(good, mult=3.0, cool_retry=False)      # the confirmation has its own cool-down retry below
            if r["verdict"] == "pass":
                self.log(f"[OK] {good} mV confirmed with a 3x longer screen ({self.short(r)}).")
                break
            if r["verdict"] == "thermal":
                if not hot_confirm_retried:
                    hot_confirm_retried = True
                    self.log(f"    -> {good} mV hit hotspot limit during confirmation ({self.short(r)}) – cooling down and retrying once...")
                    self.p.smart_cooldown(65.0, 60)
                    continue
                self.log(f"[!] Hotspot limit reached again during confirmation ({self.short(r)}) – keeping {good} mV (cooling limit, not a voltage error).")
                break
            self.log(f"    -> {good} mV failed the confirmation ({self.short(r)}) -> {good + 2} mV")
            good = min(0, good + 2)
        # v3.5.8: focused FP16 matrix pack at the edge (hot). Protects every user, also without ROCm/PyTorch.
        if refine and getattr(self, "matrix_edge", None) is not None and good < self.matrix_edge - 4:
            self.log(f"    -> FP16 matrix edge of the first pass was {self.matrix_edge} mV – checking from {self.matrix_edge - 4} mV.")
            good = self.matrix_edge - 4                  # saves 3-4 steps (~2 min); still tested, not assumed
        for _ in range(10):
            if self.stopped() or good >= 0:
                break
            hit = self.matrix_pack(good)
            if self.stopped():
                break
            if not hit:
                self.log(f"[OK] {good} mV clean in the focused FP16 matrix tests (AI cycles, matrix cores, GEMM).")
                break
            self.log(f"    -> FP16 matrix tests found wrong results at {good} mV ({', '.join(hit)}) -> {min(0, good + 5)} mV")
            good = min(0, good + 5)
        self.matrix_edge = good
        return good

    def validate(self, uv=0, vram=None, power=None, cap=None, minutes=10, label="factory settings"):
        """Stability check of FIXED values – nothing is searched (v3.5.8, features suggested by Kad-ffs: stock validation
        and manual validation). The values are applied, the card is preheated, then every load pattern runs hot in a loop
        (mixed screen, full suite, near-full VRAM, game load with spikes, AI probe if hipBLASLt/ROCm is there) until the
        time is up or the first wrong result; at the end a cold-boost test. Returns {"ok": True|False|None, "why", "rounds"}."""
        if not self.tool:
            return {"ok": None, "why": "test engine rdna4_stress missing", "rounds": 0}
        self.hang_guard()
        self.check_tests = {}
        self._validating = True
        self.check_ai = "not run"
        self.check_writes = "not confirmed"
        self.check_readbacks = []
        self.covered = set()
        try:
            result = self._validate_body(uv=uv, vram=vram, power=power, cap=cap, minutes=minutes, label=label)
            result.update(coverage=len(self.covered), ai=self.check_ai, cap=cap,
                          writes=self.check_writes, readbacks=self.check_readbacks)
            return result
        finally:
            self._validating = False
            if self.load_profile().get("probe"):
                self.save_profile(probe=None)

    def _validate_body(self, uv=0, vram=None, power=None, cap=None, minutes=10, label="factory settings"):
        minutes = max(2, min(240, int(minutes)))
        self.stages = ["selfcheck", "check"]
        self.est = {"selfcheck": 60, "check": minutes * 60 + self.cfg["preheat_s"] * 0.6 + self.cfg["cold_boost_s"] + 60}
        self.stage, self.stage_t0 = None, time.time()
        self.enter("selfcheck")
        self.vram_oc, self.cap = False, None
        ok = self.selfcheck()
        if ok == "aborted" or self.stopped():
            return {"ok": None, "why": "stopped", "rounds": 0}
        if ok == "too_hot":
            return {"ok": None, "why": f"the hotspot reached {MAX_HOTSPOT_C:.0f} °C already at factory settings – improve cooling", "rounds": 0}
        if ok is None:
            return {"ok": None, "why": "the stress tool is not usable on this driver", "rounds": 0}
        if not ok:
            return {"ok": False, "why": "wrong results already at FACTORY settings (self-check)", "rounds": 0, "factory": True}
        self.enter("check")
        self.vram_oc = vram is not None
        self.cap = cap
        if self.apply(int(uv or 0), int(vram) if vram is not None else self.base_vram) is not True:
            return {"ok": None, "why": getattr(self.p, "last_apply_error", "") or "profile not confirmed", "rounds": 0}
        if power is not None and self.p.smart_set_power(int(power)) is not True:
            return {"ok": None, "why": "power limit not confirmed", "rounds": 0}
        self.check_writes = "voltage" + (", memory" if vram is not None else "") + (
            ", clock" if cap is not None else "") + (", power" if power is not None else "")
        if minutes < 5:
            self.log("[CHECK] Partial check only. A complete stability verdict requires at least five minutes.")
        confirm = getattr(self.p, "confirm_profile", None)
        def confirmed():
            if not confirm:
                return False
            ok = confirm(int(uv or 0), vram, cap)
            self.check_readbacks[1:] = [getattr(self.p, "check_readback", "unavailable")]
            return ok is True
        if not confirmed():
            return {"ok": None, "why": "profile readback mismatch", "rounds": 0}
        self.log(f"Stability check of {label}: {int(uv or 0):+d} mV | VRAM {vram or self.base_vram} MHz | power limit "
                 f"{int(power or 0):+d} %{' | clock cap ' + str(cap) if cap is not None else ''} – {minutes} min, every load hot ...")
        pr = self.preheat("stability check")
        if pr["verdict"] == "thermal" and self.p.smart_cooldown(70, 60) is True:
            if not confirmed():
                return {"ok": None, "why": "profile changed during cooldown", "rounds": 0}
            pr = self.preheat("stability check retry")
        if pr["verdict"] != "pass":
            return self._check_fail("preheat (game load)", pr, 0)
        plan = [("screen", "mixed screen (boost, load jumps, AI cycles, RT)", max(20, self.cfg["screen_s"] * 3), []),
                ("suite", "full suite (all engines)", 120, []),
                ("varload", "variable load sweep (15-100 % V/F curve)", 30, []),
                ("vram", "graphics memory (near-full)", 60, ["--fill", self.cfg["vram_fill"]]),
                ("gfxburst", "game load with frame-time spikes", 30, []),
                ("ai", "AI probe (hipBLASLt FP16/FP8/INT8 / PyTorch)", 30, None)]
        t_end, rounds, hot, ai = time.time() + minutes * 60, 0, [], None
        required = {test for test, _, _, _ in plan if test != "ai"} | {"boost", "idlejump"}

        def tally(name, r, verdict=None, text="", minimum=0):
            t = self.check_tests.setdefault(name, {"runs": 0, "passed": 0, "errors": 0, "hot_max": 0, "clk_max": 0,
                                                   "pwr_max": 0, "gbps_min": 0, "gbps_max": 0, "seconds": 0, "last": ""})
            v = verdict or r.get("verdict")
            t["min_seconds"] = max(minimum, t.get("min_seconds", 0))
            t["checks"] = t.get("checks", 0) + int(r.get("checks") or 0)
            t["runs"] += 1
            t["passed"] += v == "pass"
            t["errors"] += int(r.get("errors") or 0) if v in ("fail", "crash") else 0
            t["hot_max"] = max(t["hot_max"], round(r.get("hot_max") or 0))
            t["clk_max"] = max(t["clk_max"], int(r.get("clk_max") or 0))
            t["pwr_max"] = max(t["pwr_max"], round(r.get("pwr_avg") or 0))
            t["seconds"] += float(r.get("elapsed") or 0)
            if r.get("vram_gbps"):
                g = float(r["vram_gbps"])
                t["gbps_min"] = min(t["gbps_min"] or g, g)
                t["gbps_max"] = max(t["gbps_max"], g)
            t["last"] = text or (v if v != "fail" else self.short(r))
        def stage(test, name, sec, minimum, extra=None):
            for attempt in range(2):
                if self.stopped():
                    return {"ok": None, "why": "stopped", "rounds": rounds}
                if not confirmed():
                    return {"ok": None, "why": f"{name}: profile readback mismatch", "rounds": rounds}
                r = self.run(test, sec, extra, hot=test != "idlejump")
                if r.get("verdict") == "pass" and outcome(r.get("rc"), r, test, sec, self.pci_bus) != "pass":
                    r = dict(r, verdict="unusable", note="missing, short or mismatched stress result")
                tally(name, r, minimum=minimum, text="partial" if r["verdict"] == "pass" and sec < minimum else "")
                if r.get("hot_max"):
                    hot.append(r["hot_max"])
                self.log(f"    {name}: {self.short(r)}")
                if r["verdict"] == "thermal" and not attempt:
                    if self.p.smart_cooldown(55 if test in ("boost", "idlejump") else 70, 60) is True:
                        continue
                if r["verdict"] != "pass":
                    return self._check_fail(name, r, rounds)
                if sec >= minimum:
                    self.covered.add(test)
                return None

        while time.time() < t_end and not self.stopped():
            finished = True
            for test, name, minimum, extra in plan:
                remaining = int(t_end - time.time())
                if test == "ai":
                    if remaining <= 0 or ai is False:
                        continue
                    if not confirmed():
                        return {"ok": None, "why": "profile readback mismatch before AI", "rounds": rounds}
                    v, text = self.ai_probe(min(minimum, max(10, remaining)))
                    self.check_ai = f"{v} ({text or 'optional'})"
                    if v == "skip":
                        ai = False
                        self.log(f"    AI probe skipped ({text or 'unavailable'}).")
                        continue
                    ai = True
                    tally(name, {}, v, text)
                    if v != "pass":
                        return self._check_fail(name, {"verdict": v}, rounds, text)
                    continue
                if remaining <= 0 or self.stopped():
                    finished = False
                    break
                sec = min(minimum, max(10, remaining))
                failure = stage(test, name, sec, minimum, extra)
                if failure:
                    return failure
                if sec < minimum:
                    finished = False
                    break
            if finished:
                rounds += 1
            else:
                break
        if self.stopped():
            return {"ok": None, "why": "stopped", "rounds": rounds}
        if self.p.smart_cooldown(55, 90) is not True:
            return {"ok": None, "why": "cooldown not confirmed", "rounds": rounds}
        for test, name, sec in (("boost", "cold boost (idle -> light load, highest clock)", self.cfg["cold_boost_s"]),
                                ("idlejump", "deep idle -> load jump (Alt-Tab / menus)", min(18, max(10, self.cfg["cold_boost_s"])))):
            failure = stage(test, name, sec, sec)
            if failure:
                return failure
        if not confirmed():
            return {"ok": None, "why": "profile changed during check", "rounds": rounds}
        missing = sorted(required - self.covered)
        if self.stopped() or minutes < 5 or missing or not rounds:
            return {"ok": None, "why": f"Partial check ({len(self.covered)}/7). Missing: {', '.join(missing) or 'full round'}",
                    "rounds": rounds}
        return {"ok": True, "why": "", "rounds": rounds, "hot_max": round(max(hot or [0]))}

    def _check_fail(self, name, r, rounds, text=""):
        if r.get("verdict") not in ("fail", "crash"):
            return {"ok": None, "why": f"{name}: {text or self.short(r)} ({len(self.covered)}/7)", "rounds": rounds}
        return {"ok": False, "why": f"{name}: {text or self.short(r)}", "rounds": rounds, "verdict": r.get("verdict")}

    def core_floor(self, vram):
        """Lowest allowed final core voltage. vram_core_min (graphics-only errors during the memory search) only binds
        when the memory is actually overclocked – at the factory memory clock that combination never runs."""
        f = getattr(self, "core_soak_min", None)
        g = getattr(self, "vram_core_min", None)
        if g is not None and vram and vram > self.base_vram:
            f = g if f is None else max(f, g)
        return f

    def max_core_raises(self):
        """+10 mV steps the memory search may add to the core hold for graphics-only errors. Every step raises the floor
        of the final voltage (more memory clock, less undervolt): Performance goal 2 steps, Balanced / Efficiency 1 –
        there the undervolt is worth more than the last memory megahertz."""
        return 2 if (self.goal or {}).get("pl_mode") == "up" else 1

    @staticmethod
    def gfx_only(r):
        parts = r.get("parts") or {}
        # v3.5.20: a collapse (huge count / stalled test) is never "the core is a bit low"
        return r.get("verdict") == "fail" and bool(parts.get("gfx")) and not parts.get("vram") and not r.get("collapse")

    def gfx_core_retry(self, r, core, vram, secs, fill):
        """v3.5.12 (Reddit, tsoltan): wrong results ONLY in the graphics load between the memory patterns (memory patterns
        clean) come from the undervolted core, not from the memory – at ANY memory clock, also in the bisection, the
        full-fill confirmation and the hot soak. Same memory clock with 10 mV more core voltage (Performance at most twice, Balanced / Efficiency once per run):
        clean -> keep the higher core hold; the final voltage never goes below it. Returns (result, core)."""
        if not (self.gfx_only(r) and core < 0 and getattr(self, "_core_raises", 0) < self.max_core_raises()) or self.stopped():
            return r, core
        self._core_raises = getattr(self, "_core_raises", 0) + 1
        core = min(0, core + 10)
        self.apply(core, vram)
        r = self.run("vram", secs, ["--fill", fill])
        self.log(f"VRAM {vram} MHz with the core at {core} mV: {'[OK] ' if r['verdict'] == 'pass' else '[X] '}{self.short(r)}"
                 + (" -> the undervolt was to blame, not the memory: core held at this voltage from now on, the final "
                    "voltage will not go below it." if r["verdict"] == "pass" else ""))
        if r["verdict"] == "pass":
            self.vram_core_min = max(getattr(self, "vram_core_min", -999), core)
        return r, core
