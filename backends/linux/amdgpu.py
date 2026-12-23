"""Strict parsers for amdgpu's sysfs ABI. Never invent absent driver ranges."""
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

from capabilities import Limit, identify

DRM = Path("/sys/class/drm")
MASK = Path("/sys/module/amdgpu/parameters/ppfeaturemask")
IDS = Path("/usr/share/libdrm/amdgpu.ids")
OVERDRIVE = 0x4000
PCI = re.compile(r"[0-9a-f]{4}:([0-9a-f]{2}):[01][0-9a-f]\.[0-7]", re.I)
WATT = 1_000_000


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def integer(path: Path) -> int | None:
    try:
        return int(read(path), 0)
    except ValueError:
        return None


def mask_error() -> str:
    mask = integer(MASK)
    if mask is None or not 0 <= mask <= 0xffffffff:
        return f"amdgpu.ppfeaturemask nicht lesbar. {MASK} und amdgpu-Treiber prüfen."
    if not mask & OVERDRIVE:
        return (f"OverDrive deaktiviert ({mask:#010x}). Für Bit 14 "
                f"amdgpu.ppfeaturemask={mask | OVERDRIVE:#010x} als Kernelparameter setzen und neu starten.")
    return ""


def _model(device: Path) -> str:
    name = read(device / "product_name")
    if identify(name):
        return name
    # libdrm ships an offline table keyed by both PCI device ID and revision.
    pci_id, rev = integer(device / "device"), integer(device / "revision")
    if pci_id is not None and rev is not None:
        for line in read(IDS).splitlines():
            fields = line.split(",", 2)
            if len(fields) == 3:
                try:
                    if (int(fields[0], 16), int(fields[1], 16)) == (pci_id, rev):
                        return fields[2].strip()
                except ValueError:
                    continue
    try:
        result = subprocess.run(["/usr/bin/lspci", "-D", "-s", device.name], capture_output=True,
                                text=True, errors="replace", timeout=2, check=True)
        match = re.search(r"\[(Radeon [^\]]+)\]", result.stdout, re.I)
        if match:
            return match[1]
    except (OSError, subprocess.SubprocessError):
        pass
    return name or "AMD GPU"


def fingerprint(device: Path) -> str:
    fields = [integer(device / key) for key in ("vendor", "device", "revision", "subsystem_vendor", "subsystem_device")]
    if (fields[0] != 0x1002 or any(value is None for value in fields)
            or (device / "driver").resolve().name != "amdgpu"):
        raise RuntimeError("GPU-Zuordnung und amdgpu-Treiber nicht überprüfbar.")
    return device.name + "-" + "-".join(f"{n:04x}" for n in fields)


@dataclass(frozen=True)
class Card:
    drm: str
    device: Path
    uid: str
    name: str
    bus: int

    def verify(self) -> None:
        if fingerprint(self.device) != self.uid:
            raise RuntimeError("Die GPU am PCI-Steckplatz hat sich geändert. Zugriff verweigert.")


