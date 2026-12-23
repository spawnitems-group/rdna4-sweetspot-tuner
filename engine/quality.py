"""Check telemetry on the same sampling window as the workload."""
import math
from statistics import median


def valid_number(x):
    return type(x) in (float, int) and math.isfinite(x)


class Window:
    fields = ("power_w", "hotspot_c", "fan_rpm", "gpu_mhz", "effective_mhz")

    def __init__(self):
        self.samples = []
        self.delayed = False
        self.gap = False
        self.last = None
        self.background = False

    def add(self, sample, now):
        if self.last is not None and now - self.last > 2.5:
            # The reading itself is fresh. Only the monitoring was interrupted.
            self.gap = True
        self.last = now
        self.background |= bool(sample.get("background_load"))
        age = sample.get("sample_age_s", 0)
        if not valid_number(age) or age < 0 or age > 2.5 or sample.get("invalid_sensor"):
            self.delayed = True
        self.samples.append({k: sample[k] for k in self.fields if valid_number(sample.get(k))
                             and (sample[k] > 0 or k == "fan_rpm" and sample[k] == 0)})

    def finish(self, result, stage):
        rows = self.samples
        n = len(rows)
        if n >= 3:
            # Driver startup and transfer time can precede the actual workload.
            rows = rows[n // 5:]
        for field in self.fields:
            data = [s.get(field) for s in rows]
            present = [v for v in data if v is not None]
            result.pop(field, None)
            if present and len(present) >= .8 * len(data):
                result[field] = median(present)
        flat = False
        if self.background or self.delayed or self.gap:
            result.update(invalid_sensor=self.delayed or self.gap, background_load=self.background, sensor_samples=n)
        if stage == "alu":
            # A flat *vector* is suspicious. A single flat/quantized sensor is normal.
            flat = len(rows) >= 8 and len(rows[0]) >= 3 and all(row == rows[0] for row in rows)
            result.update(sensor_samples=n, invalid_sensor=bool(flat or self.delayed or self.gap or n < 3),
                          background_load=self.background)
        if self.gap and not self.delayed and not flat:
            result["sample_gap"] = True
        return result
