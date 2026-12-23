"""Guided search. Only data from the most recent completed comparison is shown."""
from __future__ import annotations

import math
import time
import tkinter as tk

from .insights import assistance, calculator, cost_estimate, recommendation
from .options import Choices, GOALS
from .stability import TEST_NAMES, overview
from .telemetry import display, number
from .workflow import DEPTHS, ai_status, guide_view, predicted_seconds, verdict


STEPS = (
    ("Vorprüfung", "Wir prüfen die Grafikkarte und sichern deine bisherigen Einstellungen."),
    ("Ausgangswerte messen", "Wir messen, wie sich die Karte unter Last verhält."),
    ("Spannung prüfen", "Wir testen, wie weit sich die Spannung ohne Rechenfehler senken lässt."),
    ("Grafikspeicher prüfen", "Wir prüfen, ob der Speicher fehlerfrei arbeitet und wirklich schneller wird."),
    ("Verbrauch optimieren", "Wir vergleichen die Rechenleistung und den Stromverbrauch bei verschiedenen Leistungsgrenzen."),
    ("Stabilität prüfen", "Wir wiederholen die Tests unter wechselnder Last und beobachten die Temperaturen."),
)
RESULT_ROWS = (
    ("power_w", "Stromverbrauch", "W", 1),
    ("hotspot_c", "Hotspot", "°C", 1),
    ("gops", "Rechenleistung", "GIter/s", 1),
    ("fan_rpm", "Lüfter", "U/min", 1),
)


def has_changes(device):
    return bool(device and any(lim.default is not None and lim.current != lim.default for lim in device.controls.values()))


def savings(before, after):
    start, end = number(before.get("power_w")), number(after.get("power_w"))
    if start is None or end is None or start <= 0 or end <= 0:
        return None
    return start - end, 100 * (start - end) / start


def rate_change(before, after):
    start, end = number(before.get("gops")), number(after.get("gops"))
    if start is None or end is None or start <= 0 or end <= 0:
        return None
    change = (end - start) * 100 / start
    return ("+" if change > 0 else "") + display(change, digits=1)


def remaining(seconds, tr):
    if number(seconds) is None or seconds <= 0:
        return tr("Restzeit wird geschätzt …")
    if seconds < 60:
        return tr("Noch etwa {seconds} s", seconds=math.ceil(seconds))
    return tr("Noch etwa {minutes} min", minutes=math.ceil(seconds/60))


