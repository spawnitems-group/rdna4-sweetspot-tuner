"""Three synthetic responses to identical controls, with no benchmark or sensor noise.

The models share only board descriptors, units and the Response interface.
All coefficients are designed for software tests, not fitted to real GPU data.
"""
from dataclasses import dataclass, replace
from math import exp, sqrt, tanh

from .scenarios import Scenario, generate
from .sim_fleet import Case, LoadModel, Response


@dataclass(frozen=True, slots=True)
class Electrothermal:
    """A: switching energy scales with voltage squared. Power and heat limit boost."""
    card: Scenario

    def advance(self, heat, stage, seconds):
        equilibrium = .77 if stage in ("vram", "idlejump") else 1.
        # First-order thermal response, different heatsinks on different boards.
        tau = 32 + self.card.watts / 9
        return equilibrium + (heat - equilibrium) * exp(-seconds / tau)

    def response(self, values, stage, seconds, heat):
        c = self.card
        drop = -values.get("uv", 0)
        delta = values.get("clock", c.clock) - c.clock
        cap = values.get("power", 0)
        mem = values.get("vram", c.memory) / c.memory
        graphic = stage in ("gfx", "gfxburst", "boost", "suite", "screen")
        activity = .78 if stage == "vram" else 1.02 if graphic else .98
        voltage = 1 + (.22 * delta - drop) / (1040 + 20 * (4 - c.device.generation))
        requested = 1 + .72 * delta / c.boost + .000145 * drop + .0013 * max(0, cap)
        dynamic = .74 * voltage * voltage * requested * activity
        leakage = .105 + .016 * heat
        demand = dynamic + leakage + .135 * mem * mem
        # The firmware boost table can saturate before the last driver step.
        rail = 1 + .01 * min(cap, 6 + c.device.bus % 9)
        watts = c.watts * min(rail, demand)
        # Near the limit approximate the required frequency correction by
        # a cube root (higher voltage is needed at higher frequencies).
        throttle = min(1., (rail / demand) ** (1 / 3))
        clock = c.boost * requested * throttle * (1 - .0025 * heat)
        stretched = c.kind == "stretch" and drop + .12 * delta > c.stretch_mv
        effective = clock * (.90 if stretched else .989)
        ram_pct = 100 * (mem - 1)
        strap = c.cliff_pct - (.25 if c.device.timing == "Fast" else 0)
        cliff = ram_pct > strap and (c.kind != "soak" or (heat > .68 and seconds >= 45))
        bandwidth = c.bandwidth * (.14 + .86 * mem) * (.865 if cliff else 1)
        gops = effective * (2.92 if graphic else 3.22) * (1 + .042 * (mem - 1))
        hot = 37 + 14 * heat + 24 * watts / c.watts
        core_cost = drop + .24 * delta + .46 * max(0, cap) + 4.5 * heat + (2 if graphic else 0)
        core_cost += max(0, ram_pct) * (2.15 if c.kind == "coupled" else .62)
        stable = core_cost <= c.chip_mv and ram_pct + .4 * heat <= c.ram_pct
        return Response(gops, bandwidth, watts, clock, effective, hot, 49 + 14 * heat + .94 * ram_pct,
                        round(830 + 35 * (hot - 53)), stable)


@dataclass(frozen=True, slots=True)
class Coupled:
    """B: interacting core and memory limits, clock bins, non-linear power response."""
    card: Scenario

    def advance(self, heat, stage, seconds):
        target = .88 if stage in ("idlejump", "varload") else 1.
        return heat + (target - heat) * seconds / (seconds + 21 + self.card.device.bus % 32)

    def response(self, values, stage, seconds, heat):
        c = self.card
        uv = -values.get("uv", 0)
        headroom = values.get("power", 0)
        offset = values.get("clock", c.clock) - c.clock
        ram = (values.get("vram", c.memory) - c.memory) * 100 / c.memory
        # A change in the timing table can reduce throughput while all bits still verify.
        barrier = c.cliff_pct + (.2 if c.device.timing == "Standard" else -.2)
        if c.kind == "soak" and (heat < .85 or seconds < 45):
            barrier += 20
        throughput = 1 + .009 * ram - .00012 * ram * ram
        if ram > barrier:
            throughput -= .137
        bandwidth = c.bandwidth * throughput
        gfx = stage in ("screen", "gfx", "gfxburst", "suite")
        load_ratio = .93 if stage == "vram" else 1.025 if gfx else 1.
        bios = 4 + c.watts % 10
        boost = tanh(min(headroom, bios) / 18) * c.sensitivity * 22
        voltage_gain = .021 * tanh(uv / 90)
        contention = .00019 * max(0., ram) ** 1.5
        bin_mhz = 6 + c.device.generation
        requested = c.boost * (1 + boost + voltage_gain - contention - .002 * heat) + .64 * offset
        clock = bin_mhz * round(requested / bin_mhz)
        stretch = c.kind == "stretch" and uv > c.stretch_mv
        effective = clock * (.895 if stretch else .984)
        # Graphics trades more core execution time for memory traffic than ALU.
        share = .29 if gfx else .045
        rate = 3.15 * c.boost / ((1 - share) * c.boost / effective + share / throughput)
        saving = .172 * tanh(uv / 130)
        power_ratio = load_ratio + .0059 * min(headroom, bios) + .00047 * offset + .0017 * ram - saving
        watts = c.watts * min(1 + .01 * headroom, power_ratio + .004 * heat)
        hot = 32 + 11 * heat + 32 * sqrt(watts / c.watts)
        # Stability region is a tilted ellipse. Two safe one-axis tests do not
        # imply that their combination lies within the same region.
        core = max(0., uv + .175 * offset + .38 * max(0, headroom) + (3 if gfx else 0) + 2 * heat) / c.chip_mv
        memory = max(0., ram) / c.ram_pct
        cross = 1.05 if c.kind == "coupled" else .32
        stable = core * core + memory * memory + cross * core * memory <= 1
        return Response(rate, bandwidth, watts, clock, effective, hot, 46 + 18 * heat + .77 * ram,
                        round(805 + 31 * max(0., hot - 52)), stable)


