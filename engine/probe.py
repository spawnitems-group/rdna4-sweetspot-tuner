"""Subprocess boundary for the bundled Vulkan verifier."""
import math
import os
import subprocess
import tempfile
import time

from backends import BIN
from .quality import Window
from gpu_evidence import outcome, read_result

SEED = 481516
HOT = ("suite", "screen", "selfcheck", "aicycle", "mat", "matjump", "gemm", "gemmfull")
TOOL = BIN / ("rdna4_stress.exe" if os.name == "nt" else "rdna4_stress")


class Hang(RuntimeError):
    """The test program did not end in time."""


class NoEvidence(RuntimeError):
    """The verifier ended without a usable result. Says nothing about the GPU settings."""
    def __init__(self, message, data=None):
        super().__init__(message)
        # Numbers and part names only. Notes may contain paths or driver text.
        self.facts = {k: data[k] for k in ("seconds", "checks", "errors", "ok") if type(data.get(k)) in (int, float, bool)} \
            if isinstance(data, dict) else {}
        if isinstance(data, dict) and isinstance(data.get("parts"), dict):
            self.facts["parts"] = sorted(str(name)[:24] for name in data["parts"])[:32]


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def verify(rc, data, name, seconds, bus):
    info = data.get("info") if isinstance(data, dict) else None
    if (not isinstance(info, dict) or type(info.get("pci_bus")) is not int or info["pci_bus"] != bus
            or info.get("vendor") != 0x1002 or data.get("protocol") != 2 or data.get("test") != name
            or data.get("tool") != "rdna4_stress"):
        detail = data.get("note", "") if isinstance(data, dict) else ""
        raise RuntimeError(f"Vulkan-Prüfer oder PCI-Bus passt nicht. Hilfsprogramme neu bauen. {detail}")
    if name == "info":
        used = info.get("vram_used_gb")
        if (rc != 0 or data.get("ok") is not True or data.get("hang") is not False
                or data.get("device_lost") is not False or data.get("errors") != 0 or data.get("pcie_errors") != 0
                or info.get("memory_budget") is not True or not positive(info.get("vram_total_gb")) or not positive(info.get("vram_budget_gb"))
                or type(used) not in (int, float) or not math.isfinite(used) or used < 0):
            raise RuntimeError("Vulkan-Speicherbelegung oder Gerätestatus nicht prüfbar.")
        if (info["vram_budget_gb"] - used) < info["vram_total_gb"] * .65:
            raise RuntimeError("Zu wenig freies Vulkan-Speicherbudget für einen vollständigen VRAM-Test.")
        return data
    if not positive(seconds):
        raise RuntimeError("Ungültige Testdauer.")
    verdict = outcome(rc, data, name, seconds, bus)
    if verdict == "tool_error":
        raise NoEvidence(f"{name} lieferte keinen gültigen Prüfnachweis. {data.get('note', '')}", data)
    if data["hang"] or data["device_lost"] or data["pcie_errors"] or data["errors"] >= 10000:
        raise RuntimeError(f"{name} abgebrochen. GPU-Hang, Geräteverlust, PCIe- oder Massenfehler.")
    if verdict == "pass":
        parts = data.get("parts")
        required = {"suite": {"boost", "transient", "vram", "gfxburst", "varload"},
                    "screen": {"boost", "gfxburst", "varload"}, "selfcheck": {"vram", "boost", "gfxburst"}}
        if (not isinstance(parts, dict) or not required.get(name, {name}).issubset(parts)
                or any(type(x) is not int or x != 0 for x in parts.values())):
            raise NoEvidence(f"Unvollständige Prüfabschnitte bei {name}.", data)
        if name == "vram" and not (positive(data.get("vram_gbps")) and positive(data.get("vram_gb"))
                                   and positive(info.get("vram_total_gb"))
                                   and data["vram_gb"] >= info["vram_total_gb"] * .5):
            raise RuntimeError("Keine verwertbare VRAM-Bandbreite oder Speicherabdeckung.")
        if name == "alu" and not positive(data.get("gops")):
            raise RuntimeError("Leistungsmessung fehlgeschlagen.")
    return data


def allocation(info, sample):
    """Cap the Vulkan client's budget by the global driver headroom, both in GiB."""
    total = info["vram_total_gb"]
    remaining = min(total, info["vram_budget_gb"] - info["vram_used_gb"])
    if "vram_used_mb" in sample:
        used = sample["vram_used_mb"]
        if type(used) not in (int, float) or not math.isfinite(used) or used < 0:
            raise RuntimeError("VRAM-Belegung ungültig.")
        remaining = min(remaining, total - used / 1024)
    if remaining < total * .65:
        raise RuntimeError("Zu wenig VRAM frei. Bitte Anwendungen mit GPU-Last schließen.")
    return math.floor(remaining * .85 * 4) / 4


def run(bus, stage, seconds, watch, fill_gb=None):
    if not TOOL.is_file():
        raise RuntimeError("Vulkan-Prüfer fehlt. Bitte zuerst die Hilfsprogramme bauen.")
    cmd = [str(TOOL), "--pci-bus", str(bus), "--test", stage, "--seconds", str(seconds),
           "--seed", str(SEED), "--fill", "85", "--quiet"]
    if fill_gb is not None and stage in ("suite", "selfcheck", "vram", "aicycle"):
        cmd += ["--fill-gb", str(fill_gb)]
        if stage == "aicycle":
            cmd.append("--hold")
    if stage in HOT:
        cmd.append("--hot")
    rc, reply, samples = supervise(cmd, stage, seconds + 25, watch)
    return samples.finish(verify(rc, reply, stage, seconds, bus), stage)


def supervise(cmd, stage, timeout, watch, parse=read_result):
    samples = Window()
    deadline = time.monotonic() + timeout
    # Never block the thermal watchdog on stdout. Kill and reap on every exit path.
    with tempfile.TemporaryFile() as output:
        child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            while child.poll() is None:
                if time.monotonic() >= deadline:
                    raise Hang(f"{stage} reagiert nicht mehr.")
                try:
                    child.wait(timeout=.45)
                except subprocess.TimeoutExpired:
                    sample = watch()
                    samples.add(sample, time.monotonic())
            output.seek(0)
            return child.returncode, parse(output.read(65536)), samples
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