class Guide:
    def __init__(self, app, parent):
        self.app, self.p, self.tr = app, app.palette, app.tr
        self.view = None
        self.shown = None
        self.shown_active = None
        self.container = tk.Frame(parent, bg=self.p.base)
        self.container.pack(fill="both", expand=True)
        self.container.columnconfigure(0, weight=1)
        self.container.rowconfigure(0, weight=1)
        self.body = tk.Frame(self.container, bg=self.p.base)
        self.body.grid(row=0, column=0, sticky="ew", padx=16)
        self.container.bind("<Configure>", self.fit)
        self.details = None
        self.message = app.label(self.container, color="muted", size=9, wraplength=round(610*app.zoom))
        self.message.bind("<Button-1>", app.full_error)
        self.message.bind("<Return>", app.full_error)
        self.message.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.sync(force=True)

    def fit(self, event):
        x = max(4, (event.width - round(890*self.app.zoom)) // 2)
        self.body.grid_configure(padx=x)

    def sync(self, force=False):
        a = self.app
        view = guide_view(a)
        updated = view in ("preview", "result") and (self.shown is not a.result or self.shown_active != a.active)
        if force or self.view != view or updated:
            for child in self.body.winfo_children():
                child.destroy()
            self.view, self.details = view, None
            self.shown = a.result if view in ("preview", "result") else None
            self.shown_active = a.active
            a.buttons = {k: b for k, b in a.buttons.items() if b.winfo_exists()}
            getattr(self, view)()
        if view == "welcome":
            self.show_ai()
        if view == "running":
            self.progress()
        if view == "result":
            self.result_state()
        text = self.tr(a.message)[:320] if a.tone != "cyan" else ""
        failure = a.tone == "error"
        if failure:
            text = self.tr(assistance(a.message, a.pending, a.error_code)) + "   ·   " + self.tr("Mehr Details")
        self.message.configure(text=text, fg=getattr(self.p, a.tone), takefocus=failure,
                               cursor="hand2" if failure else "", font=a.font(10 if failure else 9, failure))
        a.set_enabled()

    def heading(self, text):
        self.app.label(self.body, text, size=20, bold=True, wraplength=round(695*self.app.zoom)).pack(anchor="w", pady=(0, 15))

    def note(self, text, color="muted"):
        self.app.label(self.body, text, color, justify="left", wraplength=round(695*self.app.zoom)).pack(anchor="w", pady=(0, 10))

    def primary(self, text, command, name):
        self.app.button(self.body, text, command, "primary", name).pack(fill="x", ipady=7, pady=(6, 0))

    def welcome(self):
        a = self.app
        self.heading("Dein Sweet Spot")
        if a.tuned or has_changes(a.device):
            self.note("Die Karte ist bereits angepasst. Wir sichern deine Werte vor dem Test und stellen sie danach wieder her.", "warning")
        else:
            self.note("Die Suche prüft die Karte unter Last und stellt danach deine Werte wieder her.")
        if len(a.search_controls()) < 4:
            self.note(self.tr("Die Suche ist auf diese Einstellungen begrenzt: {items}", items=", ".join(
                self.tr(label) for label in a.search_controls())))
        settings = tk.Frame(self.body, bg=self.p.base)
        self.estimate = a.label(settings, color="muted", wraplength=round(310*a.zoom), justify="left")
        self.estimate.pack(side="right")
        self.more = a.button(settings, "Weitere Einstellungen", self.toggle_depth)
        self.more.pack(side="left")
        self.goals = Choices(a, self.body, "Dein Ziel", a.goal, GOALS, "balanced", on_change=self.forecast)
        settings.pack(fill="x", pady=(0, 6))
        self.depth_panel = tk.Frame(self.body, bg=self.p.base)
        self.depth_panel.pack(fill="x")
        self.depths = None
        self.update_depth()
        self.ai_row = tk.Frame(self.body, bg=self.p.base)
        self.ai_row.pack(fill="x", pady=(2, 4))
        self.ai_shown = None
        self.show_ai()
        self.primary("Meinen Sweet Spot finden", lambda: a.submit("search"), "search")
        self.forecast()
        if a.proposal:
            a.button(self.body, "Sicherere Werte ansehen", a.preview_proposal).pack(pady=(8, 0))
        if a.login or a.startup or a.startup_phase == "paused":
            a.button(self.body, "Bei der Anmeldung", a.login_settings, name="startup").pack(pady=(8, 0))

    def show_ai(self):
        """Always say before the search whether the AI test is ready or has to be downloaded first."""
        a = self.app
        loading = a.busy and a.action == "ai_install"
        parts, color, download = ai_status(a.ai)
        state = (loading, parts, a.busy)
        if self.ai_shown != state:
            self.ai_shown = state
            for child in self.ai_row.winfo_children():
                child.destroy()
            a.buttons.pop("ai_install", None)
            if loading:
                a.button(self.ai_row, "Abbrechen", a.controller.stop).pack(side="right")
            elif download:
                a.button(self.ai_row, "KI-Test laden (rund 90 MB)", lambda: a.submit("ai_install"), "secondary",
                         "ai_install").pack(side="right")
            self.ai_label = a.label(self.ai_row, color="cyan" if loading else color, bold=True, justify="left",
                                    wraplength=round((380 if loading or download else 690)*a.zoom))
            self.ai_label.pack(side="left", anchor="w")
            if a.device:
                self.forecast()
        text = (self.tr("KI-Test wird geladen: {percent} %", percent=round(100 * a.fraction)) if loading else
                ("✓   " if color == "success" else "") + "   ·   ".join(map(self.tr, parts)))
        self.ai_label.configure(text=text)

    def forecast(self):
        a = self.app
        seconds = predicted_seconds(a.device, a.goal.get(), a.depth.get(), a.ai)
        text = (self.tr("Voraussichtlich {seconds} s", seconds=seconds) if seconds < 60 else
                self.tr("Voraussichtlich {minutes} min", minutes=math.ceil(seconds / 60)))
        if a.depth.get() != "standard":
            text = self.tr(DEPTHS[a.depth.get()][0]) + "   ·   " + text
        self.estimate.configure(text=text)
        if "search" in a.buttons:
            title = "Vorprüfung starten" if a.depth.get()=="quick" else "Meinen Sweet Spot finden"
            a.buttons["search"].configure(text=self.tr(title))

    def update_depth(self):
        a = self.app
        self.more.configure(text=("▾   " if a.show_depth else "▸   ") + self.tr("Weitere Einstellungen"))
        if a.show_depth:
            self.depths = Choices(a, self.depth_panel, "Prüftiefe", a.depth, DEPTHS, "standard",
                                  on_change=self.forecast)
        elif self.depths:
            self.depths.panel.destroy()
            self.depths = None

    def toggle_depth(self):
        self.app.show_depth = not self.app.show_depth
        self.update_depth()

    def preview(self):
        a = self.app
        self.heading("Vorprüfung bestanden")
        self.note("Die kurzen Tests liefen ohne Fehler. Deine Einstellungen sind unverändert.", "cyan")
        overview(a, self.body, a.result)
        self.note("Die Standardsuche vergleicht neue Einstellungen mit deinen bisherigen Werten und prüft sie unter Last.")
        duration = predicted_seconds(a.device, a.goal.get(), "standard", a.ai)
        self.note(self.tr("Voraussichtlich {minutes} min", minutes=math.ceil(duration / 60)))
        self.primary("Standardsuche starten", self.start_standard, "search")
        a.button(self.body, "Zurück", self.back, name="discard").pack(pady=(8, 0))

    def start_standard(self):
        self.app.depth.set("standard")
        self.app.submit("search")

    def back(self):
        self.app.result = {}
        self.app.notice("Bereit", "Vorprüfung abgeschlossen. Einstellungen unverändert.", "success")

    def loading(self):
        self.heading("Grafikkarte wird erkannt …")

    def unavailable(self):
        a = self.app
        if a.setup:
            self.heading("GPU-Steuerung einrichten")
            self.primary("Einrichtung öffnen", a.installer, "installer")
        else:
            self.heading("Suche nicht verfügbar")
            if a.device and not a.offline:
                self.note("Für diese GPU fehlen bestätigte Treibergrenzen. Details stehen im Protokoll.")
            self.primary("Neu verbinden", lambda: a.submit("refresh"), "refresh")
        if a.login or a.startup_phase == "paused":
            a.button(self.body, "Autostart deaktivieren", lambda: a.submit("startup_off"), name="startup_off").pack()
        a.button(self.body, "Protokoll", lambda: a.switch(3)).pack(pady=8)

    def recover(self):
        a = self.app
        self.heading("Wiederherstellung offen" if a.pending else "Sitzungsprofil aktiv")
        if a.pending:
            self.note("Ein früherer Test wurde unterbrochen. Stelle zuerst die gesicherten Einstellungen dieser Karte wieder her.",
                      "warning")
        else:
            self.note("Dieser Schritt beendet das aktive Profil und stellt deine früheren Werte wieder her.")
        self.primary("Ausgangswerte wiederherstellen", lambda: a.submit("restore"), "restore")
        if a.pending and a.action == "restore" and a.tone == "error":
            self.note("Wenn die Sicherung nicht funktioniert, prüfe zuerst das Protokoll und den Treiber. Ein Werksreset ersetzt deine Einstellungen.")
            a.button(self.body, "Werkseinstellungen", lambda: a.submit("reset"), "danger", "reset").pack(anchor="e", pady=5)
        if a.login or a.startup or a.startup_phase == "paused":
            a.button(self.body, "Autostart deaktivieren", lambda: a.submit("startup_off"), name="startup_off").pack(pady=5)
        a.button(self.body, "Protokoll", lambda: a.switch(3)).pack(pady=8)

    def running(self):
        a = self.app
        line = tk.Frame(self.body, bg=self.p.base)
        line.pack(fill="x")
        self.counter = a.label(line, color="cyan", bold=True)
        self.counter.pack(side="left")
        self.eta = a.label(line, color="muted")
        self.eta.pack(side="right")
        self.headline = a.label(self.body, size=21, bold=True, wraplength=round(625*a.zoom), justify="left")
        self.headline.pack(anchor="w", pady=(14, 8))
        self.explanation = a.label(self.body, color="muted", wraplength=round(650*a.zoom), justify="left")
        self.explanation.pack(anchor="w")
        self.progressbar = tk.Canvas(self.body, height=6, bg=self.p.edge, highlightthickness=0, bd=0)
        self.progressbar.pack(fill="x", pady=(25, 16))
        self.progressbar.bind("<Configure>", lambda event: self.draw())
        buttons = tk.Frame(self.body, bg=self.p.base)
        buttons.pack(fill="x")
        self.toggle = a.button(buttons, "Details anzeigen", self.toggle_details)
        self.toggle.pack(side="left")
        self.abort = a.button(buttons, "Abbrechen", a.stop, "danger")
        if a.action != "restore":
            self.abort.pack(side="right")

    def toggle_details(self):
        if self.details:
            self.details.destroy()
            self.details = None
            self.toggle.configure(text=self.tr("Details anzeigen"))
        else:
            a = self.app
            self.toggle.configure(text=self.tr("Details ausblenden"))
            self.details = a.panel(self.body)
            self.details.pack(fill="x", pady=(10, 0))
            self.measurements = a.label(self.details, color="cyan", bold=True)
            self.measurements.pack(anchor="w")
            self.log = a.label(self.details, color="muted", size=9, justify="left", anchor="nw", height=5,
                               wraplength=round(635*a.zoom))
            self.log.pack(fill="x", pady=(7, 0))
            self.progress()

    def draw(self):
        self.progressbar.delete("all")
        self.progressbar.create_rectangle(0, 0, self.app.fraction*self.progressbar.winfo_width(), 6,
                                          fill=self.p.cyan, outline="")

    def progress(self):
        a = self.app
        step = min(6, max(1, a.step))
        title, text = STEPS[step-1]
        if a.action == "restore" or a.stage == "Wiederherstellung":
            title, text = "Wiederherstellung", "Warte auf die Rückmeldung des Treibers …"
        elif a.action == "single":
            title, text = "Einzeltest", a.message
        elif a.running_quick:
            title, text = "Vorprüfung", DEPTHS["quick"][1]
        elif a.action in ("login", "adopt") and a.stage == "Validierung":
            text = "Gespeichertes Ergebnis unter Last nachprüfen"
        test, _, seconds = a.message.partition(" · ")
        if a.stage == "Validierung" and test in ("ai", "aimodel"):
            text = self.tr(TEST_NAMES[test]) + "   ·   " + seconds
        if a.message == "Treiber geändert. Vollständige Prüfung erforderlich.":
            text = a.message
        if a.stopping or a.closing:
            title, text = "Abbruch angefordert", "Warte auf die Rückmeldung des Treibers …"
        full_search = a.action == "search" and not a.running_quick
        self.counter.configure(text=self.tr("Schritt {step} von 6", step=step) if full_search else "")
        self.headline.configure(text=self.tr(title))
        self.explanation.configure(text=self.tr(text))
        self.abort.configure(state="disabled" if a.stopping or a.closing else "normal")
        self.draw()
        self.tick()

    def tick(self):
        if self.view != "running":
            return
        a = self.app
        eta = remaining(a.deadline - time.monotonic() if a.deadline else None, self.tr)
        self.eta.configure(text="" if a.stopping else eta)
        if self.details:
            self.measurements.configure(text="   ·   ".join(
                f"{self.tr(label)}  {display(a.latest.get(key), self.tr(unit))}"
                for key, label, unit in (("hotspot_c", "Hotspot", "°C"), ("power_w", "Leistung", "W"),
                                         ("fan_rpm", "Lüfter", "U/min"))))
            self.log.configure(text="\n".join(list(a.log)[-4:]))

    def result(self):
        a = self.app
        before, after = a.result.get("before", {}), a.result.get("after", {})
        difference = savings(before, after)
        speed = rate_change(before, after)
        keep = verdict(a.result) == "keep"
        self.heading("Deine Einstellungen passen gut" if keep else "Dein Ergebnis")
        recommendation(a, self.body, a.result)
        overview(a, self.body, a.result)
        summary = []
        if difference:
            watts, percent = difference
            phrase = ("{watts} W weniger im Test ({percent} %)" if watts > 0 else
                      "{watts} W mehr im Test ({percent} %)" if watts < 0 else "Gleicher Stromverbrauch im Test")
            summary.append(self.tr(phrase, watts=display(abs(watts), digits=1), percent=display(abs(percent), digits=1)))
        if speed:
            summary.append(self.tr("Rechenleistung {percent} %", percent=speed))
        if summary:
            row = tk.Frame(self.body, bg=self.p.base)
            row.pack(fill="x", pady=(0, 10))
            if difference:
                a.button(row, "Stromkosten schätzen", lambda: calculator(a, difference[0]), "secondary",
                         "calculator").pack(side="right")
            a.label(row, "    ·    ".join(summary), "cyan", 11, True,
                    wraplength=round(455*a.zoom), justify="left").pack(side="left")
        if difference and a.result.get("cost_inputs"):
            price, hours = a.result["cost_inputs"]
            amount, conditions = cost_estimate(self.tr, difference[0], price, hours)
            a.label(self.body, amount, "warning" if difference[0] < 0 else "text", 11, True,
                    wraplength=round(610*a.zoom), justify="left").pack(anchor="w")
            a.label(self.body, f"{price} €/kWh   ·   {conditions}", "muted", 9,
                    wraplength=round(610*a.zoom), justify="left").pack(anchor="w", pady=(3, 10))
        card = a.panel(self.body, 20, 14)
        card.pack(fill="x", pady=(0, 8))
        for column, title in enumerate(("Messwert", "Vorher", "Nachher", "Änderung")):
            card.columnconfigure(column, weight=1)
            a.label(card, title, "muted", 9).grid(row=0, column=column, sticky="w" if not column else "e", padx=8, pady=4)
        for row, (key, label, unit, digits) in enumerate(RESULT_ROWS, 1):
            a.label(card, label).grid(row=row, column=0, sticky="w", padx=8, pady=6)
            for col, values in enumerate((before, after), 1):
                a.label(card, display(values.get(key), self.tr(unit), digits), "text", 11, col == 2).grid(
                    row=row, column=col, sticky="e", padx=8)
            start, end = number(before.get(key)), number(after.get(key))
            change = "—"
            if start is not None and end is not None:
                change = ("+" if end > start else "") + display(end-start, self.tr(unit), digits)
            a.label(card, change, "muted", 10).grid(row=row, column=3, sticky="e", padx=8)
        if any(before.get(k) is None or after.get(k) is None for k, *_ in RESULT_ROWS):
            self.note("Alle Werte gelten für diesen Test. Ein Strich bedeutet, dass ein Messwert fehlt.")
        self.result_note = a.label(self.body, color="muted", size=9, justify="left", wraplength=round(690*a.zoom))
        self.result_note.pack(anchor="w", pady=6)
        if verdict(a.result) != "improve":
            self.primary("Bisherige Werte behalten" if keep else "Zurück zur Suche", self.discard, "discard")
            return
        row = tk.Frame(self.body, bg=self.p.base)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        if a.active:
            self.primary("Bei der Anmeldung", a.login_settings, "startup")
        else:
            self.primary("Ergebnis übernehmen", lambda: a.submit("adopt"), "adopt")
        a.button(row, "Profil speichern", lambda: a.save_named(a.result["values"]), "secondary", "save_result").pack(side="left")
        a.button(row, "Ausgangswerte wiederherstellen", self.discard, name="discard").pack(side="right")

    def result_state(self):
        self.result_note.configure(text=self.tr(
            "Das Ergebnis ist aktiv. Du kannst es auch bei der Anmeldung anwenden lassen." if self.app.active else
            "Die Ausgangswerte sind bereits aktiv." if verdict(self.app.result) != "improve" else
            "Die Ausgangswerte sind bereits aktiv. Wiederherstellen verwirft den Vorschlag."))

    def discard(self):
        if self.app.active:
            self.app.submit("restore")
            return
        self.app.result = {}
        self.app.suggestion = {}
        if not self.app.draft_changed():
            self.app.load_draft({})
        self.app.notice("Bereit", "Ausgangswerte wiederhergestellt.", "success")