def discover() -> list[Card]:
    cards = []
    for path in sorted(DRM.glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", path.name):
            continue
        dev = (path / "device").resolve()
        match = PCI.fullmatch(dev.name)
        if match is None:
            continue
        try:
            uid = fingerprint(dev)
        except RuntimeError:
            continue
        cards.append(Card(path.name, dev, uid, _model(dev), int(match[1], 16)))
    return sorted(cards, key=lambda card: not identify(card.name))


def select(gpu: str | None) -> Card:
    cards = discover()
    if not cards:
        raise RuntimeError("Keine amdgpu-GPU erkannt. /sys/class/drm/card*/device/driver prüfen.")
    if gpu is None:
        matches = [c for c in cards if identify(c.name)] or cards
    else:
        matches = [c for c in cards if gpu in (c.uid, c.device.name, c.drm, f"bus:{c.bus}")]
    if len(matches) != 1:
        raise RuntimeError("GPU-Auswahl fehlt oder ist mehrdeutig. Volle PCI-Adresse oder GPU-ID angeben.")
    card = matches[0]
    if sum(c.bus == card.bus for c in cards) > 1:
        raise RuntimeError("Mehrere GPUs teilen sich eine PCI-Busnummer. Keine eindeutige Lastzuordnung.")
    return card


def parse_od(text: str) -> dict[str, Limit]:
    """Pair each OD_* readback with its own OD_RANGE entry, independent of section order."""
    sections = {}
    key = ""
    for line in text.upper().splitlines():
        line = line.strip()
        if re.fullmatch(r"OD_\w+:", line):
            key = line[:-1]
            if key in sections:
                raise RuntimeError(f"Doppelter amdgpu-Abschnitt {key}.")
            sections[key] = []
        elif key and line:
            sections[key].append(line)
    ranges = sections.get("OD_RANGE", [])
    result = {}
    for key, names, unit, mode in (
        ("uv", ("VO", "VDDGFX_OFFSET"), "MV", "offset"),
        ("clock", ("SCLK_OFFSET",), "MHZ", "offset"),
        ("clock", ("SCLK",), "MHZ", "absolute"),
        ("vram", ("MCLK",), "MHZ", "absolute"),
    ):
        values = [sections["OD_" + name] for name in names if "OD_" + name in sections]
        pairs = [m for line in ranges for name in names
                 if (m := re.fullmatch(fr"{name}:\s*(-?\d+)\s*{unit}\s+(-?\d+)\s*{unit}", line))]
        if len(values) != 1 or len(pairs) != 1:
            continue
        low, high = map(int, pairs[0].groups())
        if mode == "offset":
            offset = re.fullmatch(fr"(-?\d+)\s*{unit}", " ".join(values[0]))
            if not offset or not low <= 0 <= high:
                continue
            current = int(offset[1])
            if key == "uv":
                high = min(high, 0)
        else:
            levels = re.fullmatch(r"0:\s*(\d+)\s*MHZ 1:\s*(\d+)\s*MHZ", " ".join(values[0]))
            if not levels:
                continue
            low = max(low, int(levels[1]), 1)
            current = int(levels[2])
        if key in result:
            raise RuntimeError("Widersprüchliche GPU-Taktmodelle.")
        if low < high and low <= current <= high:
            result[key] = Limit(low, high, 1, current, 0 if mode == "offset" else None, mode)
    return result


def voltage_is_neutral(text: str) -> bool:
    # SMU11 often has a current value without a range. It is still useful for reset
    # verification even though changing the offset is disabled on such firmware.
    if not re.search(r"^OD_(?:VO|VDDGFX_OFFSET):", text, re.I | re.M):
        return True
    readings = re.findall(r"^OD_(?:VO|VDDGFX_OFFSET):\s*(-?\d+)\s*mV\s*$", text, re.I | re.M)
    return len(readings) == 1 and int(readings[0]) == 0


@dataclass(frozen=True)
class Power:
    """amdgpu truncates µW to whole W. Round before writing and verify the actual cap in µW."""
    watts: int
    limit: Limit

    def cap(self, percent: int) -> int:
        return ((self.watts * (100 + percent) + 50) // 100) * WATT

    @classmethod
    def probe(cls, hwmon: Path) -> "Power | None":
        raw = [integer(hwmon / ("power1_cap" + name)) for name in ("_min", "_max", "_default", "")]
        if any(v is None or v <= 0 or v % WATT for v in raw):
            return None
        lo, hi, base, current = [v // WATT for v in raw]
        if not (lo <= current <= hi and lo <= base <= hi and hi > lo):
            return None
        # Below 100 W, nearby percentage values may alias. Use unambiguous integer steps.
        step = (100 + base - 1) // base
        low = -((base - lo) * 100 // (base * step)) * step
        high = ((hi - base) * 100 // (base * step)) * step
        pct = round((current - base) * 100 / (step * base)) * step
        if not low <= pct <= high or low == high:
            return None
        power = cls(base, Limit(low, high, step, pct, 0, "offset"))
        return power if power.cap(pct) == raw[3] else None


@dataclass(frozen=True)
class Fan:
    points: tuple[tuple[int, int], ...]
    temperature: tuple[int, int]
    speed: tuple[int, int]

    @classmethod
    def parse(cls, text: str) -> "Fan | None":
        match = re.fullmatch(
            r"OD_FAN_CURVE:\s*((?:\d+:\s*\d+C\s+\d+%\s+)+)OD_RANGE:\s*"
            r"FAN_CURVE\(hotspot temp\):\s*(\d+)C\s+(\d+)C\s+FAN_CURVE\(fan speed\):\s*(\d+)%\s+(\d+)%", text.strip(), re.I)
        if not match:
            return None
        points = []
        for i, t, p in re.findall(r"(\d+):\s*(\d+)C\s+(\d+)%", match[1], re.I):
            if int(i) != len(points):
                return None
            points.append((int(t), int(p)))
        return cls(tuple(points), (int(match[2]), int(match[3])), (int(match[4]), int(match[5])))

    def validate(self, points) -> None:
        if not isinstance(points, (list, tuple)) or not 2 <= len(points) == len(self.points) <= 16:
            raise RuntimeError("Anzahl der Lüfterpunkte passt nicht zum Treiber.")
        prev_temp, prev_speed = -1, 0
        for pair in points:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or any(type(v) is not int for v in pair):
                raise RuntimeError("Ungültiger Lüfterkurvenpunkt.")
            t, p = pair
            if (not self.temperature[0] <= t <= self.temperature[1] or not self.speed[0] <= p <= self.speed[1]
                    or t <= prev_temp or not prev_speed <= p <= 100):
                raise RuntimeError("Lüfterkurve nicht monoton oder außerhalb der Treibergrenzen.")
            prev_temp, prev_speed = t, p


def sensors(device: Path, hwmon: Path) -> dict:
    sample = {}
    for key, filename, scale in (
        ("temp_c", "temp1_input", 1000), ("hotspot_c", "temp2_input", 1000), ("memory_c", "temp3_input", 1000),
        ("gpu_mhz", "freq1_input", WATT), ("vram_mhz", "freq2_input", WATT),
        ("fan_rpm", "fan1_input", 1), ("voltage_mv", "in0_input", 1),
        ("power_w", "power1_average", WATT), ("power_w", "power1_input", WATT),
    ):
        if key in sample:
            continue
        if key in ("hotspot_c", "memory_c"):
            label = read(hwmon / filename.replace("_input", "_label")).lower()
            expected = ("junction", "hotspot", "hot spot") if key == "hotspot_c" else ("mem", "memory", "vram")
            if label and label not in expected:
                continue
        value = integer(hwmon / filename)
        if value is not None and value >= 0:
            sample[key] = value / scale if scale != 1 else value
    busy = integer(device / "gpu_busy_percent")
    if busy is not None and 0 <= busy <= 100:
        sample["busy_pct"] = busy
    used = integer(device / "mem_info_vram_used")
    if used is not None and used >= 0:
        sample["vram_used_mb"] = used // (1024 * 1024)
    ras = read(device / "ras" / "umc_err_count")
    for field, key in (("ce", "ecc_corrected"), ("ue", "ecc_uncorrected")):
        if counter := re.search(fr"^{field}:\s*(\d+)\s*$", ras, re.M | re.I):
            sample[key] = int(counter[1])
    return sample
