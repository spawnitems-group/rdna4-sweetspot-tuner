"""Read-only search evidence. No operation here can load or apply a profile."""
from __future__ import annotations

import tkinter as tk

from .fields import UNITS, names
from .telemetry import display, number


VIEWS = ("Messpunkte", "Pareto", "Stabilitätskarte", "Kandidaten", "Streuung")


def points(analysis, controls, *, stability=False):
    """Keep coordinates from real observations, with original trial numbers."""
    data = []
    if stability:
        rows = [r for r in analysis.get("points", []) if isinstance(r, dict) and type(r.get("ok")) is bool]
        keys = [k for k in ("uv", "vram", "clock", "power") if k in controls]
        observed = {k: {v for r in rows if (v := number(r.get(k))) is not None} for k in keys}
        varied = [k for k in keys if len(observed[k]) > 1]
        axes = varied or [k for k in keys if observed[k]][:1]
        if not axes:
            return [], ()
        xkey, ykey = axes[:2] if len(axes)>1 else ("#", axes[0])
        for i, row in enumerate(rows, 1):
            x = i if xkey == "#" else number(row.get(xkey))
            y = number(row.get(ykey))
            if x is not None and y is not None:
                data.append((x, y, i, row, row))
        return data, (xkey, ykey)
    for i, row in enumerate(analysis.get("candidates", []), 1):
        metrics = row.get("metrics") or {}
        x, y = number(metrics.get("power_w")), number(metrics.get("gops"))
        if x and y and x > 0 and y > 0:
            data.append((x, y, i, row, row.get("values") or {}))
    return data, ("power_w", "gops")


