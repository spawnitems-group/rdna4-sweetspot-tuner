"""Read-only view of controller snapshots. No persisted data is read on the Tk thread."""
from __future__ import annotations

import time
import tkinter as tk

from . import analysis as charts
from .fields import UNITS, names
from .insights import ERROR_NAMES, assistance
from .lab import MEASURES
from .telemetry import display, number, SENSORS
from .widgets import dialog


PHASES = {"before": "Vorher", "after": "Nachher", "voltage": "Spannungsversatz", "clock": "GPU-Takt",
          "memory": "VRAM-Takt", "power": "Power-Limit", "joint": "Kombination", "compute": "Rechenfehler", "heat": "Zu heiß",
          "stretch": "Clock-Stretching", "known": "Bereits instabil", "performance": "Leistungsverlust",
          "reference": "Referenz", "candidate": "Kandidat", "control": "Vergleichsmessung"}
ACTIONS = {"search": "Suche", "check": "Nur prüfen", "apply": "Prüfen & aktivieren", "single": "Einzeltest",
           "login": "Bei der Anmeldung", "restore": "Wiederherstellung", "monitor": "Überwachung",
           "adopt": "Ergebnis übernehmen", "reset": "Werkseinstellungen", "refresh": "Neu verbinden"}


def stamp(record, short=False):
    try:
        when = number(record.get("time"))
        if when is not None:
            return time.strftime("%H:%M:%S" if short else "%d.%m.%Y   %H:%M:%S", time.localtime(when))
    except (OSError, OverflowError, ValueError):
        pass
    return "—"


def reading(record, key):
    if key == "efficiency":
        power, speed = number(record.get("power_w")), number(record.get("gops"))
        return speed/power if power and power > 0 and speed and speed > 0 else None
    value = number(record.get(key))
    if value is not None and (key in UNITS or value >= 0):
        return value


def exact_run(runs, values):
    """Never infer performance from sliders or mix settings from different runs."""
    for run in runs:
        if values and run.get("values") == values and not run.get("error") and run.get("outcome") in ("ok", "result"):
            result = (run.get("comparison") or {}).get("after")
            if isinstance(result, dict) and result:
                return run
    return {}


def exact_measurement(runs, values):
    return exact_run(runs, values).get("comparison", {}).get("after", {})


def dropdown(app, parent, options, index, select):
    p = app.palette
    btn = tk.Menubutton(parent, text=options[index] + "   ▾", takefocus=1, cursor="hand2", font=app.font(),
                        bg=p.inset, fg=p.text, activebackground=p.hover, activeforeground=p.text,
                        highlightcolor=p.cyan, highlightbackground=p.edge, highlightthickness=1, padx=10, pady=5)
    menu = tk.Menu(btn, tearoff=False)
    for i, caption in enumerate(options):
        menu.add_command(label=caption, command=lambda idx=i: select(idx), columnbreak=bool(i and i%18 == 0))
    btn.configure(menu=menu)
    return btn


