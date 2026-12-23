"""Single-peer, socket-activated amdgpu worker. Install only at the fixed root-owned location."""
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

if __name__ == "__main__":
    if not sys.flags.isolated or not sys.flags.no_site or os.geteuid() != 0:
        raise SystemExit("Use the systemd socket.")
    sys.path.insert(0, "/usr/local/lib/sweetspot-amdgpu")

from backends.linux import Direct, ipc
from profiles import Journal, atomic, identity, read

RUN = Path("/run/sweetspot-amdgpu")
ACTION = "org.spawnitems.sweetspot.tune"


def _start(pid):
    # /proc/PID/stat field 22. comm (field 2) can contain spaces and closing parentheses.
    return int(Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])


def authorize(sock):
    pid, uid, _ = ipc.peer(sock)
    if pid <= 0 or uid < 0:
        raise RuntimeError("Lokaler Auftraggeber unbekannt.")
    try:
        start = _start(pid)
        result = subprocess.run(
            ["/usr/bin/pkcheck", "--action-id", ACTION, "--process", f"{pid},{start},{uid}", "--allow-user-interaction"],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=85)
        if _start(pid) != start:
            raise RuntimeError("Auftraggeber hat sich während der Autorisierung geändert.")
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Polkit-Prüfung fehlgeschlagen. pkcheck und Sitzungsagent prüfen.") from exc
    if result.returncode:
        reason = {1: "Zugriff verweigert", 2: "Sitzungsagent fehlt", 3: "Vorgang abgebrochen"}
        raise RuntimeError("Polkit · " + reason.get(result.returncode, "Autorisierung fehlgeschlagen"))


class Guard:
    """Hold a per-GPU lock and keep a trusted copy of the pre-write state."""
    def __init__(self, hw):
        self.hw = hw
        self.device = hw.describe()
        self.journal = Journal(RUN, self.device)
        self.confirmed = self.journal.path.with_suffix(".confirmed")
        self.before = None
        self.dirty = False
        self.failed = False

    def recover(self):
        if not self.journal.path.exists():
            return
        saved = read(self.journal.path)
        if saved.get("gpu") != identity(self.device):
            raise RuntimeError("Dienstsicherung gehört nicht zu diesem Gerät.")
        if saved.get("phase") != "active":
            self.failed = True
            return
        # A second crash must not turn into an endless recovery loop.
        self.before = self.journal.mark_restoring(self.device)
        self.dirty = True
        self.rollback()

    def rollback(self):
        self.failed = True
        self.hw.restore(self.before)
        if self.hw.snapshot() != self.before:
            raise RuntimeError("Dienst konnte den Ausgangszustand nicht bestätigen.")
        atomic(self.confirmed, self.before)
        self.journal.clear()
        self.dirty = self.failed = False
        self.before = None

    def release(self):
        if self.dirty:
            raise RuntimeError("Die GPU-Sperre kann während einer Änderung nicht freigegeben werden.")
        self.journal.close()

    def call(self, op, data):
        if op == "reset" and data is None:
            self.hw.reset()
            self.journal.clear()
            self.confirmed.unlink(missing_ok=True)
            self.before = None
            self.failed = self.dirty = False
            return {"defaults": self.hw._factory, "auto_curve": self.hw._auto_curve}
        if self.failed:
            raise RuntimeError("Wiederherstellung im Dienst fehlgeschlagen. Werksreset erforderlich.")
        if op == "health" and type(data) in (float, int) and math.isfinite(data):
            return self.hw.check_health(data)
        if op == "snapshot" and data is None:
            snapshot = self.hw.snapshot()
            if not self.dirty:
                self.before = snapshot
            return snapshot
        if op == "apply" and type(data) is dict:
            if self.before is None:
                raise RuntimeError("Keine Sicherung im Dienst.")
            self.hw.describe().validate(data)
            if not self.dirty:
                self.hw.check_health(time.time() - 3)
                if self.hw.snapshot() != self.before:
                    raise RuntimeError("Ausgangszustand seit Sicherung verändert.")
                self.journal.begin(self.device, self.before)
                self.dirty = True
            return self.hw.apply(data)
        if op == "restore" and type(data) is dict:
            if self.dirty:
                if self.before != data:
                    raise RuntimeError("Dienstsicherung stimmt nicht überein.")
                self.rollback()
            else:
                # A disconnected client may have left its own marker after our rollback.
                # Never write an arbitrary caller-supplied snapshot as root.
                if self.confirmed.exists():
                    saved = read(self.confirmed)
                    if data == saved and "auto_curve" in saved:
                        self.hw._auto_curve = saved["auto_curve"]
                if self.hw.snapshot() != data:
                    raise RuntimeError("Keine passende Dienstsicherung für diese GPU.")
            return {"defaults": self.hw._factory, "auto_curve": self.hw._auto_curve}
        raise RuntimeError("Unzulässiger Dienstauftrag.")

    def close(self):
        try:
            if self.dirty and not self.failed:
                try:
                    self.rollback()
                except Exception:
                    self.hw.reset()
                    self.journal.clear()
                    self.confirmed.unlink(missing_ok=True)
                    print("Automatische Wiederherstellung fehlgeschlagen. Werksreset bestätigt.", file=sys.stderr)
        finally:
            self.journal.close()
            self.hw.close()


def serve(sock):
    opening = ipc.receive(sock, 5)
    request = opening.get("data")
    if (set(opening) != {"op", "data"} or opening.get("op") != "open" or type(request) is not dict
            or set(request) != {"gpu", "version"} or type(request["version"]) is not int
            or request["version"] != ipc.VERSION or type(request["gpu"]) is not str):
        raise RuntimeError("Inkompatibles Dienstprotokoll.")
    authorize(sock)
    hw = Direct(request["gpu"])
    if hw.card.uid != request["gpu"]:
        raise RuntimeError("Keine eindeutige GPU-ID.")
    guard = None
    verify_restore = False
    try:
        guard = Guard(hw)
        guard.recover()
        ipc.send(sock, {"ok": hw.card.uid})
        while True:
            # No GPU lock and no remaining authorization while the UI is idle.
            message = ipc.receive(sock, ipc.WATCHDOG if guard else 900)
            if set(message) != {"op", "data"}:
                raise RuntimeError("Unzulässige Dienstnachricht.")
            op = message["op"]
            if verify_restore and op == "snapshot" and message["data"] is None:
                # The engine verifies the completed rollback independently. This read-only
                # operation never starts a new transaction or authorizes another write.
                verify_restore = False
                ipc.send(sock, {"verified": hw.snapshot()})
                continue
            verify_restore = False
            if guard is None:
                authorize(sock)
                guard = Guard(hw)
                guard.recover()
            try:
                result = guard.call(op, message["data"])
            except (RuntimeError, ValueError, TypeError) as exc:
                if not guard.dirty and op in ("health", "reset", "snapshot", "restore"):
                    guard.release()
                    guard = None
                reply = {"error": str(exc), "released": guard is None}
            else:
                if op in ("reset", "restore"):
                    verify_restore = op == "restore"
                    guard.release()
                    guard = None
                reply = {"ok": result}
            ipc.send(sock, reply)
    finally:
        if guard:
            guard.close()
        else:
            hw.close()


def _terminate(*_):
    raise SystemExit()


def main():
    signal.signal(signal.SIGTERM, _terminate)
    with socket.fromfd(0, socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        try:
            serve(sock)
        except (EOFError, ConnectionError):
            return
        except (RuntimeError, ValueError) as exc:
            ipc.send(sock, {"error": str(exc)})


if __name__ == "__main__":
    main()