class Scatter:
    """Power/performance and pass/fail maps with pointer and keyboard inspection."""

    def __init__(self, a, parent, analysis, stability):
        self.app, self.stability = a, stability
        self.rows, self.axes = points(analysis, a.device.controls, stability=stability)
        p = a.palette
        if not self.rows:
            a.label(parent, "Keine Messwerte", "muted").pack(expand=True)
            return
        self.index = next((i for i, row in enumerate(self.rows) if row[3].get("selected")), 0)
        self.fixed, self.positions = False, []
        labels = {**names(a.device), "power_w": "Stromverbrauch", "gops": "Rechenleistung", "#": "Versuch"}
        self.units = {**UNITS, "power_w": "W", "gops": "GIter/s", "#": ""}
        line = tk.Frame(parent, bg=p.panel)
        line.pack(fill="x", pady=(8, 3))
        y = self.axes[1]
        a.label(line, a.tr(labels[y]) + "   " + self.units[y], bold=True).pack(side="left")
        for label, tone, marker in (("Verworfen", "error", "×"), ("Bestanden", "cyan", "●")) if stability else (
                ("Vollständig geprüft", "violet", "◎"), ("Pareto", "cyan", "●")):
            a.label(line, marker + "  " + a.tr(label), tone, 9, True).pack(side="right", padx=(10, 0))
        self.canvas = c = tk.Canvas(parent, width=290, height=round(184*a.zoom), takefocus=1, bg=p.inset, bd=0,
                                    highlightbackground=p.edge, highlightcolor=p.cyan, highlightthickness=1,
                                    cursor="crosshair")
        c.pack(fill="both", expand=True)
        x = self.axes[0]
        a.label(parent, a.tr(labels[x]) + "   " + self.units[x], "muted", 9).pack(pady=(2, 0))
        self.info = a.label(parent, anchor="nw", justify="left", wraplength=round(710*a.zoom), height=3)
        self.info.pack(fill="x", pady=(3, 0))
        explanation = ("Jedes Symbol zeigt einen einzelnen Prüfschritt. Gleiche Positionen können unterschiedliche "
                       "Taktraten oder Leistungsgrenzen haben." if stability else
                       "Auf der Pareto-Grenze liefert kein anderer Messpunkt bei gleichem oder geringerem Verbrauch mehr Leistung.")
        for text in (explanation, "Klicken zum Fixieren. Mit Pfeiltasten durch die Messpunkte wechseln."):
            a.label(parent, text, "muted", 9, wraplength=round(710*a.zoom), justify="left").pack(anchor="w", pady=1)
        c.bind("<Configure>", self.draw)
        c.bind("<Motion>", self.hover)
        c.bind("<Button-1>", self.pin)
        c.bind("<Left>", lambda event: self.mark(self.index-1))
        c.bind("<Right>", lambda event: self.mark(self.index+1))
        c.bind("<Home>", lambda event: self.mark(0))
        c.bind("<End>", lambda event: self.mark(-1))

    def draw(self, event=None):
        a, c, p = self.app, self.canvas, self.app.palette
        c.delete("all")
        self.positions.clear()
        width, height = c.winfo_width(), c.winfo_height()
        if width < 160 or height < 90:
            return
        left, right, top, bottom = round(86*a.zoom), width-round(46*a.zoom), 20, height-round(39*a.zoom)
        scales = []
        for dim in range(2):
            values = [row[dim] for row in self.rows]
            low, high = min(values), max(values)
            delta = high-low
            steps = min(4, int(delta)) if self.stability else 4
            ticks = [i/steps for i in range(steps+1)] if steps and delta else (.5,)
            for ratio in ticks:
                value = display(low+ratio*delta, digits=1 if not self.stability else 0)
                if dim == 0:
                    x = left+ratio*(right-left)
                    c.create_line(x, top, x, bottom, fill=p.edge, dash=(3, 4))
                    c.create_text(x, bottom+round(24*a.zoom), text=value, font=a.font(9), fill=p.muted)
                else:
                    y = bottom-ratio*(bottom-top)
                    c.create_line(left, y, right, y, fill=p.edge)
                    c.create_text(left-20, y, text=value, font=a.font(9), fill=p.muted, anchor="e")
            scales.append([(v-low)/delta if delta else .5 for v in values])
        self.positions = [(left+x*(right-left), bottom-y*(bottom-top)) for x, y in zip(*scales, strict=True)]
        if not self.stability:
            frontier = sorted({xy for xy, row in zip(self.positions, self.rows, strict=True) if row[3].get("pareto")})
            if len(frontier) > 1:
                c.create_line(frontier, fill=p.cyan, width=2, dash=(5, 4))
        for (x, y), (_, _, _, row, _) in zip(self.positions, self.rows, strict=True):
            passed = row.get("ok") if self.stability else row.get("pareto")
            if self.stability and not passed:
                for d in (-5, 5):
                    c.create_line(x-5, y+d, x+5, y-d, width=2, fill=p.error)
            else:
                c.create_oval(x-5, y-5, x+5, y+5, fill=p.cyan if passed else p.muted, outline=p.panel)
            if row.get("validated") is True:
                c.create_oval(x-9, y-9, x+9, y+9, outline=p.violet, width=2)
        self.mark(self.index)

    def hover(self, event):
        if not self.fixed and self.positions:
            index = min(range(len(self.rows)), key=lambda i: (self.positions[i][0]-event.x)**2 +
                        (self.positions[i][1]-event.y)**2)
            if index != self.index:
                self.mark(index)

    def pin(self, event):
        self.canvas.focus_set()
        self.hover(event)
        self.fixed = not self.fixed
        self.mark(self.index)

    def mark(self, index):
        a, c, p = self.app, self.canvas, self.app.palette
        self.index = index % len(self.rows)
        if not self.positions:
            return
        x, y = self.positions[self.index]
        c.delete("focus")
        c.create_oval(x-13, y-13, x+13, y+13, fill="", outline=p.text, width=2 if self.fixed else 1, tags="focus")
        watts, rate, idx, row, values = self.rows[self.index]
        items = [f"#{idx}"]
        if self.stability:
            items.append(a.tr("Bestanden" if row["ok"] else "Verworfen"))
        else:
            items += [display(watts, "W", 1), display(rate, "GIter/s", 1), display(rate/watts, "GIter/J", 2)]
            items.append(a.tr("Vollständig geprüft" if row.get("validated") is True else "Nur gemessen"))
            if row.get("pareto"):
                items.append(a.tr("Pareto"))
        fields = [a.tr(title) + " " + display(values[key], UNITS[key]) for key, title in names(a.device).items() if key in values]
        self.info.configure(text="   ·   ".join(items) + "\n" + "   ·   ".join(fields))


