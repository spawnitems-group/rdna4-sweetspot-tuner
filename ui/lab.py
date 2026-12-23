"""A stand-alone, current-state benchmark. No draft or profile is submitted."""
from __future__ import annotations

import tkinter as tk

from .fields import integer
from .telemetry import display, number
from .widgets import dialog


WORKLOADS = {
    "alu": ("Rechenleistung", "Misst den Durchsatz des Grafikchips bei fortlaufenden Berechnungen."),
    "vram": ("Grafikspeicher", "Prüft den Speicher und misst die Bandbreite."),
    "gfx": ("Grafiklast", "Belastet die Grafikeinheiten des Chips."),
    "boost": ("Boost", "Prüft die Karte unter hoher Last mit hohen Taktraten."),
    "idlejump": ("Lastsprünge", "Wechselt zwischen Leerlauf und hoher Last."),
    "varload": ("Wechselnde Last", "Ändert die Last während der Messung."),
    "screen": ("Schnelltest", "Kombiniert mehrere kurze Belastungen."),
    "suite": ("Vollständiger Test", "Kombiniert Rechen-, Grafik- und Speicherlast."),
}
MEASURES = (
    ("gops", "Rechenleistung", "GIter/s", 1), ("vram_gbps", "Speicherbandbreite", "GB/s", 1),
    ("power_w", "Leistung", "W", 1), ("hotspot_c", "Hotspot", "°C", 1), ("fan_rpm", "Lüfter", "U/min", 0),
    ("gpu_mhz", "GPU-Takt", "MHz", 0), ("effective_mhz", "Effektiver Takt", "MHz", 0),
    ("checks", "Prüfungen", "", 0), ("errors", "Fehler", "", 0),
)


def single_test(app):
    p = app.palette
    win, body = dialog(app, "Einzeltest", 535, 512)
    app.label(body, "Einzeltest", size=16, bold=True).pack(anchor="w", pady=(0, 6))
    app.label(body, "Testet die aktuellen Einstellungen der Karte unter Last. Dein Entwurf bleibt unverändert.",
              "muted", wraplength=round(465*app.zoom), justify="left").pack(anchor="w")
    group = tk.Frame(body, bg=p.panel)
    group.pack(fill="x", pady=(12, 4))
    stage = tk.StringVar(win, app.single_stage)
    seconds = tk.StringVar(win, str(app.single_seconds))
    description = app.label(body, color="cyan", wraplength=round(465*app.zoom), justify="left")

    def select():
        description.configure(text=app.tr(WORKLOADS[stage.get()][1]))

    for i, (key, (name, _)) in enumerate(WORKLOADS.items()):
        group.columnconfigure(i % 2, weight=1, uniform="test")
        btn = tk.Radiobutton(group, text=app.tr(name), value=key, variable=stage, command=select, font=app.font(),
                             anchor="w", fg=p.text, bg=p.inset, activeforeground=p.text, activebackground=p.hover,
                             selectcolor=p.edge, highlightcolor=p.cyan, highlightbackground=p.inset, cursor="hand2",
                             bd=0, padx=8, pady=7, wraplength=round(190*app.zoom))
        btn.grid(row=i//2, column=i % 2, sticky="nsew", padx=3, pady=3)
        btn.bind("<Return>", lambda event, b=btn: b.invoke())
    select()
    description.pack(anchor="w", pady=6)
    row = tk.Frame(body, bg=p.panel)
    row.pack(fill="x", pady=(14, 4))
    app.label(row, "Testdauer", bold=True).pack(side="left")
    entry = app.entry(row, seconds, 6)
    entry.pack(side="left", padx=12, ipady=4)
    app.label(row, "5–600 s", "muted").pack(side="left")
    error = app.label(body, color="warning")
    error.pack(anchor="w", pady=5)

    def start():
        try:
            length = integer(seconds.get())
            if not 5 <= length <= 600:
                raise ValueError
        except ValueError:
            error.configure(text=app.tr("Gib eine Dauer von 5 bis 600 Sekunden ein."))
            entry.focus_set()
            return
        app.single_stage, app.single_seconds = stage.get(), length
        win.destroy()
        app.submit("single", stage=app.single_stage, seconds=length)

    app.button(body, "Einzeltest starten", start, "primary").pack(side="bottom", fill="x", ipady=3)


def single_result(app, data):
    win, body = dialog(app, "Einzeltest", 500, 485)
    stage = WORKLOADS.get(data.get("stage"), ("Einzeltest", ""))[0]
    app.label(body, stage, size=15, bold=True).pack(anchor="w")
    app.label(body, app.tr("Testdauer") + "   " + display(data.get("requested_s"), "s"),
              "muted").pack(anchor="w", pady=(4, 12))
    table = tk.Frame(body, bg=app.palette.panel)
    table.pack(fill="x", pady=(0, 10))
    table.columnconfigure(0, weight=1)
    for row, (key, title, unit, digits) in enumerate(MEASURES):
        value = number(data.get(key))
        if value is not None and value >= 0:
            app.label(table, title, "muted").grid(row=row, column=0, sticky="w", pady=5)
            app.label(table, display(value, app.tr(unit), digits), "error" if key == "errors" and value else "text",
                      11, True).grid(row=row, column=1, sticky="e")
    app.label(body, "Ein Einzeltest belegt keine dauerhafte Stabilität.", "muted",
              wraplength=round(440*app.zoom), justify="left").pack(anchor="w")
    app.button(body, "Fertig", win.destroy, "secondary").pack(side="bottom", anchor="e")
