"""Local, bounded history. A stored result is evidence, never authority to write to a GPU."""
import csv
from copy import deepcopy
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import tempfile
import time

from . import atomic, decode_profile, identity, profile_data, read

RETENTION = 12
MAX_FILE = 16 * 1024 * 1024
SENSOR_LIMIT = 20000
KEYS = ("uv", "clock", "vram", "power", "fan")
COLUMNS = ("time", "action", "outcome", "kind", "stage", "phase", "ok", *KEYS, "requested_s", "seconds",
           "errors", "checks", "parts", "power_w", "hotspot_c", "temp_c", "memory_c", "voltage_mv", "gpu_mhz",
           "effective_mhz", "vram_mhz", "gops", "vram_gbps", "vram_gb", "fan_rpm", "busy_pct", "vram_used_mb",
           "ecc_corrected", "ecc_uncorrected", "pcie_errors", "error", "data")


def _stamp(device, driver):
    data = [identity(device), device.timing, driver, {k: [v.mode, v.low, v.high, v.step, v.default]
                                                    for k, v in device.controls.items()}]
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _csv_value(value):
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _csv_rows(run):
    meta = {k: run.get(k) for k in ("action", "outcome", "time", "error")}
    yield {**meta, **run["values"], "kind": "summary", "data": {k: v for k, v in run.items()
                                                                if k not in ("samples", "events")}}
    for key in ("before", "after"):
        if key in run["comparison"]:
            yield {**meta, **run["comparison"][key], "kind": key}
    for kind, group in (("point", run["analysis"].get("points", ())), ("event", run["events"]), ("sample", run["samples"])):
        for row in group:
            yield {**meta, **row, **row.get("settings", {}), "kind": kind, "data": row}