class Trace:
    """A chronological series with individually inspectable samples and discontinuities."""
    def __init__(self, app, parent, rows, key, unit, sensors=False):
        p = app.palette
        self.app, self.rows = app, rows
        self.key, self.unit, self.sensors = key, unit, sensors
        self.values = [reading(row, key) for row in rows]
        self.index = next((i for i in reversed(range(len(rows))) if self.values[i] is not None), len(rows)-1)
        self.canvas = c = tk.Canvas(parent, width=260, height=198, takefocus=1, bg=p.inset, highlightthickness=1,
                                    highlightbackground=p.edge, highlightcolor=p.cyan, cursor="crosshair", bd=0)
        c.pack(fill="both", expand=True, pady=(10, 5))
        self.info = app.label(parent, justify="left", anchor="nw", wraplength=round(700*app.zoom), height=3)
        self.info.pack(fill="x")
        self.coords = []
        c.bind("<Configure>", self.draw)
        c.bind("<Motion>", self.select)
        c.bind("<Button-1>", lambda event: (c.focus_set(), self.select(event)))
        c.bind("<Left>", lambda event: self.move(self.index-1))
        c.bind("<Right>", lambda event: self.move(self.index+1))
        c.bind("<Home>", lambda event: self.move(0))
        c.bind("<End>", lambda event: self.move(len(rows)-1))

    def draw(self, event=None):
        c, p, a = self.canvas, self.app.palette, self.app
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        self.coords.clear()
        known = [v for v in self.values if v is not None]
        if not known:
            c.create_text(w/2, h/2, text=a.tr("Keine Messwerte"), fill=p.muted, font=a.font())
            self.move(self.index)
            return
        low, high = min(known), max(known)
        if low == high:
            high += 1
            low -= 1
        left, right, top, bottom = round(80*a.zoom), w-round(44*a.zoom), 20, h-round(35*a.zoom)
        for i in range(5):
            y = top + (bottom-top)*i/4
            c.create_line(left, y, right, y, fill=p.edge)
            c.create_text(left-8, y, text=display(high-(high-low)*i/4, digits=2 if high-low < 10 else 1),
                          fill=p.muted, anchor="e", font=a.font(9))
        times = [number(row.get("time")) for row in self.rows]
        timed = self.sensors and all(t is not None for t in times) and times == sorted(times) and times[-1] > times[0]
        for i, value in enumerate(self.values):
            f = (times[i]-times[0])/(times[-1]-times[0]) if timed else (i/(len(self.rows)-1) if len(self.rows)>1 else .5)
            x = left + f*(right-left)
            y = bottom-(bottom-top)*(value-low)/(high-low) if value is not None else None
            if i in (0, len(self.rows)-1):
                label = stamp(self.rows[i], True) if self.sensors else f"#{self.rows[i].get('_trial', i+1)}"
                c.create_text(x, bottom+15, text=label, fill=p.muted, font=a.font(9))
            if y is not None:
                if i and self.coords[-1][1] is not None and not (timed and times[i]-times[i-1] > 5):
                    c.create_line(*self.coords[-1], x, y, fill=p.cyan, width=2)
                color = p.error if self.rows[i].get("ok") is False else p.cyan
                radius = 2 if self.sensors else 4
                c.create_oval(x-radius, y-radius, x+radius, y+radius, fill=color, outline="")
            self.coords.append((x, y))
        self.move(self.index)

    def select(self, event):
        if self.coords:
            self.move(min(range(len(self.rows)), key=lambda i: abs(self.coords[i][0]-event.x)))

    def move(self, index):
        if not self.rows:
            return
        c, p, a = self.canvas, self.app.palette, self.app
        self.index = index = max(0, min(len(self.rows)-1, index))
        row = self.rows[index]
        c.delete("focus")
        if self.coords:
            x, y = self.coords[index]
            c.create_line(x, 8, x, c.winfo_height()-24, dash=(3, 3), fill=p.text, tags="focus")
            if y is not None:
                c.create_oval(x-5, y-5, x+5, y+5, outline=p.text, width=2, tags="focus")
        value = display(self.values[index], self.unit, 2 if self.key=="efficiency" else 1)
        if self.sensors:
            details = [stamp(row), value]
        else:
            phase = row.get("phase", "")
            details = [f"#{row.get('_trial', index+1)}", a.tr(PHASES.get(phase, phase)), value]
            if row.get("ok") is False:
                details.append(a.tr("Verworfen"))
        line = "   ·   ".join(details)
        if not self.sensors:
            controls = [f"{a.tr(label)} {display(row[key], UNITS[key])}"
                        for key, label in names(a.device).items() if key in row and key != self.key]
            line += "\n" + "   ·   ".join(controls)
        self.info.configure(text=line, fg=p.error if row.get("ok") is False else p.text)


