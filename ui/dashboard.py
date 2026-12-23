"""Single-threaded Tk view. GPU, disk and workload operations belong to the controller."""
from __future__ import annotations

import queue
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox

from .curve import FanEditor
from .fields import UNITS, names, read_controls
from .guide import Guide
from .history import HistoryDialog
from .insights import assistance, recommendation
from .lab import single_result, single_test
from .language import LANGUAGES, Language
from .library import save_named, open_library, replace_startup, startup_dialog
from .options import TIPS, expert_options
from .spawnitems import update_button
from .telemetry import History, Plot, display
from .tray import Tray
from .widgets import DARK, LIGHT, ScrollArea, chip, font_family, title_bar, tooltip
from .workflow import TEST_ACTIONS, accept_event, ai_status, allowed, begin, request_stop, search_request, verdict


TAB_NAMES = ("Suche", "Feintuning", "Profile", "Protokoll")
METRICS = (
    ("hotspot_c", "Hotspot", "°C"), ("memory_c", "VRAM-Temperatur", "°C"),
    ("gpu_mhz", "GPU-Takt", "MHz"), ("power_w", "Leistung", "W"), ("fan_rpm", "Lüfter", "U/min"),
)


class Dashboard:
    def __init__(self, root, controller, *, expert=False, language=None):
        self.root, self.controller = root, controller
        self.login = getattr(controller, "login", False)
        self.expert = expert
        self.guide = None
        self.setup = self.startup = self.replaced = False
        self.devices = []
        self.tuned, self.unknown_defaults, self.profiles_list = [], [], []
        self.startup_phase = self.startup_message = ""
        self.result, self.proposal = {}, {}
        self.ai = {}
        self.goal = tk.StringVar(root, "balanced")
        self.depth = tk.StringVar(root, "standard")
        self.expert_depth = "standard"
        self.targets = {}
        self.show_depth = False
        self.reserve = tk.StringVar(root, "standard")
        self.scope = {key: tk.BooleanVar(root, True) for key in UNITS}
        self.duration_pct, self.bounds = 100, {}
        self.single_stage, self.single_seconds = "alu", 120
        self.cost_inputs = ("", "2")
        self.history_tab, self.dialog_data = 0, None
        self.tray = Tray(root, enabled=getattr(controller, "mock", False) is None)
        self.step, self.deadline, self.next_tick = 1, None, 0
        self.language = language or Language(persist=getattr(controller, "mock", False) is None)
        self.tr = self.language.tr
        self.palette = DARK
        self.family = self.language.font_for(root) or font_family(root)
        self.device = self.mock = None
        self.history, self.log = History(), deque(maxlen=400)
        self.latest, self.fields, self.suggestion = {}, {}, {}
        self.entries, self.initial = {}, {}
        self.measurement = ""
        self.search_hint = None
        self.offline = False
        self.fan = None
        self.active = self.busy = self.closing = self.stopping = self.pending = False
        self.action = "refresh"
        self.running_quick = False
        self.error_code = ""
        self.last_sample = None
        self.close_error = ""
        self.tab, self.fraction = 0, 0.0
        self.stage, self.message, self.tone = "Verbinden", "Grafikkarte und Treiber werden geprüft …", "muted"
        self.widgets, self.buttons, self.plots = {}, {}, {}
        root.title("SweetSpot Tuner")
        width, height = root.winfo_screenwidth()-20, root.winfo_screenheight()-80
        self.zoom = max(1, min(root.winfo_fpixels("1i")/96, width/960, height/695))
        root.geometry(f"{min(round(1080*self.zoom), width)}x{min(round(740*self.zoom), height)}")
        root.minsize(min(width, 630), min(height, 450))
        # Load the native PNGs once. Tk subsampling drops edge pixels in the header.
        assets = Path(__file__).resolve().parents[1] / "assets"
        self.icons = {}
        for size in (256, 48, 32, 24):
            try:
                self.icons[size] = tk.PhotoImage(master=root, file=assets / f"spawnitems_{size}.png")
            except tk.TclError:
                continue
        if self.icons:
            root.iconphoto(True, *self.icons.values())
        self.small_icon = self.icons.get(48 if self.zoom >= 1.25 else 32) or self.icons.get(24)
        if self.small_icon is None and 256 in self.icons:
            self.small_icon = self.icons[256].subsample(6 if self.zoom >= 1.25 else 8)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda event: self.stop())
        root.bind("<Control-Tab>", lambda event: self.switch((self.tab + 1) % len(TAB_NAMES)))
        for i in range(len(TAB_NAMES)):
            root.bind(f"<Control-Key-{i+1}>", lambda event, index=i: self.switch(index))
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind(event, lambda ev: self.viewport.scroll(ev), add="+")
        root.bind("<FocusIn>", lambda ev: self.viewport.reveal(ev), add="+")
        self.build()
        self.timer = root.after(0, self.pump)

    def font(self, size=10, bold=False):
        # Match the user's scaling, bounded by the space available on small displays.
        return self.family, -round(size * 96 / 72 * self.zoom), "bold" if bold else "normal"

    def label(self, parent, text="", color="text", size=10, bold=False, **kwargs):
        if self.language.rtl and "justify" in kwargs:
            kwargs["justify"] = "right"
        widget = tk.Label(parent, text=self.tr(text), fg=getattr(self.palette, color), bg=parent["background"],
                          font=self.font(size, bold), bd=0, padx=0, pady=0, **kwargs)
        if text in TIPS:
            tooltip(widget, self.tr(TIPS[text]), self.palette, self.font())
        return widget

    def button(self, parent, text, command, style="regular", name=None):
        btn = chip(parent, self.palette, self.font(10, style in ("primary", "current")), self.tr(text), command, style)
        if name:
            self.buttons[name] = btn
        return btn

    def panel(self, parent, padx=20, pady=16):
        p = self.palette
        return tk.Frame(parent, bg=p.panel, highlightthickness=1, highlightbackground=p.edge, padx=padx, pady=pady)

    def build(self):
        for child in self.root.winfo_children():
            child.destroy()
        self.buttons.clear()
        self.widgets.clear()
        self.plots.clear()
        self.entries.clear()
        self.guide = self.search_hint = None
        self.compact = None
        p = self.palette
        self.root.configure(bg=p.base)
        size = (735, 545) if self.expert else (695, 545)
        self.viewport = ScrollArea(self.root, p.base, tuple(round(v*self.zoom) for v in size))
        body = tk.Frame(self.viewport.content, bg=p.base, padx=24, pady=18)
        body.grid(sticky="nsew")
        self.viewport.content.bind("<Configure>", self.layout, add="+")
        header = self.header = tk.Frame(body, bg=p.base)
        header.pack(fill="x")
        if self.small_icon:
            self.label(header, image=self.small_icon).pack(side="left", padx=(0, 9))
        self.label(header, "SweetSpot Tuner", size=14, bold=True).pack(side="left")
        self.mode = self.label(header, size=9, bold=True)
        self.mode.pack(side="left", padx=10)
        self.button(header, "Einsteigermodus" if self.expert else "Expertenmodus", self.toggle_mode,
                    "secondary").pack(side="right", padx=(8, 0))
        self.button(header, "Hell" if p is DARK else "Dunkel", self.theme, "secondary").pack(side="right")
        lang = tk.Menubutton(header, text=LANGUAGES[self.language.code] + " ▾", font=self.font(), cursor="hand2",
                             bg=p.base, fg=p.text, activebackground=p.hover, activeforeground=p.text,
                             takefocus=1, highlightthickness=1, highlightcolor=p.cyan, highlightbackground=p.base)
        menu = tk.Menu(lang, tearoff=False)
        for code, name in LANGUAGES.items():
            menu.add_command(label=name, command=lambda key=code: self.set_language(key))
        lang.configure(menu=menu)
        lang.pack(side="right", padx=6)
        if self.expert:
            self.utilities = tk.Frame(body, bg=p.base)
            tray = self.button(self.utilities, "↓", self.tray.minimize)
            tray.configure(padx=5)
            tooltip(tray, self.tr("In den Infobereich"), p, self.font())
            tray.pack(side="right", padx=(2, 0))
            report = self.button(self.utilities, "Diagnose speichern", lambda: self.file("diagnose"), name="diagnose")
            report.configure(padx=4)
            report.pack(side="right", padx=4)
            refresh = self.button(self.utilities, "Neu verbinden", lambda: self.submit("refresh"), name="refresh")
            refresh.configure(padx=4)
            refresh.pack(side="right")

        identity = self.identity_row = tk.Frame(body, bg=p.base)
        identity.pack(fill="x", pady=(12, 12))
        update_button(identity, "dark" if p is DARK else "light", self.language.code,
                      compact=not self.expert, simulation=lambda: bool(self.mock),
                      busy=lambda: self.busy or self.closing,
                      choose_view=self.choose_view).pack(side="right", padx=(8, 0))
        self.device_button = self.button(identity, "Grafikkarte wechseln", self.choose_gpu, "secondary", "gpu")
        self.applied = self.label(identity, color="success", bold=True, wraplength=round(162*self.zoom))
        self.applied.pack(side="right")
        self.gpu_info = tk.Frame(identity, bg=p.base)
        self.gpu_info.pack(side="left", fill="x", expand=True)
        self.gpu = self.label(self.gpu_info, "Grafikkarte", size=17 if self.expert else 11,
                              bold=True, wraplength=round(360*self.zoom), justify="left")
        self.bus = self.label(self.gpu_info, color="muted", wraplength=round(286*self.zoom), justify="left")
        if self.setup:
            self.button(identity, "Einrichtung öffnen", self.installer, name="installer").pack(side="right")
        if not self.expert:
            self.identity()
            self.guide = Guide(self, body)
            title_bar(self.root, p is DARK)
            return
        strip = self.panel(body, 0, 12)
        strip.pack(fill="x")
        for i, (key, title, _) in enumerate(METRICS):
            strip.columnconfigure(i, weight=1, uniform="metric")
            cell = tk.Frame(strip, bg=p.panel)
            cell.grid(row=0, column=i, sticky="nsew")
            if i:
                tk.Frame(cell, bg=p.edge, width=1).pack(side="left", fill="y")
            self.label(cell, title, "muted", 9, wraplength=round(118*self.zoom), justify="left").pack(anchor="w", padx=10)
            self.widgets[key] = self.label(cell, "—", size=15, bold=True)
            self.widgets[key].pack(anchor="w", padx=10)

        self.footer(body)
        main = self.main = tk.Frame(body, bg=p.base)
        main.pack(fill="both", expand=True, pady=14)
        main.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=6, uniform="split")
        main.columnconfigure(1, weight=5, uniform="split")
        graphs = self.graph_panel = self.panel(main)
        graphs.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.graphs(graphs)
        tools = self.tools_panel = self.panel(main, 14, 14)
        tools.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.tabs = tk.Frame(tools, bg=p.inset, padx=3, pady=3)
        self.tabs.pack(fill="x")
        self.page = tk.Frame(tools, bg=p.panel)
        self.page.pack(fill="both", expand=True, padx=6, pady=(12, 0))
        self.identity()
        self.render_page()
        self.telemetry()
        self.status()
        title_bar(self.root, p is DARK)

    def layout(self, event):
        if self.expert and event.widget == self.viewport.content:
            compact = event.width < round(1000*self.zoom)
            if compact != self.compact:
                self.compact = compact
                self.utilities.pack_forget()
                self.footer_panel.pack_forget()
                if compact:
                    self.utilities.pack(before=self.identity_row, anchor="e", pady=(4, 0))
                    self.footer_panel.pack(before=self.main, fill="x", pady=(10, 0))
                    self.main.columnconfigure(1, weight=0, uniform="")
                    self.main.columnconfigure(0, weight=1, uniform="")
                    self.tools_panel.grid_configure(column=0, row=0, padx=0)
                    self.graph_panel.grid_configure(column=0, row=1, padx=0, pady=(12, 0))
                else:
                    self.utilities.pack(in_=self.header, side="right")
                    self.footer_panel.pack(before=self.main, side="bottom", fill="x")
                    self.main.columnconfigure(0, weight=6, uniform="split")
                    self.main.columnconfigure(1, weight=5, uniform="split")
                    self.graph_panel.grid_configure(column=0, row=0, padx=(0, 7), pady=0)
                    self.tools_panel.grid_configure(column=1, row=0, padx=(7, 0))
                self.identity()

    def toggle_mode(self):
        self.choose_view(not self.expert)

    def choose_view(self, expert):
        if not self.busy and not self.closing and self.expert != expert:
            self.expert = expert
            self.build()

    def set_language(self, code):
        self.language.set_code(code)
        self.family = self.language.font_for(self.root) or font_family(self.root)
        self.build()

    def installer(self):
        from .installer import open_installer
        open_installer(self.root, self.language, lambda: self.submit("refresh"))

    def choose_gpu(self):
        if not self.enabled("gpu"):
            return
        p = self.palette
        win = tk.Toplevel(self.root, bg=p.panel, padx=16, pady=14)
        win.title(self.tr("Grafikkarte wählen"))
        win.transient(self.root)
        win.bind("<Escape>", lambda event: win.destroy())

        def choose(uid):
            if self.draft_changed() and not messagebox.askokcancel(
                    self.tr("Grafikkarte wechseln"), self.tr("Die noch nicht gespeicherten Werte beim Wechsel verwerfen?"), parent=win):
                return
            win.destroy()
            self.submit("refresh", gpu=uid)

        for uid, name in self.devices:
            btn = self.button(win, f"{name}   ·   {uid}", lambda key=uid: choose(key), "secondary")
            btn.pack(fill="x", pady=4)
            if self.device and self.device.uid == uid and not self.offline:
                btn.configure(state="disabled", bg=p.inset)
        win.grab_set()

    def login_settings(self):
        startup_dialog(self)

    def preview_proposal(self):
        if self.proposal and self.replace_draft():
            self.load_draft(self.proposal)
            self.switch(1)

    def footer(self, body):
        p = self.palette
        row = self.footer_panel = self.panel(body, 18, 12)
        row.pack(side="bottom", fill="x")
        self.track = tk.Canvas(row, height=3, bg=p.edge, bd=0, highlightthickness=0)
        self.track.pack(side="bottom", fill="x", pady=(10, 0))
        self.track.bind("<Configure>", lambda event: self.draw_progress())
        self.abort = self.button(row, "Abbrechen", self.stop, "danger")
        self.undo = self.button(row, "Wiederherstellen", lambda: self.submit("restore"), "secondary", "restore")
        self.phase = self.label(row, bold=True)
        self.phase.pack(anchor="w")
        self.detail = self.label(row, color="muted", size=9, justify="left", anchor="w", wraplength=round(670*self.zoom))
        self.detail.bind("<Button-1>", self.full_error)
        self.detail.bind("<Return>", self.full_error)
        self.detail.pack(fill="x")

    def graphs(self, panel):
        p = self.palette
        for index, (key, title, color) in enumerate((
                ("voltage_mv", "GPU-Spannung", "cyan"), ("vram_mhz", "VRAM-Takt", "violet"))):
            head = tk.Frame(panel, bg=p.panel)
            head.pack(fill="x", pady=(8 if index else 0, 2))
            self.label(head, title, bold=True).pack(side="left")
            self.widgets[key] = self.label(head, "—", color, 12, True)
            self.widgets[key].pack(side="right")
            self.plots[key] = Plot(panel, p, key, getattr(p, color), self.history, self.font(9), self.tr)
            self.plots[key].pack(fill="both", expand=True)
        timeline = tk.Frame(panel, bg=p.panel)
        timeline.pack(fill="x", padx=(0, 50))
        self.label(timeline, "Jetzt", "muted", 9).pack(side="right")
        self.widgets["timeline"] = self.label(timeline, color="muted", size=9)
        self.widgets["timeline"].pack(side="left")
        zoom = self.button(timeline, "", self.zoom_graphs, "secondary")
        zoom.configure(padx=8, pady=1)
        zoom.pack()
        self.widgets["zoom"] = zoom
        tooltip(zoom, self.tr("Zeitraum"), p, self.font())
        tk.Frame(panel, bg=p.edge, height=1).pack(fill="x", pady=12)
        for key in ("extra", "ecc"):
            self.widgets[key] = self.label(panel, color="muted", size=9)
            self.widgets[key].pack(anchor="w")
            tooltip(self.widgets[key], self.tr(TIPS["Effektiver Takt" if key == "extra" else "ECC"]), p, self.font())
        actions = tk.Frame(panel, bg=p.panel)
        actions.pack(fill="x", pady=(10, 0))
        history = self.button(actions, "Verlauf & Vergleich", self.show_history, "secondary", "history")
        history.pack(side="left", fill="x", expand=True, padx=(0, 4))
        tooltip(history, self.tr("Lädt die letzten Messwerte und die gespeicherten Profile der ausgewählten Grafikkarte."),
                p, self.font())
        self.button(actions, "Einzeltest", lambda: single_test(self), "secondary", "single").pack(
            side="right", fill="x", expand=True, padx=(4, 0))

    def zoom_graphs(self):
        windows = (None, 5, 15, 30, 60)
        self.history.window = windows[(windows.index(self.history.window) + 1) % len(windows)]
        self.telemetry()

    def telemetry(self):
        if not self.expert:
            return
        data = self.latest
        span = self.history.span(time.monotonic())
        period = f"{self.history.window} s" if self.history.window else self.tr("Automatisch")
        self.widgets["zoom"].configure(text=self.tr("Zeitraum") + "   ·   " + period)
        self.widgets["timeline"].configure(text=f"−{span} s")
        for key, _, unit in METRICS + (("voltage_mv", "", "mV"), ("vram_mhz", "", "MHz")):
            self.widgets[key].configure(text=display(data.get(key), self.tr(unit)))
        self.widgets["extra"].configure(
            text=f"{self.tr('GPU-Temperatur')}  {display(data.get('temp_c'), '°C')}     ·     "
                 f"{self.tr('Effektiver Takt')}  {display(data.get('effective_mhz'), 'MHz')}")
        self.widgets["ecc"].configure(
            text=f"{self.tr('ECC korrigiert')}  {display(data.get('ecc_corrected'))}     ·     "
                 f"{self.tr('Unkorrigiert')}  {display(data.get('ecc_uncorrected'))}")
        for plot in self.plots.values():
            plot.draw()

    def identity(self):
        d = self.device
        self.device_button.pack_forget()
        if len(self.devices) > 1:
            self.device_button.pack(side="right", padx=(8, 0), before=self.gpu_info)
        self.gpu.pack_forget()
        self.bus.pack_forget()
        if self.expert and (self.compact or len(self.devices)>1):
            self.gpu.pack(anchor="w")
            self.bus.pack(anchor="w")
        else:
            self.gpu.pack(side="left")
            self.bus.pack(side="left", padx=16)
        if not d or self.offline:
            self.gpu.configure(text=self.tr("Keine GPU verbunden" if self.offline else "Grafikkarte"))
            self.bus.configure(text="")
            return
        self.mode.configure(text=self.tr("SIMULATION" if self.mock else "HARDWARE"),
                            fg=self.palette.warning if self.mock else self.palette.cyan)
        self.gpu.configure(text=d.name)
        parts = [f"RDNA {d.generation}" if d.generation else self.tr("Unbekannte GPU"), self.tr("PCI-Bus {bus}", bus=d.bus)]
        if d.timing:
            parts.append(self.tr("Timing {timing}", timing=d.timing))
        self.bus.configure(text="   ·   ".join(parts) if self.expert else "")

    def switch(self, tab):
        if not self.expert:
            if self.busy or self.closing:
                return "break"
            self.tab = tab
            self.toggle_mode()
        else:
            self.render_page(tab)
        self.tabs.winfo_children()[tab].focus_set()
        return "break"

    def render_page(self, tab=None):
        if not self.expert:
            self.guide.sync(force=True)
            return
        if tab is not None:
            self.tab = tab
        self.entries.clear()
        self.search_hint = None
        for parent in (self.tabs, self.page):
            for child in parent.winfo_children():
                child.destroy()
        self.buttons = {k: b for k, b in self.buttons.items() if b.winfo_exists()}
        for index, label in enumerate(TAB_NAMES):
            button = self.button(self.tabs, label, lambda i=index: self.switch(i),
                                 "current" if self.tab == index else "regular")
            button.pack(side="left", expand=True, fill="x")
        if self.tab == 3:
            self.protocol()
        elif not self.device or self.offline:
            self.label(self.page, "Keine GPU verbunden", size=13, bold=True).pack(anchor="w")
            self.hint("Prüfe das Protokoll und verbinde die Grafikkarte erneut.")
        elif self.tab == 0 or self.device.controls or self.device.fan:
            (self.search, self.tuning, self.profiles)[self.tab]()
        else:
            self.label(self.page, "Nur Messwerte", size=13, bold=True).pack(anchor="w")
            self.hint("Für diese GPU fehlen bestätigte Treibergrenzen. Details stehen im Protokoll.")
        self.set_enabled()

    def hint(self, text):
        label = self.label(self.page, text, "muted", 10, wraplength=round(335*self.zoom), justify="left")
        label.pack(anchor="w", pady=(3, 10))
        return label

    def search(self):
        available = self.search_controls()
        if not available:
            title = "Suche nicht verfügbar"
            help_text = "Für diese GPU fehlen bestätigte Treibergrenzen. Details stehen im Protokoll."
            action = "Keine Suchparameter"
        elif len(available) < 4:
            title = "Teilsuche"
            help_text = self.tr("Die Suche ist auf diese Einstellungen begrenzt: {items}", items=", ".join(self.tr(s) for s in available))
            action = "Teilsuche starten"
        else:
            title = "Sweet Spot finden"
            help_text = "Die Suche prüft die Stabilität unter Last. Danach gelten wieder deine bisherigen Einstellungen."
            action = "Sweet Spot suchen"
        heading = tk.Frame(self.page, bg=self.palette.panel)
        heading.pack(fill="x")
        if available:
            self.button(heading, "Suchoptionen", lambda: expert_options(self), "secondary", "options").pack(side="right")
        self.label(heading, title, size=13, bold=True, wraplength=round(207*self.zoom), justify="left").pack(side="left")
        self.help_text = help_text
        self.search_hint = self.hint(self.search_help())
        if available:
            parts, color, download = ai_status(self.ai)
            self.label(self.page, "   ·   ".join(map(self.tr, parts)), color, 9, wraplength=round(335*self.zoom),
                       justify="left").pack(anchor="w", pady=(0, 6))
            if download:
                self.button(self.page, "KI-Test laden (rund 90 MB)", lambda: self.submit("ai_install"), "secondary",
                            "ai_install").pack(anchor="w", pady=(0, 6))
        if self.result:
            recommendation(self, self.page, self.result, compact=True)
        settings = {}
        if available and self.expert_depth == "quick":
            action = "Vorprüfung starten"
            if verdict(self.result) == "preview":
                action, settings = "Standardsuche starten", {"depth": "standard"}
        self.button(self.page, action, lambda: self.submit("search", **settings), "primary", "search").pack(
            side="bottom", fill="x", ipady=3)
        if self.suggestion:
            self.button(self.page, "Ergebnis im Feintuning öffnen", self.open_result, name="open_result").pack(
                side="bottom", fill="x")
        if not self.device.controls:
            return
        table = tk.Frame(self.page, bg=self.palette.panel)
        table.pack(fill="x", pady=4)
        table.columnconfigure(0, weight=1)
        for col, text in enumerate(("Parameter", "Aktuell", "Vorschlag")):
            self.label(table, text, "muted", 9).grid(row=0, column=col, sticky="w" if not col else "e",
                                                     padx=(20 if col == 2 else 0, 6), pady=(0, 3))
        for row, (key, label) in enumerate(names(self.device).items(), 1):
            current, result = self.device.controls[key].current, self.suggestion.get(key)
            self.label(table, label).grid(row=row, column=0, sticky="w", pady=4)
            self.label(table, display(current, UNITS[key])).grid(row=row, column=1, sticky="e", padx=(0, 6))
            self.label(table, display(result, UNITS[key]), "cyan" if result is not None else "muted").grid(
                row=row, column=2, sticky="e", padx=(16, 6))

    def entry(self, parent, variable, width=7):
        p = self.palette
        return tk.Entry(parent, textvariable=variable, justify="right", width=width, bd=0, highlightthickness=1,
                        font=self.font(11), fg=p.text, bg=p.inset, insertbackground=p.text, selectbackground=p.hover,
                        selectforeground=p.text, highlightbackground=p.edge, highlightcolor=p.cyan,
                        readonlybackground=p.inset, state="readonly" if self.busy else "normal")

    def tuning(self):
        for key, label in names(self.device).items():
            limit = self.device.controls[key]
            row = tk.Frame(self.page, bg=self.palette.panel)
            row.pack(fill="x", pady=3)
            self.label(row, UNITS[key], "muted", 9, width=5, anchor="e").pack(side="right")
            self.entries[key] = self.entry(row, self.fields[key])
            self.entries[key].pack(side="right", ipady=4)
            self.label(row, label, bold=True).pack(anchor="w")
            self.label(row, self.tr("{low} bis {high}   ·   Schritt {step}", low=limit.low, high=limit.high, step=limit.step),
                       "muted", 9).pack(anchor="w")
        if self.device.fan:
            text = "Lüfterkurve bearbeiten" if self.fan is None else "Lüfterkurve geändert"
            self.button(self.page, text, self.fan_dialog, name="fan").pack(anchor="w")
        row = tk.Frame(self.page, bg=self.palette.panel)
        row.pack(side="bottom", fill="x")
        for action, text, style in (("check", "Nur prüfen", "secondary"), ("apply", "Prüfen & aktivieren", "primary")):
            self.button(row, text, lambda a=action: self.submit(a), style, action).pack(
                side="left", expand=True, fill="x", ipady=3, padx=1)

    def fan_dialog(self):
        FanEditor(self)

    def draft_changed(self):
        return (any(var.get() != self.initial.get(key) for key, var in self.fields.items())
                or self.fan != self.initial.get("fan"))

    def load_draft(self, values):
        self.fan = values.get("fan")
        self.initial = {"fan": self.fan}
        for key, field in self.fields.items():
            self.initial[key] = str(values.get(key, self.device.controls[key].current))
            field.set(self.initial[key])

    def replace_draft(self):
        return not self.draft_changed() or messagebox.askokcancel(
            self.tr("Entwurf ersetzen"), self.tr("Deine Änderungen im Feintuning durch die neuen Werte ersetzen?"), parent=self.root)

    def open_result(self):
        if self.replace_draft():
            self.load_draft(self.suggestion)
            self.render_page(1)

    def search_help(self):
        if self.pending or self.active:
            return "Stelle zuerst die gesicherten Werte wieder her. Danach kannst du erneut suchen."
        if self.busy and self.measurement:
            return self.measurement
        if self.result:
            return (self.result.get("analysis") or {}).get("reason") or self.help_text
        if self.expert_depth == "quick":
            return "Bei der Vorprüfung bleiben Messziele und Zusatztests unberücksichtigt."
        if self.targets or self.expert_depth == "extended":
            settings = [self.tr("Erweitert" if self.expert_depth == "extended" else "Standard")]
            if "max_watts" in self.targets:
                settings.append(self.tr("Verbrauchsziel") + " " + display(self.targets["max_watts"], "W"))
            if "min_rate_pct" in self.targets:
                settings.append(self.tr("Mindestleistung") + " " + display(self.targets["min_rate_pct"], "%"))
            if "sequence" in self.targets:
                settings.append(self.tr("Zusatztests") + " " + str(len(self.targets["sequence"])))
            return "   ·   ".join(settings)
        if self.bounds or self.duration_pct != 100 or any(not self.scope[k].get() for k in self.device.controls if k in UNITS):
            choices = [self.tr(label) for k, label in names(self.device).items() if self.scope[k].get()]
            return "   ·   ".join(choices + [self.tr("Testdauer") + f" {self.duration_pct} %"])
        return self.help_text

    def profiles(self):
        header = tk.Frame(self.page, bg=self.palette.panel)
        header.pack(fill="x")
        if self.proposal:
            self.button(header, "Sicherere Werte ansehen", self.preview_proposal, "secondary", "proposal").pack(side="right")
        self.label(header, "Lokale Profile", size=13, bold=True).pack(side="left", pady=6)
        self.button(self.page, "Profil speichern", self.save_named, "primary", "save").pack(fill="x", pady=3)
        row = tk.Frame(self.page, bg=self.palette.panel)
        row.pack(fill="x", pady=3)
        self.button(row, "Profile verwalten", lambda: open_library(self), "secondary", "profiles").pack(
            side="left", fill="x", expand=True)
        self.button(row, "Profile vergleichen", lambda: self.show_history(2), "secondary", "compare").pack(
            side="right", fill="x", expand=True)
        row = tk.Frame(self.page, bg=self.palette.panel)
        row.pack(fill="x", pady=3)
        self.button(row, "Importieren …", lambda: self.file("import"), "secondary", "import").pack(side="left", fill="x", expand=True)
        self.button(row, "Exportieren …", lambda: self.file("export"), "secondary", "export").pack(side="right", fill="x", expand=True)
        text = self.startup_message or ("Autostart aktiv" if self.startup else "Autostart deaktiviert")
        self.button(self.page, "Bei der Anmeldung", lambda: startup_dialog(self), "secondary", "startup").pack(fill="x", pady=(10, 4))
        self.label(self.page, text, "cyan", 9, wraplength=round(340*self.zoom)).pack(anchor="w")
        self.button(self.page, "Werkseinstellungen", lambda: self.submit("reset"), "danger", "reset").pack(side="bottom", fill="x")

    def save_named(self, values=None):
        if values is None:
            try:
                values = self.read_draft()
            except ValueError as exc:
                self.notice("Eingabe prüfen", str(exc), "warning")
                self.render_page(1)
                return
        save_named(self, values)

    def read_draft(self):
        values = read_controls(self.device, self.fields)
        if self.fan is not None:
            values["fan"] = self.fan
        self.device.validate(values)
        return values

    def protocol(self):
        p = self.palette
        self.button(self.page, "Fehler", lambda: self.show_history(3), "secondary", "failures").pack(
            side="bottom", fill="x", pady=(6, 0))
        scrollbar = tk.Scrollbar(self.page)
        scrollbar.pack(side="right", fill="y")
        self.lines = tk.Text(self.page, font=self.font(9), bg=p.panel, fg=p.text, width=20, height=5, wrap="word",
                             bd=0, highlightthickness=0, spacing3=4, yscrollcommand=scrollbar.set)
        self.lines.pack(fill="both", expand=True)
        self.lines.bind("<Tab>", lambda event: self.switch((self.tab + 1) % len(TAB_NAMES)))
        scrollbar.configure(command=self.lines.yview)
        self.lines.insert("end", "\n".join(self.log) + "\n")
        self.lines.see("end")
        self.lines.configure(state="disabled")

    def append(self, text):
        line = f"{time.strftime('%H:%M:%S')}   {self.tr(str(text).strip())[:2048]}"
        self.log.append(line)
        if self.expert and self.tab == 3:
            self.lines.configure(state="normal")
            follow = self.lines.yview()[1] > 0.99
            self.lines.insert("end", line + "\n")
            if int(self.lines.index("end-1c").split(".")[0]) > 500:
                self.lines.delete("1.0", "end-500l")
            if follow:
                self.lines.see("end")
            self.lines.configure(state="disabled")

    def file(self, action):
        kwargs = dict(parent=self.root, filetypes=[("JSON", "*.json"), ("Alle Dateien", "*")])
        if action == "import":
            path = filedialog.askopenfilename(**kwargs)
        else:
            name = "Diagnose" if action == "diagnose" else "Profil"
            path = filedialog.asksaveasfilename(defaultextension=".json", initialfile=f"SweetSpot-{name}.json", **kwargs)
        if path:
            self.submit(action, path=path)

    def show_history(self, page=0):
        self.history_tab = page
        self.submit("history")

    def save_measurements(self, fmt):
        extension = "." + fmt.lower()
        path = filedialog.asksaveasfilename(parent=self.root, initialfile="SweetSpot"+extension,
                                            defaultextension=extension, filetypes=[(fmt, "*"+extension)])
        if path:
            if Path(path).suffix.lower() != extension:
                self.notice("Exportieren …", self.tr("Dateiendung prüfen") + "   " + extension, "warning")
                return
            self.submit("measurements", path=path, **({"language": self.language.code} if fmt == "HTML" else {}))

    def submit(self, action, **kwargs):
        if not self.enabled(action):
            return
        if action in ("import", "load", "fallback") and not self.replace_draft():
            return
        if action == "search":
            try:
                depth = kwargs.pop("depth", self.expert_depth) if self.expert else self.depth.get()
                kwargs.update(search_request(self.device, goal=self.goal.get(), depth=depth, goals=self.targets,
                              expert=self.expert, reserve=self.reserve.get(), bounds=self.bounds,
                              scope={k: v.get() for k, v in self.scope.items()}, duration_pct=self.duration_pct))
            except ValueError as exc:
                self.notice("Suchoptionen", str(exc), "warning")
                return
        if action in ("apply", "check", "export"):
            try:
                values = self.read_draft()
            except ValueError as exc:
                self.notice("Eingabe prüfen", str(exc), "warning")
                self.render_page(1)
                return
            kwargs["values"] = values
            if action != "export":
                kwargs.update(goal=self.goal.get(), safety=self.reserve.get())
        if action in ("apply", "check") and self.expert:
            kwargs["duration_pct"] = self.duration_pct
            if self.expert_depth != "quick":
                kwargs.update(self.targets)
                if self.expert_depth == "extended":
                    kwargs["depth"] = "extended"
        if not self.mock and action in ("apply", "adopt", "check", "search", "reset", "single"):
            msg = {
                "apply": "Nach erfolgreicher Prüfung bleibt das Profil bis zum Beenden der App aktiv.",
                "adopt": "Vor der Übernahme prüfen wir das Ergebnis nochmals rund eine Minute unter Last. Danach bleibt es bis zum Beenden der App aktiv.",
                "search": "Die Suche verändert vorübergehend GPU-Werte und belastet die Grafikkarte.",
                "check": "Der Test verändert vorübergehend GPU-Werte und belastet die Grafikkarte.",
                "reset": "Die Werkseinstellungen ersetzen die aktuellen Einstellungen.",
                "single": "Der Einzeltest belastet die Grafikkarte mit den aktuellen Einstellungen.",
            }[action]
            title = "Einzeltest starten" if action=="single" else "GPU-Einstellungen ändern"
            if action == "search" and kwargs.get("depth") == "quick":
                title = "Vorprüfung starten"
                msg = "Die Vorprüfung belastet die Grafikkarte mit den aktuellen Einstellungen."
            if not messagebox.askokcancel(self.tr(title), f"{self.device.name}\n\n{self.tr(msg)}\n" +
                                          self.tr("Speichere offene Dateien und schließe andere Tuning-Tools."), parent=self.root):
                return
        if self.controller.submit(action, **kwargs):
            begin(self, action, kwargs)
            if self.expert and self.tab == 0:
                self.render_page()
            self.notice("In Arbeit", "Auftrag wird vorbereitet …")
        else:
            self.notice("Auftrag nicht angenommen", "Gerät ist beschäftigt oder die Verbindung wurde beendet.", "warning")

    def stop(self):
        if request_stop(self):
            self.notice("Abbruch angefordert", "Warte auf die Rückmeldung des Treibers …", "warning")

    def close(self):
        if not self.closing:
            self.closing = True
            self.notice("Beenden", "Sitzung wird sicher beendet …", "warning")
            self.controller.close()

    def theme(self):
        self.palette = LIGHT if self.palette is DARK else DARK
        self.build()

    def draw_progress(self):
        self.track.delete("all")
        if self.fraction:
            self.track.create_rectangle(0, 0, self.track.winfo_width() * self.fraction, 3,
                                        fill=getattr(self.palette, self.tone), outline="")

    def notice(self, stage, message, tone="muted"):
        self.stage, self.message, self.tone = stage, str(message), tone
        self.status()

    def full_error(self, event=None):
        if self.tone == "error":
            messagebox.showerror(self.tr(self.stage), self.tr(self.message) + "\n\n" +
                                 self.tr(assistance(self.message, self.pending, self.error_code)), parent=self.root)

    def status(self):
        self.applied.configure(text=self.tr("Sitzungsprofil aktiv" if self.active else "Wiederherstellung offen" if self.pending else ""),
                               fg=self.palette.success if self.active else self.palette.warning)
        if not self.expert:
            self.guide.sync()
            return
        if self.search_hint is not None:
            self.search_hint.configure(text=self.tr(self.search_help()))
        self.abort.pack_forget()
        self.undo.pack_forget()
        if self.busy and self.action in TEST_ACTIONS:
            self.abort.pack(side="right", before=self.phase, padx=(10, 0))
            self.abort.configure(state="disabled" if self.stopping or self.closing else "normal")
        elif self.active or self.pending:
            self.undo.pack(side="right", before=self.phase)
        self.phase.configure(text=self.tr(self.stage), fg=getattr(self.palette, self.tone))
        text = " ".join(self.tr(self.message).split())
        failure = self.tone == "error"
        if failure:
            text = text[:210] + " …" if len(text) > 225 else text
            text += "   ·   " + self.tr("Mehr Details")
        elif len(text) > 110:
            text = text[:95] + f" … ({self.tr('Protokoll')})"
        self.detail.configure(text=text, takefocus=failure, cursor="hand2" if failure else "")
        self.draw_progress()
        self.set_enabled()

    def set_enabled(self):
        for entry in self.entries.values():
            entry.configure(state="readonly" if self.busy or self.closing else "normal")
        for name, button in self.buttons.items():
            enabled = self.enabled(name)
            button.configure(state="normal" if enabled else "disabled", cursor="hand2" if enabled else "",
                             bg=button.idle_bg if enabled else self.palette.inset)

    def search_controls(self):
        available = names(self.device) if self.device else {}
        return [available[k] for k in UNITS if k in available]

    def enabled(self, name):
        return allowed(self, name)

    def dispatch(self, event):
        kind = event["kind"]
        if "devices" in event:
            self.devices = event["devices"]
            self.identity()
        if kind in ("device", "library"):
            self.profiles_list = event.get("profiles", self.profiles_list)
            self.startup = event.get("startup", self.startup)
            self.startup_phase = event.get("startup_phase", self.startup_phase)
            self.startup_message = event.get("startup_message", self.startup_message)
            self.proposal = event.get("proposal", self.proposal)
        if kind == "library":
            if self.expert and self.tab == 2:
                self.render_page()
            elif self.guide and self.guide.view == "welcome":
                self.guide.sync(force=True)
            return
        if kind == "ai":
            self.ai = event["status"]
            if self.guide and self.guide.view == "welcome":
                self.guide.show_ai()
            elif self.expert and self.tab == 0:
                self.render_page()
            return
        if kind == "device":
            self.setup = event.get("setup", False)
            self.tuned = event.get("tuned", [])
            self.unknown_defaults = event.get("unknown_defaults", [])
            d = event["device"]
            old = self.device
            changed = (not old or (d.uid, d.bus, d.generation, d.name, d.timing) !=
                       (old.uid, old.bus, old.generation, old.name, old.timing))
            redraw = self.offline or d != old
            self.offline = False
            def ranges(device):
                return {k: (v.low, v.high, v.step, v.mode, v.default) for k, v in device.controls.items()}
            if changed:
                self.ai = {}
            if changed or ranges(d) != ranges(old):
                self.result = {}
                self.suggestion = {}
                self.bounds, self.duration_pct = {}, 100
                self.expert_depth, self.targets = "standard", {}
                for key in self.scope:
                    self.scope[key].set(key in d.controls)
                self.history.samples.clear()
                self.latest = {}
                self.telemetry()
            if changed or old.notes != d.notes or self.action == "refresh":
                for note in d.notes:
                    self.append(note)
            self.device, self.mock = d, event["mock"]
            if changed or set(d.controls) != set(self.fields) or len(old.fan) != len(d.fan):
                self.suggestion = {}
                self.fields = {key: tk.StringVar(self.root) for key in d.controls}
                self.load_draft({})
            elif redraw and not self.suggestion and not self.draft_changed():
                self.load_draft({})
            self.identity()
            if redraw and self.tab != 3:
                self.render_page()
            if self.action == "refresh":
                self.notice("Bereit", "Simulation ohne Änderungen an der Grafikkarte." if self.mock else
                            "Andere Tuning-Tools vor einem Durchlauf schließen.", "success")
        elif kind == "sample":
            self.latest = event["data"]
            self.last_sample = time.monotonic()
            self.history.add(self.latest, self.last_sample)
        elif kind == "progress" and not self.closing and not self.stopping:
            self.step = event.get("step", self.step)
            if event.get("eta") is not None:
                self.deadline = time.monotonic() + event["eta"]
            self.fraction = min(1.0, max(0.0, event["fraction"]))
            self.notice(event["stage"], event["message"], "cyan")
        elif kind == "log":
            self.append(event["message"])
            if event.get("measurement") and self.busy:
                self.measurement = event["message"]
                if self.search_hint is not None:
                    self.search_hint.configure(text=self.search_help())
        elif kind == "busy":
            accept_event(self, event)
            if not self.busy and self.stage == "In Arbeit":
                self.notice("Bereit", "Auftrag beendet.")
            self.status()
            if not self.busy and not self.closing and self.dialog_data:
                callback, args = self.dialog_data
                self.dialog_data = None
                callback(self, *args)
        elif kind in ("result", "error"):
            cancelled_search = (kind == "result" and event.get("action") == "search"
                                and (self.stopping or self.closing or event.get("aborted")))
            accept_event(self, event)
            message = event["message"]
            self.append(message)
            if cancelled_search:
                # The worker may finish between the Stop click and this Tk
                # callback. Preserve its recovery state, not its proposal.
                self.result, self.suggestion = {}, {}
                self.dialog_data = None
                self.fraction = 0
                if self.expert and self.tab == 0:
                    self.render_page(0)
                self.notice("Abbruch angefordert", "Auftrag beendet.", "warning")
                return
            status = "Wiederhergestellt" if event.get("restored") else "Abgeschlossen"
            if kind == "error":
                self.dialog_data = None
                if self.root.state() != "withdrawn" or self.tray.enabled:
                    self.tray.restore()
                if event.get("action") in ("adopt", "restore", "monitor"):
                    if self.expert and self.tab == 0:
                        self.render_page()
                if event.get("action") == "close":
                    self.close_error = message
                if event.get("action") == "refresh" and not self.pending:
                    self.setup = event.get("setup", False)
                    self.offline = True
                    self.identity()
                    self.latest = {}
                    self.history.samples.clear()
                    self.telemetry()
                    if self.tab != 3:
                        self.render_page()
                self.fraction = 0
                if (event.get("action") == "startup_on" and event.get("error_code") == "legacy_startup"
                        and not self.replaced and not self.mock):
                    self.dialog_data = (replace_startup, ())
                    return
                self.notice("Fehler · Wiederhergestellt" if event.get("restored") else "Fehler", message, "error")
            else:
                values = event.get("values") or {}
                action = event.get("action")
                if action == "single":
                    self.dialog_data = (single_result, (event.get("measurement") or {},))
                if action == "history":
                    self.dialog_data = (HistoryDialog, (event.get("history") or {}, self.history_tab))
                if action == "search":
                    values = self.suggestion
                    if not values and self.expert:
                        self.render_page(0)
                if action == "restore":
                    if self.expert and self.tab == 0:
                        self.render_page()
                if action in ("import", "load", "search", "fallback") and values:
                    self.suggestion = values
                    if action != "search" or not self.draft_changed():
                        self.load_draft(values)
                    else:
                        message = self.tr(message) + " " + self.tr("Dein Entwurf im Feintuning bleibt erhalten.")
                    if self.expert:
                        self.render_page(0 if action == "search" else 1)
                tone = "warning" if action == "search" and verdict(self.result) in ("uncertain", "keep") else "success"
                self.notice(status, message, tone)

    def pump(self):
        """Bound each Tk turn in time and space. Catch up on bursts without blocking input."""
        dirty = False
        delay = 8
        deadline = time.monotonic() + 0.012
        for _ in range(256):
            try:
                event = self.controller.events.get_nowait()
            except queue.Empty:
                delay = 75 if self.busy else 160
                break
            if event["kind"] == "closed":
                failure = event.get("error") or self.close_error
                if failure:
                    if self.tray.enabled:
                        self.tray.restore()
                    messagebox.showerror(self.tr("Wiederherstellung prüfen"), self.tr(str(failure)), parent=self.root)
                self.tray.close()
                self.root.destroy()
                return
            self.dispatch(event)
            dirty = dirty or event["kind"] == "sample"
            if time.monotonic() >= deadline:
                break
        if self.latest and self.last_sample and time.monotonic() - self.last_sample > 6:
            self.latest = {}
            self.history.add({})
            dirty = True
        if dirty:
            self.telemetry()
        if self.guide and time.monotonic() >= self.next_tick:
            self.guide.tick()
            self.next_tick = time.monotonic() + 0.5
        self.timer = self.root.after(delay, self.pump)
