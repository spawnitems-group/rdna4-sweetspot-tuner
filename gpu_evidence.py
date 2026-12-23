"""Shared validation for fixed GPU profiles and the isolated Linux boot service."""
import json
import math
import os
import subprocess
import time

COLD_PLAN = (("boost", 15), ("idlejump", 20), ("vram", 30), ("gfxburst", 20))


def accepted(reply):
    return isinstance(reply, dict) and reply.get("status") == "ok" and "error" not in reply


def outcome(rc, data, name, seconds, bus=None):
    """Distinguish a real failure from absence of evidence. A failed tool is never a pass."""
    if not isinstance(data, dict) or data.get("tool") != "rdna4_stress" or data.get("test") != name:
        return "tool_error"
    if bus is not None and (not isinstance(data.get("info"), dict) or data["info"].get("pci_bus") != bus):
        return "tool_error"
    for field in ("errors", "pcie_errors", "checks"):
        if type(data.get(field)) is not int or data[field] < 0:
            return "tool_error"
    if any(type(data.get(k)) is not bool for k in ("ok", "hang", "device_lost")):
        return "tool_error"
    if rc == 4 and data["ok"] is False and (data["hang"] or data["device_lost"]):
        return "unstable"
    if rc == 2 and data.get("ok") is False and (data["errors"] or data["pcie_errors"]):
        return "unstable"
    elapsed = data.get("seconds")
    if (rc != 0 or data.get("ok") is not True or data["errors"] or data["pcie_errors"] or not data["checks"]
            or data.get("hang") is not False or data.get("device_lost") is not False
            or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < seconds * 0.95):
        return "tool_error"
    return "pass"


def read_result(stdout):
    try:
        # --quiet should produce exactly one final result.
        return json.loads(stdout.strip())
    except (ValueError, AttributeError):
        return None