def compare(a, parent, analysis, dropdown):
    rows = analysis.get("candidates") or []
    if not rows:
        a.label(parent, "Keine Messwerte", "muted").pack(expand=True)
        return
    table = tk.Frame(parent, bg=a.palette.panel)
    table.pack(fill="x", pady=(12, 8))
    items = [(key, label, UNITS[key]) for key, label in names(a.device).items()]
    items += [("power_w", "Stromverbrauch", "W"), ("gops", "Rechenleistung", "GIter/s"),
              ("hotspot_c", "Hotspot", "°C"), ("fan_rpm", "Lüfter", "U/min"), ("pareto", "Pareto", ""),
              ("selected", "Ausgewählt", ""), ("validated", "Vollständig geprüft", "")]
    for j, (_, label, _) in enumerate(items, 1):
        a.label(table, label, "muted", wraplength=round(215*a.zoom), justify="left").grid(
            row=j, column=0, sticky="w", pady=4)

    def select(column, index):
        for widget in table.grid_slaves(column=column):
            widget.destroy()
        row = rows[index]
        dropdown(a, table, [f"#{i+1}" for i in range(len(rows))], index,
                 lambda idx: select(column, idx)).grid(row=0, column=column, sticky="e")
        for j, (key, _, unit) in enumerate(items, 1):
            if not unit:
                text = a.tr("Ja" if row.get(key) is True else "Nein")
            else:
                values = row.get("values" if key in UNITS else "metrics") or {}
                text = display(values.get(key), a.tr(unit), 0 if key in UNITS else 1)
            a.label(table, text, "cyan" if row.get("validated") is True else "text").grid(row=j, column=column, sticky="e")

    order = sorted(range(len(rows)), key=lambda i: (not rows[i].get("selected"), not rows[i].get("pareto")))
    for j, i in enumerate(order[:3], 1):
        table.columnconfigure(j, weight=1, uniform="candidates")
        select(j, i)
    a.label(parent, "Kandidaten dienen nur dem Vergleich. Grün markierte Werte haben den vollständigen Test durchlaufen.",
            "muted", 9, wraplength=round(715*a.zoom), justify="left").pack(anchor="w")


def variation(a, parent, analysis):
    pairs = analysis.get("pairs") or {}
    table = tk.Frame(parent, bg=a.palette.panel)
    table.pack(fill="x", pady=(14, 8))
    for j, title in enumerate(("Messbereich", "Vorher", "Nachher")):
        table.columnconfigure(j, weight=1)
        a.label(table, title, "muted", bold=True).grid(row=0, column=j, sticky="e" if j else "w", pady=8)
    items = [("power_w", "Stromverbrauch", "W"), ("gops", "Rechenleistung", "GIter/s"),
             ("hotspot_c", "Hotspot", "°C"), ("fan_rpm", "Lüfter", "U/min")]
    for i, (key, label, unit) in enumerate(items, 1):
        a.label(table, label).grid(row=i, column=0, sticky="w", pady=8)
        for j, group in enumerate(("before", "after"), 1):
            values = [number(row.get(key)) for row in pairs.get(group, [])]
            visible = [v for v in values if v is not None]
            text = "—"
            if visible:
                text = display(min(visible), digits=1) + " – " + display(max(visible), a.tr(unit), 1) + f"  (×{len(visible)})"
            a.label(table, text, "text" if j==1 else "cyan").grid(row=i, column=j, sticky="e")
    for key, label, unit in (("drift_pct", "Größte Abweichung", "%"), ("repeats", "Nachmessungen", ""),
                             ("outliers", "Ausreißer", "")):
        text = a.tr(label) + "   " + display(analysis.get(key), unit, 2 if unit else 0)
        a.label(parent, text, bold=True).pack(anchor="w", pady=4)
    a.label(parent, "Die Spannen zeigen die kleinsten und größten Messwerte. Sie sind keine Prognose für den Alltag.",
            "muted", 9, wraplength=round(715*a.zoom), justify="left").pack(anchor="w", pady=10)
