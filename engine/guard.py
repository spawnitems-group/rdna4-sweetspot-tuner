"""Keep the hardware owner alive long enough to restore when its client disappears."""
from multiprocessing import get_context
from queue import Queue
import signal
import sys
import threading

from .controller import Controller


def _outlast_window():
    """Windows ends processes from high to low level. The default is 0x280, 0x100 is the last one for applications."""
    if sys.platform == "win32":
        import ctypes
        ctypes.WinDLL("kernel32.dll", winmode=0x800).SetProcessShutdownParameters(0x100, 0)


def _serve(pipe, gpu, mock, login, resume=False):
    # Ctrl+C first closes the CLI. This process must finish restore even on console cancellation.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _outlast_window()
    controller = Controller(gpu, mock, login=login, resume=resume)

    def receive():
        disconnected = True
        try:
            while True:
                action, args = pipe.recv()
                if action == "_close":
                    disconnected = False
                    return
                if action == "_stop":
                    controller.stop()
                elif action == "_sign_out":
                    controller.sign_out(**args)
                elif not controller.submit(action, **args):
                    controller.report("error", action, "Hardware ist beschäftigt.")
        except (EOFError, OSError):
            pass
        finally:
            controller.close(disconnected=disconnected)

    listener = threading.Thread(target=receive, name="SweetSpot client", daemon=True)
    listener.start()
    try:
        while True:
            event = controller.events.get()
            pipe.send(event)
            if event["kind"] == "closed":
                break
    except (EOFError, OSError):
        pass
    finally:
        controller.close(disconnected=True)
        controller.thread.join()
        pipe.close()


class Guardian:
    """Private inherited pipe. No listening port, named server or external clients."""
    def __init__(self, gpu=None, mock=None, *, login=False, resume=False):
        self.mock, self.login = mock, login
        context = get_context("spawn")
        self.pipe, remote = context.Pipe()
        self.process = context.Process(target=_serve, args=(remote, gpu, mock, login, resume), name="SweetSpot HAL")
        self.process.start()
        remote.close()
        self.events = Queue()
        self.lock = threading.Lock()
        self.busy, self.closing = True, False
        self.thread = threading.Thread(target=self._receive, name="SweetSpot events")
        self.thread.start()

    def _receive(self):
        try:
            while True:
                event = self.pipe.recv()
                if event["kind"] == "busy":
                    with self.lock:
                        self.busy = event["active"]
                self.events.put(event)
                if event["kind"] == "closed":
                    break
        except (EOFError, OSError):
            message = "Verbindung zur GPU-Überwachung verloren. Treiberwerte und Sicherung prüfen."
            self.events.put(dict(kind="error", action="monitor", message=message))
            self.events.put(dict(kind="closed", error=message))
        finally:
            self.pipe.close()
            self.process.join()

    def _send(self, action, args):
        try:
            self.pipe.send((action, args))
            return True
        except (EOFError, OSError):
            return False

    def submit(self, action, **args):
        with self.lock:
            if self.busy or self.closing:
                return False
            self.busy = self._send(action, args)
            return self.busy

    def stop(self):
        self._send("_stop", {})

    def sign_out(self, leaving=True):
        self._send("_sign_out", {"leaving": leaving})

    def close(self):
        if not self.closing:
            self.closing = True
            self._send("_close", {})
