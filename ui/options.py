"""Shared choices for guided and advanced searches."""
from __future__ import annotations

import tkinter as tk

from .fields import UNITS, integer, names
from .lab import WORKLOADS
from .widgets import dialog, tooltip
from .workflow import DEPTHS, targets, verdict


GOALS = {
    "performance": ("Maximale Leistung", "Höchste gemessene Rechenleistung. Der Verbrauch kann steigen."),
    "balanced": ("Ausgewogen", "Spart Strom bei möglichst gleicher Leistung."),
    "quiet": ("Leise und effizient", "Weniger Strom und Wärme. Etwas weniger Leistung ist möglich."),
}
RESERVES = {
    "stable": ("Besonders stabil", "Mehr Abstand zur Fehlergrenze für den täglichen Einsatz."),
    "standard": ("Standard", "Guter Kompromiss aus Reserve und Effizienz."),
    "aggressive": ("Aggressiv", "Kleine Reserve mit höherem Risiko für Abstürze."),
}
TIPS = {
    "Hotspot": "Höchste gemeldete Temperatur im Grafikchip.",
    "VRAM-Temperatur": "Temperatur des Grafikspeichers, sofern ein Sensor vorhanden ist.",
    "GPU-Takt": "Aktuell gemeldete Taktfrequenz des Grafikchips.",
    "Leistung": "Elektrische Leistungsaufnahme in Watt laut Treiber.",
    "Lüfter": "Gemeldete Lüfterdrehzahl in Umdrehungen pro Minute.",
    "GPU-Spannung": "Gemessene Spannung am Grafikchip. Der eingestellte Versatz ist ein eigener Wert.",
    "Spannungsversatz": "Änderung in Millivolt gegenüber der Werksspannung. Negative Werte senken die Spannung.",
    "VRAM-Takt": "Frequenz des Grafikspeichers in der Einheit des Treibers.",
    "Taktversatz": "Änderung der maximalen GPU-Frequenz in MHz gegenüber dem Werkswert.",
    "Max. GPU-Takt": "Absolute Obergrenze für den GPU-Takt in MHz.",
    "Power-Limit": "Leistungsgrenze in Prozent relativ zum Werkswert. Null entspricht dem Werkswert.",
    "Sicherheitsreserve": "Abstand zur gemessenen Fehlergrenze. Mehr Reserve verringert das Risiko späterer Abstürze.",
    "ECC": "Gemeldete Speicherfehler mit und ohne Korrektur. Ein Strich bedeutet, dass der Sensor fehlt.",
    "Effektiver Takt": "Tatsächlich genutzte Taktfrequenz, wenn der Treiber sie meldet.",
    "Rechenleistung": "Milliarden Testdurchläufe pro Sekunde. Das Ergebnis ist keine Bildrate.",
    "Sweet Spot": "Die getestete Kombination aus Leistung, Verbrauch und Sicherheitsreserve.",
}