def linux_boot(bridge, v, canary, stress, save, note, *, run=subprocess.run, sleep=time.sleep):
    """Root service. All mutable state belongs to this one protected installation."""
    def require(reply, step):
        if not accepted(reply):
            raise RuntimeError(f"{step} unconfirmed: {reply}")

    def confirm():
        actual = bridge.get_telemetry()
        require(actual, "profile readback")
        lim = actual.get("limits", {})
        clock = bridge.clock_cap_info()
        if (actual.get("pci_bus") != bus or lim.get("mclk_cur") != v["vram_mhz"]
                or lim.get("uv_cur") != v["uv_mv"] or not bridge.power_matches(v.get("power_pct", 0))
                or (v.get("clock_cap") is not None and clock.get("current") != v["clock_cap"])
                or (v.get("clock_cap") is None and clock.get("mode") == "offset" and clock.get("current") != 0)):
            raise RuntimeError("Applied settings do not match profile")

    def apply():
        if v.get("power_pct"):
            require(bridge.set_power_limit(v["power_pct"]), "power")
        require(bridge.set_uv(v["uv_mv"]), "voltage")
        require(bridge.set_vram(v["vram_mhz"]), "VRAM")
        if v.get("clock_cap") is not None:
            require(bridge.set_clock_cap(v["clock_cap"]), "clock")
        confirm()

    def profile():
        key = {k: v.get(k) for k in ("gpu", "pci_bus", "uv_mv", "vram_mhz", "power_pct", "clock_cap")}
        key["kernel"] = os.uname().release if hasattr(os, "uname") else None
        return key

    def block(reason, reset=False):
        v.update(blocked=True, last_apply=None, coldboot_verified=None, coldboot_profile=None)
        persisted = False
        try:
            save(v)
            persisted = True
        except OSError as exc:
            note(f"Cannot save block: {exc}")
        note(f"Auto-apply paused: {reason}")
        if reset:
            try:
                require(bridge.reset(expected_memory=v["base_vram_mhz"]), "rollback")
                note("Reset acknowledged. Auto-apply remains paused.")
                if persisted and os.path.exists(canary):
                    os.unlink(canary)
            except Exception as exc:
                note(f"RESET INCOMPLETE: {exc}")
        return 2

    def now():
        return time.strftime("%Y-%m-%dT%H:%M:%S")

    bus = v.get("pci_bus")
    if (type(bus) is not int or bus < 0 or bridge.pci_bus != bus or not v.get("gpu")
            or v["gpu"] not in (bridge.pci_slot, bridge.card_name)):
        return block("GPU identity or PCI bus mismatch")
    if os.path.exists(canary):
        return block("interrupted boot", reset=True)
    if v.get("blocked"):
        note("Auto-apply paused. Review the saved profile.")
        return 2
    try:
        journal = run(["journalctl", "-k", "-b", "-1", "--no-pager", "-q"],
                      capture_output=True, text=True, timeout=20)
        if journal.returncode == 0 and any(x in journal.stdout.lower() for x in
                ("gpu reset", "ring gfx", "job timed out", "gpu recovery")):
            v["uv_mv"] = min(0, v["uv_mv"] + v["heal_mv"])
            v["vram_mhz"] = max(v["base_vram_mhz"], v["vram_mhz"] - v["heal_vram_mhz"])
            v.update(coldboot_pending=True, coldboot_verified=None, heals=int(v.get("heals", 0)) + 1)
            note("amdgpu reset detected. Rechecking adjusted profile.")
    except (OSError, subprocess.SubprocessError) as exc:
        note(f"Kernel log unavailable: {exc}")
    with open(canary, "x", encoding="utf-8") as marker:
        marker.write("1")
        marker.flush()
        os.fsync(marker.fileno())
    try:
        require(bridge.reset(expected_memory=v["base_vram_mhz"]), "initial reset")
        apply()
        sleep(15)
        if not v.get("coldboot_verified") or v.get("coldboot_profile") != profile():
            v.update(coldboot_verified=None, coldboot_pending=True)
        if v.get("coldboot_pending"):
            v["coldboot_verified"] = None
            telemetry = bridge.get_telemetry()
            require(telemetry, "GPU telemetry")
            hot = float(telemetry.get("hotspot_c") or 0)
            if not 0 < hot <= 50:
                note("Cold-boot check postponed. No cold hotspot reading.")
            else:
                v["coldboot_attempts"] = int(v.get("coldboot_attempts", 0)) + 1
                save(v)
                for name, seconds in COLD_PLAN:
                    confirm()
                    try:
                        result = run([stress, "--test", name, "--seconds", str(seconds), "--quiet",
                                      "--pci-bus", str(bus)], capture_output=True, text=True, timeout=seconds + 90)
                        data = read_result(result.stdout)
                        verdict = outcome(result.returncode, data, name, seconds, bus)
                    except (OSError, subprocess.SubprocessError, UnicodeError):
                        verdict = "tool_error"
                    if verdict == "tool_error":
                        v["coldboot_tool_errors"] = int(v.get("coldboot_tool_errors", 0)) + 1
                        return block(f"Invalid or missing {name} result", reset=True)
                    if verdict == "unstable":
                        strikes = int(v.get("coldboot_failures", 0)) + 1
                        v["coldboot_failures"] = strikes
                        if strikes >= 3:
                            v.update(uv_mv=0, vram_mhz=v["base_vram_mhz"], power_pct=0, clock_cap=None,
                                     coldboot_pending=False)
                            return block("Three confirmed cold-boot failures", reset=True)
                        require(bridge.reset(expected_memory=v["base_vram_mhz"]), "recovery reset")
                        parts = data.get("parts") or {}
                        core_only = (name == "vram" and parts.get("gfx", 0) > 0 and not parts.get("vram")
                                     and not data.get("pcie_errors"))
                        v["uv_mv"] = min(0, v["uv_mv"] + 10)
                        if not core_only:
                            v["vram_mhz"] = max(v["base_vram_mhz"], v["vram_mhz"] - v["cold_vram_step"])
                        apply()
                        note(f"Cold-boot check failed at {name}. Adjusted profile pending retest.")
                        break
                else:
                    confirm()
                    v.update(coldboot_pending=False, coldboot_verified=now(), coldboot_failures=0, coldboot_profile=profile())
                    note("Cold-boot check passed. All four stages completed.")
        confirm()
        v["last_apply"] = now()
        save(v)
        os.unlink(canary)
        return 0
    except Exception as exc:
        return block(str(exc), reset=True)

