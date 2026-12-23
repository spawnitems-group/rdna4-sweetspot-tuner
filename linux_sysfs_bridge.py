#!/usr/bin/env python3
"""RDNA 4 Linux bridge: amdgpu OverDrive (pp_od_clk_voltage) + hwmon telemetry.

Used as a module by autotuner_linux.py (class RDNA4LinuxSysfsBridge) and as a CLI by the systemd service:
    linux_sysfs_bridge.py --status | --set-uv <mV> | --set-vram <MHz> <flag> | --set-power <percent> | --reset
    linux_sysfs_bridge.py --diagnose [--json]   (v3.5.33: read-only system check with a fix for every problem)"""
import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time

# v3.5.33: roots are module variables so the tests can point them at a simulated sysfs tree (tests/test_linux_sysfs.py)
SYSFS_DRM = "/sys/class/drm"
SYSFS_AMDGPU_MODULE = "/sys/module/amdgpu"
PP_OVERDRIVE_MASK = 0x4000      # amdgpu.ppfeaturemask bit that unlocks OverDrive (pp_od_clk_voltage)


def _pci_slot_and_bus(device_path):
    """Extract PCI slot (e.g. '0000:03:00.0') and decimal bus number (e.g. 3) from a DRM device symlink."""
    try:
        slot = os.path.basename(os.path.realpath(device_path))
        m = re.match(r"^[0-9a-fA-F]{4}:([0-9a-fA-F]{2}):[0-9a-fA-F]{2}\.[0-9a-fA-F]$", slot)
        if m:
            return slot, int(m.group(1), 16)
    except Exception:
        pass
    return "", -1


def _is_integrated_name(name, vram_mb=0):
    lc = str(name or "").lower()
    if re.search(r"\brx\s*\d{3,4}\b", lc) or "pro " in lc or "instinct" in lc or re.search(r"\bw[67]\d{3}\b", lc):
        return False
    if any(k in lc for k in ("radeon(tm) graphics", "radeon graphics", "raphael", "granite ridge",
                             "phoenix", "rembrandt", "cezanne", "renoir", "barcelo", "vega ", "780m", "890m", "680m")):
        return True
    return 0 < int(vram_mb or 0) <= 2048


