"""Model of an RX 9070 XT, fitted to 6,950 samples of five real runs (two thermal nodes, error 1.2 K).

It drives the real Session.test, so the search, the repeats, the pauses and the heat limits are the shipped code.
"""
from contextlib import contextmanager
from dataclasses import replace
import random
from unittest.mock import patch

from backends.mock import Backend
from capabilities import Limit
from engine import session
from engine.search import Critical, Overheat

# Share of the power limit and hotspot rise above the edge temperature in K per watt.
LOADS = dict(alu=(1, .1073), gfx=(.99, .080), selfcheck=(.72, .083), vram=(.74, .080), screen=(.80, .080), aicycle=(.72, .076),
             ai=(.70, .083), aimodel=(.35, .080), mat=(.95, .076), matjump=(.65, .074), gemm=(.9, .076), gemmfull=(.55, .055),
             suite=(.85, .086), varload=(.8, .08), gfxburst=(.8, .08), idlejump=(.4, .08), boost=(.7, .08))


class Clock:
    now = 0.

    @classmethod
    def monotonic(cls):
        return cls.now

    time = monotonic


@contextmanager
def clock():
    Clock.now = 1000.
    with patch.object(session, "time", Clock):
        yield


class Stop:
    def __init__(self, card):
        self.wait = lambda seconds: card.step(0, .1, seconds)


class Card(session.Session):
    def __init__(self, start, room, seed, loads):
        self.random = random.Random(seed)
        device = Backend(4).describe()
        controls = dict(uv=Limit(-200, 0, 1, start["uv"], 0, "offset"), power=Limit(-30, 10, 1, start["power"], 0, "offset"),
                        clock=Limit(-500, 1000, 5, start["clock"], 0, "offset"), vram=Limit(2518, 3000, 2, start["vram"], 2518))
        self.device = replace(device, controls=controls)
        self.values, self.loads, self.room = dict(start), {**LOADS, **loads}, room
        self.die = self.sink = self.hotspot = room + 6.
        self.fan = self.peak = 0.
        self.critical, self.previous, self.mock, self.hot_since = 0, "", False, None
        self.stop, self.runs = Stop(self), []
        self.edge = -self.random.uniform(68, 80)

    def emit(self, *_, **__):
        pass

    def step(self, watts, rise, seconds):
        watts = max(watts, 25)
        while seconds > 0:
            dt = min(seconds, .25)
            seconds -= dt
            Clock.now += dt
            flow = (self.die - self.sink) * 50
            self.die += dt * (watts - flow) / 90
            self.sink += dt * (flow - (self.sink - self.room) * (1.43 + .0069 * self.fan)) / 744
            self.hotspot = self.die + watts * rise
            self.fan = min(3750, max(0, self.fan + dt * (2.95 * (self.hotspot - 68) - .0088 * self.fan)))
            self.peak = max(self.peak, self.hotspot)

    def watch(self, force=False):
        hot, limit = round(self.hotspot), self.device.policy.hotspot_stop
        if hot >= limit:
            raise Critical("Hotspot hat die Abschaltgrenze erreicht.")
        if hot < limit - 6:
            self.hot_since = None
        elif self.hot_since is None:
            self.hot_since = Clock.now
        elif Clock.now - self.hot_since >= 3:
            raise Overheat("Hotspot seit mindestens 3 Sekunden nahe der Abschaltgrenze.")
        return dict(hotspot_c=hot)

    def apply(self, values):
        self.values = {**self.values, **values}
        self.step(0, .1, 1)

    def attempt(self, name, seconds, again=False):
        share, rise = self.loads[name]
        first = self.previous != "alu"
        self.previous = name
        watts = 317 * (1 + self.values["power"] / 100) * share
        # PyTorch fills the memory for 24 s without load. The fan slows down meanwhile.
        self.step(0, .1, 24 if name == "aimodel" else 1.5)
        run = [name, self.values["power"], True]
        self.runs.append(run)
        for _ in range(int(seconds * 2)):
            self.step(watts, rise, .5)
            self.watch()
        run[2] = False
        uv = self.values["uv"]
        rate = 161.9 * (watts / 317) ** .245 * (1 - .0006 * uv) * (.99 if first else 1) * self.random.gauss(1, .001)
        errors = 8 * (name not in ("alu", "vram") and uv < self.edge)
        return dict(errors=errors, gops=rate, power_w=round(watts), hotspot_c=round(self.hotspot), fan_rpm=round(self.fan),
                    gpu_mhz=round(rate * 18.7), vram_gbps=640 + .15 * (self.values["vram"] - 2518))
