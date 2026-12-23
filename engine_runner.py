"""Smart engine, part 1: running rdna4_stress, crash/hang guard, card profile, self-check (split out of smart_engine.py in v3.5.33, code unchanged)."""
from gpu_evidence import outcome, read_result
import json
import os
import subprocess
import threading
import time

from engine_common import (  # noqa: F401
    COLLAPSE_ERRORS,
    ENGINE_VERSION,
    FAN_RAMP_GRACE_S,
    HANG_UV_MIN_MV,
    HARD_HOTSPOT_C,
    MAX_HOTSPOT_C,
    STALL_FACTOR,
)


class EngineRunnerMixin:
    def hang_guard(self):
        """Previous run ended INSIDE a test (black screen / hard hang / power-off): stay clear of that value for good –
        unless the value was so close to factory that it cannot be the undervolt (v3.5.21, see HANG_UV_MIN_MV)."""
        prof = self.load_profile()
        pr = prof.get("probe")
        hang = dict(prof.get("hang") or {})
        if pr:
            v, u = int(pr.get("vram") or 0), int(pr.get("uv") or 0)
            self.log(f"[!] The last tuning run ended in the middle of a test ({pr.get('test')} at {u} mV | {v or 'factory'} MHz, "
                     f"{pr.get('t')}) – the PC restarted, hung or went black.")
            why = ""
            info = getattr(self.p, "smart_crash_info", None)
            if info and pr.get("ts"):
                try:
                    why = info(int(pr["ts"])) or ""
                except Exception:
                    why = ""
            if why:
                self.log(f"    -> Windows event log: {why}")
            restarts = int(prof.get("restarts") or 0) + 1
            if v and v > self.base_vram:
                hang["vram"] = min(int(hang.get("vram") or 99999), v)
                self.log("    -> this memory clock is now treated as unsafe on this card.")
            elif u <= HANG_UV_MIN_MV:
                hang["uv"] = max(int(hang.get("uv") or -999), u)
                self.log("    -> this voltage is now treated as unsafe on this card.")
            else:
                self.log(f"    -> NOT stored as a voltage limit: {u} mV is too close to the factory voltage to be the undervolt "
                         "(a too-deep undervolt shows up as wrong results, not as a restart at a mild offset). A sudden "
                         "restart here usually means the power supply switched off on the test's fast load jumps (its "
                         "over-current protection), or the system itself is not stable. Check: More options -> Stability "
                         "check -> Factory; if the PC restarts there too, it is not the tuning.")
            if restarts >= 2:
                self.log(f"[!] This PC has restarted {restarts}x during tuning runs. Repeated restarts at different steps point to "
                         "the power supply (wattage / quality, one cable per 8-pin / 12V-2x6 connector, no daisy chain) or a "
                         "system problem, not to the GPU values.")
            self.save_profile(probe=None, hang=hang, restarts=restarts)
        if hang.get("uv") and int(hang["uv"]) > HANG_UV_MIN_MV:
            # v3.5.21: older versions stored every restart as a voltage limit – a mild one is dropped again
            self.log(f"    -> dropped the stored voltage limit {hang['uv']} mV from an earlier restart (too close to the factory "
                     "voltage to be the undervolt – it would hold the result near 0 mV).")
            hang.pop("uv", None)
            self.save_profile(hang=hang)
        if hang.get("vram"):
            cap = int(hang["vram"]) - self._vstep(25)
            if cap < self.vram_max:
                self.vram_max = max(self.base_vram, cap)
                self.log(f"    -> memory search stops at {self.vram_max} MHz ({hang['vram']} MHz hung or collapsed on this card before; "
                         "delete card_profile.json to forget it).")
        if hang.get("uv"):
            floor = min(0, int(hang["uv"]) + 10)
            if floor > self.uv_floor:
                self.uv_floor = floor
                self.log(f"    -> voltage search stops at {self.uv_floor} mV ({hang['uv']} mV hung this system before; "
                         "delete card_profile.json to forget it).")

    def _run(self, test, seconds, extra=None, label=None, hot=True):
        """Run rdna4_stress and watch the GPU meanwhile. Returns a dict with 'verdict':
        pass | fail (wrong results) | crash (device lost / hang / driver reset) | thermal | unusable."""
        args = [self.tool, "--test", test, "--seconds", f"{seconds:g}", "--quiet"]
        if self.pci_bus is not None:
            args += ["--pci-bus", str(self.pci_bus)]
            if self.gpu_name and self.gpu_name not in ("GPU", "SIM"):
                args += ["--gpu-name", str(self.gpu_name)]
        if not self.rt_ok:
            args.append("--no-rt")
        args += self.mat_args
        if hot and test not in ("boost", "idlejump", "info"):        # v3.5.8 / v3.5.34: heat DURING the test, never during boost/idlejump/info
            args.append("--hot")
        args += [str(a) for a in (extra or [])]
        flags = 0x08000000 if os.name == "nt" else 0      # CREATE_NO_WINDOW
        t0 = time.time()
        tele = {"pwr": [], "clk": [], "hot": 0.0, "hots": []}
        try:
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace", creationflags=flags)
        except Exception as e:
            return {"verdict": "unusable", "note": f"cannot start rdna4_stress: {e}"}
        out = {"text": ""}
        reader = threading.Thread(target=lambda: out.__setitem__("text", proc.stdout.read()), daemon=True)
        reader.start()
        aborted = thermal = timed_out = False
        hot_hits = 0
        hard_hits = 0
        limit = seconds + 90
        stream_fn = getattr(self.p, "smart_telemetry_stream", None)
        stream = None
        if stream_fn:
            try:
                stream = stream_fn(limit, 150)
            except Exception:
                stream = None
        poll_sleep = 0.25 if stream is not None else 0.6
        # Scale hit thresholds to polling cadence so wall-clock grace (3.5 s in first 6 s, 1.8 s steady, 0.5-1.2 s hard) matches
        hard_need = 3 if stream is not None else 2
        grace_need = 14 if stream is not None else 5
        steady_need = 7 if stream is not None else 3
        try:
            while proc.poll() is None:
                if self.stopped():
                    aborted = True
                    proc.kill()
                    break
                if time.time() - t0 > limit:
                    timed_out = True
                    proc.kill()
                    break
                samples = stream.drain() if stream is not None else []
                # v3.5.30: an alive stream with no new sample adds nothing (no double counting of one reading); a stalled
                # or exited stream (driver reset) falls back to a direct status read instead of re-using an old value.
                fresh = stream is not None and (stream.fresh() if hasattr(stream, "fresh") else stream.latest() is not None)
                if not samples and not fresh:
                    s0 = self.p.smart_status() or {}
                    samples = [s0] if s0 else []
                for s in samples:
                    if s.get("power_w"):
                        tele["pwr"].append(float(s["power_w"]))
                    if s.get("gpu_mhz"):
                        tele["clk"].append(int(s["gpu_mhz"]))
                    hot = float(s.get("hotspot_c") or 0)
                    tele["hot"] = max(tele["hot"], hot)
                    if hot:
                        tele["hots"].append(hot)
                    hard_hits = hard_hits + 1 if hot >= HARD_HOTSPOT_C else 0
                    hot_hits = hot_hits + 1 if hot >= MAX_HOTSPOT_C else 0
                    need_hits = grace_need if (time.time() - t0) < FAN_RAMP_GRACE_S else steady_need
                    if hard_hits >= hard_need or hot_hits >= need_hits:
                        thermal = True
                        proc.kill()
                        break
                if thermal:
                    break
                self.report()
                time.sleep(poll_sleep)
        finally:
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
                reader.join(timeout=5)
            finally:
                proc.stdout.close()
                if stream is not None:
                    stream.close()
        if aborted:
            return {"verdict": "aborted"}
        obj = read_result(out["text"])
        res = obj if isinstance(obj, dict) else {}
        rc = proc.returncode
        res["rc"] = rc
        # v3.5.29: exclude idle startup readings (< 45 W during shader/BLAS init) from pwr_avg when active load samples exist
        active_pwr = [w for w in tele["pwr"] if w >= 45.0]
        pwr_use = active_pwr if active_pwr else tele["pwr"]
        res["pwr_avg"] = round(sum(pwr_use) / len(pwr_use), 1) if pwr_use else 0
        res["clk_max"] = max(tele["clk"]) if tele["clk"] else 0
        res["hot_max"] = tele["hot"]
        res["hot_avg"] = round(sum(tele["hots"]) / len(tele["hots"])) if tele["hots"] else 0
        reset_seen = self.p.smart_driver_reset_since(t0 - 2)
        res["elapsed"] = round(time.time() - t0, 1)
        if thermal:
            res["verdict"] = "thermal"
            res["note"] = f"hotspot {tele['hot']:.0f} °C, limit {MAX_HOTSPOT_C:.0f} °C"
        elif getattr(self, "_validating", False) and not reset_seen and (
                timed_out or outcome(rc, res, test, seconds, self.pci_bus) == "tool_error"):
            res["verdict"] = "unusable"
            res["note"] = "tool timeout" if timed_out else "unconfirmed, short or mismatched stress result"
        elif rc == 0 and res.get("ok") and not reset_seen:
            res["verdict"] = "pass"
        elif rc == 2:
            res["verdict"] = "fail"
        elif rc == 3:
            res["verdict"] = "unusable"
        else:
            res["verdict"] = "crash"
            res.setdefault("note", "driver reset" if reset_seen else (
                "no JSON output (exit 0)" if rc == 0 else f"tool ended unexpectedly (exit {rc})"
            ))
        if res["verdict"] == "fail" and reset_seen:
            # v3.5.20: wrong results AND a driver reset – before, this stayed "fail" and the card was not reset
            res["verdict"] = "crash"
            res["note"] = f"{res.get('errors', '?')} wrong results + driver reset"
        if res["verdict"] == "fail":
            stalled = res["elapsed"] > seconds * STALL_FACTOR + 20
            if int(res.get("errors") or 0) >= COLLAPSE_ERRORS or stalled:
                res["collapse"] = True
                res["note"] = (f"collapse: {res.get('errors', '?')} wrong results"
                               + (f", the {seconds:g} s test took {res['elapsed']:.0f} s" if stalled else ""))
        if (res["verdict"] == "crash" or res.get("collapse")) and not getattr(self, "_validating", False):
            self.p.smart_reset()
            time.sleep(3.0)
            if res.get("collapse") and self.vram_oc and self.vram and self.vram > self.base_vram:
                self.apply(self.uv, self.base_vram)   # never sit on a collapsed memory clock – the caller applies the next value
            else:
                self.apply()
        return res

    def short(self, r):
        v = r.get("verdict")
        if v == "pass":
            extra = f" | {r['vram_gbps']:.1f} GB/s" if r.get("vram_gbps") else ""
            hot = f" | hotspot {r['hot_avg']}-{r.get('hot_max', 0):.0f} °C" if r.get("hot_avg") else ""
            return f"0 errors{extra} | peak {r.get('clk_max', 0)} MHz | {r.get('pwr_avg', 0)} W{hot}"
        if v == "fail":
            bad = ", ".join(f"{k} {n}" for k, n in (r.get("parts") or {}).items() if n)
            return (f"{r.get('errors', '?')} wrong results ({bad or r.get('first_error', '')})"
                    + (f" – {r['note']}" if r.get("collapse") else ""))
        note = r.get("note", "")
        return f"{v}: {note}" if note else str(v)

    # ------------------------------------------------------------------------------------------ card profile
    def load_profile(self):
        try:
            with open(self.profile_file, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict) or d.get("gpu") != self.gpu_name:
                return {}
            # Multi-GPU safety: if two identical cards exist, never mix card profiles from different PCI slots
            if self.pci_bus is not None and d.get("pci_bus") is not None:
                if int(d["pci_bus"]) != int(self.pci_bus):
                    return {}
            return d
        except Exception:
            return {}

    def save_profile(self, **kw):
        """Atomic write + fsync so a hard reboot / black screen right after writing a probe marker never corrupts card_profile.json."""
        d = self.load_profile()
        d.update(kw, gpu=self.gpu_name, updated=time.strftime("%Y-%m-%d %H:%M"))
        if self.pci_bus is not None:
            d["pci_bus"] = int(self.pci_bus)
        tmp = self.profile_file + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp, self.profile_file)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    # ------------------------------------------------------------------------------------------ phases
    def selfcheck(self):
        self.log(f"Smart engine {ENGINE_VERSION}: self-check of the stress tool at factory settings (20 s)...")
        if self.apply(0, self.base_vram) is not True:
            self.log("[!] Factory profile was not confirmed. No load started.")
            return None
        if "--no-gemm" not in self.mat_args and "--no-mat" not in self.mat_args and not getattr(self, "_gemm_checked", False):
            # the GEMM-from-VRAM path runs alone first: a driver that cannot run it must never cost the whole self-check
            self._gemm_checked = True
            g = self.run("gemm", 6)
            if g.get("verdict") == "aborted" or self.stopped():
                return "aborted"
            if g.get("gemm") != "ok" or g["verdict"] != "pass":
                self.mat_args.append("--no-gemm")
                why = "not supported" if g.get("gemm") in ("unsupported", None) or g["verdict"] == "unusable" else self.short(g)
                self.log(f"    -> FP16 GEMM test (matrix multiply from VRAM): off ({why}).")
            else:
                self.log(f"    -> FP16 GEMM test (matrix multiply from VRAM, like PyTorch): ok ({self.short(g)})")
        r = self.run("selfcheck", 20)
        if r.get("verdict") == "aborted" or self.stopped():
            return "aborted"
        info = r.get("info") or {}
        if info:
            self.log(f"    -> {info.get('gpu')} | {info.get('cus')} CUs | VRAM {info.get('vram_total_gb')} GB "
                     f"(free {round(info.get('vram_budget_gb', 0) - info.get('vram_used_gb', 0), 1)} GB) | "
                     f"hardware ray tracing: {'yes' if info.get('ray_query') else 'no'}")
        if info:
            self.log(f"    -> FP16 matrix test: {self.mat_label(r.get('mat'), info)}")
            self.log("    -> graphics-pipeline test (rasterizer, blending, textures – game load): "
                     + {"ok": "on", "disabled": "off", "unsupported": "not available on this driver"}.get(r.get("gfx", ""), str(r.get("gfx"))))
        if r["verdict"] == "pass":
            self.rt_ok = r.get("rt") == "ok"
            self.mat_mode = r.get("mat", "?")
            self.log(f"[OK] Self-check clean ({self.short(r)}).")
            self.ai_precheck()
            return "aborted" if self.stopped() else True
        if r["verdict"] == "fail":
            parts = r.get("parts") or {}
            gfxbad = (parts.get("gfx") or 0) + (parts.get("gfxburst") or 0)
            if gfxbad and sum(v for k, v in parts.items() if k not in ("gfx", "gfxburst")) == 0 and "--no-gfx" not in self.mat_args:
                # same rule as for the optional matrix paths: a test that is not reproducible at factory never judges the card
                self.mat_args.append("--no-gfx")
                self.log("[!] Graphics test not reproducible on this driver at factory settings -> graphics test off, self-check repeated.")
                return self.selfcheck()
            gemmbad = (parts.get("gemm") or 0) + (parts.get("gemmfull") or 0) + (parts.get("gemmsmall") or 0)
            if gemmbad and sum(v for k, v in parts.items() if k not in ("gemm", "gemmfull", "gemmsmall")) == 0 and "--no-gemm" not in self.mat_args:
                self.mat_args.append("--no-gemm")
                self.log("[!] FP16 GEMM results not reproducible at factory settings -> GEMM test off, self-check repeated.")
                return self.selfcheck()
            matbad = (parts.get("mat") or 0) + (parts.get("matjump") or 0) + (parts.get("matfull") or 0)
            if matbad and sum(v for k, v in parts.items() if k not in ("mat", "matjump", "matfull")) == 0 and "--no-mat" not in self.mat_args:
                # a driver whose matrix path is not reproducible at factory settings: never judge the card with it
                self.mat_args = (["--mat-f16"] if r.get("mat") == "wmma" else ["--no-mat"]) + ["--no-gemm"]
                self.log(f"[!] FP16 matrix results ({r.get('mat')}) not reproducible on this driver at factory settings -> "
                         f"retrying the self-check with {self.mat_args[0]}.")
                return self.selfcheck()
            if parts.get("rt") and sum(v for k, v in parts.items() if k != "rt") == 0:
                self.rt_ok = False
                self.log("[!] Ray tracing results are not reproducible on this driver even at factory settings -> "
                         "RT test disabled, all other tests stay active.")
                self.ai_precheck()
                return "aborted" if self.stopped() else True
            self.log(f"[ERROR] Wrong results already at FACTORY settings ({self.short(r)}). Something else is unstable "
                     "(other overclock tool, faulty card, driver). Tuning stopped – nothing was changed.")
            return False
        if r["verdict"] == "thermal":
            # v3.5.14 (Reddit, staticm00nlight: "thermal" in the self-check -> classic search without error counting ->
            # -87 mV, Stellar Blade failed): heat is never a reason to fall back to the blind classic search.
            if not getattr(self, "_sc_hot_retry", False) and hasattr(self.p, "smart_fan_boost") and self.p.smart_fan_boost(True):
                self._sc_hot_retry = True
                self.log(f"[!] Hotspot reached the tuner's limit in the self-check ({self.short(r)}) – cooling down and "
                         "repeating it with the fans at full speed...")
                try:
                    cooled = self.p.smart_cooldown(60.0, 90)
                    if getattr(self, "_validating", False) and cooled is not True:
                        return "too_hot"
                    return self.selfcheck()
                finally:
                    self.p.smart_fan_boost(False)
            self.log(f"[!] Hotspot reached the tuner's limit already at FACTORY settings ({self.short(r)})"
                     + (" even with the fans at full speed" if getattr(self, "_sc_hot_retry", False) else "")
                     + ". The card cannot be tested safely – improve airflow / fan curve, then re-run.")
            return "too_hot"
        if r.get("rc") == 0 and r["verdict"] == "crash" and not getattr(self, "_sc_empty_retry", False):
            self._sc_empty_retry = True
            self.log("[!] Self-check ended with exit 0 and no JSON output – retrying once after 1.5 s...")
            time.sleep(1.5)
            return self.selfcheck()
        self.log(f"[!] Stress tool not usable ({self.short(r)}) -> falling back to the classic search.")
        return None

    @staticmethod
    def mat_label(mode, info):
        return {"wmma": "matrix cores (WMMA, VK_KHR_cooperative_matrix)", "fp16": "packed FP16 FMA (driver offers no matrix cores)",
                "disabled": "off", "unsupported": "not available on this driver", "no-fp16": "not available (no FP16 shaders)"}.get(
                    mode or "", f"{mode} (matrix cores: {'yes' if info.get('matrix_cores') else 'no'})")

    def ai_precheck(self):
        """Optional AI soak (ROCm/PyTorch): only used if it is clean at factory settings."""
        if not self.cfg["ai_s"] or self.stopped():
            return
        v, text = self.p.smart_ai_soak(25)
        if v == "aborted" or self.stopped():
            return
        if v == "pass":
            self.log(f"[OK] Optional AI soak available and clean at factory settings ({text}) – used as an extra judge.")
        else:
            self.cfg["ai_s"] = 0
            why = ("ROCm/PyTorch not installed" if not text else text) if v == "skip" else f"{v}: {text}"
            self.log("Optional AI soak not used (" + why + ").")
            if v == "skip" and "busy" in (text or ""):   # v3.5.11 (Reddit, tsoltan): only when a port is really busy
                # v3.5.6 log 18:03: the AI Studio / ComfyUI was running -> soak skipped, but the log said "not installed"
                self.log("[!] An AI app is using the GPU – close the AI Studio / ComfyUI and re-run: without the AI soak "
                         "the result is NOT verified for AI work (on the author's card the AI edge was ~25 mV higher).")
