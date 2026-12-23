"""Interpret a measured result without extrapolating beyond the selected load."""
from __future__ import annotations

import re
import tkinter as tk

from .telemetry import display, number
from .widgets import DARK, title_bar
from .workflow import verdict


VERDICTS = {
    "preview": ("cyan", "Vorprüfung bestanden"),
    "improve": ("success", "Übernahme empfohlen"),
    "keep": ("warning", "Bisherige Werte behalten"),
    "uncertain": ("error", "Kein verlässliches Ergebnis"),
}
ERROR_NAMES = {
    "temperature": "Temperaturgrenze", "sensor": "Sensordaten fehlen", "ecc": "Speicherfehler",
    "reset": "Treiberfehler", "memory": "Grafikspeicher", "compute": "Rechenfehler",
    "stretch": "Clock-Stretching", "performance": "Leistungsverlust", "restore": "Wiederherstellung",
    "cancel": "Abbruch", "load": "Hintergrundlast", "known": "Bereits instabil", "other": "Fehler",
    "verifier": "Prüfprogramm unvollständig",
}


def recommendation(app, parent, result, *, compact=False):
    color, title = VERDICTS[verdict(result)]
    row = tk.Frame(parent, bg=parent["bg"])
    row.pack(fill="x", pady=(0, 5))
    diameter = round(app.zoom * 11)
    dot = tk.Canvas(row, width=diameter, height=diameter, bg=parent["bg"], bd=0, highlightthickness=0)
    dot.pack(side="left", padx=(0, 7))
    dot.create_oval(0, 0, diameter, diameter, fill=getattr(app.palette, color), outline="")
    app.label(row, title, color, 10 if compact else 12, True, justify="left",
              wraplength=round((310 if compact else 630)*app.zoom)).pack(side="left")
    analysis = result.get("analysis")
    reason = analysis.get("reason") if isinstance(analysis, dict) else None
    if reason and not compact:
        app.label(parent, reason, "muted", wraplength=round(700*app.zoom), justify="left").pack(anchor="w", pady=(0, 8))


def annual_cost(watts, hours, price):
    """Signed differences in kWh and money. A negative signed value is extra cost."""
    def decimal(value):
        if not re.fullmatch(r"[0-9]{1,6}(?:[.,][0-9]{1,6})?", value.strip()):
            raise ValueError
        return float(value.strip().replace(",", "."))
    h, p = decimal(hours), decimal(price)
    if number(watts) is None or not 0 < h <= 24 or p < 0:
        raise ValueError
    kwh = watts * 365 * h / 1000
    return kwh, kwh * p


def cost_estimate(tr, watts, price, hours):
    energy, cost = annual_cost(watts, hours, price)
    phrase = ("Etwa {energy} kWh und {cost} € weniger pro Jahr" if energy > 0 else
              "Etwa {energy} kWh und {cost} € mehr pro Jahr" if energy < 0 else "Keine Änderung im Test")
    amount = tr(phrase, energy=display(abs(energy), digits=1), cost=display(abs(cost), digits=2))
    assumptions = tr("365 Tage mit jeweils {hours} Stunden bei gleicher GPU-Last und gleichbleibendem Strompreis.",
                     hours=hours.strip())
    return amount, assumptions


