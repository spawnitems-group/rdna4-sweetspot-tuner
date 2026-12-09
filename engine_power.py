"""Smart engine, part 5: goal optimizer (power limit x max clock) (split out of smart_engine.py in v3.5.33, code unchanged)."""
import time


class EnginePowerMixin:
    # ------------------------------------------------------------------------------------------ goal optimizer
    def goal_plan(self):
        """v3.5.12 (owner: "Max FPS, Balanced und Quiet & cool sollen sich spürbar unterscheiden, Core-Takt mit einbinden").
        Each goal optimizes its own metric over a measured grid of power limit x max-clock offset:
          Max FPS     – maximum speed (objective "perf"): power limit up, + clock offset if the preset allows it
          Balanced    – best energy-delay product (objective "edp": speed² per watt), at most 3 % slower
          Quiet & cool – best speed per watt = least energy per frame (objective "eff"), at most 10 % slower
        EDP / ED²P are the standard metrics for DVFS tuning: they weigh speed against power instead of a fixed loss budget."""
        g = dict(self.goal or {})
        up = g.get("pl_mode") == "up"
        g.setdefault("objective", "perf" if up else ("eff" if float(g.get("pl_max_loss", 0.01)) >= 0.02 else "edp"))
        g.setdefault("pl_grid", [0, 5, 10] if up else [0, -5, -10, int(g.get("pl_floor_pct", -10))])
        g.setdefault("clock_grid", [0])
        g.setdefault("pl_max_loss", 0.0 if up else 0.03)
        return g

    def clock_value(self, off):
        """Driver value for a max-frequency offset in MHz (offset mode on RDNA 4, absolute max clock on RDNA 2/3)."""
        info = self._clk_info
        if info.get("mode") == "offset":
            return max(int(info.get("min", off)), min(int(info.get("max", off)), off))
        val = int(info.get("default", 0)) + off
        return max(int(info.get("min", val)), min(int(info.get("max", val)), val))

    def search_power(self):
        """Wrapper (v3.5.17): a fan boost started for a hot goal-grid reading is undone before step 4 and the hardening."""
        self._goal_hot_retry = False
        try:
            return self._search_power()
        finally:
            if getattr(self, "_goal_hot_retry", False) and getattr(self, "_fans_boosted", False) and hasattr(self.p, "smart_fan_boost"):
                self.p.smart_fan_boost(False)
                self._fans_boosted = False
                self.log("    -> fan curve back to normal.")

    def _search_power(self):
        """Goal optimizer (v3.5.12): measures speed and power over a small grid of power limit x max-clock offset under the
        realistic cross load (core + VRAM, 2 x 6 s per point), keeps the Pareto-optimal points (nothing else is faster AND
        uses less power) and picks the best one for the goal's metric. Near-ties (inside the measurement noise) go to the
        quieter point (less power) – or, for Balanced, the faster one. All final values are re-checked afterwards: voltage
        edge at the final clock / power limit (step 4, may only move up) and the hardening incl. cold boost."""
        g = self.goal_plan()
        if self.power_mode != "auto":
            self.log("Power limit: " + ("driver default (off)." if self.power_mode == "off" else f"{self.power:+d} % (manual)."))
            return
        obj = g["objective"]
        max_loss = float(g["pl_max_loss"])
        # clock offsets: the preset's spike-protection cap is an upper bound; positive offsets (more clock) only when the
        # preset has no cap and "boost limit = stock" is off – a higher clock is re-verified by step 4 and the hardening
        self._clk_info = self.p.smart_clock_cap_info() or {}
        base_off = int(self.cap_mhz or 0) if self.cap is not None else 0
        offs = [base_off]
        if self._clk_info.get("supported"):
            allow_up = base_off == 0 and not getattr(self, "boost_limit_stock", False)
            hi = int(self._clk_info.get("max", 0)) if self._clk_info.get("mode") == "offset" else 300
            for o in g["clock_grid"]:
                o = int(o)
                if o > 0 and (not allow_up or o > hi):
                    continue
                o = min(o, base_off) if o <= 0 else o
                if o not in offs:
                    offs.append(o)
        offs = [offs[0]] + sorted(offs[1:], key=lambda o: abs(o - base_off))
        names = {"perf": "maximum speed", "edp": "best speed² per watt (energy-delay product)", "eff": "best speed per watt"}
        self.log(f"Goal optimizer ({g['label']}): {names.get(obj, obj)}"
                 + (f", at most {max_loss * 100:.0f} % slower" if max_loss else "")
                 + f" – power limit {', '.join('%+d %%' % p for p in g['pl_grid'])} x max clock "
                 + ", ".join("%+d MHz" % o for o in offs) + "...")
        # v3.5.32 (owner log 2026-12-08 21:24: the goal grid started right after the hot VRAM soak at 87 °C hotspot and
        # hit the 94 °C cutoff within 8 s -> fan boost + retry): start the grid from a moderately warm card instead
        self.p.smart_reset()
        self.p.smart_cooldown(72.0, 60)

        def setp(pct, off):
            if not self.p.smart_set_power(pct):
                return None
            if self._clk_info.get("supported") and (off != base_off or self.cap is not None):
                self.cap, self.cap_mhz = self.clock_value(off), off
            self.apply()
            time.sleep(1.0)
            return True

        def cool_for_retry():
            """v3.5.17 (Reddit staticm00nlight, log 2026-11-25 21:09: hotspot 94 °C in the reference reading -> the goal
            optimizer silently stayed at 0 % / factory clock, Quiet & cool did nothing): heat is a cooling limit, not a
            failed reading. Fans to full speed (restored after the hardening), cool down, measure again."""
            if getattr(self, "_goal_hot_retry", False):
                return False
            self._goal_hot_retry = True
            boosted = hasattr(self.p, "smart_fan_boost") and self.p.smart_fan_boost(True)
            if boosted:
                self._fans_boosted = self._fans_boosted_used = True
            self.log("    [!] Hotspot limit reached while measuring the goal grid – a cooling limit, not instability. "
                     + ("Fans to full speed, " if boosted else "") + "cooling down and measuring again...")
            self.p.smart_reset()
            self.p.smart_cooldown(65.0, 90)
            self.apply()
            time.sleep(1.0)
            return True

        def measure(_again=True):
            ms = []
            for _ in range(2):           # v3.5.11: the 6 s cross-load reading scatters by about ±15 W -> average two
                if self.stopped():
                    return False
                m = self.p.smart_measure(6)
                if self.stopped():
                    return False
                if m.get("thermal") and _again and cool_for_retry():
                    return measure(False)
                if m.get("thermal") and not m.get("hung"):
                    # v3.5.19 (Reddit staticm00nlight, v3.5.18 Quiet & cool: card >94 °C, result PL 0 %): a hotspot stop is
                    # no driver failure – report it, so a lower power limit (= less heat) can still be measured and chosen
                    self.apply()
                    return "hot"
                if not m.get("ok") or m.get("hung") or self.p.smart_driver_reset_since(time.time() - 20):
                    self.p.smart_reset()
                    time.sleep(2.0)
                    return False
                if m.get("gflops"):
                    ms.append(m)
            if not ms:
                return False
            return {"gflops": sum(m["gflops"] for m in ms) / len(ms), "power_w": sum(m["power_w"] for m in ms) / len(ms),
                    "clock_mhz": max(m.get("clock_mhz", 0) for m in ms)}

        setp(0, base_off)
        self.p.smart_measure(8)                                   # warm-up: clocks and temperature settle
        ref = measure()
        if ref == "hot":
            if obj != "perf":
                self._hot_power_fallback(g, base_off, measure, setp)
                return
            ref = False
        if not ref:
            self.log("[!] Goal optimizer: reference measurement failed"
                     + (" (card too hot even with the fans at full speed)" if getattr(self, "_goal_hot_retry", False) else "")
                     + " – staying at 0 % / factory clock limit.")
            self.p.smart_set_power(0)
            self.apply()
            return
        self.log(f"    -> reference 0 % | {base_off:+d} MHz: {ref['gflops']:.1f} GFLOPS | {ref['clock_mhz']} MHz at {ref['power_w']:.0f} W")
        pts = {(0, base_off): ref}

        def score(m):
            gf, pw = m["gflops"], max(1.0, m["power_w"])
            return gf if obj == "perf" else (gf * gf / pw if obj == "edp" else gf / pw)

        for off in offs:
            best_here = None
            for pct in g["pl_grid"]:
                if self.stopped():
                    break
                if (pct, off) in pts:
                    best_here = pts[(pct, off)]
                    continue
                if setp(pct, off) is None:
                    continue                                      # power limit outside the driver's range
                m = measure()
                if m == "hot":
                    self.log(f"    -> {pct:+d} % | {off:+d} MHz: hotspot limit reached – too hot at this point")
                    if obj == "perf":
                        break                                     # more power limit / clock only adds heat
                    continue                                      # a lower limit runs cooler – keep measuring
                if not m:
                    self.log(f"    -> {pct:+d} % | {off:+d} MHz: driver reset / no reading – not usable")
                    self.apply()
                    break
                pts[(pct, off)] = m
                loss = 1 - m["gflops"] / ref["gflops"]
                self.log(f"    -> {pct:+d} % | {off:+d} MHz: {m['gflops']:.1f} GFLOPS | {m['clock_mhz']} MHz at {m['power_w']:.0f} W "
                         f"({-loss * 100:+.1f} % speed, {m['gflops'] / max(1.0, m['power_w']):.2f} GF/W)")
                if obj == "perf":
                    if best_here and m["gflops"] < best_here["gflops"] * 1.003:
                        break                                     # more power limit adds nothing at this clock
                elif loss > max_loss + 0.02:
                    break                                         # any lower limit is only slower
                if not best_here or score(m) > score(best_here):
                    best_here = m
            if obj == "perf" and off > base_off and best_here and \
                    max(m["gflops"] for k, m in pts.items() if k[1] != off) >= best_here["gflops"] * 0.999:
                break                                             # a higher clock gave nothing – do not go further up

        if self.stopped():
            return
        # Pareto filter + goal metric + noise-aware tie-break
        feas = {k: m for k, m in pts.items() if obj == "perf" or 1 - m["gflops"] / ref["gflops"] <= max_loss + 0.003}
        front = {k: m for k, m in feas.items() if not any(o is not m and o["gflops"] >= m["gflops"] * 1.002
                                                         and o["power_w"] <= m["power_w"] - 3 for o in feas.values())}
        if not front:
            front = pts
        top = max(score(m) for m in front.values())
        tol = 0.004 if obj == "perf" else 0.01
        near = [k for k, m in front.items() if score(m) >= top * (1 - tol)]
        if obj == "edp":
            pick = max(near, key=lambda k: front[k]["gflops"])
        else:
            pick = min(near, key=lambda k: front[k]["power_w"])  # Max FPS / Quiet: equal speed -> less power
        # Refinement along the clock axis (owner logs 2026-11-24 18:42 / 19:09): the coarse grid left gains on the table –
        # Quiet & cool: -200 MHz -5.7 % at 216 W, -400 MHz -11.7 % at 167 W (just over the 10 % limit, 44 vs 37 GF/W);
        # Max FPS: +200 MHz still gave +1.7 % over +100 MHz. Speed-per-watt goals have their optimum AT the speed limit,
        # so bisect the offset towards it (2 extra points); Max FPS tries one more +100 MHz step while it still pays.
        if self._clk_info.get("supported") and not self.stopped():
            pct0, off0 = pick
            hi = int(self._clk_info.get("max", 0)) if self._clk_info.get("mode") == "offset" else 300
            if obj in ("eff", "edp"):
                better = [k for k, m in pts.items() if k[1] < off0 and k not in feas and score(m) > score(pts[pick])]
                if better:
                    lo_off, hi_off = off0, max(k[1] for k in better)          # lo_off feasible, hi_off too slow
                    for _ in range(2):
                        mid = int(round((lo_off + hi_off) / 2 / 25.0) * 25)
                        if mid in (lo_off, hi_off) or self.stopped():
                            break
                        if (pct0, mid) in pts:
                            m = pts[(pct0, mid)]                 # already measured in the grid
                        else:
                            if setp(pct0, mid) is None:
                                break
                            m = measure()
                            if not m or m == "hot":
                                self.apply()
                                break
                            pts[(pct0, mid)] = m
                        loss = 1 - m["gflops"] / ref["gflops"]
                        ok = loss <= max_loss + 0.003
                        self.log(f"    -> refine {pct0:+d} % | {mid:+d} MHz: {m['gflops']:.1f} GFLOPS at {m['power_w']:.0f} W "
                                 f"({-loss * 100:+.1f} % speed, {m['gflops'] / max(1.0, m['power_w']):.2f} GF/W)"
                                 + (" [OK]" if ok else " – too slow"))
                        if ok:
                            lo_off = mid
                            if score(m) > score(pts[pick]):
                                pick = (pct0, mid)
                        else:
                            hi_off = mid
            elif obj == "perf" and off0 > 0 and off0 == max(k[1] for k in pts) and off0 + 100 <= min(hi, 300):
                prev = [m["gflops"] for k, m in pts.items() if k[1] < off0]
                if prev and pts[pick]["gflops"] >= max(prev) * 1.01:
                    nxt = off0 + 100
                    if setp(pct0, nxt) is not None:
                        m = measure()
                        if m and m != "hot":
                            pts[(pct0, nxt)] = m
                            gain = m["gflops"] >= pts[pick]["gflops"] * 1.004
                            self.log(f"    -> extend {pct0:+d} % | {nxt:+d} MHz: {m['gflops']:.1f} GFLOPS | {m['clock_mhz']} MHz at "
                                     f"{m['power_w']:.0f} W" + (" [GAIN]" if gain else " – no extra speed"))
                            if gain:
                                pick = (pct0, nxt)
                        else:
                            self.apply()
        pct, off = pick
        best_m = pts[pick]
        self.p.smart_set_power(pct)
        if self._clk_info.get("supported") and (off != base_off or self.cap is not None):
            self.cap, self.cap_mhz = self.clock_value(off), off
        self.apply()
        self.power = pct
        loss = (best_m["gflops"] / ref["gflops"] - 1) * 100
        self.pl_result = {"pct": pct, "pwr0": int(ref["power_w"]), "pwr": int(best_m["power_w"]), "loss": round(loss, 1),
                          "clock_off": off, "objective": obj, "points": len(pts), "uv": int(self.uv or 0)}
        self.log(f"[OK] {g['label']}: power limit {pct:+d} %, max clock {off:+d} MHz – {ref['power_w']:.0f} W -> "
                 f"{best_m['power_w']:.0f} W, speed {loss:+.1f} %, {best_m['gflops'] / max(1.0, best_m['power_w']):.2f} GF/W "
                 f"(was {ref['gflops'] / max(1.0, ref['power_w']):.2f}; {len(pts)} points measured, {len(front)} Pareto-optimal).")

    def _hot_power_fallback(self, g, base_off, measure, setp):
        """v3.5.19 (Reddit staticm00nlight, v3.5.18 Quiet & cool / Standard, RX 9070 XT at >94 °C hotspot): the reference
        reading at 0 % hit the hotspot limit even with the fans at full speed, so the goal optimizer kept 0 % – the one
        goal that exists to make the card cooler did nothing. A card that reaches the limit at the factory power limit
        is exactly the case a lower limit fixes: walk down the goal's power-limit grid (at the current max clock) and take
        the FIRST point that measures below the hotspot limit (= the fastest cool point). If none does, take the lowest
        limit the driver accepts; the hardening still verifies everything (and reports a cooling limit if it stays hot)."""
        self.log("    [!] The card reaches the hotspot limit already at the factory power limit (even with the fans at full speed) – "
                 "a lower power limit is the fix: measuring the lower limits of the goal, the first one that stays cool is used...")
        pick, pick_m = None, None
        for pct in sorted((int(p) for p in g["pl_grid"] if int(p) < 0), reverse=True):
            if self.stopped():
                break
            if setp(pct, base_off) is None:
                continue                                          # outside the driver's range
            pick = pct                                            # lowest accepted so far (fallback if all stay hot)
            m = measure(False)
            if m == "hot":
                self.log(f"    -> {pct:+d} % | {base_off:+d} MHz: still at the hotspot limit")
                continue
            if not m:
                self.log(f"    -> {pct:+d} % | {base_off:+d} MHz: driver reset / no reading – not usable")
                continue
            pick_m = m
            self.log(f"    -> {pct:+d} % | {base_off:+d} MHz: {m['gflops']:.1f} GFLOPS | {m['clock_mhz']} MHz at {m['power_w']:.0f} W – "
                     "below the hotspot limit")
            break
        if pick is None:
            self.log("[!] Goal optimizer: the driver accepts no lower power limit – staying at 0 %. Improve airflow / fan curve.")
            self.p.smart_set_power(0)
            self.apply()
            return
        self.p.smart_set_power(pick)
        self.apply()
        self.power = pick
        self.pl_result = {"pct": pick, "pwr0": 0, "pwr": int(pick_m["power_w"]) if pick_m else 0, "loss": 0.0,
                          "clock_off": base_off, "objective": g.get("objective"), "points": 0, "thermal": True}
        self.log(f"[OK] {g['label']}: power limit {pick:+d} % – chosen because the card is too hot at 0 %"
                 + (f" ({pick_m['power_w']:.0f} W, below the hotspot limit)." if pick_m
                    else " (the lowest limit the driver accepts; still hot – the hardening decides).")
                 + " Less power = less heat and fan noise; the undervolt alone does not make the card cooler.")
