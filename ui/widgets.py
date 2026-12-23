"""The dashboard's small set of native controls and drawing primitives."""
from __future__ import annotations

import ctypes
import os
import tkinter as tk
from dataclasses import dataclass
from tkinter import font

from .spawnitems import TOKENS, theme


@dataclass(frozen=True)
class Palette:
    base: str
    panel: str
    inset: str
    edge: str
    hover: str
    text: str
    muted: str
    cyan: str
    violet: str
    highlight: str
    active: str
    ink: str
    success: str
    warning: str
    error: str


def _palette(mode):
    p = theme(mode)
    return Palette(
        base=p["bg"], panel=p["surface"], inset=p["raised"], edge=p["line"],
        hover=p["soft_hover"], text=p["text"], muted=p["muted"], cyan=p["ink"],
        violet="#B58AFF" if mode == "dark" else "#6933AB",
        highlight=p["accent"], active=p["hover"], ink=p["onAccent"],
        success=p["accent"], warning=p["warning"], error=p["error"],
    )


DARK = _palette("dark")
LIGHT = _palette("light")


def font_family(root):
    names = set(font.families(root))
    for candidate in (TOKENS["font"]["desktop"], TOKENS["font"]["web"], "Noto Sans", "DejaVu Sans"):
        if candidate in names:
            return candidate
    return font.nametofont("TkDefaultFont").actual("family")


def title_bar(window, dark):
    """Optional DWM caption color. Tk still owns the system close/minimize buttons."""
    if os.name == "nt":
        try:
            window.update_idletasks()
            hwnd = ctypes.c_void_p(ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id())
            mode = ctypes.c_int(dark)
            for attr in (20, 19):
                if not ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(mode), 4):
                    break
        except (AttributeError, OSError):
            pass


def chip(parent, palette, font_, text, command, style="regular"):
    """Focusable controls kept native for keyboard traversal and activation."""
    p = palette
    bg, fg, hover = {
        "primary": (p.highlight, p.ink, p.active),
        "secondary": (p.inset, p.text, p.edge),
        "current": (p.hover, p.text, p.hover),
        "regular": (parent["background"], p.muted, p.hover),
        "danger": (p.edge, p.error, p.hover),
    }[style]
    button = tk.Button(
        parent, text=text, command=command, font=font_, cursor="hand2", relief="flat", overrelief="flat",
        bd=0, padx=8, pady=6, bg=bg, fg=fg, activebackground=hover, activeforeground=fg,
        disabledforeground=p.muted,
        highlightcolor=p.cyan, highlightbackground=parent["background"], highlightthickness=1,
    )
    button.idle_bg = bg
    button.bind("<Return>", lambda event: button.invoke())
    button.bind("<Enter>", lambda event: button.configure(bg=hover) if button["state"] != "disabled" else None)
    button.bind("<Leave>", lambda event: button.configure(bg=bg) if button["state"] != "disabled" else None)
    return button


