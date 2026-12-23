"""Approximate time left from remaining workload budgets, updated during long stages."""
from time import monotonic

from .search import FOCUS, HARDEN

STEPS = {"Vorprüfung": 1, "Referenz": 2, "Spannung": 3, "Speicher": 4, "Effizienz": 5}


class Progress:
    def __init__(self, action, options, device):
        self.started = self.last = self.start_step = monotonic()
        self.step = self.fraction = 0
        self.stage = self.message = ""
        keys = options.selected(device) if action == "search" else ()
        self.budgets = [6, 154, 30 * (action == "search") + (330 + sum(d for _, d in FOCUS)) * ("uv" in keys),
                        115 * ("vram" in keys), 40 * len(options.grid) * ("power" in keys) + 60 * ("clock" in keys),
                        56 + sum(options.duration(d) for _, d in HARDEN)]
        if action == "search":
            self.budgets[4] += (240 if options.depth == "extended" else 140) if len(keys) > 1 else 40
        self.budgets[5] += (68 if options.depth == "extended" else 34) * (action == "search")
        self.budgets[5] += sum(seconds for _, seconds in options.sequence or ())
        if action == "search" and ({"uv", "vram"} <= set(keys) or options.goal == "performance" and {"power", "clock"} & set(keys)):
            self.budgets[5] += options.duration(75)
        if action == "search" and options.depth == "quick":
            self.budgets = [34, 0, 0, 0, 0, 0]
        if action in ("adopt", "login"):
            self.budgets = [6, 0, 0, 0, 0, 69 if action == "adopt" else 85]

    def extend(self, ai, options, voltage, start=0):
        """The AI pack is located after the plan was made."""
        self.budgets[1] += ai["reference"] + start
        self.budgets[2] += ai["voltage"] if voltage else 0
        self.budgets[5] += options.duration(ai["final"]) + start

    def update(self, stage, fraction, message):
        self.stage, self.message = stage, message
        self.fraction = max(self.fraction, fraction)
        step = STEPS.get(stage, 6)
        if self.step != step or (step == 6 and stage == "Validierung" and fraction == .65):
            self.start_step, self.step = monotonic(), step
        return self.event()

    def event(self):
        self.last = monotonic()
        budget = self.budgets[self.step - 1]
        spent = min(self.last - self.start_step, budget)
        remaining = max(0, sum(self.budgets[self.step - 1:]) - spent)
        if self.stage == "Wiederherstellung":
            remaining = 3
        if self.fraction == 1:
            remaining = 0
        self.fraction = max(self.fraction, min(.96, 1 - remaining / sum(self.budgets)))
        return dict(stage=self.stage, fraction=self.fraction, message=self.message, step=self.step,
                    eta=0 if self.fraction == 1 else max(3, round(remaining)))
