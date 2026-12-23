"""A test assessment separate from the performance recommendation."""
from __future__ import annotations

import tkinter as tk

from .lab import WORKLOADS
from .telemetry import display, SENSORS
from .widgets import dialog
from .workflow import ai_result, stability_level


LEVELS = {
    "reliable": ("Im Test zuverlässig", "success"),
    "review": ("Weitere Prüfung empfohlen", "warning"),
    "rejected": ("Profil verworfen", "error"),
}
TEST_NAMES = {**{k: row[0] for k, row in WORKLOADS.items()}, "transient": "Lastwechsel", "gfxburst": "Grafikspitzen",
              "ai": "KI-Matrixtest", "aimodel": "KI-Test mit PyTorch", "aicycle": "Matrixlast"}


def overview(a, parent, result):
    title, color = LEVELS[stability_level(result)]
    row = tk.Frame(parent, bg=parent["bg"])
    row.pack(fill="x", pady=(0, 3))
    a.label(row, a.tr("Stabilität") + "   ·   " + a.tr(title), color, 10, True,
            wraplength=round(430*a.zoom), justify="left").pack(side="left")
    a.button(row, "Prüfdetails", lambda: details(a, result), "secondary", "evidence").pack(side="right")
    checked = ai_result(result)
    if checked and a.ai.get("pack") not in ("unsupported", "simulation"):
        parts, color = checked
        a.label(parent, "   ·   ".join(map(a.tr, parts)), color, 10, True,
                wraplength=round(610*a.zoom), justify="left").pack(anchor="w", pady=(0, 6))


def details(a, result):
    win, body = dialog(a, "Prüfdetails", 590, 534)
    title, color = LEVELS[stability_level(result)]
    a.label(body, title, color, 14, True, wraplength=round(515*a.zoom), justify="left").pack(anchor="w")
    a.label(body, "Die Einschätzung gilt für die getesteten Lasten. Sie ist keine Garantie für jede Anwendung.",
            "muted", wraplength=round(515*a.zoom), justify="left").pack(anchor="w", pady=(4, 12))
    table = tk.Frame(body, bg=a.palette.panel)
    table.pack(fill="x")
    table.columnconfigure(1, weight=1)
    analysis = result.get("analysis") or {}
    data = analysis.get("stability")
    if not isinstance(data, dict):
        data = {}

    def row(title, value):
        index = table.grid_size()[1]
        a.label(table, title, "muted", wraplength=round(200*a.zoom), justify="left").grid(
            row=index, column=0, sticky="nw", pady=5, padx=(0, 8))
        a.label(table, value, wraplength=round(322*a.zoom), justify="right").grid(row=index, column=1, sticky="ne", pady=5)

    row("Prüfungen", display(data.get("checks")))
    tests = data.get("tests") or []
    row("Testabschnitte", "  ·  ".join(a.tr(TEST_NAMES.get(key, key)) for key in tests if isinstance(key, str)) or "—")
    for key, title, unit, digits in (("reserve_mv", "Spannungsreserve", "mV", 0), ("reserve_mhz", "Speicherreserve", "MHz", 0),
                                     ("drift_pct", "Leistungsdrift", "%", 2), ("thermal_delta_c", "Temperaturänderung", "°C", 1)):
        row(title, display(data.get(key), unit, digits))
    if "reference_heat" in (analysis.get("warnings") or []):
        row("Power-Limit", "Werkswert zu heiß für diese Kühlung")
    checked = data.get("stretch_checked")
    row("Effektiver Takt geprüft", "Ja" if checked is True else "Nein" if checked is False else "—")
    for key, label in (("sensors", "Verfügbare Sensoren"), ("missing", "Fehlende Sensoren")):
        keys = data.get(key) or []
        row(label, "  ·  ".join(a.tr(SENSORS.get(k, (k,))[0]) for k in keys if isinstance(k, str)) or "—")
    a.button(body, "Fertig", win.destroy, "secondary").pack(side="bottom", anchor="e", pady=(10, 0))
