"""A draft-only fan curve preview. The controller performs the actual hardware change."""
from __future__ import annotations

import tkinter as tk

from capabilities import validate_curve
from .fields import integer


class FanEditor:
    def __init__(self, view):
        self.view = view
        self.device = view.device
        p = self.palette = view.palette
        hold = self.dialog = tk.Toplevel(view.root, bg=p.panel, padx=20, pady=18)
        hold.title(view.tr("Lüfterkurve"))
        hold.transient(view.root)
        hold.resizable(False, False)
        hold.bind("<Escape>", lambda event: hold.destroy())
        self.caption = view.label(hold, "Lüfterkurve", size=14, bold=True)
        self.caption.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        self.plot = tk.Canvas(hold, bg=p.inset, width=350, height=198, highlightthickness=0, bd=0)
        self.plot.grid(row=1, column=0, rowspan=len(self.device.fan)+1, padx=(0, 10), sticky="ns")
        for col, text in enumerate(("°C", "%"), 1):
            view.label(hold, text, color="muted", bold=True).grid(row=1, column=col)
        self.fields = []
        self.active = None
        self.points = []
        for i, point in enumerate(view.fan or self.device.fan, 2):
            variables = tuple(tk.StringVar(hold, str(n)) for n in point)
            self.fields.append(variables)
            for j, var in enumerate(variables, 1):
                view.entry(hold, var, width=6).grid(row=i, column=j, padx=6, pady=3, sticky="ew", ipady=4)
                var.trace_add("write", self.preview)
        self.note = view.label(hold, color="muted", size=9, wraplength=round(470*view.zoom), justify="left")
        self.note.grid(row=len(self.fields)+2, column=0, columnspan=3, sticky="w", pady=12)
        buttons = tk.Frame(hold, bg=p.panel)
        buttons.grid(row=len(self.fields)+3, column=0, columnspan=3, sticky="ew")
        view.button(buttons, "Entwurf verwerfen", lambda: self.finish(True)).pack(side="left")
        self.accept = view.button(buttons, "Zum Entwurf", self.finish, "primary")
        self.accept.pack(side="right")
        self.plot.bind("<Configure>", self.preview)
        self.plot.bind("<Button-1>", self.grab)
        self.plot.bind("<B1-Motion>", self.drag)
        self.plot.bind("<ButtonRelease-1>", self.release)
        self.plot.bind("<Motion>", self.hover)
        hold.grab_set()

    def hit(self, event):
        for i, (x, y) in enumerate(self.points):
            if (x-event.x)**2 + (y-event.y)**2 < 110:
                return i
        return None

    def hover(self, event):
        self.plot.configure(cursor="hand2" if self.hit(event) is not None else "")

    def grab(self, event):
        self.active = self.hit(event)
        self.preview()

    def drag(self, event):
        i = self.active
        if i is None:
            return
        curve = self.values()
        left, low = curve[i-1] if i else (-1, 0)
        right, high = curve[i+1] if i+1 < len(curve) else (111, 100)
        if i == len(curve)-1:
            low = max(low, 60)
        t = round((event.x-46) * 110 / max(1, self.plot.winfo_width()-69))
        s = round((self.plot.winfo_height()-28-event.y) * 100 / max(1, self.plot.winfo_height()-49))
        temp, speed = self.fields[i]
        temp.set(str(max(left+1, min(right-1, t))))
        speed.set(str(max(low, min(high, s))))

    def release(self, event):
        self.active = None
        self.preview()

    def values(self):
        curve = [[integer(t.get()), integer(rpm.get())] for t, rpm in self.fields]
        validate_curve(curve, len(self.device.fan))
        return curve

    def preview(self, *args):
        c, p = self.plot, self.palette
        c.delete("all")
        self.points = []
        x0, y0 = 46, c.winfo_height()-28
        w, h = c.winfo_width()-69, y0-21
        for speed in (0, 25, 50, 75, 100):
            y = y0 - h*speed/100
            c.create_line(x0, y, x0+w, y, fill=p.edge)
            c.create_text(x0-8, y, anchor="e", text=f"{speed} %", fill=p.muted, font=self.view.font(9))
        for temp in (0, 25, 50, 75, 100):
            x = x0 + w*temp/110
            c.create_text(x, y0+14, text=f"{temp} °C", fill=p.muted, font=self.view.font(9))
        try:
            curve = self.values()
        except ValueError as exc:
            self.note.configure(text=self.view.tr(str(exc)), fg=p.warning)
            self.accept.configure(state="disabled", bg=p.edge)
            return
        self.note.configure(text=self.view.tr("Punkte ziehen oder Zahlen bearbeiten.") + " " +
                            self.view.tr("Der Entwurf gilt erst nach erfolgreicher Prüfung und Aktivierung."), fg=p.muted)
        self.accept.configure(state="normal", bg=p.highlight)
        points = self.points = [(x0 + w*t/110, y0 - h*s/100) for t, s in curve]
        if len(points) > 1:
            c.create_line(points, fill=p.cyan, width=2)
        for i, (x, y) in enumerate(points):
            radius = 7 if i == self.active else 5
            c.create_oval(x-radius, y-radius, x+radius, y+radius, fill=p.cyan, outline=p.panel)

    def finish(self, clear=False):
        if self.device is self.view.device and self.view.enabled("fan"):
            self.view.fan = None if clear else self.values()
            self.view.render_page()
        self.dialog.destroy()