@dataclass(frozen=True, slots=True)
class Transient:
    """C: bursts, delayed boost droop and faults after prolonged heat exposure."""
    card: Scenario

    def advance(self, heat, stage, seconds):
        # Alternating workloads partially cool the board. A sustained load
        # consumes a finite thermal reserve instead of using an RC curve.
        duty = .60 if stage == "idlejump" else .83 if stage == "varload" else 1.
        span = 95 + self.card.chip_mv // 3
        if duty < heat:
            return max(duty, heat - seconds / (span * 1.8))
        return min(duty, heat + seconds / span)

    def response(self, values, stage, seconds, heat):
        c = self.card
        uv = -values.get("uv", 0)
        limit = values.get("power", 0)
        ceiling = values.get("clock", c.clock) - c.clock
        ram = 100 * (values.get("vram", c.memory) - c.memory) / c.memory
        burst = stage in ("idlejump", "boost", "varload", "suite")
        graphics = stage in ("gfx", "gfxburst", "screen", "suite")
        duty = .84 if stage == "idlejump" else .91 if stage == "varload" else 1.
        exposure = min(1., seconds / 95) * heat
        long_load = exposure > .45
        cap = min(limit, 5 + c.boost % 11)
        # A short burst borrows headroom from a longer power averaging window.
        peak = c.boost * (1 + .00019 * uv + cap * c.sensitivity) + .67 * ceiling
        sag = .004 * heat + .006 * exposure + (.002 if graphics else 0)
        clock = peak * (1 - sag)
        missed_cycles = .1 if c.kind == "stretch" and uv > c.stretch_mv else .012
        effective = clock * (1 - missed_cycles)
        threshold = c.cliff_pct - (.3 if c.device.timing == "Fast" else 0)
        retry = ram > threshold and (c.kind != "soak" or long_load)
        bandwidth = c.bandwidth * (1 + .0084 * ram) / (1.17 if retry else 1)
        throughput = effective * (2.88 if graphics else 3.09) * (1 + (.002 if graphics else .0003) * ram)
        requested = 1 + .0066 * cap + .00052 * ceiling + .0019 * ram - .00116 * uv + .006 * heat
        watts = c.watts * duty * min(requested, 1 + .01 * limit)
        hot = 39 + 20 * heat + 17 * watts / c.watts
        # Late marginal faults emerge on a long workload or an idle-to-boost
        # transition, while a brief cold screen can remain numerically clean.
        aged = exposure * (9 if c.kind in ("soak", "coupled") else 4)
        spike = (3 if burst else 0) + (2 if graphics else 0)
        need = uv + .19 * ceiling + max(0, cap) * .5 + .93 * max(ram, 0) + aged + spike
        stable = need <= c.chip_mv and ram + .85 * exposure <= c.ram_pct
        return Response(throughput, bandwidth, watts, clock, effective, hot, 50 + 16 * heat + ram,
                        round(900 + 28 * (hot - 55)), stable)


def model_for(case: Case) -> LoadModel:
    """Only reuse the 4.2 descriptor generator. None of its load equations run."""
    template = generate(case.index, case.seed)
    device = replace(template.device, uid=f"mock-{case.stream(0):x}")
    card = replace(template, device=device)
    cls = {"electrothermal": Electrothermal, "coupled": Coupled, "transient": Transient}[case.model]
    return cls(card)