def _gpu_name_for_device(device_path, pci_slot=""):
    if device_path:
        try:
            pn = os.path.join(device_path, "product_name")
            if os.path.exists(pn):
                with open(pn, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read().strip()
                if txt:
                    return txt
        except Exception:
            pass
    try:
        # v3.5.30: no shell (pci_slot comes from sysfs, but keep it injection-proof)
        args = ["lspci", "-s", pci_slot] if pci_slot else ["lspci", "-d", "1002:"]
        res = subprocess.run(args, capture_output=True, text=True, timeout=5)
        lines = [ln for ln in res.stdout.splitlines() if re.search(r"vga|display", ln, re.I)] if not pci_slot else res.stdout.splitlines()
        out = (lines[0] if lines else "").strip()
        m = re.search(r"\[(Radeon[^\]]+)\]", out)
        if m:
            return "AMD " + m.group(1)
        m2 = re.search(r":\s*(.+)$", out)
        if m2 and "amd" in m2.group(1).lower():
            return m2.group(1).strip()
    except Exception:
        pass
    return "AMD Radeon RDNA 4 GPU"


def list_amd_gpus():
    """Enumerate all AMD DRM GPUs, sorted with OverDrive-capable discrete GPUs first (iGPUs last)."""
    gpus = []
    for idx, card in enumerate(sorted(glob.glob(os.path.join(SYSFS_DRM, "card[0-9]*", "device")))):
        vendor_path = os.path.join(card, "vendor")
        if not os.path.exists(vendor_path):
            continue
        try:
            with open(vendor_path, "r") as f:
                if "0x1002" not in f.read().strip().lower():
                    continue
        except Exception:
            continue
        card_name = os.path.basename(os.path.dirname(card))
        pci_slot, pci_bus = _pci_slot_and_bus(card)
        vram_mb = read_int(os.path.join(card, "mem_info_vram_total"), 1024 * 1024)
        overdrive = os.path.exists(os.path.join(card, "pp_od_clk_voltage"))
        name = _gpu_name_for_device(card, pci_slot)
        gtype = "integrated" if _is_integrated_name(name, vram_mb) else "discrete"
        gpus.append({
            "index": idx,
            "card": card_name,
            "device_path": card,
            "pci_slot": pci_slot,
            "pci_bus": pci_bus,
            "name": name,
            "type": gtype,
            "vram_mb": vram_mb,
            "overdrive": overdrive,
        })
    gpus.sort(key=lambda g: (0 if g["overdrive"] else 1, 0 if g["type"] == "discrete" else 1, -int(g["vram_mb"] or 0), g["card"]))
    return gpus


def find_amd_gpu(gpu_spec=None):
    gpus = list_amd_gpus()
    if gpu_spec is not None and str(gpu_spec).strip() != "":
        s = str(gpu_spec).strip()
        sl = s.lower()
        bus_req = None
        if sl.startswith("bus:"):
            try:
                bus_req = int(sl[4:])
            except ValueError:
                bus_req = -999
        elif sl.isdigit():
            bus_req = int(sl)
        for g in gpus:
            if g["card"].lower() == sl or g["device_path"] == s or (g["pci_slot"] and g["pci_slot"].lower() == sl):
                return g["device_path"] if g["overdrive"] else None
            if bus_req is not None and g["pci_bus"] == bus_req:
                return g["device_path"] if g["overdrive"] else None
        if sl.isdigit():
            i = int(sl)
            if 0 <= i < len(gpus) and gpus[i]["overdrive"]:
                return gpus[i]["device_path"]
        return None
    for g in gpus:
        if g["overdrive"]:
            return g["device_path"]
    return None


def get_hwmon_path(device_path):
    hwmons = glob.glob(os.path.join(device_path, "hwmon", "hwmon*"))
    return hwmons[0] if hwmons else None


def read_int(path, scale=1):
    try:
        with open(path, "r") as f:
            return int(f.read().strip()) // scale
    except Exception:
        return 0


def get_od_ranges(device_path):
    od_file = os.path.join(device_path, "pp_od_clk_voltage")
    ranges = {"vram_min": 500, "vram_max": 3000, "vo_min": -200, "vo_max": 0}
    try:
        with open(od_file, "r") as f:
            content = f.read()
        m_vram = re.search(r"MCLK:\s*(\d+)Mhz\s*(\d+)Mhz", content)
        if m_vram:
            ranges["vram_min"] = int(m_vram.group(1))
            ranges["vram_max"] = int(m_vram.group(2))
        # voltage-offset range: "VO:" (RDNA 4 kernels) or "VDDGFX_OFFSET:" (RDNA 3), units mV/mv
        m_vo = re.search(r"(?:\bVO|VDDGFX_OFFSET):\s*(-?\d+)\s*mV\s*(-?\d+)\s*mV", content.split("OD_RANGE:")[-1], re.I)
        if m_vo:
            ranges["vo_min"] = int(m_vo.group(1))
            ranges["vo_max"] = int(m_vo.group(2))
        # current max memory clock (= stock right after a reset). Linux reports the real memory clock, which is half
        # the "effective" value Adrenalin shows on Windows for GDDR6 (e.g. 1250 here = 2500 there).
        uv = re.search(r"OD_(?:VO|VDDGFX_OFFSET):\s*(-?\d+)\s*mV", content, re.I)
        if uv:
            ranges["uv_cur"] = int(uv.group(1))
        m_mc = re.search(r"OD_MCLK:\s*\n\s*0:\s*\d+\s*Mhz\s*\n\s*1:\s*(\d+)\s*Mhz", content, re.I)
        if m_mc:
            ranges["mclk_cur"] = int(m_mc.group(1))
    except Exception:
        pass
    return ranges


def _ppfeaturemask():
    """amdgpu.ppfeaturemask as int (None if the module parameter is not readable)."""
    try:
        with open(os.path.join(SYSFS_AMDGPU_MODULE, "parameters", "ppfeaturemask"), "r") as f:
            return int(f.read().strip(), 0)
    except Exception:
        return None


def diagnose(gpu=None):
    """v3.5.33: everything the tuner needs on Linux, checked one by one, each with a plain fix.
    Returns {"checks": [{"name", "ok": True|False|None, "detail", "fix"}], "ready": bool, ...}. Read-only: writes nothing.
    Contains no user name, host name or home path, so the report can be posted in a bug report as it is."""
    checks = []

    def add(name, ok, detail, fix=""):
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix if ok is not True else ""})

    add("Kernel", True, platform.release() or "unknown")
    loaded = os.path.isdir(SYSFS_AMDGPU_MODULE)
    add("amdgpu driver loaded", loaded, "yes" if loaded else "no",
        "The amdgpu kernel driver is not loaded - RDNA 4 needs Linux 6.13 or newer with amdgpu.")
    mask = _ppfeaturemask()
    if mask is None:
        add("OverDrive unlocked (ppfeaturemask)", None, "not readable",
            "Add amdgpu.ppfeaturemask=0xffffffff to the kernel command line and reboot.")
    else:
        od_bit = bool(mask & PP_OVERDRIVE_MASK)
        add("OverDrive unlocked (ppfeaturemask)", od_bit, hex(mask),
            "Add amdgpu.ppfeaturemask=0xffffffff to the kernel command line (GRUB / systemd-boot) and reboot.")
    gpus = list_amd_gpus()
    add("AMD GPUs found", bool(gpus), ", ".join(f"{g['card']}: {g['name']} ({g['type']}, bus {g['pci_bus']}, "
                                                 f"OverDrive {'yes' if g['overdrive'] else 'no'})" for g in gpus) or "none",
        "No AMD GPU in /sys/class/drm - is the card in use by the amdgpu driver (not vfio / passthrough)?")
    dev = find_amd_gpu(gpu)
    add("GPU with OverDrive selected", bool(dev), os.path.basename(os.path.dirname(dev)) if dev else "none",
        "No GPU exposes pp_od_clk_voltage - unlock OverDrive (ppfeaturemask) or pick the card with --gpu.")
    info = {"gpu": None, "ranges": None}
    if dev:
        name = _gpu_name_for_device(dev, _pci_slot_and_bus(dev)[0])
        info["gpu"] = name
        rdna4 = bool(re.search(r"\b(9070|9060)\b", name))
        add("RDNA 4 card", rdna4 or None, name,
            "Not an RX 9070 / 9060 card - RX 6000/7000 work only with --experimental-legacy.")
        r = get_od_ranges(dev)
        info["ranges"] = r
        add("Voltage offset range", r.get("vo_min", 0) < 0, f"{r.get('vo_min')} .. {r.get('vo_max')} mV",
            "The driver offers no negative voltage offset - kernel too old (needs 6.13+) or OverDrive locked.")
        add("Memory clock range", r.get("vram_max", 0) > r.get("vram_min", 0),
            f"{r.get('vram_min')} .. {r.get('vram_max')} MHz (current max {r.get('mclk_cur', '?')} MHz)", "")
        h = get_hwmon_path(dev)
        add("hwmon sensors", bool(h), os.path.basename(h) if h else "none",
            "No hwmon folder for the card - temperatures and power cannot be read (driver problem).")
        if h:
            hot = os.path.exists(os.path.join(h, "temp2_input"))
            add("Hotspot temperature", hot, "temp2_input" if hot else "missing",
                "No hotspot sensor - the tuner falls back to the edge temperature (less safety margin).")
            pw = any(os.path.exists(os.path.join(h, n)) for n in ("power1_average", "power1_input"))
            add("Power reading", pw, "yes" if pw else "missing", "No power sensor - the goal optimizer cannot measure efficiency.")
            cap = os.path.exists(os.path.join(h, "power1_cap")) and read_int(os.path.join(h, "power1_cap_default")) > 0
            add("Power limit control", cap, "power1_cap" if cap else "missing", "The power limit stays at factory (power1_cap not available).")
            fan = os.path.exists(os.path.join(h, "pwm1_enable")) and os.path.exists(os.path.join(h, "pwm1"))
            add("Fan control (fan boost)", fan or None, "pwm1" if fan else "missing",
                "No pwm1 - the fans cannot be boosted for hot tests (tuning still works, tests may stop at the heat limit).")
    root = (os.geteuid() == 0) if hasattr(os, "geteuid") else False
    add("Root rights", root or None, "yes" if root else "no (needed to write values - run with sudo)",
        "Run the tuner with sudo; reading this report works without.")
    here = os.path.dirname(os.path.abspath(__file__))
    stress = os.path.isfile(os.path.join(here, "rdna4_stress")) and os.access(os.path.join(here, "rdna4_stress"), os.X_OK)
    add("rdna4_stress test engine built", stress, "yes" if stress else "no", "Run ./build_linux.sh once (needs g++ or clang++).")
    vk = any(os.path.exists(p) for p in ("/usr/lib/libvulkan.so.1", "/usr/lib64/libvulkan.so.1", "/usr/lib/x86_64-linux-gnu/libvulkan.so.1"))
    add("Vulkan runtime (libvulkan.so.1)", vk or None, "found" if vk else "not found in the usual places",
        "Install the Vulkan loader + Mesa RADV (e.g. vulkan-radeon / mesa-vulkan-drivers).")
    sysd = shutil.which("systemctl") is not None
    add("systemd (apply at boot)", sysd or None, "yes" if sysd else "no", "Without systemd the values are not re-applied at boot (use --no-persist).")
    ready = all(c["ok"] is not False for c in checks)
    return {"status": "ok", "ready": ready, "checks": checks, **info}


