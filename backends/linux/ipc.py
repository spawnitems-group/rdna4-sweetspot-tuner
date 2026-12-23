"""Fixed-size, deadline-bounded local RPC. No executable names, shell commands or paths on the wire."""
import json
import select
import socket
import struct
import time

SOCKET = "/run/sweetspot-amdgpu.sock"
VERSION = 2
MAX_MESSAGE = 16384
WATCHDOG = 20


def peer(sock):
    size = struct.calcsize("3i")
    return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))


def _unique(items):
    result = {}
    for key, val in items:
        if key in result:
            raise ValueError("Doppelter Schlüssel im Dienstprotokoll.")
        result[key] = val
    return result


def send(sock, data):
    raw = json.dumps(data, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_MESSAGE:
        raise ValueError("Nachricht an den Dienst zu groß.")
    sock.settimeout(4)
    sock.sendall(len(raw).to_bytes(4, "big") + raw)


def receive(sock, timeout):
    deadline = time.monotonic() + timeout

    def exact(size):
        data = bytearray()
        while len(data) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock.settimeout(remaining)
            part = sock.recv(size - len(data))
            if not part:
                raise EOFError
            data.extend(part)
        return data

    size = int.from_bytes(exact(4), "big")
    if not 0 < size <= MAX_MESSAGE:
        raise ValueError("Ungültige Nachrichtenlänge.")
    data = json.loads(exact(size).decode("utf-8"), object_pairs_hook=_unique)
    if type(data) is not dict:
        raise ValueError("Ungültige Dienstnachricht.")
    return data


class Client:
    """Lazy authorization. Never replay a mutation on a lost connection."""
    def __init__(self, uid):
        self.uid = uid
        self.sock = None
        self.idle = False
        self.epoch = 0

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None
        self.idle = False

    def _exchange(self, op, data, timeout):
        send(self.sock, {"op": op, "data": data})
        reply = receive(self.sock, timeout)
        if set(reply) == {"error"}:
            self.close()
            raise RuntimeError(str(reply["error"]))
        if set(reply) == {"error", "released"}:
            self.idle = reply["released"] is True
            raise RuntimeError(str(reply["error"]))
        if op == "snapshot" and set(reply) == {"verified"}:
            self.idle = True
            return reply["verified"]
        if set(reply) != {"ok"}:
            raise ValueError("Ungültige Dienstantwort.")
        self.idle = op in ("reset", "restore")
        return reply["ok"]

    def call(self, op, data=None):
        try:
            if self.sock and select.select([self.sock], [], [], 0)[0]:
                # All requests are synchronous. Readability here indicates an expired
                # connection or a worker failure, before we have sent the next request.
                was_idle = self.idle
                self.close()
                if not was_idle:
                    raise EOFError
            if self.sock is None:
                if op == "apply":
                    raise RuntimeError("Verbindung zur Sicherung verloren. Keine Änderung wiederholt.")
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(4)
                self.sock.connect(SOCKET)
                if peer(self.sock)[1] != 0:
                    raise PermissionError("Unsicherer Dienst.")
                try:
                    uid = self._exchange("open", {"gpu": self.uid, "version": VERSION}, 95)
                    if uid != self.uid:
                        raise ValueError("GPU-Zuordnung fehlgeschlagen.")
                    self.epoch += 1
                except RuntimeError:
                    self.close()
                    raise
            return self._exchange(op, data, 95 if self.idle else 12)
        except (OSError, EOFError, ValueError, RecursionError) as exc:
            self.close()
            raise RuntimeError("Verbindung zu sweetspot-amdgpu.socket fehlgeschlagen. Dienst, Polkit und Protokollversion prüfen.") from exc