class Choices:
    """Three native radio choices with a single concise explanation per row."""

    def __init__(self, app, parent, title, variable, options, recommended, *, compact=False, on_change=None):
        self.app, self.variable, self.options = app, variable, options
        self.on_change = on_change
        self.buttons = {}
        self.panel = app.panel(parent, 18, 12) if not compact else tk.Frame(parent, bg=parent["bg"])
        self.panel.pack(fill="x", pady=(0, 10))
        p = app.palette
        header = tk.Frame(self.panel, bg=self.panel["bg"])
        header.pack(fill="x")
        app.label(header, title, size=11, bold=True).pack(side="left")
        self.message = app.label(header, color="cyan", size=9, bold=True)
        self.message.pack(side="right")
        options_row = tk.Frame(self.panel, bg=self.panel["bg"])
        options_row.pack(fill="x", pady=(9, 6))
        for i, (name, (caption, explanation)) in enumerate(options.items()):
            options_row.columnconfigure(i, weight=1, uniform="item")
            btn = tk.Radiobutton(
                options_row, text=app.tr(caption), variable=variable, value=name, command=self.update,
                font=app.font(10, True), fg=p.text, bg=p.inset, activeforeground=p.text,
                activebackground=p.hover, selectcolor=p.edge, highlightcolor=p.cyan,
                highlightthickness=1, borderwidth=0, cursor="hand2", anchor="center",
                padx=2, pady=7, wraplength=round((148 if compact else 190)*app.zoom))
            btn.grid(row=0, column=i, padx=(0 if not i else 6, 0), sticky="nsew")
            btn.bind("<Return>", lambda event, b=btn: b.invoke())
            for key, offset in (("Left", -1), ("Up", -1), ("Right", 1), ("Down", 1)):
                btn.bind(f"<{key}>", lambda event, n=i+offset: self.move(n))
            tooltip(btn, app.tr(explanation), p, app.font(10))
            self.buttons[name] = btn
        self.explanation = app.label(self.panel, color="muted", wraplength=round((505 if compact else 700)*app.zoom),
                                     justify="left")
        self.explanation.pack(anchor="w")
        self.recommended = recommended
        self.update()

    def move(self, index):
        buttons = tuple(self.buttons.values())
        button = buttons[index % len(buttons)]
        button.focus_set()
        button.invoke()
        return "break"

    def update(self):
        selected = self.variable.get()
        p = self.app.palette
        for name, button in self.buttons.items():
            chosen = name == selected
            button.configure(fg=p.cyan if chosen else p.muted, bg=p.edge if chosen else p.inset,
                             highlightbackground=p.cyan if chosen else p.edge)
        self.message.configure(text=self.app.tr("Empfohlen") if selected == self.recommended else "")
        self.explanation.configure(text=self.app.tr(self.options[selected][1]),
                                   fg=p.warning if selected == "aggressive" else p.muted)
        if self.on_change:
            self.on_change()


def axis_bounds(key, limit):
    """The editable high end must sit on the driver's step grid."""
    neutral = limit.default if limit.default is not None else limit.current
    return limit.low, limit.high - (limit.high-limit.low) % limit.step, neutral


def read_bounds(key, limit, low, high):
    lo, hi = integer(low), integer(high)
    _, _, neutral = axis_bounds(key, limit)
    if not limit.accepts(lo) or not limit.accepts(hi) or not lo <= neutral <= hi or (key == "uv" and hi > 0):
        raise ValueError("Bereich und Schrittweite prüfen. Der Ausgangswert muss im Bereich liegen.")
    return [lo, hi]


