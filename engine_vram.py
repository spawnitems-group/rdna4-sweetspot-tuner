"""Smart engine, part 3: VRAM clock search, hot VRAM soak, combined soaks (split out of smart_engine.py in v3.5.33, code unchanged)."""
import time

from engine_common import (  # noqa: F401
    VRAM_SOAK_DROP_PCT,
    VRAM_STEP_S,
    manual_vram_test,
)


class EngineVramMixin:
    def vram_only(self):
        """Toggle "VRAM only": core voltage, clock and power limit stay at factory. Searches the VRAM edge (pattern test +
        GPU-timed bandwidth, 25 -> 5 MHz), then runs the long VRAM test for the chosen minutes at the result; on a
        failure it steps 25 MHz down and tests again (2 min) until clean."""
        mins = int(self.vram_only_min)
        self.log(f"VRAM only: voltage, clock and power limit stay at factory – VRAM edge search, then {mins} min VRAM test.")
        self.uv, self.cap, self.cap_mhz = 0, None, 0
        for k in ("clock_cap", "voltage", "power", "refine"):      # time plan: only VRAM search + the long test remain
            self.est[k] = 0
        self.est["harden"] = mins * 62 + 30
        self.enter("vram")
        vram = self.search_vram() if self.vram_oc else self.base_vram
        stop = type("S", (), {"is_set": lambda _s: self.stopped()})()
        extra_stress = []
        if self.pci_bus is not None:
            extra_stress += ["--pci-bus", str(self.pci_bus)]
            if self.gpu_name and self.gpu_name not in ("GPU", "SIM"):
                extra_stress += ["--gpu-name", str(self.gpu_name)]

        def _run_marked_vram(m_dur):
            if vram > self.base_vram:
                self.save_profile(probe={"uv": 0, "vram": int(vram), "test": "vram_only",
                                         "t": time.strftime("%Y-%m-%d %H:%M"), "ts": int(time.time())})
            try:
                return manual_vram_test(self.work_dir, m_dur, self.log, self.p.smart_driver_reset_since, stop,
                                        strict_bw=True, extra_args=extra_stress)
            finally:
                if vram > self.base_vram:
                    self.save_profile(probe=None)

        self.enter("harden")
        self.apply(0, vram)
        self.preheat("VRAM test")
        ok = _run_marked_vram(mins)
        while not ok and not self.stopped() and vram > self.base_vram:
            vram = max(self.base_vram, vram - self._vstep(25))
            self.log(f"    -> VRAM test failed – trying {vram} MHz (2 min).")
            self.p.smart_reset()
            self.apply(0, vram)
            self.preheat("VRAM test")
            ok = _run_marked_vram(2)
        if self.stopped():
            self.result = {"reason": "stopped"}
            return None
        self.result = {"uv": 0, "vram": vram, "cap": None, "cap_mhz": 0, "edge_uv": 0, "rt": self.rt_ok, "power": 0,
                       "pl_result": None, "vram_only": True}
        self.log(f"[OK] VRAM only: {vram} MHz {'clean' if ok else '(factory clock)'} – core stays at factory.")
        return self.result

    def vram_reference_retry(self, r):
        """Log 2026-11-23 14:08: the HOT VRAM test failed already at the factory memory clock (core held at -115 mV,
        Fast Timing on) and the tuner silently kept factory clock + Fast Timing. Find out which setting is to blame:
        1. core back at factory voltage (the heater between the memory patterns is the graphics test – an undervolted
           core can fail there), 2. Fast Timing off. Returns (passing reference run, core mV for the search) or None."""
        parts = r.get("parts") or {}
        self.log(f"[!] VRAM test at the FACTORY memory clock failed ({self.short(r)}) – finding out why ...")
        held = int(self.uv or 0)
        if self.gfx_only(r) and held < 0:
            # v3.5.12 (owner log 17:40: gfx 2 at -57 mV -> whole search at core 0 mV -> the final -75 mV needed 25 mV more
            # in the soak anyway): graphics-only errors = the core is a bit too low; try +10 / +20 mV before 0 mV
            for add in (10, 20):
                c = min(0, held + add)
                self.apply(c, self.base_vram)
                r0 = self.run("vram", VRAM_STEP_S, ["--fill", 50])
                self.log(f"    -> core at {c} mV: {self.short(r0)}")
                if r0["verdict"] == "pass":
                    self.log(f"    -> clean with {add} mV more core voltage: the undervolt was at its edge, not the memory. "
                             f"VRAM search continues with the core at {c} mV (the final voltage will not go below it if the "
                             "memory ends overclocked).")
                    self.vram_core_min = max(getattr(self, "vram_core_min", -999), c)
                    return r0, c
                if c == 0:
                    break
        self.apply(0, self.base_vram)
        r1 = self.run("vram", VRAM_STEP_S, ["--fill", 50])
        self.log(f"    -> core at factory voltage: {self.short(r1)}")
        if r1["verdict"] == "pass":
            what = "graphics load between the memory patterns" if parts.get("gfx") and not parts.get("vram") else "memory test"
            self.log(f"    -> clean with the core at factory voltage: the UNDERVOLT failed in the {what}, not the memory. "
                     "VRAM search continues with the core at 0 mV; the final combination gets its own hot VRAM soak.")
            self.vram_core_fallback = True        # v3.5.9: soak again at the FINAL core voltage (combo_soak)
            return r1, 0
        if int(getattr(self.p, "ft", 0) or 0) and hasattr(self.p, "smart_set_fast_timing"):
            self.p.smart_set_fast_timing(False)
            self.apply(0, self.base_vram)
            r2 = self.run("vram", VRAM_STEP_S, ["--fill", 50])
            self.log(f"    -> Fast Timing off: {self.short(r2)}")
            if r2["verdict"] == "pass":
                self.log("[!] Fast Timing is NOT stable on this card when the memory is hot -> switched OFF for the result "
                         "(it would cause crashes in long games / AI renders).")
                self.ft_disabled = True
                return r2, 0
        self.log("[X] Wrong results at factory memory clock, factory voltage and default timing: the graphics memory itself "
                 "is not stable when hot (check cooling / airflow; if it stays, it is a case for warranty). Keeping factory VRAM clock.")
        self.vram_factory_bad = True
        return None

    def matrix_pack(self, uv):
        """Focused FP16 matrix tests (log 2026-11-23: the 3x screen passed at -125 mV, these found errors at -113 mV
        right after an AI error). Returns the failing tests ([] = clean)."""
        if "--no-mat" in self.mat_args:
            return []
        if not self.apply(uv):
            # v3.5.34: never treat a failed apply as "clean" (would skip all FP16 matrix tests silently)
            self.p.smart_reset()
            if not self.apply(uv):
                self.log(f"    -> FP16 matrix pack could not apply {uv} mV – treating step as unsafe.")
                return ["apply_failed"]
        tests = [("aicycle", 20), ("mat", 4), ("matjump", 4)]
        if "--no-gemm" not in self.mat_args:
            tests += [("gemm", 4), ("gemmfull", 4)]
        bad = []
        for test, sec in tests:
            if self.stopped():
                break
            r = self.run(test, sec)
            if r["verdict"] in ("fail", "crash"):
                bad.append(test)
                break                                   # one hit is enough – next step
        return bad

    def vram_hard_edge(self, f, r, good):
        """v3.5.20: a driver reset or a collapse (huge error count / stalled test) at a memory clock = the hard memory edge.
        Logs it, remembers it in card_profile.json (future runs stop 25 MHz below) and returns True – the caller stops the
        search at the last clean clock instead of probing next to it (that rebooted AriGrandeisQT's PC)."""
        if not (r.get("verdict") == "crash" or r.get("collapse")):
            return False
        self.log(f"    -> {f} MHz: the memory collapsed ({r.get('note') or self.short(r)}). That is the hard memory edge of this "
                 f"card, not the undervolt. No more tests next to it (that can hang or reboot Windows): the search stops at the "
                 f"last clean clock {good} MHz, and {f} MHz is remembered as unsafe in card_profile.json.")
        hang = dict(self.load_profile().get("hang") or {})
        hang["vram"] = min(int(hang.get("vram") or 99999), int(f))
        self.save_profile(hang=hang)
        self.vram_max = min(self.vram_max, max(self.base_vram, int(f) - self._vstep(25)))
        return True

    def search_vram(self, core_override=None):
        if not self.vram_oc:
            self.log("VRAM search skipped (VRAM overclock off).")
            return self.base_vram
        # Logs 2026-11-23: the VRAM edge moved with the core voltage held during the search (core -70 mV -> 2723 MHz,
        # core -80 mV -> 2553 MHz); the errors came from the graphics load at the higher memory clock ("gfx"), i.e. the
        # undervolted core x memory clock combination. Hold the core where the RESULT will roughly be (edge + preset
        # reserve + 8 mV) – the final combination is verified in the hardening anyway.
        # v3.5.12 (Reddit, tsoltan, 3 runs): the first-pass edge overshot the refined edge by 16 / 6 / 11 mV, so "+8" left
        # the core only 4 mV above its real edge (-95 -> -79, held at -75) – the graphics load between the memory patterns
        # failed and the memory was blamed. +16 covers the measured overshoot; gfx_core_retry() handles the rest.
        core = min(0, self.uv + int(self.cfg["uv_guard"]) + 16) if core_override is None else int(core_override)
        self._bw_steps = 0
        v_step = self._vstep(25)
        v_bisect = self._vstep(5)
        v_guard = self._vstep(self.cfg["vram_guard"])
        self.log(f"VRAM search: {v_step} MHz steps with on-GPU pattern test + bandwidth (core held at {core} mV – near the "
                 "final value + headroom)...")
        self.apply(core, self.base_vram)
        self.preheat("VRAM search")                       # reference and every step measured on a HOT card (v3.5.8)
        r = self.run("vram", VRAM_STEP_S, ["--fill", 50])
        if r["verdict"] != "pass":
            fix = self.vram_reference_retry(r)
            if fix is None:
                return self.base_vram
            r, core = fix
        r2 = self.run("vram", VRAM_STEP_S, ["--fill", 50])          # second reference: the bandwidth must be reproducible
        best_bw, good, bad = max(r.get("vram_gbps", 0), r2.get("vram_gbps", 0) if r2["verdict"] == "pass" else 0), self.base_vram, None
        spread = abs(r.get("vram_gbps", 0) - r2.get("vram_gbps", 0)) if r2["verdict"] == "pass" else 0
        self.log(f"    -> reference {self.base_vram} MHz: {best_bw:.1f} GB/s (GPU-timed read pass, spread {spread:.1f} GB/s)")
        bw_at = {good: best_bw}
        # knee threshold: 1 % or 2x the measured spread – a single noisy sample must never end the search (v3.5.0 bug)
        tol = max(2.0, best_bw * 0.01, spread * 2)
        drops = 0
        f = self.base_vram
        while not self.stopped():
            f += v_step
            if f > self.vram_max:
                break
            if not self.apply(core, f):
                # the driver rejected the clock (above its maximum): never "test" a value that is not set
                self.log(f"    -> {f} MHz rejected by the driver - its VRAM maximum is reached.")
                self.apply(core, good)
                break
            r = self.run("vram", VRAM_STEP_S, ["--fill", 50])
            bw = r.get("vram_gbps", 0)
            gfx_only = self.gfx_only(r)
            self.log(f"VRAM {f} MHz: {'[OK] ' if r['verdict'] == 'pass' else '[X] '}{self.short(r)}"
                     + (" – in the graphics load at this memory clock (core voltage x memory clock)" if gfx_only else ""))
            if gfx_only:
                before_core = core
                r, core = self.gfx_core_retry(r, core, f, VRAM_STEP_S, 50)
                bw = r.get("vram_gbps", 0)
                # v3.5.34 (owner log 2026-12-12 17:14 -> 20:03 cold-boot fail): if gfx-only errors hit again after the
                # core-raise budget was spent, core is sitting right on the failing cliff – add +4 mV margin to vram_core_min.
                if r["verdict"] == "fail" and self.gfx_only(r) and core == before_core and core < 0:
                    safe_c = min(0, core + 4)
                    self.vram_core_min = max(getattr(self, "vram_core_min", -999), safe_c)
                    self.log(f"    -> core-raise budget reached at {core} mV (graphics load unstable at {f} MHz): "
                             f"keeping core floor >= {safe_c} mV for combined stability.")
            if r["verdict"] == "aborted" or self.stopped():
                return good
            if self.vram_hard_edge(f, r, good):
                self.apply(core, good)
                bad = None                       # no bisection next to a collapse – the last clean step is the edge
                break
            if r["verdict"] != "pass":
                bad = f
                break
            if bw < best_bw - tol:                   # below the best: measure once more before believing it
                r2 = self.run("vram", VRAM_STEP_S, ["--fill", 50])
                if r2["verdict"] != "pass":
                    self.log(f"VRAM {f} MHz (repeat): [X] {self.short(r2)}")
                    if self.vram_hard_edge(f, r2, good):
                        self.apply(core, good)
                        bad = None
                    else:
                        bad = f
                    break
                bw2 = r2.get("vram_gbps", 0)
                retry_spread = abs(bw - bw2)
                # v3.5.27 (Reddit NumbaWanAndDone, RX 9070 XT Pulse): 2818 MHz dipped 699.0 -> 691.8 GB/s then
                # bounced to 700.7 GB/s on repeat (8.9 GB/s spread vs 0.5 GB/s baseline) – classic GDDR6 ECC retry
                # jitter; taking max() called 2818 clean and black-screened full-fill at 2793 MHz. Treat wild retry
                # jitter as an unstable ECC boundary instead of accepting the step as clean.
                jitter_lim = max(6.0, spread * 4.0, best_bw * 0.01)
                if retry_spread > jitter_lim:
                    self.log(f"    -> {f} MHz: bandwidth unstable on repeat ({bw:.1f} vs {bw2:.1f} GB/s, "
                             f"spread {retry_spread:.1f} GB/s – GDDR6 ECC retries); stopping below {f} MHz.")
                    bad = f
                    break
                bw = max(bw, bw2)
            bw_at[f] = bw
            if bw >= best_bw - tol:
                best_bw, good, drops = max(best_bw, bw), f, 0
            else:
                drops += 1
                if drops >= 2:                   # two steps below the best = error correction is eating bandwidth
                    self.log(f"    -> bandwidth knee: {bw:.1f} GB/s < best {best_bw:.1f} GB/s (GDDR error correction).")
                    bad = f - v_step
                    break
        if bad is not None:
            lo, hi = good, bad
            while hi - lo > v_bisect and not self.stopped():
                mid = lo + max(v_bisect, ((hi - lo) // 2) // v_bisect * v_bisect)
                if mid >= hi:
                    break
                if not self.apply(core, mid):
                    hi = mid
                    continue
                r = self.run("vram", VRAM_STEP_S, ["--fill", 50])
                bw = r.get("vram_gbps", 0)
                self.log(f"VRAM {mid} MHz: {'[OK] ' if r['verdict'] == 'pass' else '[X] '}{self.short(r)}"
                         + (" – in the graphics load (core voltage x memory clock)" if self.gfx_only(r) else ""))
                if self.gfx_only(r):
                    r, core = self.gfx_core_retry(r, core, mid, VRAM_STEP_S, 50)
                    bw = r.get("vram_gbps", 0)
                if self.vram_hard_edge(mid, r, lo):
                    self.apply(core, lo)
                    break
                if r["verdict"] == "pass" and bw >= best_bw - tol:
                    lo = mid
                    best_bw = max(best_bw, bw)
                else:
                    hi = mid
            good = lo
        final = max(self.base_vram, good - v_guard)
        self.log(f"[OK] VRAM edge {good} MHz ({best_bw:.1f} GB/s) -> minus {v_guard} MHz preset reserve = {final} MHz.")
        # confirm at near-full VRAM
        confirmed = False
        for _ in range(4):
            if self.stopped():
                return self.base_vram
            self.apply(core, final)
            r = self.run("vram", 20, ["--fill", self.cfg["vram_fill"]])
            if r["verdict"] == "aborted" or self.stopped():
                return final
            if self.gfx_only(r):
                r, core = self.gfx_core_retry(r, core, final, 20, self.cfg["vram_fill"])
            if r["verdict"] == "pass":
                self.log(f"[OK] {final} MHz confirmed at {r.get('vram_gb', 0):.1f} GB filled ({self.short(r)}).")
                confirmed = True
                break
            step_down = self._vstep(10)
            if (r.get("collapse") or r["verdict"] == "crash") and final > self.base_vram:
                step_down = self._vstep(25)
                self.vram_hard_edge(final, r, max(self.base_vram, final - step_down))
            self.log(f"    -> {final} MHz failed at {self.cfg['vram_fill']} % fill ({self.short(r)}) -> {max(self.base_vram, final - step_down)} MHz")
            if final <= self.base_vram:
                break
            final = max(self.base_vram, final - step_down)
        if not confirmed:
            self.log("[!] VRAM overclock could not be confirmed at full fill -> factory memory clock.")
            final = self.base_vram
        elif final > self.base_vram:
            self._soak_base_fail = False
            self._soak_core = core
            final = self.vram_hot_soak(core, final)
            core = self._soak_core                     # v3.5.12: the soak may have raised the core (gfx-only errors)
            if self._soak_base_fail and core < 0:
                new_core = self.core_guard_soak(core)
                if core_override is None and not self.stopped():
                    # v3.5.11 (owner: Maximum must not end worse than Standard): the memory edge found with the failing
                    # core is no memory edge – search the memory again with the core voltage that passed the soak
                    self.est["vram"] = self.est.get("vram", 0) + (time.time() - self.stage_t0)
                    self.log(f"Repeating the VRAM search with the core at {new_core} mV (the errors came from the undervolt, "
                             "not from the memory)...")
                    return self.search_vram(core_override=new_core)
        self.save_profile(vram_edge=good, vram_bw=round(best_bw, 1))
        return final

    def vram_hot_soak(self, core, vram):
        """Hot VRAM soak (v3.5.8): N x 1 min at near-full fill on the hot card (the tool heats between the pattern passes).
        Any wrong word, driver reset or a bandwidth drop > VRAM_SOAK_DROP_PCT against the first minute (GDDR6 error-
        correction retries when the memory is hot) -> 25 MHz lower and the soak starts again. Goal: zero errors."""
        n = int(self.cfg.get("vram_soak_min", 1))
        blocks = n + 1 if n == 1 else n           # v3.5.34: log the actual number of 1-min blocks (always >= 2)
        while not self.stopped():
            self.apply(core, vram)
            self.log(f"Hot VRAM soak: {blocks} x 1 min at {vram} MHz, {self.cfg['vram_fill']} % fill, card kept hot...")
            bws, why, collapsed = [], "", False
            for k in range(blocks):
                r = self.run("vram", 60, ["--fill", self.cfg["vram_fill"]])
                if r["verdict"] == "aborted" or self.stopped():
                    return vram
                bw = float(r.get("vram_gbps") or 0)
                self.log(f"    -> minute {k + 1}: {self.short(r)}")
                if r["verdict"] == "thermal":
                    self.log("[!] Hotspot limit reached – keeping this VRAM clock, improve cooling.")
                    return vram
                if r["verdict"] != "pass":
                    why = self.short(r)
                    if (r.get("collapse") or r["verdict"] == "crash") and vram > self.base_vram:
                        collapsed = True
                        self.vram_hard_edge(vram, r, max(self.base_vram, vram - self._vstep(50)))
                    # v3.5.12 (Reddit, tsoltan: minute 2 "gfx 32" only at 2563 MHz -> memory lowered to 2538 MHz although
                    # the memory patterns were clean): graphics-only errors -> 10 mV more core, same memory clock, soak
                    # again (Performance at most twice, Balanced / Efficiency once per run). Not in combo_soak (one verdict at fixed values) and not at the factory
                    # memory clock (core_guard_soak handles that case).
                    if self.gfx_only(r) and core < 0 and vram > self.base_vram and getattr(self, "_core_raises", 0) < self.max_core_raises() \
                            and not getattr(self, "_soak_no_step", False):
                        self._core_raises = getattr(self, "_core_raises", 0) + 1
                        core = min(0, core + 10)
                        self._soak_core = core
                        self.vram_core_min = max(getattr(self, "vram_core_min", -999), core)
                        self.log(f"    -> wrong results only in the graphics load (memory patterns clean) – the undervolt, "
                                 f"not the memory: core {core - 10} -> {core} mV, same {vram} MHz, soak again.")
                        why = "retry"
                    break
                if bw:
                    bws.append(bw)
                if len(bws) >= 2 and (bws[0] - bw) / bws[0] * 100 > VRAM_SOAK_DROP_PCT:
                    why = f"bandwidth fell {bws[0]:.1f} -> {bw:.1f} GB/s while hot (GDDR6 error-correction retries)"
                    # v3.5.12 (Reddit, The_Divine_One: Stable preset walked from ~2750 MHz all the way back to stock "from
                    # the moment ECC hit"): real error-correction retries stop 25-50 MHz lower. A drop that keeps coming
                    # back is heat / clock drift, not memory errors – and no wrong result was seen at all. At most 2 steps.
                    self._bw_steps = getattr(self, "_bw_steps", 0) + 1
                    if self._bw_steps > 2:
                        self.log(f"    -> {why} – but already 2 steps lower for bandwidth alone with zero wrong results: "
                                 "this is heat / clock drift, not memory errors. Keeping this clock.")
                        why = ""
                        bws = bws[:1]
                    break
            if why == "retry":
                continue
            if not why:
                self.log(f"[OK] {vram} MHz clean and stable while hot ({min(bws or [0]):.1f}–{max(bws or [0]):.1f} GB/s).")
                # v3.5.11: remember the deepest core voltage this combined load has passed with (see search(): a final
                # voltage below it gets its own soak)
                self.soaked_core = min(getattr(self, "soaked_core", 0), int(core))
                return vram
            if getattr(self, "_soak_no_step", False):  # combo_soak: one verdict at exactly these values
                self._soak_fail = True
                return vram
            if vram <= self.base_vram:
                self._soak_base_fail = True           # errors even at the factory memory clock (see combo_soak)
                return self.base_vram
            step = self._vstep(50) if collapsed else self._vstep(25)
            vram = max(self.base_vram, vram - step)
            self.log(f"    -> {why} -> VRAM back to {vram} MHz")
            if collapsed or "crash" in why or "reset" in why:
                self.p.smart_reset()
        return vram

    def core_guard_soak(self, core):
        """v3.5.11 (owner log 2026-11-24 11:52, Aggressive): the hot VRAM soak failed at 2543 MHz AND at the factory
        memory clock (gfx errors, core held at -77 mV) – the search simply went on, and the result became -74 mV. Errors at
        the factory memory clock mean the UNDERVOLT fails under this combined load (memory traffic + graphics at the power
        limit), not the memory. Raise the core in 5 mV steps until the soak at the factory memory clock is clean; the final
        voltage will never be lower than that."""
        self.log("[!] Wrong results in the hot VRAM soak even at the factory memory clock – the undervolt fails under this "
                 "combined load, not the memory. Raising the core voltage until it is clean...")
        while core < 0 and not self.stopped():
            core = min(0, core + 5)
            self._soak_base_fail = False
            self.vram_hot_soak(core, self.base_vram)
            if not self._soak_base_fail:
                break
        self.core_soak_min = core
        self.log(f"    -> clean at {core} mV: the final voltage will not go below {core} mV.")
        return core

    def combo_soak(self, uv, vram):
        """v3.5.9 (owner log 2026-11-24 10:52): the VRAM test failed at the FACTORY memory clock with the core held at
        -70 mV (errors in the graphics load between the memory patterns), so the VRAM search and its hot soak ran with
        the core at 0 mV and found 2793 MHz. The final -67 mV + 2793 MHz then only got the 120 s hardening suite – the
        day before exactly this kind of combination (core -65 mV, 2793/2768 MHz) failed the hot soak in minute 2. Now the
        final combination gets the same hot VRAM soak: wrong results -> 25 MHz lower; wrong results even at the factory
        memory clock -> the core voltage is too low under this load -> +5 mV and the soak starts again."""
        self.log(f"Hot VRAM soak at the FINAL values ({uv} mV | {vram} MHz)...")
        # v3.5.11: gfx errors under this combined load come from the core (they persist at the factory memory clock),
        # so first raise the core (up to 3 x 5 mV) at the SAME memory clock before giving up memory speed.
        for _ in range(3):
            if self.stopped():
                return uv, vram
            self._soak_no_step, self._soak_fail = True, False
            try:
                self.vram_hot_soak(uv, vram)
            finally:
                self._soak_no_step = False
            if not self._soak_fail:
                return uv, vram
            # v3.5.31 (owner log 2026-12-08 13:30: -62 mV failed here, +5 mV -> -57 mV, and that PC blue-screened at the
            # next cold boot): a failure at the final values IS the real edge under this combined load. The preset
            # reserve belongs on top of it, not 5 mV: first failure -> + uv_guard, further failures -> +5 mV each.
            add = 5 if getattr(self, "_combo_guard_used", False) else max(5, int(self.cfg["uv_guard"]))
            self._combo_guard_used = True
            failed = uv
            uv = min(0, uv + add)
            self.log(f"    -> wrong results at the final values ({failed} mV is the real edge under this load): core voltage "
                     f"+{add} mV -> {uv} mV (memory stays at {vram} MHz)")
            if uv == 0:
                break
        # still failing: the old path – memory steps down; errors even at the factory clock raise the core further
        for _ in range(8):
            if self.stopped():
                return uv, vram
            self._soak_base_fail = False
            v = self.vram_hot_soak(uv, vram)
            if not self._soak_base_fail:
                return uv, v
            uv = min(0, uv + 5)
            self.log(f"    -> wrong results even at the factory memory clock: core voltage too low under this load -> {uv} mV")
            if uv == 0:
                break
        return uv, self.vram_hot_soak(uv, self.base_vram) if uv == 0 else self.base_vram
