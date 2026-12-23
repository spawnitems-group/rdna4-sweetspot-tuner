"""Time-based plots. Missing measurements break the line and never turn into zeroes."""
from __future__ import annotations

import math
import time
import tkinter as tk
from collections import deque

SENSORS = {
    "power_w": ("Leistung", "W"), "hotspot_c": ("Hotspot", "°C"), "temp_c": ("GPU-Temperatur", "°C"),
    "memory_c": ("VRAM-Temperatur", "°C"), "voltage_mv": ("GPU-Spannung", "mV"),
    "gpu_mhz": ("GPU-Takt", "MHz"), "effective_mhz": ("Effektiver Takt", "MHz"),
    "vram_mhz": ("VRAM-Takt", "MHz"), "vram_used_mb": ("Belegter Grafikspeicher", "MiB"),
    "fan_rpm": ("Lüfter", "U/min"), "ecc_corrected": ("ECC korrigiert", ""),
    "ecc_uncorrected": ("Unkorrigiert", ""),
    "busy_pct": ("GPU-Auslastung", "%"), "pcie_errors": ("PCIe-Fehler", ""),
}


def number(value):
    if type(value) is int and value.bit_length() <= 64:
        return value
    if type(value) is float and math.isfinite(value) and abs(value) <= 2**64:
        return value
    return None


def display(value, unit="", digits=0):
    if number(value) is None:
        return "—"
    return f"{value:.{digits}f}".replace(".", ",") + (f" {unit}" if unit else "")


WINDOW = 60


class History:
    """Keep only one minute, even across bursts or slow driver calls."""

    def __init__(self):
        self.samples = deque(maxlen=600)
        self.window = None

    def add(self, data, now=None):
        now = time.monotonic() if now is None else now
        self.samples.append((now, data))
        while self.samples[0][0] < now - WINDOW:
            self.samples.popleft()

    def series(self, key, now):
        result = []
        segment = []
        for stamp, data in self.samples:
            age = now - stamp
            if age > (self.window or WINDOW):
                continue
            value = number(data.get(key))
            if value is not None and value < 0:
                # Absolute sensor readings. A negative driver sentinel is never an offset.
                value = None
            if value is None or (segment and segment[-1][0] - age > 5):
                segment = []
            if value is not None:
                if not segment:
                    result.append(segment)
                segment.append((age, value))
        return result

    def span(self, now):
        """Expand the shared axis during startup so early changes remain legible."""
        if self.window:
            return self.window
        if not self.samples:
            return WINDOW
        age = now - self.samples[0][0]
        return next((s for s in (5, 10, 20, 30) if age <= s), WINDOW)


def bounds(values):
    """Use a stable vertical scale on a flat signal and round outwards."""
    lo, hi = min(values), max(values)
    step = max(10, 10 ** math.floor(math.log10(max(1, hi - lo))))
    floor = max(0, math.floor((lo - 5) / step) * step)
    return floor, max(floor + step, math.ceil((hi + 5) / step) * step)


class Plot(tk.Canvas):
    def __init__(self, parent, palette, key, color, history, font_, tr=str):
        super().__init__(parent, bg=palette.panel, width=160, height=60, bd=0, highlightthickness=0)
        self.palette, self.key, self.color = palette, key, color
        self.history, self.font = history, font_
        self.tr = tr
        rgb = zip(self.winfo_rgb(color), self.winfo_rgb(palette.panel), strict=True)
        self.shade = "#" + "".join(f"{(c + 7 * b) // 2056:02x}" for c, b in rgb)
        self.cursor = None
        self.samples = []
        self.bind("<Configure>", self.draw)
        self.bind("<Motion>", self.inspect)
        self.bind("<Leave>", self.clear)

    def clear(self, event=None):
        self.cursor = None
        self.delete("cursor")

    def inspect(self, event=None):
        if event:
            self.cursor = event.x
        self.delete("cursor")
        if self.cursor is None or not self.samples:
            return
        x, y, age, value = min(self.samples, key=lambda row: abs(row[0]-self.cursor))
        p, w, h = self.palette, self.winfo_width(), self.winfo_height()
        self.create_line(x, 8, x, h-8, fill=p.muted, dash=(3, 3), tags="cursor")
        self.create_oval(x-4, y-4, x+4, y+4, fill=self.color, outline=p.panel, tags="cursor")
        text = f"−{display(age, 's', 1)}   ·   {display(value, 'mV' if self.key == 'voltage_mv' else 'MHz')}"
        item = self.create_text(x+9 if x<w/2 else x-9, 8 if y>h/2 else h-8, text=text, fill=p.text,
                                anchor=("n" if y>h/2 else "s")+("w" if x<w/2 else "e"), font=self.font, tags="cursor")
        a, b, c, d = self.bbox(item)
        back = self.create_rectangle(a-4, b-2, c+4, d+2, fill=p.inset, outline=p.edge, tags="cursor")
        self.tag_lower(back, item)

    def draw(self, event=None):
        self.delete("all")
        self.samples.clear()
        p, w, h = self.palette, self.winfo_width(), self.winfo_height()
        if w < 100 or h < 45:
            return
        left, right, top, bottom = 4, w - 52, 10, h - 10
        now = time.monotonic()
        span = self.history.span(now)
        for y in (top, (top + bottom) / 2, bottom):
            self.create_line(left, y, right, y, fill=p.edge)
        for i in (1, 2, 3):
            x = left + (right - left) * i / 4
            self.create_line(x, top, x, bottom, fill=p.edge, dash=(2, 5))
        segments = self.history.series(self.key, now)
        if not segments:
            self.create_rectangle(w/2-68, h/2-12, w/2+68, h/2+12, fill=p.panel, outline="")
            self.create_text(w / 2, h / 2, text=self.tr("Keine Messwerte"), fill=p.muted, font=self.font)
            return
        low, high = bounds([value for segment in segments for _, value in segment])
        for y, value in ((top, high), (bottom, low)):
            self.create_text(w - 2, y, text=str(value), fill=p.muted, font=self.font, anchor="e")
        for segment in segments:
            points = []
            for age, value in segment:
                x = right - age / span * (right - left)
                y = bottom - (value - low) / (high - low) * (bottom - top)
                points.extend((x, y))
                self.samples.append((x, y, age, value))
            if len(points) > 2:
                self.create_polygon(points[0], bottom, *points, points[-2], bottom, fill=self.shade)
                self.create_line(*points, fill=self.color, width=2, joinstyle="round")
            x, y = points[-2:]
            self.create_oval(x-3, y-3, x+3, y+3, fill=self.color, outline="")
        self.inspect()
