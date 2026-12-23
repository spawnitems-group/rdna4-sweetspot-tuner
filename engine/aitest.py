"""Optional AI checks, compared bit for bit.

"ai" runs AMD's hipBLASLt matrix kernels. "aimodel" adds PyTorch: about 11 GB of graphics memory in use, attention,
convolutions, load changes and transfers. It uses the Python environment that v3 stored in ai_python.txt.
"""
import json
import os
from pathlib import Path

from backends import BIN
import ai_pack
from ai_python_finder import rocm_torch_version
from . import probe

PROBE = "rdna4_aiprobe.exe" if os.name == "nt" else "rdna4_aiprobe"


class Unavailable(RuntimeError):
    """The AI libraries cannot run here. Not evidence for or against stability."""


def folders(state):
    yield state
    yield BIN
    if BIN.name == "SweetSpot" and BIN.parent.name == "dist":  # built inside the source tree
        yield BIN.parent.parent


def locate(state, gpu):
    """(probe, pack) after a full SHA-256 check, or None. Never downloads anything."""
    arch = ai_pack.arch_for_gpu(gpu)
    if arch is None:
        return None
    for folder in folders(state):
        info = ai_pack.status(folder)
        tool = next((path / PROBE for path in (BIN, folder) if (path / PROBE).is_file()), None)
        if tool and info["installed"] and info["arch"] == arch and ai_pack.verify(folder):
            return tool, folder / "ai_pack"
    return None


def readiness(state, gpu):
    """What the next search can run. Reads and hashes local files only, no network and no GPU load."""
    if ai_pack.arch_for_gpu(gpu) is None:
        return dict(pack="unsupported", model=False)
    if locate(state, gpu):
        return dict(pack="ready", model=locate_model(state) is not None)
    found = any((Path(folder) / "ai_pack" / "pack.json").is_file() for folder in folders(state))
    return dict(pack="damaged" if found else "missing", model=False)


def verify(rc, data, seconds, bus):
    if not isinstance(data, dict) or type(data.get("ok")) is not bool:
        raise probe.NoEvidence("ai lieferte keinen gültigen Prüfnachweis.")
    if rc == 3:
        raise Unavailable("Der KI-Test läuft auf diesem System nicht.")
    if data.get("pci_bus") != bus:
        raise RuntimeError("KI-Prüfer und PCI-Bus passen nicht zusammen.")
    runs = data.get("cycles")
    if rc == 2 and data["ok"] is False:
        # Anything other than a wrong product is a failed GPU call, usually a driver reset.
        if not str(data.get("reason", "")).startswith("wrong result"):
            raise RuntimeError("ai abgebrochen. GPU-Hang, Geräteverlust, PCIe- oder Massenfehler.")
        return dict(errors=1, checks=runs if type(runs) is int else 0)
    elapsed = data.get("seconds")
    if (rc != 0 or data["ok"] is not True or type(runs) is not int or runs <= 0
            or not probe.positive(elapsed) or elapsed < seconds * .95):
        raise probe.NoEvidence("ai lieferte keinen gültigen Prüfnachweis.", data)
    return dict(errors=0, checks=runs, seconds=elapsed)


def run(kit, bus, seconds, watch):
    tool, pack = kit
    cmd = [str(tool), "--pack", str(pack.resolve()), "--seconds", str(seconds), "--pci-bus", str(bus)]
    # Loading the libraries and the reference results takes a while on the first call.
    rc, reply, samples = probe.supervise(cmd, "ai", seconds + 60, watch)
    return samples.finish(verify(rc, reply, seconds, bus), "ai")


def locate_model(state):
    """(python, script) or None. Only the environment chosen earlier, no search across the disks."""
    for folder in folders(state):
        try:
            python = Path((folder / "ai_python.txt").read_text(encoding="utf-8-sig").strip())
            script = next((path / "ai_stress.py" for path in (folder, BIN) if (path / "ai_stress.py").is_file()), None)
            if script and python.is_absolute() and python.is_file() and rocm_torch_version(str(python)):
                return python, script
        except (OSError, ValueError):
            continue
    return None


def last_line(raw):
    """PyTorch may print notices before the result."""
    for line in reversed(raw.decode("utf-8", "replace").splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                return None
    return None


def verify_model(rc, data, seconds):
    """Only a calculation or memory error counts against the settings. Everything else is a missing test."""
    if not isinstance(data, dict) or type(data.get("ok")) is not bool:
        raise Unavailable("PyTorch lieferte kein Ergebnis.")
    runs, reason = data.get("cycles"), str(data.get("reason", ""))
    checks = runs if type(runs) is int and runs >= 0 else 0
    if rc == 2 and data["ok"] is False and "out of memory" not in reason.casefold():
        return dict(errors=1, checks=checks, parts={"vram" if reason.startswith("Speicherfehler") else "aimodel": 1})
    if (rc != 0 or data["ok"] is not True or not checks or not probe.positive(data.get("seconds"))
            or data["seconds"] < seconds * .95 or not probe.positive(data.get("vram_gb"))):
        raise Unavailable("PyTorch lieferte kein Ergebnis.")
    return dict(errors=0, checks=checks, seconds=data["seconds"], vram_gb=data["vram_gb"], parts={"aimodel": 0})


def run_model(kit, bus, name, seconds, watch):
    python, script = kit
    cmd = [str(python), "-X", "utf8", str(script), "--seconds", str(seconds), "--pci-bus", str(bus), "--gpu", name]
    # Importing PyTorch and filling the memory can take a minute on a cold disk.
    try:
        rc, reply, samples = probe.supervise(cmd, "aimodel", seconds + 180, watch, last_line)
    except OSError as exc:
        raise Unavailable("PyTorch lieferte kein Ergebnis.") from exc
    except probe.Hang:
        # It finished in time at the reference, or it is not used at all. A hang now counts like a wrong result.
        return dict(errors=1, checks=0, parts={"aimodel": 1})
    return samples.finish(verify_model(rc, reply, seconds), "aimodel")