class ScrollArea:
    """Keep the editor reachable on small screens without shrinking system fonts."""

    def __init__(self, parent, bg, minimum):
        frame = tk.Frame(parent, bg=bg)
        frame.pack(fill="both", expand=True)
        # A toplevel already owns its geometry. Letting disappearing scrollbars
        # shrink it to a 1px canvas during startup can leave that canvas unmapped.
        frame.grid_propagate(False)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(frame, bg=bg, bd=0, highlightthickness=0, width=1, height=1)
        self.canvas.grid(sticky="nsew")
        self.content = tk.Frame(self.canvas, bg=bg)
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1, minsize=minimum[1])
        self.item = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.x = tk.Scrollbar(frame, orient="horizontal", command=self.canvas.xview)
        self.y = tk.Scrollbar(frame, command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=self.x.set, yscrollcommand=self.y.set, xscrollincrement=1, yscrollincrement=16)
        self.minimum = self.base = minimum
        self.canvas.bind("<Configure>", self.fit)
        self.content.bind("<Configure>", self.resize)

    def resize(self, event=None):
        if not self.content.winfo_exists():
            return
        children = self.content.winfo_children()
        natural = children[0].winfo_reqheight() if children else 1
        size = self.base[0], max(self.base[1], natural)
        if size != self.minimum:
            self.minimum = size
            self.fit()

    def fit(self, event=None):
        w, h = self.minimum
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < w:
            self.x.grid(row=1, column=0, sticky="ew")
        else:
            self.x.grid_remove()
        if ch < h:
            self.y.grid(row=0, column=1, sticky="ns")
        else:
            self.y.grid_remove()
        width, height = max(cw, w), max(ch, h)
        # Leave height natural so Tk can notify the viewport when a new tab,
        # long translation or inline warning changes the required height.
        self.content.rowconfigure(0, minsize=max(ch, self.base[1]))
        self.canvas.itemconfigure(self.item, width=width)
        self.canvas.configure(scrollregion=(0, 0, width, height))

    def scroll(self, event):
        if isinstance(event.widget, (tk.Text, tk.Listbox)):
            return
        if self.canvas.winfo_height() < self.minimum[1]:
            delta = -1 if event.num == 4 or event.delta > 0 else 1
            self.canvas.yview_scroll(delta * 3, "units")

    def reveal(self, event):
        cell = event.widget
        c = self.canvas
        if not str(cell).startswith(str(self.content)):
            return
        for axis, span, top, size in (
                ("x", c.winfo_width(), cell.winfo_rootx() - c.winfo_rootx(), cell.winfo_width()),
                ("y", c.winfo_height(), cell.winfo_rooty() - c.winfo_rooty(), cell.winfo_height())):
            shift = min(0, top - 8) or max(0, top + size + 8 - span)
            if shift and size <= span:
                units = (abs(shift)+15)//16
                getattr(c, axis + "view_scroll")(shift if axis == "x" else units if shift > 0 else -units, "units")


def dialog(app, title, width, height):
    """A keyboard-navigable modal with an internal viewport on small screens."""
    p = app.palette
    win = tk.Toplevel(app.root, bg=p.panel)
    win.title(app.tr(title))
    win.transient(app.root)
    win.bind("<Escape>", lambda event: win.destroy())
    w, h = round(width*app.zoom), round(height*app.zoom)
    win.geometry(f"{min(w+22, win.winfo_screenwidth()-30)}x{min(h, win.winfo_screenheight()-90)}")
    viewport = ScrollArea(win, p.panel, (w, 1))
    for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        win.bind(event, viewport.scroll, add="+")
    win.bind("<FocusIn>", viewport.reveal, add="+")
    body = tk.Frame(viewport.content, bg=p.panel, padx=18, pady=14)
    body.grid(sticky="nsew")
    win.grab_set()
    title_bar(win, p is DARK)
    return win, body


def tooltip(widget, text, palette, font_):
    """Delayed mouse and keyboard hints with destruction-safe timers."""
    popup = timer = None

    def hide(event=None):
        nonlocal popup, timer
        if timer is not None:
            widget.after_cancel(timer)
            timer = None
        if popup:
            popup.destroy()
            popup = None

    def show():
        nonlocal popup, timer
        timer = None
        if not widget.winfo_viewable():
            return
        popup = tk.Toplevel(widget, bg=palette.hover, padx=1, pady=1)
        popup.overrideredirect(True)
        popup.withdraw()
        tk.Label(popup, bg=palette.inset, fg=palette.text, text=text, padx=12, pady=9,
                 font=font_, wraplength=325, justify="left").pack()
        popup.update_idletasks()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - popup.winfo_reqwidth() - 8)
        y = widget.winfo_rooty() + widget.winfo_height() + 6
        if y + popup.winfo_reqheight() > widget.winfo_screenheight() - 38:
            y = widget.winfo_rooty() - popup.winfo_reqheight() - 6
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()

    def schedule(event):
        nonlocal timer
        hide()
        timer = widget.after(600, show)

    for event in ("<Enter>", "<FocusIn>"):
        widget.bind(event, schedule, add="+")
    for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Destroy>", "<Unmap>"):
        widget.bind(event, hide, add="+")
