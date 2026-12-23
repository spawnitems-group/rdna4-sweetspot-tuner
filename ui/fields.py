"""Editable controls are derived exclusively from the reported device ranges."""
from __future__ import annotations

import re


UNITS = {"uv": "mV", "clock": "MHz", "vram": "MHz", "power": "%"}


def names(device):
    labels = {"uv": "Spannungsversatz", "vram": "VRAM-Takt", "power": "Power-Limit"}
    clock = device.controls.get("clock")
    labels["clock"] = "Taktversatz" if clock and clock.mode == "offset" else "Max. GPU-Takt"
    return {key: labels[key] for key in UNITS if key in device.controls}


def integer(raw):
    text = str(raw).strip().replace("−", "-")
    if not re.fullmatch(r"[+-]?[0-9]{1,9}", text):
        raise ValueError("Ganze Zahl eingeben.")
    return int(text)


def read_controls(device, entries):
    values = {}
    for key, label in names(device).items():
        limit = device.controls[key]
        try:
            n = integer(entries[key].get())
        except ValueError as exc:
            raise ValueError(f"{label} · {exc}") from exc
        if not limit.accepts(n):
            raise ValueError(
                f"{label} · Erlaubt sind {limit.low} bis {limit.high} {UNITS[key]} "
                f"in Schritten von {limit.step} {UNITS[key]}."
            )
        values[key] = n
    return values