def calculator(app, watts):
    p = app.palette
    result = app.result
    win = tk.Toplevel(app.root, bg=p.panel, padx=20, pady=16)
    win.title(app.tr("Stromkosten schätzen"))
    win.transient(app.root)
    win.bind("<Escape>", lambda event: win.destroy())
    app.label(win, "Stromkosten schätzen", size=14, bold=True).pack(anchor="w", pady=(0, 10))
    app.label(win, "Die Schätzung gilt nur für Stunden mit ähnlicher GPU-Last wie im Test. "
                   "Andere Komponenten und Leerlauf sind ausgenommen.", "muted", justify="left",
              wraplength=round(405*app.zoom)).pack(anchor="w")
    fields = tk.Frame(win, bg=p.panel)
    fields.pack(fill="x", pady=12)
    fields.columnconfigure(0, weight=1)
    variables = [tk.StringVar(win, val) for val in app.cost_inputs]
    for i, caption in enumerate(("Strompreis in €/kWh", "Stunden pro Tag")):
        app.label(fields, caption).grid(row=i, column=0, padx=(0, 12), sticky="w")
        entry = app.entry(fields, variables[i], 11)
        entry.grid(row=i, column=1, ipady=4, pady=3)
        if i == 0:
            entry.focus_set()
    answer = app.label(win, size=12, bold=True, justify="left", wraplength=round(405*app.zoom))
    answer.pack(anchor="w", pady=(0, 6))
    assumptions = app.label(win, color="muted", size=9, justify="left", wraplength=round(405*app.zoom))
    assumptions.pack(anchor="w", pady=(0, 12))

    def update(*_):
        price, hours = (variable.get() for variable in variables)
        try:
            amount, conditions = cost_estimate(app.tr, watts, price, hours)
        except ValueError:
            answer.configure(text=app.tr("Strompreis und bis zu 24 Stunden pro Tag eingeben."), fg=p.muted)
            assumptions.configure(text="")
            done.configure(state="disabled")
            return
        answer.configure(text=amount, fg=p.warning if watts < 0 else p.cyan)
        assumptions.configure(text=conditions)
        done.configure(state="normal")

    def finish():
        if result is app.result and app.guide and app.guide.view == "result":
            app.cost_inputs = tuple(var.get().strip() for var in variables)
            result["cost_inputs"] = app.cost_inputs
            app.guide.sync(force=True)
        win.destroy()

    done = app.button(win, "Fertig", finish, "secondary")
    done.pack(anchor="e")
    for variable in variables:
        variable.trace_add("write", update)
    update()
    win.grab_set()
    title_bar(win, p is DARK)


def assistance(message, pending=False, code=""):
    text = str(message).casefold()
    if pending or "wiederherstellung fehlgeschlagen" in text:
        return "Keinen weiteren Test starten. Stelle zuerst die gesicherten Werte wieder her und prüfe den Treiber."
    if "ki-testpaket" in text:
        return "Prüfe die Internetverbindung und versuche es erneut. Die Suche läuft auch ohne den KI-Test."
    if code in ("restore", "reset") or any(word in text for word in ("gpu-hang", "gpu-reset", "geräteverlust")):
        return "Keine Einstellungen ändern. Prüfe den Treiber und die gesicherten Werte."
    if code == "sensor" or "sensor" in text:
        return "Prüfe die Temperatur- und Leistungssensoren im Expertenmodus. Verbinde die Grafikkarte erneut."
    if code == "temperature" or any(word in text for word in ("temperatur", "hotspot", "zu heiß", "überhitz")):
        return "Lass die Karte abkühlen. Prüfe Lüfter und Luftzufuhr vor einem weiteren Test."
    if code == "load" or any(word in text for word in ("speicherbudget", "vram frei", "hintergrundlast", "programme vor")):
        return "Beende Spiele und andere Programme, die die Grafikkarte nutzen. Versuche es anschließend erneut."
    if code == "memory" or "bandbreitenverlust" in text:
        return "Reduziere den Speichertakt und prüfe die Karte erneut."
    if code in ("compute", "ecc", "stretch", "performance", "known") or any(
            word in text for word in ("rechenfehler", "instabil", "ecc", "absturz")):
        return "Lass die bisherigen Werte aktiv. Wähle für den nächsten Test die größere Sicherheitsreserve."
    if code == "cancel" or "abgebrochen" in text:
        return "Prüfe vor einem neuen Versuch den Status der Wiederherstellung."
    if code == "verifier":
        return "Das liegt am Prüfprogramm und nicht an deinen Einstellungen. Speichere eine Diagnose im Expertenmodus."
    if any(word in text for word in ("treiber", "vulkan", "verbindung", "pci-bus")):
        return "Prüfe Grafikkarte und Treiber. Verbinde die Karte im Expertenmodus erneut."
    return "Das Protokoll im Expertenmodus zeigt den letzten Schritt. Dort kannst du auch eine Diagnose speichern."
