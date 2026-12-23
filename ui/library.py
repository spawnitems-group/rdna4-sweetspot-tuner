"""Dialogs for device-specific named profiles and explicit login opt-in."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog
from profiles.library import Library
from startup.registration import Declined, desktop


def save_named(app, values):
    a = app
    name = simpledialog.askstring(a.tr("Profil speichern"), a.tr("Profilname"), parent=a.root)
    if name is None:
        return
    try:
        name = Library.normalize(name)
    except ValueError as exc:
        a.notice("Eingabe prüfen", str(exc), "warning")
        return
    if name in a.profiles_list and not messagebox.askokcancel(
            a.tr("Profil speichern"), a.tr("Profil „{name}“ ersetzen?", name=name), parent=a.root):
        return
    a.submit("save", name=name, values=values)


def open_library(a):
    p = a.palette
    win = tk.Toplevel(a.root, bg=p.panel, padx=18, pady=14)
    win.title(a.tr("Lokale Profile"))
    win.transient(a.root)
    win.bind("<Escape>", lambda event: win.destroy())
    a.label(win, "Lokale Profile", size=13, bold=True).pack(anchor="w", pady=6)
    row = tk.Frame(win, bg=p.panel)
    row.pack(fill="both", expand=True)
    scroll = tk.Scrollbar(row)
    scroll.pack(side="right", fill="y")
    items = tk.Listbox(row, bg=p.inset, fg=p.text, selectbackground=p.hover, selectforeground=p.text,
                       highlightcolor=p.cyan, highlightbackground=p.edge, font=a.font(11), relief="flat",
                       bd=0, width=48, height=8, activestyle="none", yscrollcommand=scroll.set)
    items.pack(fill="both", expand=True)
    scroll.configure(command=items.yview)
    for entry in a.profiles_list:
        items.insert("end", entry)
    if a.profiles_list:
        items.select_set(0)
    else:
        a.label(win, "Noch keine Profile gespeichert.", "muted").pack(pady=5)

    def select(action):
        if not items.curselection():
            return
        name = items.get(items.curselection()[0])
        if action == "delete" and not messagebox.askokcancel(
                a.tr("Profil löschen"), a.tr("Profil „{name}“ löschen?", name=name), parent=win):
            return
        win.destroy()
        a.submit(action, name=name)

    items.bind("<Double-1>", lambda event: select("load"))
    items.bind("<Return>", lambda event: select("load"))
    controls = tk.Frame(win, bg=p.panel)
    controls.pack(fill="x", pady=(10, 0))
    for label, style, action, side in (("Profil löschen", "danger", "delete", "left"),
                                       ("Im Feintuning öffnen", "primary", "load", "right")):
        btn = a.button(controls, label, lambda op=action: select(op), style)
        if not a.profiles_list:
            btn.configure(state="disabled", bg=p.inset)
        btn.pack(side=side)
    win.grab_set()


def replace_startup(a):
    """The worker found the v3 startup. Switch it off here, so the consent prompt opens in front of the window."""
    a.replaced = True
    a.notice("Bei der Anmeldung", "Der alte Autostart wird abgeschaltet. Bitte die Abfrage des Systems bestätigen.", "cyan")
    outcome = queue.Queue()
    window = int(a.root.wm_frame(), 16)

    def work():
        try:
            desktop().replace_legacy(window)
            outcome.put(None)
        except Exception as exc:
            outcome.put(exc)

    def wait():
        try:
            failure = outcome.get_nowait()
        except queue.Empty:
            a.root.after(120, wait)
            return
        if a.closing:
            return
        if failure:
            a.append(str(failure))
            a.notice("Bei der Anmeldung" if isinstance(failure, Declined) else "Fehler", str(failure),
                     "warning" if isinstance(failure, Declined) else "error")
        elif a.active and a.enabled("startup_on"):
            a.submit("startup_on")
        else:
            a.notice("Bei der Anmeldung", "Der alte Autostart ist abgeschaltet. Aktiviere den neuen Autostart erneut.", "warning")

    threading.Thread(target=work, daemon=True).start()
    wait()


def startup_dialog(a):
    p = a.palette
    win = tk.Toplevel(a.root, bg=p.panel, padx=18, pady=14)
    win.title(a.tr("Automatisch anwenden"))
    win.transient(a.root)
    win.bind("<Escape>", lambda event: win.destroy())
    a.label(win, "Bei der Anmeldung", size=13, bold=True).pack(anchor="w", pady=6)
    text = a.startup_message or ("Autostart aktiv" if a.startup else "Autostart deaktiviert")
    wrap = round(430*a.zoom)
    a.label(win, text, "cyan", wraplength=wrap, justify="left").pack(anchor="w")
    intro = ("Verwendet wird die aktuell geprüfte Einstellung. Beim Anmelden wird sie erneut getestet." if a.active else
             "Aktiviere zuerst ein geprüftes Profil. Beim Anmelden wird es erneut überprüft.")
    a.label(win, intro, "muted", wraplength=wrap, justify="left").pack(anchor="w", pady=(8, 12))
    if a.active or a.startup:
        a.label(win, "Bei einem Treiberwechsel, eigenen Messzielen oder Zusatztests läuft bei der Anmeldung die vollständige Prüfung.",
                "muted", 9, wraplength=wrap, justify="left").pack(anchor="w", pady=(0, 10))

    def activate():
        if messagebox.askokcancel(a.tr("Automatisch anwenden"),
                                  a.tr("Dieses geprüfte Profil künftig bei jeder Anmeldung anwenden?") + "\n\n" +
                                  a.tr("Ein alter SweetSpot-Autostart wird dabei ersetzt. Das System fragt dafür einmal nach."),
                                  parent=win):
            win.destroy()
            a.replaced = False
            a.submit("startup_on")

    def deactivate():
        win.destroy()
        a.submit("startup_off")

    def preview():
        win.destroy()
        a.preview_proposal()

    if a.proposal:
        a.button(win, "Sicherere Werte ansehen", preview, "primary").pack(fill="x", pady=4)
    on = a.button(win, "Autostart aktivieren", activate, "primary")
    on.pack(fill="x", pady=4)
    if not a.active:
        on.configure(state="disabled", bg=p.inset)
    off = a.button(win, "Autostart deaktivieren", deactivate, "secondary")
    off.pack(fill="x", pady=4)
    if a.startup_phase == "disabled" and not a.startup:
        off.configure(state="disabled", bg=p.inset)
    win.grab_set()
