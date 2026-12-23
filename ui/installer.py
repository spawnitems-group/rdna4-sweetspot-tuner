"""Polkit-assisted setup. Keep the desktop process unprivileged and responsive."""
import os
from queue import Queue, Empty
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk


def open_installer(root, language, refresh):
    from backends.linux import setup
    tr = language.tr
    window = tk.Toplevel(root)
    window.title(tr("Linux einrichten"))
    window.transient(root if root.state() != "withdrawn" else None)
    window.resizable(True, True)
    panel = ttk.Frame(window, padding=22)
    panel.pack(fill="both", expand=True)

    def label(text, **kw):
        item = ttk.Label(panel, text=tr(text), wraplength=min(520, window.winfo_screenwidth() - 70),
                         justify="left", **kw)
        item.pack(fill="x", pady=6)
        return item

    label("Linux einrichten", font=("TkDefaultFont", 16, "bold"))
    label("1 · Voraussetzungen prüfen")
    absent = setup.missing()
    label(", ".join(absent) if absent else "Alle benötigten Programme wurden gefunden.")
    label("2 · Lokalen GPU-Dienst einrichten")
    label("Nur aus einem vertrauenswürdigen Paket installieren. Die Installation benötigt Administratorrechte. Der Assistent ändert keine Startparameter und keine GPU-Werte.")
    label("/usr/local/lib/sweetspot-amdgpu\n/etc/systemd/system\n/usr/share/polkit-1/actions")
    label("3 · Grafikkarte erneut prüfen")
    status = label("Nach der Installation wird die Grafikkarte neu eingelesen.")
    queue = Queue()
    busy = False
    window.installed = False

    def close():
        if not busy:
            window.destroy()

    def install():
        try:
            result = subprocess.run(["/usr/bin/pkexec", "/usr/bin/python3", "-ISB", str(setup.SOURCE /
                                    "backends/linux/setup.py"), "--install"], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors="replace", timeout=240, check=False)
            queue.put((result.returncode == 0, result.stderr.strip()[-360:]))
        except (OSError, subprocess.SubprocessError) as exc:
            queue.put((False, str(exc)))

    def poll():
        nonlocal busy
        try:
            ok, reason = queue.get_nowait()
        except Empty:
            window.after(150, poll)
            return
        busy = False
        cancel.configure(state="normal")
        if ok:
            window.installed = True
            status.configure(text=tr("Dienst eingerichtet."))
            refresh()
        else:
            status.configure(text=tr("Einrichtung abgebrochen oder fehlgeschlagen.") + " " + reason)
            start.configure(state="normal")

    def begin():
        nonlocal busy
        busy = True
        status.configure(text=tr("Bitte die Systemabfrage bestätigen."))
        start.configure(state="disabled")
        cancel.configure(state="disabled")
        threading.Thread(target=install, daemon=True).start()
        window.after(150, poll)

    row = ttk.Frame(panel)
    row.pack(fill="x", pady=(14, 0))
    start = ttk.Button(row, text=tr("Dienst installieren"), command=begin)
    start.pack(side="right")
    cancel = ttk.Button(row, text=tr("Schließen"), command=close)
    cancel.pack(side="left")
    if absent or sys.platform != "linux" or os.geteuid() == 0:
        start.configure(state="disabled")
        status.configure(text=tr("Bitte als normaler Benutzer starten und fehlende Pakete installieren."))
    window.protocol("WM_DELETE_WINDOW", close)
    window.grab_set()
    return window


def run_installer():
    from .language import Language
    root = tk.Tk()
    root.withdraw()
    window = open_installer(root, Language(), lambda: None)
    root.wait_window(window)
    root.destroy()
    return 0 if window.installed else 1