def expert_options(a):
    p = a.palette
    win, content = dialog(a, "Suchoptionen", 640, 666)
    tabs = tk.Frame(content, bg=p.inset, padx=3, pady=3)
    tabs.pack(fill="x")
    body = tk.Frame(content, bg=p.panel)
    extra = tk.Frame(content, bg=p.panel)
    footer = tk.Frame(content, bg=p.panel)
    footer.pack(side="bottom", fill="x")

    def show(selected):
        body.pack_forget()
        extra.pack_forget()
        selected.pack(fill="x", pady=(10, 0))
        for item, frame in zip(tabs.winfo_children(), (body, extra), strict=True):
            item.configure(fg=p.cyan if selected == frame else p.muted)

    for caption, frame in (("Suchgrenzen", body), ("Messziele & Tests", extra)):
        a.button(tabs, caption, lambda page=frame: show(page)).pack(side="left", fill="x", expand=True)
    show(body)
    depth = tk.StringVar(win, a.expert_depth)
    Choices(a, extra, "Prüftiefe", depth, DEPTHS, "standard", compact=True)
    target_fields = tk.Frame(extra, bg=p.panel)
    target_fields.pack(fill="x", pady=(4, 8))
    target_fields.columnconfigure(0, weight=1)
    watts = tk.StringVar(win, str(a.targets.get("max_watts", "")))
    rate = tk.StringVar(win, str(a.targets.get("min_rate_pct", "")))
    for i, (name, var, unit) in enumerate((("Verbrauchsziel", watts, "1–2000 W"), ("Mindestleistung", rate, "1–100 %"))):
        a.label(target_fields, name, bold=True).grid(row=i, column=0, sticky="w")
        a.entry(target_fields, var, 8).grid(row=i, column=1, ipadx=3, ipady=3, padx=10, pady=3)
        a.label(target_fields, unit, "muted").grid(row=i, column=2, sticky="e")
    a.label(extra, "Leer lassen für automatische Werte. Das Wattziel ist keine feste Leistungsbegrenzung. "
            "Die Mindestleistung kann die Standardgrenze nur erhöhen.", "muted", 9,
            wraplength=round(568*a.zoom), justify="left").pack(anchor="w")
    a.label(extra, "Zusatztests", bold=True, size=11).pack(anchor="w", pady=(14, 3))
    a.label(extra, "Bis zu acht Zusatztests laufen vor der abschließenden Stabilitätsprüfung.", "muted", 9,
            wraplength=round(568*a.zoom), justify="left").pack(anchor="w")
    sequence = []
    tests = tk.Frame(extra, bg=p.panel)
    tests.pack(fill="x", pady=6)

    def add(key="alu", seconds=15):
        if len(sequence) >= 8:
            return
        line = tk.Frame(tests, bg=p.panel)
        line.pack(fill="x", pady=2)
        selected, time = tk.StringVar(win, key), tk.StringVar(win, str(seconds))
        caption = tk.StringVar(win, a.tr(WORKLOADS[key][0]) + "   ▾")
        sequence.append((line, selected, time))
        pick = tk.Menubutton(line, textvariable=caption, takefocus=1, cursor="hand2", font=a.font(),
                             bg=p.inset, fg=p.text, activebackground=p.hover, activeforeground=p.text,
                             highlightthickness=1, highlightbackground=p.edge, highlightcolor=p.cyan, padx=8, pady=3)
        menu = tk.Menu(pick, tearoff=False)
        for stage, (title, _) in WORKLOADS.items():
            menu.add_command(label=a.tr(title), command=lambda k=stage, t=title: (
                selected.set(k), caption.set(a.tr(t) + "   ▾")))
        pick.configure(menu=menu)
        pick.pack(side="left")

        def remove():
            sequence.remove((line, selected, time))
            line.destroy()
            plus.configure(state="normal")

        a.button(line, "Entfernen", remove).pack(side="right")
        a.label(line, "5–600 s", "muted").pack(side="right")
        a.entry(line, time, 6).pack(side="right", padx=8, ipady=3)
        if len(sequence) == 8:
            plus.configure(state="disabled")

    plus = a.button(extra, "Hinzufügen", add, "secondary")
    plus.pack(anchor="w")
    for key, seconds in a.targets.get("sequence", []):
        add(key, seconds)
    a.label(extra, "Bei der Vorprüfung bleiben Messziele und Zusatztests unberücksichtigt.", "muted", 9,
            wraplength=round(568*a.zoom), justify="left").pack(anchor="w", pady=(8, 0))
    goal = tk.StringVar(win, a.goal.get())
    reserve = tk.StringVar(win, a.reserve.get())
    Choices(a, body, "Dein Ziel", goal, GOALS, "balanced", compact=True)
    Choices(a, body, "Sicherheitsreserve", reserve, RESERVES, "standard", compact=True)
    a.label(body, "Suchgrenzen", bold=True, size=11).pack(anchor="w", pady=(3, 5))
    table = tk.Frame(body, bg=p.panel)
    table.pack(fill="x")
    table.columnconfigure(0, weight=1)
    for col, label in enumerate(("Parameter", "Von", "Bis", "Schritt", "Ausgangswert")):
        a.label(table, label, "muted", 9, wraplength=round(110*a.zoom)).grid(row=0, column=col, padx=4,
                                                                            sticky="w" if not col else "e")
    rows = {}
    labels = names(a.device)
    for row, (key, label) in enumerate(labels.items(), 1):
        limit = a.device.controls[key]
        low, high, neutral = axis_bounds(key, limit)
        limits = a.bounds.get(key, (low, high))
        var = tk.BooleanVar(win, a.scope[key].get())
        fields = tuple(tk.StringVar(win, str(n)) for n in limits)
        rows[key] = (var, fields)
        inputs = []
        for col, field in enumerate(fields, 1):
            entry = a.entry(table, field, 7)
            entry.grid(row=row, column=col, sticky="e", padx=4, pady=3, ipady=3)
            inputs.append(entry)

        def toggle(enabled=var, entries=inputs):
            for widget in entries:
                widget.configure(state="normal" if enabled.get() else "disabled", disabledbackground=p.inset,
                                 disabledforeground=p.muted)

        toggle()
        control = tk.Checkbutton(
            table, text=a.tr(label), variable=var, command=toggle, font=a.font(), fg=p.text, bg=p.panel,
            activeforeground=p.text, activebackground=p.hover, selectcolor=p.edge, highlightthickness=1,
            highlightcolor=p.cyan, highlightbackground=p.panel)
        control.grid(row=row, column=0, sticky="w")
        tooltip(control, a.tr(TIPS[label]) + "\n" + a.tr("{low} bis {high}   ·   Schritt {step}",
                low=low, high=high, step=limit.step) + " " + UNITS[key], p, a.font())
        for col, n in enumerate((limit.step, neutral), 3):
            a.label(table, f"{n} {UNITS[key]}", "muted", 9).grid(row=row, column=col, sticky="e", padx=4)
    duration = tk.StringVar(win, str(a.duration_pct))
    settings = tk.Frame(body, bg=p.panel)
    settings.pack(fill="x", pady=(10, 4))
    a.label(settings, "Testdauer", bold=True).pack(side="left")
    a.entry(settings, duration, 6).pack(side="left", padx=12, ipady=4)
    a.label(settings, "100–300 %", "muted").pack(side="left")
    a.label(body, "Gilt für Suche und Prüfung im Expertenmodus. Die Sicherheitsgrenzen bleiben aktiv.",
            "muted", 9, wraplength=round(565*a.zoom), justify="left").pack(anchor="w")
    error = a.label(footer, color="error", wraplength=round(575*a.zoom), justify="left")
    error.pack(anchor="w", pady=5)

    def save():
        bounds = {}
        if not any(var.get() for var, _ in rows.values()):
            show(body)
            error.configure(text=a.tr("Wähle mindestens einen Bereich für die Suche."))
            return
        for k, (var, fields) in rows.items():
            if not var.get():
                continue
            limit = a.device.controls[k]
            try:
                pair = read_bounds(k, limit, *(field.get() for field in fields))
            except ValueError as exc:
                show(body)
                error.configure(text=a.tr(labels[k]) + " · " + a.tr(str(exc)))
                return
            if tuple(pair) != axis_bounds(k, limit)[:2]:
                bounds[k] = pair
        try:
            amount = integer(duration.get())
            if not 100 <= amount <= 300:
                raise ValueError
        except ValueError:
            show(body)
            error.configure(text=a.tr("Die Testdauer muss zwischen 100 und 300 % liegen."))
            return
        try:
            goal_settings = targets(watts.get(), rate.get(), [(stage.get(), time.get()) for _, stage, time in sequence])
        except ValueError as exc:
            show(extra)
            error.configure(text=a.tr(str(exc)))
            return
        a.expert_depth, a.targets = depth.get(), goal_settings
        a.goal.set(goal.get())
        a.reserve.set(reserve.get())
        for k, (var, _) in rows.items():
            a.scope[k].set(var.get())
        a.bounds, a.duration_pct = bounds, amount
        if verdict(a.result) == "preview":
            a.result = {}
        win.destroy()
        a.render_page()

    def reset():
        duration.set("100")
        depth.set("standard")
        watts.set("")
        rate.set("")
        for line, _, _ in sequence:
            line.destroy()
        sequence.clear()
        plus.configure(state="normal")
        for key, (var, fields) in rows.items():
            # Invoke the check button so the linked inputs gain focusability, too.
            if not var.get():
                table.grid_slaves(row=list(rows).index(key)+1, column=0)[0].invoke()
            for field, n in zip(fields, axis_bounds(key, a.device.controls[key])[:2], strict=True):
                field.set(str(n))
        error.configure(text="")

    actions = tk.Frame(footer, bg=p.panel)
    actions.pack(fill="x", side="bottom")
    a.button(actions, "Grenzen zurücksetzen", reset).pack(side="left")
    a.button(actions, "Fertig", save, "primary").pack(side="right", ipadx=20)
