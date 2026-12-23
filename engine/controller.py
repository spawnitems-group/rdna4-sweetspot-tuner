"""Serialize all GPU operations, including idle monitoring, on a non-Tk worker."""
from copy import deepcopy
from queue import Queue, Empty
import threading
import time
from tempfile import TemporaryDirectory

import ai_pack
from backends import connect, platform_driver
from profiles import state_dir, save_profile, load_profile
from profiles.library import Library
from startup import LegacyStartup, Manager, safer
from . import aitest
from .options import Options
from .search import Unstable
from .session import Cancelled, Session, error_code


class Controller:
    def __init__(self, gpu=None, mock=None, *, factory=connect, login=False, resume=False):
        self.gpu, self.mock, self.factory = gpu, mock, factory
        self.events, self.commands = Queue(), Queue()
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.busy = self.closing = False
        self.session = self.manager = None
        self.devices = []
        self.proposal = {}
        self.disconnected = False
        self.login, self.armed = login, False
        self.resume = login or resume
        self.signout, self.signout_until = threading.Event(), 0
        self.thread = threading.Thread(target=self.worker, name="SweetSpot HAL")
        self.submit("refresh")
        self.thread.start()

    def emit(self, kind, **data):
        if kind == "device":
            data.update(devices=self.devices, **self.library_state())
        self.events.put({"kind": kind, **data})

    def library_state(self):
        if not self.session:
            return dict(profiles=[], startup=False, startup_phase="disabled", startup_message="", proposal={})
        device = self.session.device
        self.library = Library(self.folder, device)
        status = self.manager.status(device)
        return dict(profiles=self.library.names(), startup=status["enabled"], startup_phase=status["phase"],
                    startup_message=status["message"], proposal=status["proposal"] or self.proposal)

    def submit(self, action, **args):
        with self.lock:
            if self.busy or self.closing:
                return False
            self.busy = True
            self.cancel.clear()
            self.emit("busy", active=True)
            self.commands.put((action, deepcopy(args)))
            return True

    def stop(self):
        self.cancel.set()

    def sign_out(self, leaving=True):
        """Windows asks before it ends the desktop session. From then on a lost driver client is no fault of the card."""
        s = self.session
        if leaving:
            self.signout_until = time.monotonic() + 120  # Another program may hold the question open.
            self.signout.set()
            if self.busy:
                self.cancel.set()
        elif self.signout.is_set() and not self.closing:
            self.signout.clear()
            if s and not s.active and s.journal.ended():
                self.submit("restore")

    def close(self, *, disconnected=False):
        with self.lock:
            if self.closing:
                return
            self.disconnected = disconnected
            self.closing = True
            self.cancel.set()
            self.commands.put(None)

    def report(self, kind, action, message, values=None):
        s = self.session
        if s and kind in ("result", "error"):
            s.record_outcome(action, kind, message if kind == "error" else None)
        details = {"error_code": error_code(message)} if kind == "error" else {}
        if isinstance(message, LegacyStartup):
            details["error_code"] = "legacy_startup"
        if action == "refresh" and kind == "error":
            details["devices"] = self.devices
        if action == "refresh" and kind == "error" and self.mock is None:
            import sys
            if sys.platform == "linux":
                from pathlib import Path
                from backends.linux.ipc import SOCKET
                details["setup"] = not Path(SOCKET).is_socket()
        if s and kind == "result":
            if action in ("search", "apply", "check", "adopt", "login"):
                details.update(comparison=deepcopy(s.comparison), analysis=deepcopy(s.analysis),
                               goal=s.options.goal, safety=s.options.safety)
            elif action == "single":
                details["measurement"] = deepcopy(s.measurement)
        self.emit(kind, action=action, message=str(message), values=deepcopy(values or {}), **details,
                  applied=bool(s and s.active), restored=bool(s and s.restored),
                  pending=bool(s and not s.active and s.journal.path.exists()))

    def check_ai(self, folder):
        """Tell the window before a search whether the AI test can run."""
        status = (dict(pack="simulation", model=False) if self.mock is not None
                  else aitest.readiness(folder, self.session.device.name))
        self.emit("ai", status=status)
        return status

    def install_ai(self, folder):
        """The only network access of the window. It starts with a click on the download button."""
        s = self.session
        if self.mock is not None or s.active or s.journal.path.exists():
            raise RuntimeError("Bitte zuerst das Sitzungsprofil zurücknehmen.")

        def progress(fraction, _):
            self.emit("progress", stage="KI-Test laden", fraction=fraction, message="KI-Testpaket wird von AMD geladen.")
        progress(0, "")
        folder.mkdir(parents=True, exist_ok=True)
        done, _ = ai_pack.install(str(folder), s.device.name, progress, log=lambda *_: None, stop=self.cancel.is_set)
        status = self.check_ai(folder)
        if self.cancel.is_set():
            return "Download abgebrochen."
        if not done or status["pack"] != "ready":
            raise RuntimeError("KI-Testpaket konnte nicht geladen werden.")
        return "KI-Testpaket geladen und geprüft."

    def command(self, action, args, folder):
        s = self.session
        if action == "refresh":
            login, self.login = self.login, False
            resume, self.resume = self.resume, False
            if s and s.active:
                raise RuntimeError("Bitte zuerst das Sitzungsprofil zurücknehmen.")
            selected = args.get("gpu", self.gpu)
            if s and selected != self.gpu and s.journal.path.exists():
                raise RuntimeError("Bitte zuerst die offene Sitzung wiederherstellen.")
            if s:
                s.close()
                self.session = None
            self.gpu = selected
            self.proposal = {}
            self.devices = []
            try:
                hw = self.factory(self.gpu, self.mock)
            except RuntimeError:
                if self.mock is None and self.factory is connect:
                    try:
                        self.devices = platform_driver().list_devices()
                    except (RuntimeError, OSError):
                        pass
                raise
            try:
                self.session = s = Session(hw, folder, self.emit, self.cancel, self.mock is not None)
            except Exception:
                hw.close()
                raise
            s.signout = self.signout
            self.devices = getattr(hw, "devices", ())
            if not self.devices and self.mock is None and self.factory is connect:
                self.devices = platform_driver().list_devices()
            if not self.devices:
                self.devices = [(s.device.uid, s.device.name)]
            s.describe()
            s.poll()
            if not login:
                self.check_ai(folder)
            if resume and s.journal.ended():
                try:
                    s.recover()
                    s.restored = False
                    s.describe()
                    self.emit("log", message="Windows wurde bei aktivem Profil beendet. Ausgangswerte wiederhergestellt.")
                except Exception as exc:
                    self.report("error", "recovery", exc)
                    return
            if s.journal.path.exists():
                self.report("error", "recovery", "Offene Sicherung nach Abbruch. Wiederherstellen oder auf Werk zurücksetzen.")
            elif login and not self.closing:
                self.emit("busy", active=True, action="login")
                try:
                    if self.gpu != s.device.uid:
                        raise RuntimeError("Anmeldeprofil gehört zu einer anderen GPU.")
                    self.command("login", {}, folder)
                except Exception as exc:
                    self.report("error", "login", exc)
                self.check_ai(folder)
            return
        if action == "startup_off":
            self.manager.disable()
            self.armed = False
            self.emit("library", **self.library_state())
            self.report("result", action, "Anmeldung deaktiviert.")
            return
        if not s:
            raise RuntimeError("Keine GPU-Verbindung. Bitte aktualisieren.")
        s.restored = False
        values = args.get("values")
        if action == "history":
            named, versions = {}, {}
            for name in self.library.names():
                try:
                    s.keepalive()
                    named[name] = self.library.load(name)
                    versions[name] = self.library.versions(name)
                except (ValueError, OSError):
                    continue
            data = s.archive.summary(s.device, s.keepalive)
            data.update(profiles=named, versions=versions, samples=list(s.history), diagnostics=s.diagnostics())
            s.keepalive()
            self.emit("result", action=action, history=data, message="Verlauf geladen.", values={},
                      applied=s.active, restored=False, pending=not s.active and s.journal.path.exists())
            return
        if action == "measurements":
            try:
                if str(args["path"]).lower().endswith(".html"):
                    from profiles.report import export_html
                    export_html(s.archive, args["path"], s.device, s.mock, s.keepalive, args.get("language", "de"))
                else:
                    s.archive.export(args["path"], s.device, s.mock, s.keepalive)
            finally:
                s.keepalive()
            message = "Messreihen lokal gespeichert."
        elif action == "fallback":
            values = s.archive.summary(s.device, s.keepalive)["fallback"]
            if not values:
                raise RuntimeError("Kein passendes geprüftes Profil vorhanden.")
            message = "Profil geladen. Werte vor dem Anwenden prüfen."
        elif action in ("save", "load", "delete"):
            if action == "save":
                self.library.save(args["name"], values)
                message = "Profil lokal gespeichert."
            elif action == "load":
                values = self.library.load(args["name"], args.get("revision"))
                message = "Profil geladen. Werte vor dem Anwenden prüfen."
            else:
                self.library.delete(args["name"])
                message = "Profil gelöscht."
            self.emit("library", **self.library_state())
        elif action == "ai_install":
            message = self.install_ai(folder)
        elif action == "startup_on":
            if not s.active or not s.expected:
                raise RuntimeError("Bitte zuerst ein geprüftes Profil übernehmen.")
            self.idle(force=True)
            self.manager.enable(s.device, s.expected, s.vulkan, active=True,
                                goal=s.options.goal, safety=s.options.safety, duration_pct=s.options.duration_pct,
                                validation=s.options.validation())
            self.armed = True
            self.emit("library", **self.library_state())
            message = "Anmeldung aktiviert."
        elif action == "export":
            save_profile(args["path"], s.device, values)
            message = "Profil lokal gespeichert."
        elif action == "import":
            values = load_profile(args["path"], s.device)
            message = "Profil geladen. Werte vor dem Anwenden prüfen."
        elif action == "diagnose":
            s.diagnose(args["path"])
            message = "Diagnose lokal gespeichert."
        elif action in ("search", "check", "apply", "adopt", "login", "single"):
            options = Options(**{k: args[k] for k in ("goal", "safety", "voltage", "memory", "power", "clock", "bounds", "duration_pct", "depth", "max_watts", "min_rate_pct", "sequence") if k in args})
            if action == "login":
                if s.active or s.journal.path.exists():
                    raise RuntimeError("Bitte zuerst die offene Sitzung wiederherstellen.")
                values = self.manager.begin(s.device)
                self.armed = True
            if s.active:
                raise RuntimeError("Bitte zuerst das Sitzungsprofil zurücknehmen.")
            try:
                if action == "login":
                    options = Options(goal=self.manager.goal, safety=self.manager.safety, duration_pct=self.manager.duration_pct, **self.manager.validation)
                values = s.execute(action, values, options, self.manager.verify,
                                   single=(args.get("stage"), args.get("seconds")))
                if action == "login":
                    self.manager.verified(s.device, s.vulkan)
                self.proposal = {}
                s.describe()
            except Exception as exc:
                if s.unstable:
                    self.proposal = safer(s.device, s.unstable)
                    self.emit("library", **self.library_state())
                try:
                    if s.active:
                        s.rollback()
                finally:
                    if action == "login" and not self.signout.is_set():  # The end of the worker decides otherwise.
                        # Nothing was written: the failed precondition says nothing about the profile. Try again next time.
                        clean = isinstance(exc, Cancelled) or (not s.written and not isinstance(exc, Unstable))
                        if clean and not self.disconnected and not s.journal.path.exists():
                            self.finish_login()
                        else:
                            self.pause_login()
                raise
            message = ("Profil bis zum Beenden aktiv. Überwachung läuft." if s.active else
                       "Prüfung beendet. Ausgangswerte wiederhergestellt.")
            if action == "search" and options.depth == "quick":
                message = s.analysis["reason"]
            if action == "single":
                message = "Einzeltest abgeschlossen. Einstellungen unverändert."
            if s.mock:
                message = "Simulation · " + message
        elif action == "reset":
            try:
                s.reset()
            finally:
                self.pause_login()
            self.proposal = {}
            s.describe()
            message = "Werkseinstellungen vom Treiber bestätigt."
        elif action == "restore":
            try:
                if not (s.rollback() or s.recover()):
                    raise RuntimeError("Keine aktive Sitzung.")
            except Exception:
                self.pause_login()
                raise
            self.finish_login()
            s.describe()
            message = "Ausgangswerte wiederhergestellt."
        else:
            raise ValueError("Unbekannter Auftrag.")
        if s.active and action in ("save", "load", "fallback", "delete", "import", "export"):
            s.keepalive()
        self.report("result", action, message, values)

    def finish_login(self):
        if self.armed:
            self.manager.finish()
            self.armed = False

    def pause_login(self):
        self.armed = False
        if self.manager.status(self.session.device)["enabled"]:
            self.manager.fail(self.session.device)
        self.emit("library", **self.library_state())

    def idle(self, force=False):
        s = self.session
        if self.signout.is_set():
            if time.monotonic() < self.signout_until:
                return
            self.signout.clear()
        if s and s.active:
            try:
                s.monitor(force)
            except Exception as exc:
                if self.signout.is_set():
                    return
                self.monitor_fault(s, exc)
                raise
        elif s:
            s.poll()

    def monitor_fault(self, s, exc):
        self.proposal = safer(s.device, s.expected)
        try:
            s.rollback()
        finally:
            try:
                self.pause_login()
            finally:
                s.record_outcome("monitor", "error", exc)
        s.describe()

    def worker(self):
        temp = None
        error = ""
        try:
            temp = TemporaryDirectory(prefix="sweetspot-mock-") if self.mock is not None else None
            folder = temp.name if temp else state_dir()
            self.folder = folder
            self.manager = Manager(folder, simulated=self.mock is not None)
            last = None
            while True:
                try:
                    job = self.commands.get(timeout=1)
                except Empty:
                    try:
                        self.idle()
                        last = None
                    except Exception as exc:
                        if str(exc) != last:
                            self.report("error", "monitor", exc)
                            last = str(exc)
                    continue
                if job is None:
                    break
                action, args = job
                try:
                    if not self.closing:
                        if self.session and self.session.active and action not in ("reset", "restore", "startup_off", "startup_on"):
                            self.idle()
                        self.command(action, args, folder)
                except Exception as exc:
                    if self.session and self.session.active and self.session.monitor_error and not self.signout.is_set():
                        try:
                            self.monitor_fault(self.session, exc)
                        except Exception as failure:
                            exc = failure
                    self.report("error", action, exc)
                    if self.closing and not self.signout.is_set() and self.session and self.session.journal.path.exists():
                        error = str(exc)
                finally:
                    with self.lock:
                        self.busy = False
                        self.emit("busy", active=False, applied=bool(self.session and self.session.active),
                                  pending=bool(self.session and not self.session.active and self.session.journal.path.exists()))
        except Exception as exc:
            error = str(exc)
            self.report("error", "worker", exc)
        finally:
            try:
                if self.session:
                    self.session.close()
                    signout = self.signout.is_set()
                    if self.disconnected and self.armed and not signout:
                        self.pause_login()
                    elif not self.session.journal.path.exists() or (signout and self.session.journal.ended()):
                        self.finish_login()
            except Exception as exc:
                error = str(exc)
                self.report("error", "close", exc)
            finally:
                try:
                    if temp:
                        temp.cleanup()
                finally:
                    self.emit("closed", error=error)
