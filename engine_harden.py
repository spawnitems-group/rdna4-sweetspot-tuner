"""Smart engine, part 4: preheat, hardening rounds, AI probe (split out of smart_engine.py in v3.5.33, code unchanged)."""
import os
import time

from engine_common import (  # noqa: F401
    AI_EDGE_RESERVE_MV,
    MAX_HOTSPOT_C,
    PREHEAT_HOT_C,
    PREHEAT_PLATEAU_C,
)


class EngineHardenMixin:
    def preheat(self, label, settings_apply=False):
        """Bring the card to its thermal plateau BEFORE a phase is judged (v3.5.8): graphics load at the board power limit
        in 10 s chunks until the hotspot rises < PREHEAT_PLATEAU_C per chunk or reaches PREHEAT_HOT_C (max preheat_s).
        Hot silicon needs more voltage and hot GDDR6 fails first – a value found cold is not stable in a long game.
        Returns the last run result (a wrong result while preheating is a real failure of the current values)."""
        limit = float(self.cfg.get("preheat_s", 90))
        if self.stopped():
            return {"verdict": "aborted"}
        t0, last, r, temps = time.time(), None, {"verdict": "pass"}, []
        while not self.stopped() and time.time() - t0 < limit:
            heater = "alu" if ("--no-gfx" in self.mat_args or getattr(self, "_no_gfx_heat", False)) else "gfx"
            r = self.run(heater, 10)
            if r["verdict"] == "aborted" or self.stopped():
                return {"verdict": "aborted"}
            if r["verdict"] == "unusable" and heater == "gfx":   # no graphics queue/pipeline -> full ALU load instead
                self._no_gfx_heat = True
                r = self.run("alu", 10)
                if r["verdict"] == "aborted" or self.stopped():
                    return {"verdict": "aborted"}
            hot = float(r.get("hot_max") or 0)
            if r["verdict"] != "pass":
                self.log(f"Preheat ({label}): {self.short(r)}")
                return r
            temps.append(hot)
            if not hot:                       # no hotspot sensor: fixed 40 s
                if time.time() - t0 >= 40:
                    break
                continue
            if hot >= PREHEAT_HOT_C or (last is not None and hot - last < PREHEAT_PLATEAU_C):
                break
            last = hot
        if self.stopped():
            return {"verdict": "aborted"}
        if temps and temps[-1]:
            self.log(f"Preheat ({label}): hotspot {temps[0]:.0f} -> {temps[-1]:.0f} °C in {time.time() - t0:.0f} s – card at its "
                     f"thermal plateau, the test starts hot.")
        else:
            self.log(f"Preheat ({label}): {time.time() - t0:.0f} s full load (no hotspot sensor).")
        return r

    def harden(self, uv, vram):
        """Order per round (fail-fast): AI soak (optional, the most sensitive judge in real runs) -> full suite x N ->
        cold boost. Early rounds back off twice as far: a failure right after the reserve means the edge was misjudged."""
        cfg = self.cfg
        self.too_hot = False
        try:
            return self._harden_rounds(uv, vram, cfg)
        finally:
            if getattr(self, "_fans_boosted", False) and hasattr(self.p, "smart_fan_boost"):
                self.p.smart_fan_boost(False)
                self._fans_boosted = False
                self.log("    -> fan curve back to normal.")

    def _harden_rounds(self, uv, vram, cfg):
        rnd, extra, pl_steps = 0, 0, 0
        while rnd < cfg["rounds"] + extra:
            rnd += 1
            if self.stopped():
                return None
            self.apply(uv, vram)
            time.sleep(1.0)
            self.log(f"Hardening round {rnd}: {uv} mV | {vram if self.vram_oc else 'factory'} MHz"
                     f"{' | cap %+d MHz' % self.cap_mhz if self.cap is not None else ''} -> "
                     f"{cfg['confirm_runs']}x {cfg['confirm_s']} s full suite, cold boost"
                     f"{', AI soak' if cfg['ai_s'] else ''}...")
            verdict, why, mem = "pass", "", False
            pr = self.preheat(f"hardening round {rnd}")      # every judge of the round runs on the hot card (v3.5.8)
            if pr["verdict"] not in ("pass", "aborted"):
                verdict, why = pr["verdict"], "preheat: " + self.short(pr)
            if pr["verdict"] == "aborted":
                return None
            if cfg["ai_s"] and verdict == "pass":
                ps = {"rock_solid": 60, "balanced": 30, "aggressive": 15}.get(self.mode, 30)
                v, text = self.ai_probe(ps)
                self.log(f"    -> AI probe (768 FP16 matmul, {ps} s): {v.upper()} – {text}")
                if v in ("fail", "thermal"):
                    verdict, why = v, text
            if cfg["ai_s"] and verdict == "pass":
                # v3.5.29: ai_probe() just verified rdna4_aiprobe (FP16/FP8/INT8); when both PyTorch and ai_pack exist,
                # skip repeating rdna4_aiprobe inside smart_ai_soak() so the full soak time goes to PyTorch VRAM/VFI/FP16.
                os.environ["RDNA4_AI_SKIP_NATIVE"] = "1"
                try:
                    v, text = self.p.smart_ai_soak(cfg["ai_s"])
                finally:
                    os.environ.pop("RDNA4_AI_SKIP_NATIVE", None)
                if v == "skip":
                    self.log("    -> AI soak: not available (optional ROCm/PyTorch) – skipped.")
                else:
                    self.log(f"    -> AI soak: {v.upper()} – {text}")
                    if v in ("fail", "thermal"):
                        verdict, why = v, text
                    if v == "fail":
                        self.diag_native(uv)
            for k in range(cfg["confirm_runs"] if verdict == "pass" else 0):
                r = self.run("suite", cfg["confirm_s"], ["--fill", cfg["vram_fill"]])
                self.log(f"    -> suite {k + 1}: {self.short(r)}")
                if r["verdict"] != "pass":
                    verdict, why = r["verdict"], self.short(r)
                    parts = r.get("parts") or {}
                    mem = bool(parts.get("vram") or r.get("pcie_errors"))
                    break
            if verdict == "pass":
                self.p.smart_cooldown(50.0, 25)
                r = self.run("boost", cfg["cold_boost_s"])
                self.log(f"    -> cold boost: {self.short(r)}")
                if r["verdict"] != "pass":
                    verdict, why = r["verdict"], self.short(r)
            if verdict == "pass":
                # v3.5.34: deep idle -> menu/heavy load jump while the card is cool (catches low-P-state / Alt-Tab crashes)
                ij_s = {"rock_solid": 15, "balanced": 12, "aggressive": 8}.get(self.mode, 12)
                r_ij = self.run("idlejump", ij_s, hot=False)
                if r_ij["verdict"] != "unusable":
                    self.log(f"    -> idle jump: {self.short(r_ij)}")
                    if r_ij["verdict"] != "pass":
                        verdict, why = r_ij["verdict"], "idlejump: " + self.short(r_ij)
            if verdict == "pass":
                self.log(f"[OK] Hardening round {rnd} passed – zero errors under every load pattern.")
                return uv, vram
            if verdict == "thermal":
                # v3.5.12 (Reddit, scottieboy44): heat is a cooling limit, not an instability.
                # 1) First hit: cool down, fans to full speed for this check, repeat the SAME round once (no back-off).
                if not getattr(self, "_harden_fans", False) and hasattr(self.p, "smart_fan_boost") and self.p.smart_fan_boost(True):
                    self._fans_boosted = self._fans_boosted_used = self._harden_fans = True
                    extra += 1
                    self.log(f"[!] Hotspot reached the tuner's limit ({MAX_HOTSPOT_C:.0f} °C) during hardening – a cooling limit, "
                             "not an instability. Cooling down and repeating this round with the fans at full speed...")
                    self.p.smart_cooldown(60.0, 90)
                    continue
                # 2) v3.5.27 (Reddit yaagocruuz1, compact RX 9070 XT Reaper on Max FPS + Safest): if auto power limit
                # is active and the card STILL hits the thermal limit during hardening, step the power limit down by 5 %
                # until the cooler can hold it instead of throwing away a 25-min run with "TOO HOT TO VERIFY".
                pl_floor = -10 if (self.goal or {}).get("pl_mode") == "up" else -30
                if self.power_mode == "auto" and pl_steps < 4 and int(self.power) > pl_floor:
                    new_pl = max(pl_floor, int(self.power) - 5)
                    if self.p.smart_set_power(new_pl):
                        pl_steps += 1
                        extra += 1
                        old_pl = int(self.power)
                        self.power = new_pl
                        if isinstance(self.pl_result, dict):
                            self.pl_result = dict(self.pl_result, pct=new_pl, thermal_stepdown=True)
                        else:
                            self.pl_result = {"pct": new_pl, "pwr0": 0, "pwr": 0, "loss": 0.0, "thermal": True, "thermal_stepdown": True}
                        self.log(f"[!] Hotspot still reached {MAX_HOTSPOT_C:.0f} °C at {old_pl:+d} % power limit – stepping power limit "
                                 f"down to {new_pl:+d} % so the cooler can hold it, cooling down and re-testing...")
                        self.p.smart_cooldown(60.0, 90)
                        continue
                self.too_hot = True
                self.log(f"[!] Hotspot reached the tuner's limit ({MAX_HOTSPOT_C:.0f} °C) during hardening"
                         + (" even with the fans at full speed" if getattr(self, "_harden_fans", False) else "") + " – the values could not be verified. "
                         "This is a cooling limit, not an instability: improve airflow, or pick Quiet & cool (less power, "
                         "less heat), then re-run.")
                return None
            if verdict == "aborted":
                return None
            self.log(f" [!] Round {rnd} failed: {why}")
            c = self.cfg
            # v3.5.9: a repeated round also preheats again and runs the AI probe/soak – count it, otherwise the
            # remaining time hits 0 and the app showed "wrapping up" for 20+ minutes (Reddit, jamexman)
            self.est["harden"] += (c["confirm_runs"] * (c["confirm_s"] + 5) + c["cold_boost_s"] + 45 + c["preheat_s"] * 0.6
                                   + ((c["ai_s"] + 60) if c["ai_s"] else 0))
            if mem and self.vram_oc and vram > self.base_vram:
                vram = max(self.base_vram, vram - self._vstep(15))
                self.log(f" -> memory errors: VRAM back to {vram} MHz")
            else:
                mult = 2 if (verdict == "crash" or rnd <= 2) else 1
                uv = min(0, uv + cfg["backoff_mv"] * mult)
                if verdict == "crash" and self.vram_oc and vram > self.base_vram:
                    vram = max(self.base_vram, vram - self._vstep(10))
                self.log(f" -> back-off to {uv} mV | {vram if self.vram_oc else 'factory'} MHz")
            if uv == 0 and (not self.vram_oc or vram == self.base_vram):
                break
        return None

    def ai_probe(self, seconds):
        """Targeted ROCm probe: only PyTorch's 768x768 FP16 matmul (the one kernel that failed under undervolt in the
        2026-11-22 diagnosis), ~400 runs/s with sync + 2 ms. Same platform call as the AI soak, switched by env var."""
        os.environ["RDNA4_AI_PROBE"] = "1"
        try:
            return self.p.smart_ai_soak(seconds)
        finally:
            os.environ.pop("RDNA4_AI_PROBE", None)

    def ai_edge_probe(self, uv):
        """With ROCm + PyTorch: short AI checks (15 s) in 10 mV steps up from the reserve value before hardening, so the
        hardening starts close to the AI edge instead of failing round after round (real runs: 3-4 failed rounds).
        Without the AI soak nothing changes. The log says clearly that the AI test set this value."""
        if not self.cfg.get("ai_s") or uv >= 0:
            return uv
        start = uv
        for _ in range(5):
            if self.stopped():
                return uv
            self.apply(uv)
            v, text = self.ai_probe(25)
            self.log(f"AI probe (768 FP16 matmul, 25 s) at {uv} mV: {v.upper()} – {text}")
            if v != "fail":
                break
            if self.diag_left > 1:
                self.diag_native(uv)
            uv = min(0, uv + 10)
        if uv != start and uv - 5 > start and not self.stopped():     # half step back: 5 mV finer
            self.apply(uv - 5)
            v, text = self.ai_probe(25)
            self.log(f"AI probe (768 FP16 matmul, 25 s) at {uv - 5} mV: {v.upper()} – {text}")
            if v == "pass":
                uv -= 5
            self.apply(uv)
        if uv != start:
            res_mv = AI_EDGE_RESERVE_MV.get(self.mode, 5)
            if res_mv:
                uv = min(0, uv + res_mv)
                self.log(f"    -> measured AI edge + {res_mv} mV reserve ({self.cfg['label']}) = {uv} mV")
            self.log(f"    -> AI edge: hardening starts at {uv} mV (the native tests passed down to {start} mV – "
                     "the optional AI soak is the stricter judge here).")
            self.est["harden"] = self.est.get("harden", 0) + 25
        return uv

    def diag_native(self, uv):
        """The AI soak found an error the voltage search did not see. Re-run the native FP16 matrix tests at exactly this
        voltage and log whether they detect it, so every log shows if rdna4_stress is still blind somewhere."""
        if self.diag_left <= 0 or "--no-mat" in self.mat_args:
            return
        self.diag_left -= 1
        if getattr(self, "est", None):
            self.est["harden"] = self.est.get("harden", 0) + 50       # 3 short runs + tool start-up, keeps the bar honest
        hits = []
        tests = [("aicycle", 20), ("mat", 4), ("matjump", 4)]
        if "--no-gemm" not in self.mat_args:
            tests += [("gemm", 4), ("gemmfull", 4)]
        for test, sec in tests:
            r = self.run(test, sec)
            if r["verdict"] in ("fail", "crash"):
                hits.append(test)
        self.log(f"    [diag] native FP16 matrix tests at {uv} mV after the AI-soak error: "
                 + (f"DETECTED ({', '.join(hits)})" if hits else "not detected (rdna4_stress blind here - please share this log)"))
        prof = self.load_profile()
        self.save_profile(diag_seen=int(prof.get("diag_seen", 0)) + 1, diag_hit=int(prof.get("diag_hit", 0)) + (1 if hits else 0))