def format_diagnose(d):
    """Plain-text report of diagnose(): one line per check, the fix below every problem."""
    sym = {True: "[OK]  ", False: "[X]   ", None: "[?]   "}
    out = ["RDNA 4 Sweet-Spot Tuner - Linux check", ""]
    for c in d.get("checks", []):
        out.append(f"{sym[c['ok']]}{c['name']}: {c['detail']}")
        if c["ok"] is not True and c.get("fix"):
            out.append(f"      -> {c['fix']}")
    out += ["", "Ready to tune." if d.get("ready") else "Not ready yet - fix the [X] lines above, then run this check again.",
            "Lines with [?] are optional or could not be checked."]
    return "\n".join(out)


class RDNA4LinuxSysfsBridge:
    """All methods return a dict; failures are reported as {"error": "..."} instead of raising."""

    def __init__(self, gpu=None):
        self.gpu_spec = gpu
        self.device = find_amd_gpu(gpu)
        self.hwmon = get_hwmon_path(self.device) if self.device else None
        self.pci_slot, self.pci_bus = _pci_slot_and_bus(self.device) if self.device else ("", -1)
        self.card_name = os.path.basename(os.path.dirname(self.device)) if self.device else ""
        self._fan_saved = None

    def _check(self, need_root=False):
        if not self.device:
            if self.gpu_spec:
                return {"error": f"Requested AMD GPU '{self.gpu_spec}' not found or OverDrive not enabled."}
            return {"error": "No AMD GPU with enabled OverDrive found. Set amdgpu.ppfeaturemask=0xffffffff and reboot."}
        if need_root and os.geteuid() != 0:
            return {"error": "Root privileges (sudo) required to write to sysfs"}
        return None

    def gpu_name(self):
        return _gpu_name_for_device(self.device, self.pci_slot)

    def get_telemetry(self):
        err = self._check()
        if err:
            return err
        if not self.hwmon:
            return {"error": "No hwmon interface found"}
        h = self.hwmon
        hotspot = read_int(os.path.join(h, "temp2_input"), 1000) or read_int(os.path.join(h, "temp1_input"), 1000)
        gpu_mhz = read_int(os.path.join(h, "freq1_input"), 1000000)
        power_w = read_int(os.path.join(h, "power1_average"), 1000000) or read_int(os.path.join(h, "power1_input"), 1000000)
        return {"status": "ok", "gpu_name": self.gpu_name(), "card": self.card_name, "pci_bus": self.pci_bus,
                "hotspot_c": hotspot, "gpu_mhz": gpu_mhz, "gfx_mhz": gpu_mhz,
                "vram_mhz": read_int(os.path.join(h, "freq2_input"), 1000000), "power_w": power_w,
                "fan_rpm": read_int(os.path.join(h, "fan1_input")), "limits": get_od_ranges(self.device)}

    def _write_od(self, commands):
        err = self._check(need_root=True)
        if err:
            return err
        try:
            with open(os.path.join(self.device, "pp_od_clk_voltage"), "w") as f:
                for cmd in commands:
                    f.write(f"{cmd}\n")
                    f.flush()
                f.write("c\n")
                f.flush()
            return {"status": "ok"}
        except Exception as e:
            return {"error": f"Failed to write pp_od_clk_voltage ({e}). Is amdgpu.ppfeaturemask=0xffffffff set?"}

    def set_uv(self, uv_mv):
        r = get_od_ranges(self.device) if self.device else {}
        if r and uv_mv < r["vo_min"]:
            return {"error": f"Voltage offset below driver minimum ({r['vo_min']} mV)"}
        result = self._write_od([f"vo {int(uv_mv)}"])
        if result.get("status") == "ok":
            current = get_od_ranges(self.device).get("uv_cur")
            if current is not None and current != int(uv_mv):
                return {"error": f"Voltage offset {uv_mv} mV did not take effect ({current} mV)"}
        return result

    def set_vram(self, vram_mhz):
        target = int(vram_mhz)
        r = get_od_ranges(self.device) if self.device else {}
        if r and target > r["vram_max"]:
            return {"error": f"VRAM clock exceeds driver maximum ({r['vram_max']} MHz)"}
        res = self._write_od([f"m 1 {target}"])
        if "error" in res:
            return res
        # v3.5.27 (real Linux RX 9070 XT log): right after a Vulkan device-lost / amdgpu reset, pp_od_clk_voltage
        # can accept a write without applying it (leaving MCLK at stock for the whole soak). Read back mclk_cur
        # and retry once after a brief settle if it did not stick.
        cur = get_od_ranges(self.device).get("mclk_cur")
        if cur is None or int(cur) != target:
            time.sleep(0.6)
            res = self._write_od([f"m 1 {target}"])
            if "error" in res:
                return res
            cur2 = get_od_ranges(self.device).get("mclk_cur")
            if cur2 is None or int(cur2) != target:
                return {"error": f"VRAM clock {target} MHz did not take effect (driver kept {cur2} MHz)"}
        return res

    def set_fan_boost(self, enable=True):
        """Temporarily set GPU fans to 100 % via hwmon pwm1_enable/pwm1 (v3.5.27), saving and restoring the original mode."""
        err = self._check(need_root=True)
        if err:
            return err
        if not self.hwmon:
            return {"error": "No hwmon interface found"}
        en_path = os.path.join(self.hwmon, "pwm1_enable")
        pwm_path = os.path.join(self.hwmon, "pwm1")
        if not (os.path.isfile(en_path) and os.path.isfile(pwm_path)):
            return {"error": "hwmon pwm1 fan control not available"}
        try:
            if enable:
                if self._fan_saved is None:
                    with open(en_path, "r") as f:
                        old_en = f.read().strip()
                    with open(pwm_path, "r") as f:
                        old_pwm = f.read().strip()
                    self._fan_saved = (old_en, old_pwm)
                pwm_max = read_int(os.path.join(self.hwmon, "pwm1_max")) or 255
                with open(en_path, "w") as f:
                    f.write("1\n")
                with open(pwm_path, "w") as f:
                    f.write(f"{pwm_max}\n")
                return {"status": "ok", "fan_boost": True}
            if self._fan_saved is None:
                return {"status": "ok", "fan_boost": False}
            old_en, old_pwm = self._fan_saved
            self._fan_saved = None
            with open(en_path, "w") as f:
                f.write(f"{old_en}\n")
            if old_en == "1" and old_pwm:
                with open(pwm_path, "w") as f:
                    f.write(f"{old_pwm}\n")
            return {"status": "ok", "fan_boost": False}
        except Exception as e:
            return {"error": f"Failed to control hwmon fan speed ({e})"}

    def clock_cap_info(self):
        """Boost-clock cap support. RDNA 4 kernels expose an SCLK offset ("OD_SCLK_OFFSET", written as "s <offset>"),
        RDNA 2/3 an absolute max SCLK ("OD_SCLK: 1: <MHz>", written as "s 1 <MHz>")."""
        err = self._check()
        if err:
            return {"supported": False, **err}
        try:
            with open(os.path.join(self.device, "pp_od_clk_voltage"), "r") as f:
                content = f.read()
        except Exception as e:
            return {"supported": False, "error": str(e)}
        m = re.search(r"OD_SCLK_OFFSET:\s*\n?\s*(-?\d+)\s*Mhz", content, re.I)
        if m:
            rng = re.search(r"SCLK_OFFSET:\s*(-?\d+)\s*Mhz\s*(-?\d+)\s*Mhz", content.split("OD_RANGE:")[-1], re.I)
            lo, hi = (int(rng.group(1)), int(rng.group(2))) if rng else (-500, 1000)
            return {"supported": True, "mode": "offset", "min": lo, "max": hi, "default": 0, "current": int(m.group(1))}
        m = re.search(r"OD_SCLK:\s*\n\s*0:\s*(\d+)Mhz\s*\n\s*1:\s*(\d+)Mhz", content, re.I)
        if m:
            rng = re.search(r"SCLK:\s*(\d+)Mhz\s*(\d+)Mhz", content.split("OD_RANGE:")[-1], re.I)
            lo, hi = (int(rng.group(1)), int(rng.group(2))) if rng else (500, int(m.group(2)))
            return {"supported": True, "mode": "absolute", "min": lo, "max": hi, "default": int(m.group(2)), "current": int(m.group(2))}
        return {"supported": False}

    def set_clock_cap(self, value):
        info = self.clock_cap_info()
        if not info.get("supported"):
            return {"error": "Boost-clock cap not supported by this kernel/GPU"}
        v = max(info["min"], min(info["max"], int(value)))
        if v != int(value):
            return {"error": "Clock cap outside supported range"}
        result = self._write_od([f"s {v}"] if info["mode"] == "offset" else [f"s 1 {v}"])
        if result.get("status") == "ok" and self.clock_cap_info().get("current") != v:
            return {"error": "Clock cap readback mismatch"}
        return result

    def apply_tuning(self, uv_mv, vram_mhz):
        res = self.set_uv(uv_mv)
        return res if "error" in res else self.set_vram(vram_mhz)

    def set_power_limit(self, percent):
        """Power cap relative to the board default (hwmon power1_cap), e.g. -5 or +10."""
        err = self._check(need_root=True)
        if err:
            return err
        if not self.hwmon:
            return {"error": "No hwmon interface found"}
        default = read_int(os.path.join(self.hwmon, "power1_cap_default"))
        cap_max = read_int(os.path.join(self.hwmon, "power1_cap_max"))
        cap_min = read_int(os.path.join(self.hwmon, "power1_cap_min"))
        if default <= 0:
            return {"error": "power1_cap_default not available"}
        target = int(default * (100 + int(percent)) / 100)
        if (cap_max and target > cap_max) or (cap_min and target < cap_min):
            return {"error": "Requested power cap outside driver range"}
        return self._write_power_cap(target)

    def power_matches(self, percent):
        if not self.hwmon:
            return False
        default = read_int(os.path.join(self.hwmon, "power1_cap_default"))
        actual = read_int(os.path.join(self.hwmon, "power1_cap"))
        return default > 0 and actual > 0 and actual == int(default * (100 + int(percent)) / 100)

    def _write_power_cap(self, target):
        if self._check(need_root=True) or not self.hwmon or target <= 0:
            return {"error": "Cannot restore power cap"}
        try:
            with open(os.path.join(self.hwmon, "power1_cap"), "w") as f:
                f.write(str(target))
            actual = read_int(os.path.join(self.hwmon, "power1_cap"))
            if actual != target:
                return {"error": f"Power cap readback {actual} differs from {target}"}
            return {"status": "ok", "power_cap_w": actual // 1000000}
        except Exception as e:
            return {"error": f"Failed to write power1_cap ({e})"}

    def snapshot_tuning(self):
        """Refuse the transient check if its changes cannot be reversed."""
        if self._check() or not self.hwmon or self.pci_bus < 0:
            return None
        lim = get_od_ranges(self.device)
        clock = self.clock_cap_info()
        cap = read_int(os.path.join(self.hwmon, "power1_cap"))
        if ("uv_cur" not in lim or not lim.get("mclk_cur") or cap <= 0
                or not clock.get("supported") or clock.get("current") is None):
            return None
        return (self.pci_slot, self.pci_bus, lim["uv_cur"], lim["mclk_cur"], clock["current"], cap)

    def restore_tuning(self, snapshot):
        if not snapshot or snapshot[:2] != (self.pci_slot, self.pci_bus):
            return {"error": "GPU changed"}
        _, _, uv, mem, clock, cap = snapshot
        try:
            for fn, args in ((self.reset, ()), (self.set_uv, (uv,)), (self.set_vram, (mem,)),
                             (self.set_clock_cap, (clock,)), (self._write_power_cap, (cap,))):
                res = fn(*args)
                if res.get("status") != "ok" or "error" in res:
                    raise RuntimeError(f"{fn.__name__} failed")
            if self.snapshot_tuning() != snapshot:
                raise RuntimeError("Readback mismatch")
            return {"status": "ok"}
        except Exception as exc:
            return {"error": str(exc), "fallback_reset": self.reset()}

    def reset(self, expected_memory=None):
        err = self._check(need_root=True)
        if err:
            return err
        try:
            with open(os.path.join(self.device, "pp_od_clk_voltage"), "w") as f:
                f.write("r\n")
                f.flush()
                f.write("c\n")
                f.flush()
            if not self.hwmon:
                return {"error": "OverDrive reset but power cap cannot be checked"}
            if not os.path.exists(os.path.join(self.hwmon, "power1_cap")):
                return {"error": "OverDrive reset but power cap unavailable"}
            power = self.set_power_limit(0)
            if power.get("status") != "ok" or not self.power_matches(0):
                return {"error": f"OverDrive reset but power reset failed: {power}"}
            if expected_memory is not None:
                lim = get_od_ranges(self.device)
                clock = self.clock_cap_info()
                if (lim.get("uv_cur") != 0 or lim.get("mclk_cur") != expected_memory
                        or not clock.get("supported") or clock.get("current") is None
                        or (clock.get("mode") == "offset" and clock["current"] != 0)):
                    return {"error": "Post-reset limits unconfirmed"}
            return {"status": "ok", "action": "reset_to_factory"}
        except Exception as e:
            return {"error": str(e)}


def main():
    parser = argparse.ArgumentParser(description="Universal RDNA 4 Linux sysfs bridge")
    parser.add_argument("--list-gpus", action="store_true", help="List detected AMD GPUs with card name, PCI bus and type")
    parser.add_argument("--gpu", default=None, help="Select GPU by card (card1), PCI slot (0000:03:00.0) or bus (bus:3)")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--set-uv", type=int, help="Voltage offset in mV (e.g. -30)")
    parser.add_argument("--set-vram", nargs="+", type=int, metavar="FREQ_MHZ", help="VRAM clock in MHz (a second value is accepted and ignored)")
    parser.add_argument("--set-power", type=int, help="Power limit in percent relative to default (e.g. -5)")
    parser.add_argument("--get-clock", action="store_true", help="Boost-clock cap support and range")
    parser.add_argument("--set-clock", type=int, help="Boost-clock cap (offset on RDNA 4, absolute MHz on RDNA 2/3)")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--diagnose", action="store_true", help="Check everything the tuner needs (read-only) and print a report")
    parser.add_argument("--json", action="store_true", help="With --diagnose: machine-readable output")
    args = parser.parse_args()
    if args.diagnose:
        d = diagnose(args.gpu)
        print(json.dumps(d) if args.json else format_diagnose(d))
        sys.exit(0 if d["ready"] else 1)
    if args.list_gpus:
        print(json.dumps({"status": "ok", "gpus": list_amd_gpus()}))
        sys.exit(0)
    b = RDNA4LinuxSysfsBridge(gpu=args.gpu)
    if args.status:
        res = b.get_telemetry()
    elif args.set_uv is not None:
        res = b.set_uv(args.set_uv)
    elif args.set_vram is not None:
        res = b.set_vram(args.set_vram[0])
    elif args.set_power is not None:
        res = b.set_power_limit(args.set_power)
    elif args.get_clock:
        res = b.clock_cap_info()
    elif args.set_clock is not None:
        res = b.set_clock_cap(args.set_clock)
    elif args.reset:
        res = b.reset()
    else:
        parser.print_help()
        return
    print(json.dumps(res))
    sys.exit(1 if "error" in res else 0)


if __name__ == "__main__":
    main()