class History:
    def __init__(self, journal_path):
        self.root = journal_path.with_suffix(".history")
        self.block_file = self.root / "rejected.state"
        self.last_good = self.root / "verified.state"
        self.fingerprint = None
        self.blocked = []

    def _entries(self):
        if self.root.is_symlink() or self.block_file.is_symlink():
            raise ValueError("Fehlerhistorie beschädigt. Bitte lokale Sicherung prüfen.")
        if not self.block_file.exists():
            return []
        stored = read(self.block_file, maximum=512 * 1024)
        entries = stored.get("entries")
        if (stored.get("schema") != "sweetspot/rejected/1" or not isinstance(entries, list)
                or len(entries) > 256 or any(type(r) is not dict or type(r.get("stamp")) is not str
                                            or type(r.get("values")) is not dict for r in entries)):
            raise ValueError("Fehlerhistorie beschädigt. Bitte lokale Sicherung prüfen.")
        return entries

    def bind(self, device, driver):
        self.fingerprint = _stamp(device, driver)
        self.blocked = []
        for row in self._entries():
            if row["stamp"] == self.fingerprint:
                device.validate(row["values"])
                self.blocked.append(row["values"])

    def reject(self, values, cause):
        if not self.fingerprint or not values or values in self.blocked:
            return
        self.blocked.append(deepcopy(values))
        entries = self._entries()
        entries.append(dict(time=time.time(), stamp=self.fingerprint, values=values, cause=cause))
        atomic(self.block_file, {"schema": "sweetspot/rejected/1", "entries": entries[-256:]})

    def _verified(self):
        if self.root.is_symlink() or self.last_good.is_symlink() or not self.last_good.is_file():
            return []
        try:
            stored = read(self.last_good)
            entries = stored.get("entries")
            if (stored.get("schema") == "sweetspot/verified/1" and isinstance(entries, list)
                    and all(type(r) is dict and type(r.get("profile")) is dict
                            and r["profile"].get("schema") == "sweetspot/1"
                            and type(r.get("stamp")) is str for r in entries)):
                return entries[:3]
        except (OSError, ValueError, RecursionError):
            pass
        return []

    def paths(self):
        if self.root.is_symlink():
            return []
        return sorted((p for p in self.root.glob("*.run") if re.fullmatch(r"[0-9]{20}\.run", p.name)
                       and p.is_file() and not p.is_symlink()), reverse=True)

    def append(self, device, run, verified):
        if self.root.is_symlink():
            raise ValueError("Ungültiges Verlaufsverzeichnis.")
        meta = profile_data(device, run["values"]) if verified else None
        if meta and self.fingerprint:
            last = [r for r in self._verified() if r["profile"] != meta]
            last.insert(0, {"profile": meta, "stamp": self.fingerprint})
            atomic(self.last_good, {"schema": "sweetspot/verified/1", "entries": last[:3]})
        doc = {"schema": "sweetspot/history/1", "gpu": identity(device), "stamp": self.fingerprint, "run": run}
        atomic(self.root / f"{time.time_ns():020d}.run", doc)
        for old in self.paths()[RETENTION:]:
            old.unlink(missing_ok=True)

    def records(self, device, tick=None):
        for path in self.paths()[:RETENTION]:
            if tick:
                tick()
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                doc = read(path, maximum=MAX_FILE)
                run = doc.get("run")
                if (doc.get("schema") == "sweetspot/history/1" and doc.get("gpu") == identity(device)
                        and isinstance(run, dict) and type(run.get("time")) in (int, float)
                        and all(type(run.get(k)) is dict for k in ("values", "analysis", "comparison"))
                        and type(run["analysis"].get("points", [])) is list
                        and all(type(run.get(k)) is list for k in ("samples", "events"))
                        and all(type(row) is dict for group in (run["samples"], run["events"],
                                                                run["analysis"].get("points", [])) for row in group)):
                    yield doc
            except (OSError, ValueError, RecursionError):
                continue

    def summary(self, device, tick=None):
        runs, fallback = [], {}
        entries = self._entries()
        for record in self.records(device, tick):
            run = record["run"]
            summary = {k: v for k, v in run.items() if k != "events"}
            samples = run["samples"]
            stride = (len(samples) + 239) // 240
            summary["samples"] = samples[::max(1, stride)]
            if samples and summary["samples"][-1] != samples[-1]:
                summary["samples"].append(samples[-1])
            runs.append(summary)
        for record in self._verified():
            try:
                values = decode_profile(record["profile"], device)
                revoked = any(row["values"] == values and row["stamp"] == record["stamp"] for row in entries)
                if not revoked and values not in self.blocked:
                    fallback = values
                    break
            except (ValueError, KeyError, TypeError):
                continue
        if tick:
            tick()
        return dict(runs=runs, fallback=fallback)

    def export(self, filename, device, simulation, tick=None):
        path = Path(filename)
        if path.suffix.lower() not in (".csv", ".json") or path.is_symlink() or ":" in path.name:
            raise ValueError("Bitte eine CSV- oder JSON-Datei wählen.")
        records = (doc["run"] for doc in self.records(device, tick))
        csv_file = path.suffix.lower() == ".csv"
        encoding = "utf-8-sig" if csv_file else "utf-8"
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding=encoding,
                                         newline="", delete=False) as handle:
            temp = Path(handle.name)
            try:
                if csv_file:
                    writer = csv.DictWriter(handle, fieldnames=("simulation", "run", *COLUMNS), delimiter=";")
                    writer.writeheader()
                else:
                    header = dict(schema="sweetspot/measurements/1", gpu=identity(device), simulation=simulation)
                    handle.write(json.dumps(header, ensure_ascii=False)[:-1] + ', "runs": [')
                index = 0
                for index, run in enumerate(records, 1):
                    if not csv_file:
                        if index > 1:
                            handle.write(",\n")
                        handle.write(json.dumps(run, ensure_ascii=False, allow_nan=False))
                        continue
                    for offset, row in enumerate(_csv_rows(run)):
                        if tick and offset % 250 == 0:
                            tick()
                        writer.writerow({"simulation": simulation, "run": index,
                                         **{k: _csv_value(row[k]) for k in COLUMNS if k in row}})
                if not index:
                    raise ValueError("Noch keine Messreihen vorhanden.")
                if not csv_file:
                    handle.write("]}")
                handle.flush()
                os.fsync(handle.fileno())
                handle.close()
                if tick:
                    tick()
                os.replace(temp, path)
            finally:
                handle.close()
                temp.unlink(missing_ok=True)