class HistoryDialog:
    TABS = ("Suchverlauf", "Sensoren", "Profile vergleichen", "Fehler", "Versionen", "Diagnose")

    def __init__(self, app, history, page=0):
        self.app, self.data, self.p = app, history, app.palette
        self.runs = history.get("runs") or []
        self.win, body = dialog(app, "Verlauf & Vergleich", 805, 646)
        self.tabs = tk.Frame(body, bg=self.p.inset, padx=3, pady=3)
        self.tabs.pack(fill="x")
        self.body = tk.Frame(body, bg=self.p.panel)
        self.body.pack(fill="both", expand=True, pady=(14, 6))
        app.label(body, "HTML enthält immer den jüngsten gespeicherten Lauf. CSV und JSON enthalten den gesamten Verlauf.",
                  "muted", 9, wraplength=round(740*app.zoom), justify="left").pack(anchor="w", pady=(4, 6))
        actions = tk.Frame(body, bg=self.p.panel)
        actions.pack(fill="x")
        for fmt in ("HTML", "CSV", "JSON"):
            button = app.button(actions, fmt, lambda ext=fmt: self.export(ext), "secondary")
            button.pack(side="left", padx=(0, 5))
            if not self.runs:
                button.configure(state="disabled")
        if history.get("fallback"):
            app.button(actions, "Letztes stabiles Profil laden", self.fallback).pack(side="left")
        app.button(actions, "Fertig", self.win.destroy, "secondary").pack(side="right")
        self.index = 0
        self.chart = 0
        self.profile = self.revision = 0
        self.metrics = ["efficiency", "power_w"]
        self.show(page)

    def export(self, fmt):
        self.win.destroy()
        self.app.save_measurements(fmt)

    def fallback(self):
        self.win.destroy()
        self.app.submit("fallback")

    def show(self, page):
        a = self.app
        for parent in (self.tabs, self.body):
            for child in parent.winfo_children():
                child.destroy()
        buttons = [a.button(self.tabs, name, lambda idx=i: self.show(idx), "current" if page==i else "regular")
                   for i, name in enumerate(self.TABS)]
        count = 3 if sum(b.winfo_reqwidth() for b in buttons) > 745*a.zoom else len(buttons)
        for i, button in enumerate(buttons):
            self.tabs.columnconfigure(i, weight=int(i < count))
            button.grid(row=i//count, column=i%count, sticky="nsew")
        if page < 2:
            self.graph(page)
        elif page == 2:
            self.compare()
        elif page == 3:
            self.failures()
        elif page == 4:
            self.versions()
        else:
            self.diagnostics()

    def caption(self, run):
        action = run.get("action", "")
        return stamp(run) + "   ·   " + self.app.tr(ACTIONS.get(action, action))

    def graph(self, page):
        a = self.app
        sensors = page == 1
        runs = ([self.data] if sensors else []) + [
            r for r in self.runs if (r.get("samples") if sensors else (r.get("analysis") or {}).get("points"))]
        if not runs:
            a.label(self.body, "Noch keine Messreihe vorhanden.", "muted", 12).pack(expand=True)
            return
        index = min(self.index, len(runs)-1)
        run = runs[index]
        analysis = run.get("analysis") or {}
        rows = (run.get("samples") if sensors else analysis.get("points")) or []
        top = tk.Frame(self.body, bg=self.p.panel)
        top.pack(fill="x")
        captions = [a.tr("Aktuelle Sitzung") if r is self.data else self.caption(r) for r in runs]
        options = SENSORS if sensors else {
            "efficiency": ("Effizienz", "GIter/J"),
            **{k: (title, unit) for k, title, unit, _ in MEASURES},
            **{k: (title, UNITS[k]) for k, title in names(a.device).items()}}
        keys = [k for k in options if any(reading(row, k) is not None for row in rows)]

        def select_run(i):
            self.index = i
            self.show(page)

        def select_metric(i):
            self.metrics[page] = keys[i]
            self.show(page)

        dropdown(a, top, captions, index, select_run).pack(side="left")
        if not sensors:
            def choose_view(i):
                self.chart = i
                self.show(0)

            dropdown(a, top, [a.tr(t) for t in charts.VIEWS], self.chart, choose_view).pack(side="left", padx=8)
            if self.chart in (1, 2):
                self.trace = charts.Scatter(a, self.body, analysis, stability=self.chart == 2)
                return
            if self.chart == 3:
                charts.compare(a, self.body, analysis, dropdown)
                return
            if self.chart == 4:
                charts.variation(a, self.body, analysis)
                return
        if keys:
            key = self.metrics[page] if self.metrics[page] in keys else keys[0]
            labels = [a.tr(options[k][0]) + "   " + a.tr(options[k][1]) for k in keys]
            dropdown(a, top, labels, keys.index(key), select_metric).pack(side="right")
        if not sensors:
            limits = analysis.get("limits") or {}
            entries = [a.tr(title) + " " + display(limits[k], UNITS[k]) for k, title in names(a.device).items() if k in limits]
            if entries:
                a.label(self.body, a.tr("Getestete Grenzen") + "    ·    " + "    ·    ".join(entries), "cyan", 10, True,
                        wraplength=round(720*a.zoom), justify="left").pack(anchor="w", pady=(10, 3))
                a.label(self.body, "Nur getestete Rasterpunkte. Diese Grenzen sind keine Empfehlung für den Alltag.", "muted", 9,
                        wraplength=round(720*a.zoom), justify="left").pack(anchor="w")
            counts = [a.tr(label) + " " + display(analysis[k]) for k, label in (
                ("repeats", "Nachmessungen"), ("outliers", "Ausreißer"), ("retries", "Korrekturen"),
                ("avoided", "Übersprungen")) if k in analysis]
            if analysis.get("stretch"):
                counts.append(a.tr("Clock-Stretching"))
            a.label(self.body, "    ·    ".join(counts), "muted", 9, wraplength=round(720*a.zoom),
                    justify="left").pack(anchor="w", pady=(6, 0))
            if analysis.get("reason"):
                a.label(self.body, analysis["reason"], "text", 9, wraplength=round(720*a.zoom),
                        justify="left").pack(anchor="w", pady=(5, 0))
        if not keys:
            a.label(self.body, "Keine Messwerte", "muted").pack(expand=True)
            return
        a.label(self.body, "Messpunkte mit der Maus oder den Pfeiltasten erkunden.", "muted", 9).pack(
            side="bottom", anchor="w", pady=(0, 5))
        if not sensors:
            rows = [dict(row, _trial=i) for i, row in enumerate(rows, 1) if reading(row, key) is not None]
            a.label(self.body, a.tr("Gültige Messpunkte") + f"   {len(rows)}", "muted", 9).pack(anchor="w")
        self.trace = Trace(a, self.body, rows, key, a.tr(options[key][1]), sensors)

    def compare(self):
        a, p = self.app, self.p
        profiles = self.data.get("profiles") or {}
        if not profiles:
            a.label(self.body, "Noch keine Profile gespeichert.", "muted", 12).pack(expand=True)
            return
        a.label(self.body, "Bis zu drei Profile auswählen. Messwerte erscheinen nur bei exakt passenden Einstellungen.",
                "muted", 10, wraplength=round(700*a.zoom), justify="left").pack(anchor="w", pady=(0, 12))
        table = tk.Frame(self.body, bg=p.panel)
        table.pack(fill="x")
        parameters = [(k, label, UNITS[k], 0) for k, label in names(a.device).items()]
        parameters += [("fan", "Lüfterkurve", "", 0)]
        measured = [MEASURES[i] for i in (0, 2, 3, 4)] + [("efficiency", "Effizienz", "GIter/J", 2)]
        items = parameters + measured + [("time", "Zeitpunkt", "", 0), ("driver", "Treiber", "", 0)]
        for i, (_, label, _, _) in enumerate(items, 1):
            a.label(table, label, "muted", wraplength=round(195*a.zoom), justify="left").grid(
                row=i, column=0, sticky="w", pady=(12 if i==len(parameters)+1 else 4, 4))

        def profile(column, index):
            for child in table.grid_slaves(column=column):
                child.destroy()
            name = list(profiles)[index]
            values = profiles[name]
            run = exact_run(self.runs, values)
            record = run.get("comparison", {}).get("after", {})
            button = dropdown(a, table, list(profiles), index, lambda i: profile(column, i))
            button.configure(wraplength=round(145*a.zoom))
            button.grid(row=0, column=column, sticky="e", padx=4, pady=(0, 6))
            for i, (k, _, unit, digits) in enumerate(items, 1):
                if k == "time":
                    text = stamp(run)
                elif k == "driver":
                    text = str(run.get(k) or "—")
                elif k == "fan":
                    text = " · ".join(f"{temp}°/{speed}%" for temp, speed in values.get(k, [])) or "—"
                else:
                    value = reading(values if i <= len(parameters) else record, k)
                    text = display(value, a.tr(unit), digits)
                a.label(table, text, "cyan" if unit and i>len(parameters) else "text", 9 if not unit else 10,
                        wraplength=round(145*a.zoom), justify="right").grid(row=i, column=column, sticky="e", padx=5)

        for i in range(min(len(profiles), 3)):
            table.columnconfigure(i+1, weight=1, uniform="profiles")
            profile(i+1, i)
        a.label(self.body, "Lastart, Zeitpunkt und Treiberversion können abweichen oder fehlen. Vergleiche die Messwerte mit Vorsicht.",
                "muted", 9, wraplength=round(725*a.zoom), justify="left").pack(anchor="w", pady=(10, 0))

    def versions(self):
        a = self.app
        versions = self.data.get("versions") or {}
        profiles = self.data.get("profiles") or {}
        choices = [name for name, items in versions.items() if items and name in profiles]
        if not choices:
            a.label(self.body, "Noch keine älteren Profilversionen vorhanden.", "muted", 12).pack(expand=True)
            return
        name = choices[self.profile]
        items = versions[name]
        revision = items[self.revision]

        def select(index, change_profile=False):
            if change_profile:
                self.profile, self.revision = index, 0
            else:
                self.revision = index
            self.show(4)

        def load():
            self.win.destroy()
            a.submit("load", name=name, revision=revision["id"])

        row = tk.Frame(self.body, bg=self.p.panel)
        row.pack(fill="x")
        btn = dropdown(a, row, choices, self.profile, lambda idx: select(idx, True))
        btn.configure(wraplength=round(300*a.zoom))
        btn.pack(side="left")
        dropdown(a, row, [f"#{len(items)-i}   ·   "+stamp(r) for i, r in enumerate(items)],
                 self.revision, select).pack(side="right")
        table = tk.Frame(self.body, bg=self.p.panel)
        table.pack(fill="x", pady=16)
        for col, title in enumerate(("Regler", "Aktuelle Version", "Ältere Version")):
            table.columnconfigure(col, weight=1)
            a.label(table, title, "muted", bold=True).grid(row=0, column=col, sticky="e" if col else "w", pady=8)
        for j, (key, title) in enumerate({**names(a.device), "fan": "Lüfterkurve"}.items(), 1):
            a.label(table, title, wraplength=round(200*a.zoom), justify="left").grid(row=j, column=0, sticky="nw", pady=8)
            for col, settings in enumerate((profiles[name], revision["values"]), 1):
                if key == "fan":
                    text = " · ".join(f"{temp}°/{speed}%" for temp, speed in settings.get(key, [])) or "—"
                else:
                    text = display(settings.get(key), UNITS[key])
                changed = col == 2 and profiles[name].get(key) != settings.get(key)
                a.label(table, text, "cyan" if changed else "text", wraplength=round(240*a.zoom),
                        justify="right").grid(row=j, column=col, sticky="ne", pady=8)
        a.label(self.body, "Deine aktuelle Profilversion bleibt gespeichert. Prüfe den Entwurf vor der Übernahme.",
                "muted", wraplength=round(725*a.zoom), justify="left").pack(anchor="w")
        a.button(self.body, "Als Entwurf laden", load, "primary").pack(anchor="e", pady=(12, 0))

    def diagnostics(self):
        a = self.app
        data = self.data.get("diagnostics") or {}
        if not data:
            a.label(self.body, "Keine Messwerte", "muted", 12).pack(expand=True)
            return

        def save():
            self.win.destroy()
            a.file("diagnose")

        def line(text, color="text", bold=False):
            a.label(self.body, text, color, 10, bold, wraplength=round(735*a.zoom), justify="left").pack(anchor="w", pady=3)

        a.button(self.body, "Diagnose speichern", save, "secondary").pack(anchor="e")
        context = [str(data.get("model") or "—"), a.tr("Treiber")+" "+str(data.get("driver") or "—"),
                   "SweetSpot "+str(data.get("version") or "—")]
        if data.get("simulation"):
            context.append(a.tr("Simulation"))
        line("   ·   ".join(context), "text", True)
        table = tk.Frame(self.body, bg=self.p.panel)
        table.pack(fill="x", pady=12)
        for j, title in enumerate(("Regler", "Bereich", "Schritt", "Standard", "Aktuell")):
            table.columnconfigure(j, weight=1)
            a.label(table, title, "muted", bold=True).grid(row=0, column=j, sticky="e" if j else "w", pady=6)
        for i, (key, label) in enumerate(names(a.device).items(), 1):
            limit = (data.get("controls") or {}).get(key) or {}
            low, high, step, default, current = [display(limit.get(k), UNITS[key])
                                               for k in ("low", "high", "step", "default", "current")]
            for j, value in enumerate((label, low + " – " + high, step, default, current)):
                a.label(table, value, "cyan" if j==4 else "text").grid(row=i, column=j, sticky="e" if j else "w", pady=5)
        for key, title in (("available", "Verfügbare Sensoren"), ("missing", "Fehlende Sensoren")):
            sensors = [a.tr(SENSORS.get(k, (k,))[0]) for k in data.get(key, [])]
            line(a.tr(title)+"    ·    "+("  ·  ".join(sensors) or "—"), "text" if key=="available" else "muted")
        for warning in data.get("warnings") or []:
            line(warning, "warning")

    def failures(self):
        a, p = self.app, self.p
        failed = [r for r in self.runs if r.get("error") or r.get("outcome")=="error"]
        if not failed:
            a.label(self.body, "Keine Fehler im Verlauf.", "muted", 12).pack(expand=True)
            return
        group = tk.Frame(self.body, bg=p.panel)
        group.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(group)
        scroll.pack(side="right", fill="y")
        log = tk.Text(group, font=a.font(), bg=p.panel, fg=p.text, width=10, height=10, bd=0, wrap="word",
                      yscrollcommand=scroll.set, highlightthickness=0, spacing3=4)
        scroll.configure(command=log.yview)
        log.pack(fill="both", expand=True)
        log.tag_configure("title", foreground=p.error, font=a.font(10, True))
        log.tag_configure("hint", foreground=p.muted)
        for run in failed:
            text = str(run.get("error") or "Fehler")
            code = run.get("error_code") or text
            name = ERROR_NAMES.get(code)
            log.insert("end", self.caption(run) + "   ·   " + a.tr(name or "Fehler") + "\n", "title")
            if not name or code == "other":
                log.insert("end", a.tr(text)+"\n")
            log.insert("end", a.tr(assistance(text, code=code))+"\n\n", "hint")
        log.configure(state="disabled")
