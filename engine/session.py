"""One reversible tuning transaction per GPU. UI and CLI share this state machine."""
from collections import deque
from dataclasses import asdict
from copy import deepcopy
import threading
import time

import ai_pack
from backends import Hardware, SensorDelay
from profiles import Journal, atomic, identity, export_path
from profiles.history import History, SENSOR_LIMIT
from . import VERSION, aitest, evidence, precheck, probe
from .options import DEFAULTS, SINGLE_STAGES
from .progress import Progress
from .search import AI, FOCUS, MODEL, Critical, Overheat, Search, Unstable


class Cancelled(RuntimeError):
    """User-initiated stop, distinct from a simultaneous driver fault."""


def error_code(detail):
    """Keep useful categories in the local history without storing paths or raw system errors."""
    if not detail:
        return ""
    if isinstance(detail, Cancelled):
        return "cancel"
    if isinstance(detail, Unstable):
        return detail.cause
    if isinstance(detail, probe.NoEvidence):
        return "verifier"
    text = str(detail).casefold()
    for code, hints in (("restore", ("wiederherstell", "werksreset")),
                        ("ecc", ("fehlerzähler", "ecc")),
                        ("reset", ("reset", "hang", "hänger", "tdr", "treiberwerte", "geräteverlust")),
                        ("sensor", ("sensor", "fehlt oder")),
                        ("temperature", ("hotspot", "temperatur")),
                        ("load", ("ausgelastet", "programme", "zu wenig", "speicherbudget", "hintergrundlast")),
                        ("memory", ("vram", "bandbreite"))):
        if any(hint in text for hint in hints):
            return code
    return "other"


class Session:
    def __init__(self, hardware: Hardware, directory, emit, stop, simulated=False):
        self.hw, self.emit, self.stop = hardware, emit, stop
        self.mock = simulated
        self.device = hardware.describe()
        self.journal = Journal(directory, self.device)
        self.active = self.restored = False
        self.signout = threading.Event()
        self.snapshot = None
        self.history = deque(maxlen=240)
        self.records = deque(maxlen=512)
        self.archive = History(self.journal.path)
        self.series = deque(maxlen=SENSOR_LIMIT)
        self.samples_seen = 0
        self.analysis, self.last_values, self.measurement = {}, {}, {}
        self.started = self.monitor_error = None
        self.late = 0
        self.since = 0
        self.ecc = {}
        self.expected = {}
        self.memory_seen = False
        self.next_check = 0
        self.next_read = 0
        self.next_scan = 0
        self.background = None
        self.written = False
        self.vulkan = self.ai = self.model = None
        self.hot_since = None
        self.critical = 0
        self.previous = ""
        self.last_run = self.journal.path.with_suffix(".report")
        self.action = self.receipt = self.plan = None
        self.unstable = {}
        self.options = DEFAULTS
        self.comparison = {}

    def describe(self):
        new = self.hw.describe()
        if identity(new) != identity(self.device):
            raise RuntimeError("Geräteidentität hat sich geändert.")
        self.device = new
        self.emit("device", device=new, mock=self.mock,
                  tuned=[k for k, v in new.controls.items() if v.default is not None and v.default != v.current],
                  unknown_defaults=[k for k, v in new.controls.items() if v.default is None],
                  setup=bool(getattr(self.hw, "needs_setup", False)))
        return new

    def progress(self, stage, fraction, message):
        if self.plan and self.plan.fraction < 1:
            self.emit("progress", **self.plan.update(stage, fraction, message))
        else:
            self.emit("progress", stage=stage, fraction=fraction, message=message, step=6, eta=3)
        self.emit("log", message=f"{stage} · {message}")

    def poll(self):
        sample = self.hw.sample()
        stamped = {"time": time.time(), **sample}
        self.history.append(stamped)
        if self.action:
            self.samples_seen += 1
            self.series.append(stamped)
        self.emit("sample", data=sample)
        return sample

    def watch(self, force=False):
        if not self.active and self.stop.is_set():
            raise Cancelled("Prüfung abgebrochen.")
        if self.plan and self.plan.fraction < 1 and time.monotonic() - self.plan.last >= 1:
            self.emit("progress", **self.plan.event())
        sample = self.poll()
        family = self.device.policy
        hot = sample.get("hotspot_c")
        mem = sample.get("memory_c")
        age = sample.get("sample_age_s", 0)
        if (type(age) not in (int, float) or not 0 <= age <= 2.5 or sample.get("invalid_sensor")):
            raise RuntimeError("Sensordaten sind veraltet. Prüfung abgebrochen.")
        if not probe.positive(hot):
            raise RuntimeError("Hotspot-Sensor nicht verfügbar.")
        if hot >= family.hotspot_stop:
            raise Critical("Hotspot hat die Abschaltgrenze erreicht.")
        if hot >= family.hotspot_stop - 6:
            if self.hot_since is None:
                self.hot_since = time.monotonic()
            elif time.monotonic() - self.hot_since >= 3:
                raise Overheat("Hotspot seit mindestens 3 Sekunden nahe der Abschaltgrenze.")
        else:
            self.hot_since = None
        self.memory_seen |= mem is not None
        if self.memory_seen and not probe.positive(mem):
            raise RuntimeError("Speichertemperatursensor nicht verfügbar.")
        if self.memory_seen and mem >= family.memory_stop:
            raise RuntimeError("Speichertemperatur hat die Abschaltgrenze erreicht.")
        for field in ("ecc_corrected", "ecc_uncorrected"):
            if field in sample or field in self.ecc:
                count = sample.get(field)
                if type(count) is not int or count < 0 or count != self.ecc.setdefault(field, count):
                    raise RuntimeError("VRAM-Fehlerzähler verändert oder nicht mehr verfügbar.")
        if force or time.monotonic() >= self.next_check:
            now = time.time()
            if now < self.since:
                raise RuntimeError("Systemzeit während der Prüfung geändert.")
            self.hw.check_health(self.since)
            # Overlap windows to catch delayed log entries and keep long-running sessions bounded.
            self.since = max(self.since, now - 30)
            self.next_check = time.monotonic() + 2
        if self.expected and (force or time.monotonic() >= self.next_read):
            live = self.hw.describe()
            if (identity(live) != identity(self.device) or live.timing != self.device.timing
                    or any(key not in live.controls or live.controls[key].current != value
                           for key, value in self.expected.items() if key != "fan")
                    or ("fan" in self.expected and [list(point) for point in live.fan] != self.expected["fan"])
                    or ("fan" not in self.expected and live.fan != self.device.fan)):
                raise RuntimeError("Treiberwerte haben sich während des Tests geändert.")
            self.next_read = time.monotonic() + 8
        if sample.get("background_load") and self.action and not self.active:
            raise RuntimeError("Hintergrundlast während der Prüfung verändert.")
        return sample

    def monitor(self, force=False):
        """Watch an active profile. Two late readings in a row are tolerated, a third one is a fault."""
        try:
            self.watch(force or self.late > 0)
        except SensorDelay:
            self.late += 1
            if self.late > 2:
                raise
            self.emit("log", message="Sensorabfrage verzögert. Die Überwachung versucht es erneut.")
        else:
            self.late = 0

    def keepalive(self):
        # Large history reads/exports must not suppress live fault detection.
        if self.active and time.monotonic() >= self.next_check:
            try:
                self.monitor()
            except Exception as exc:
                self.monitor_error = exc
                raise

    def test(self, name, seconds):
        """Repeat a stage that was not monitored or became too hot. A calculation error always counts."""
        hot = False
        for attempt in range(3):
            if attempt:
                self.emit("log", message=f"{name} wurde zu heiß. Die Karte kühlt ab, dann wird der Test wiederholt." if hot
                          else f"Messlücke bei {name}. Test wird wiederholt.")
            try:
                if hot:
                    self.cool()
                    if name == "alu":
                        data = self.ventilate(seconds)
                        if data["errors"]:
                            return data
                elif name == "alu" != self.previous and not self.mock:
                    # Every series of benchmark runs starts with a similar heatsink temperature.
                    self.cool(15)
                hot = False
                data = self.attempt(name, seconds, attempt > 0)
            except SensorDelay:
                continue
            except Critical:
                # The load was stopped at once. This load is not repeated at the same settings.
                self.critical += 1
                if self.critical > 2:
                    raise RuntimeError("Hotspot hat die Abschaltgrenze erreicht.") from None
                self.cool()
                raise Overheat("Hotspot hat die Abschaltgrenze erreicht.") from None
            except Overheat:
                hot = True
                continue
            if data["errors"] or not data.get("sample_gap"):
                return data
        if hot:
            self.cool()
            raise Overheat("Hotspot bleibt zu heiß. Lüfterkurve und Kühlung prüfen.")
        if name == "aimodel":
            # Filling the memory can hold up the driver for seconds. An optional test must not end the search.
            raise aitest.Unavailable("PyTorch lieferte kein Ergebnis.")
        raise RuntimeError("Sensorabfrage dreimal verzögert. Prüfung abgebrochen.")

    def cool(self, patience=45):
        """The load has been stopped. The absolute limit still applies while waiting.

        The hotspot falls within two seconds, the heatsink needs much longer. Wait for both.
        """
        limit = self.device.policy.hotspot_stop
        target = limit - (30 if self.mock else 45)
        self.hot_since = None
        started = time.monotonic()
        while True:
            waited = time.monotonic() - started
            try:
                hot = self.watch()["hotspot_c"]
            except Critical:
                if waited >= 5:
                    raise  # Without load this is a fault, not a matter of cooling.
                hot = limit
            if hot <= target or waited >= (patience if hot <= limit - 30 else 90):
                return
            self.stop.wait(.5)

    def ventilate(self, seconds):
        """The benchmark is the hottest load and the fan follows with a delay. Graphics work speeds it up first.

        The benchmark run after it is discarded, because the first one after another load is slower.
        """
        self.emit("log", message="Die Lüfter laufen mit Grafiklast hoch, danach wird erneut gemessen.")
        data = self.attempt("gfx", 30, True)
        if data["errors"]:
            return data
        self.cool(15)
        return self.attempt("alu", seconds, True)

    def attempt(self, name, seconds, again=False):
        if not self.mock and time.monotonic() >= self.next_scan:
            names = precheck.check(self.emit)
            self.next_scan = time.monotonic() + 15
            if self.background is not None and names != self.background:
                raise RuntimeError("Hintergrundlast während der Prüfung verändert.")
        sample = self.watch(again)
        self.previous = name
        try:
            data = self.load(name, seconds, sample)
        except Exception as exc:
            # The history has to name the test that ended the search.
            self.records.append({"interrupted": name, "time": time.time(), "requested_s": seconds,
                                 "error_code": error_code(exc), **getattr(exc, "facts", {})})
            raise
        if not self.mock and name not in ("ai", "aimodel"):
            if data["info"].get("device_id") != self.vulkan.get("device_id") or data["info"].get("driver") != self.vulkan.get("driver"):
                raise RuntimeError("Vulkan-Gerät oder Treiberversion während der Prüfung gewechselt.")
        self.watch(True)
        record = {k: data[k] for k in ("errors", "vram_gbps", "gops", "power_w", "hotspot_c", "fan_rpm", "gpu_mhz", "effective_mhz", "checks", "parts",
                                         "invalid_sensor", "sample_gap", "background_load", "sensor_samples", "seconds", "vram_gb", "pcie_errors", "mat", "gemm", "rt") if k in data}
        self.records.append({"stage": name, "time": time.time(), "requested_s": seconds, **record})
        parts = [name]
        if name == "vram" and probe.positive(data.get("vram_gbps")):
            parts.append(f"{data['vram_gbps']:.1f} GB/s".replace(".", ","))
        elif name == "alu" and probe.positive(data.get("gops")):
            parts.append(f"{data['gops']:.0f} GIter/s")
        if probe.positive(data.get("power_w")):
            parts.append(f"{data['power_w']:.0f} W")
        parts.append(f"{data['errors']} Fehler")
        self.emit("log", message=" · ".join(parts), measurement=True)
        if data.get("sample_gap"):
            data.pop("invalid_sensor", None)
        if data.get("invalid_sensor") and not data["errors"]:
            raise RuntimeError("Sensordaten sind veraltet. Prüfung abgebrochen.")
        if data.get("background_load"):
            raise RuntimeError("Hintergrundlast während der Prüfung verändert.")
        return data

    def load(self, name, seconds, sample):
        if self.mock:
            return self.hw.probe(name, seconds, self.watch)
        if name == "ai":
            return aitest.run(self.ai, self.device.bus, seconds, self.watch)
        if name == "aimodel":
            try:
                return aitest.run_model(self.model, self.device.bus, self.device.name, seconds, self.watch)
            finally:
                self.release(sample)
        # A language model keeps most of the memory occupied while it calculates.
        full = name in ("vram", "suite", "selfcheck") or name == "aicycle" and seconds >= 45
        fill = probe.allocation(self.vulkan, sample) if full else None
        return probe.run(self.device.bus, name, seconds, self.watch, fill)

    def release(self, before):
        """The driver hands back 11 GB with a delay. The next memory test needs the space."""
        end = time.monotonic() + 15
        while time.monotonic() < end and not self.stop.is_set():
            try:
                if self.hw.sample().get("vram_used_mb", 0) <= before.get("vram_used_mb", 0) + 512:
                    return
            except Exception:
                return  # The regular monitoring reports a failed sensor.
            self.stop.wait(.5)

    def apply(self, values):
        self.device.validate(values)
        self.settle()
        if values == self.expected:
            return
        self.hw.apply(values)
        self.expected = {k: v.current for k, v in self.device.controls.items()}
        self.expected.update(deepcopy(values))
        self.records.append({"time": time.time(), "settings": deepcopy(values)})
        self.next_read = time.monotonic() + 8
        self.settle()

    def calm(self, quiet=20, patience=180):
        """After sign-in the desktop still starts programs. Wait until they and the GPU have been quiet for a while."""
        self.progress("Vorprüfung", .01, "Warte, bis Windows und die übrigen Programme gestartet sind")
        end = time.monotonic() + patience
        since = time.monotonic()
        while time.monotonic() < end:
            self.stop.wait(1)
            sample = self.watch()
            if time.monotonic() >= self.next_scan:
                names = precheck.check(self.emit)
                self.next_scan = time.monotonic() + 5
                if names != self.background:
                    self.background, since = names, time.monotonic()
            if sample.get("busy_pct", 0) >= 35:
                since = time.monotonic()
            if time.monotonic() - since >= quiet:
                break
        self.next_scan = time.monotonic() + 15

    def settle(self):
        """No load is running here, so one late reading can simply be requested again."""
        try:
            self.watch()
        except SensorDelay:
            self.watch(True)

    def rollback(self, *, recovery=False):
        self.active = False
        self.monitor_error = None
        self.late = 0
        if self.snapshot is None:
            return False
        self.expected.clear()
        if not recovery and self.signout.is_set():
            # Windows no longer starts the driver client. A failed restore would end in a factory reset.
            self.journal.mark_ended(self.device)
            self.snapshot = None
            return False
        if not recovery:
            try:
                self.journal.mark_restoring(self.device)
            except (OSError, ValueError, RuntimeError) as exc:
                # The in-memory backup remains usable even on a full disk.
                try:
                    self.emit("log", message=f"Sicherungsdatei nicht aktualisierbar ({exc})")
                except Exception:
                    pass  # The client may have gone away during recovery.
        try:
            self.progress("Wiederherstellung", .98, "Gesicherte Werte zurückschreiben und prüfen")
        except Exception:
            pass  # A failed notification must not prevent restoring the card.
        try:
            self.hw.restore(self.snapshot)
            if self.hw.snapshot() != self.snapshot:
                raise RuntimeError("Abweichende Rücklesewerte")
        except Exception as exc:
            self.snapshot = None
            if recovery:
                raise RuntimeError(f"Sicherung nicht wiederherstellbar ({exc}). Bitte Werkseinstellungen prüfen.") from exc
            try:
                self.hw.reset()
            except Exception as reset:
                raise RuntimeError(f"Wiederherstellung fehlgeschlagen ({exc}). Werksreset fehlgeschlagen ({reset}). Treiber prüfen!") from exc
            self.snapshot = None
            self.journal.clear()
            raise RuntimeError(f"Ausgangswerte nicht wiederherstellbar ({exc}). Werksreset bestätigt.") from exc
        self.restored = True
        self.snapshot = None
        self.journal.clear()
        return True

    def reset(self):
        self.receipt = None
        try:
            self.hw.reset()
        except Exception:
            if self.active:
                self.rollback()
            raise
        self.expected.clear()
        self.active = False
        self.snapshot = None
        self.journal.clear()

    def recover(self):
        if self.journal.path.exists() and not self.signout.is_set():
            self.snapshot = self.journal.mark_restoring(self.device)
            return self.rollback(recovery=True)
        return False

    def driver(self):
        return tuple(self.vulkan.get(k) for k in ("vendor", "device_id", "driver", "pci_bus"))

    def focus(self):
        """Matrix stages this driver supports. aicycle has its own fallback."""
        if self.mock:
            return FOCUS
        needs = {"mat": "fp16", "matjump": "fp16", "gemm": "gemm", "gemmfull": "gemm"}
        return tuple(row for row in FOCUS if row[0] not in needs or self.vulkan.get(needs[row[0]]) is True)

    def prepare_ai(self, action, options):
        """None: not applicable. False: this GPU has a pack, but it is not installed or damaged."""
        self.ai = self.model = None
        if self.mock or action not in ("search", "check", "apply", "login") or options.depth == "quick":
            return
        if ai_pack.arch_for_gpu(self.device.name) is None:
            return
        self.ai = aitest.locate(self.journal.path.parent, self.device.name) or False
        if self.ai:
            if action != "login":
                self.plan.extend(AI, options, "uv" in self.device.controls and action == "search")
            self.emit("log", message="KI-Testpaket geprüft. Der KI-Test läuft mit.")
            self.model = aitest.locate_model(self.journal.path.parent) if action != "login" else None
            if self.model:
                self.plan.extend(MODEL, options, False, 40)
                self.emit("log", message="PyTorch gefunden. Der KI-Test läuft zusätzlich mit gefülltem Grafikspeicher.")
        else:
            self.emit("log", message="KI-Testpaket fehlt. Der KI-Test entfällt.")

    def execute(self, action, values=None, options=DEFAULTS, verify_login=None, *, single=None):
        if self.active or self.journal.path.exists():
            raise RuntimeError("Bitte zuerst die offene Sitzung wiederherstellen.")
        if action not in ("search", "check", "apply", "adopt", "login", "single"):
            raise ValueError("Unbekannter Auftrag.")
        if options.depth == "quick" and action != "search":
            raise ValueError("Die Vorprüfung kann kein Profil aktivieren.")
        self.restored = self.written = False
        self.unstable = {}
        receipt, self.receipt = self.receipt, None
        device = self.describe()
        if action == "adopt":
            if not receipt or receipt["device"] != device or receipt["until"] < time.monotonic():
                raise RuntimeError("Kein aktuelles Prüfergebnis. Bitte die Suche erneut starten.")
            values, options = receipt["values"], receipt["options"]
        if action == "single":
            if (not single or single[0] not in SINGLE_STAGES or type(single[1]) is not int or not 5 <= single[1] <= 600):
                raise ValueError("Für einen Einzeltest bitte 5 bis 600 Sekunden wählen.")
        elif action != "search":
            device.validate(values)
        self.plan = Progress(action, options, device)
        if action == "single":
            self.plan.budgets = [6, 0, 0, 0, 0, single[1] + 2]
        self.options, self.comparison = options, {}
        self.analysis, self.last_values, self.measurement = {}, {}, {}
        self.action = action
        self.series.clear()
        self.samples_seen = 0
        self.started = time.time()
        self.records.clear()
        self.critical, self.previous = 0, ""
        self.records.append({"action": action, "options": asdict(options), "time": time.time()})
        self.progress("Vorprüfung", .01, "Programme, Temperatur und freien Grafikspeicher prüfen")
        if not self.mock:
            self.background = precheck.check(self.emit)
            self.next_scan = time.monotonic() + 15
        self.hot_since = None
        self.memory_seen = False
        self.expected.clear()
        self.since = time.time() - 60
        self.ecc.clear()
        self.next_read = 0
        initial = self.watch(True)
        if action == "login" and not self.mock:
            self.calm()
            device = self.describe()  # The driver may have restored its own settings in the meantime.
            initial = self.watch(True)
        for _ in range(2):
            if initial.get("busy_pct", 0) < 35:
                break
            if not self.mock:
                self.stop.wait(.5)
            initial = self.watch()
        if initial.get("busy_pct", 0) >= 35:
            raise RuntimeError("GPU bereits ausgelastet. Bitte andere GPU-Anwendungen schließen.")
        if self.mock:
            self.vulkan = {"driver": 1, "vendor": 0x1002, "device_id": 123, "pci_bus": device.bus}
        else:
            self.vulkan = probe.run(device.bus, "info", 0, self.watch)["info"]
            size = probe.allocation(self.vulkan, initial)
            self.records.append({"time": time.time(), "vulkan": self.vulkan, "memory_target_gib": size})
            self.emit("log", message=f"VRAM-Test bis zu {size:g} GiB im verfügbaren Speicherbudget.")
        self.archive.bind(device, self.driver())
        self.prepare_ai(action, options)
        if action == "single":
            name, seconds = single
            self.last_values = {k: v.current for k, v in device.controls.items()}
            self.expected = self.last_values.copy()
            try:
                self.progress("Validierung", .1, f"{name} · {seconds} s")
                data = self.test(name, seconds)
                self.measurement = dict(self.records[-1])
                if data["errors"]:
                    raise Unstable(f"{name} meldet {data['errors']} Rechenfehler.")
                self.progress("Abgeschlossen", 1, "Prüfstufen abgeschlossen")
                return {}
            finally:
                self.expected.clear()
        if action == "search" and options.depth == "quick":
            self.expected = {k: v.current for k, v in device.controls.items()}
            try:
                self.progress("Vorprüfung", .25, "Ausgangswerte prüfen")
                for stage, seconds in (("screen", 10), ("alu", 8), ("vram", 10)):
                    data = self.test(stage, seconds)
                    if data.get("errors") or (stage == "alu" and not probe.positive(data.get("gops"))) or (
                            stage == "vram" and not probe.positive(data.get("vram_gbps"))):
                        raise Unstable("Vorprüfung fehlgeschlagen.", "memory" if stage == "vram" else "compute")
                self.analysis = dict(verdict="preview", reason="Vorprüfung abgeschlossen. Einstellungen unverändert.",
                                     stability=dict(level="review", checks=3, tests=["screen", "alu", "vram"]))
                self.progress("Abgeschlossen", 1, self.analysis["reason"])
                return {}
            finally:
                self.expected.clear()
        if values and action != "search":
            complete = {**{k: v.current for k, v in device.controls.items()}, **values}
            if complete in self.archive.blocked:
                raise Unstable("Diese Kombination war bereits instabil. Bitte andere Werte wählen.", "known")
        short = action == "adopt"
        if action == "login":
            if not verify_login:
                raise RuntimeError("Anmeldung nicht freigegeben.")
            changed = verify_login(device, self.vulkan)
            short = not (changed or options.max_watts or options.min_rate_pct or options.sequence)
            if not short:
                self.plan = Progress("apply", options, device)
                self.progress("Vorprüfung", .01, "Treiber geändert. Vollständige Prüfung erforderlich." if changed else
                              "Gespeichertes Ergebnis unter Last nachprüfen")
        snapshot = self.hw.snapshot()
        if not snapshot or self.hw.describe() != device:
            raise RuntimeError("Die Einstellungen haben sich vor dem Test verändert. Bitte neu verbinden.")
        if action == "adopt" and (receipt["snapshot"] != snapshot or receipt["driver"] != self.driver()):
            raise RuntimeError("Treiber oder Ausgangswerte geändert. Bitte die Suche erneut starten.")
        self.written = True
        self.journal.begin(device, snapshot)
        self.snapshot = snapshot
        try:
            search = Search(device, self.apply, self.test, self.progress, options,
                            rejected=self.archive.blocked, reject=self.archive.reject,
                            ai=None if self.ai is None else bool(self.ai), focus=self.focus(),
                            model=bool(self.model))
            self.analysis = search.analysis
            if short:
                self.progress("Validierung", .1, "Gespeichertes Ergebnis unter Last nachprüfen")
                profile = deepcopy(values)
                self.apply(profile)
                if action == "login":
                    search.clean("selfcheck", 35)
                else:
                    self.comparison = deepcopy(receipt["comparison"])
                    self.analysis = deepcopy(receipt["analysis"])
                search.clean("screen", 20)
                bandwidth = search.clean("vram", 15)["vram_gbps"]
                search.clean("idlejump", 15)
                if action == "adopt":
                    if bandwidth < self.analysis["verified_bandwidth"] * .99:
                        raise Unstable("VRAM-Bandbreite unter Referenz. Profil verworfen.", "memory")
                    # Repeat the decision with a fresh ALU pair under the same settings.
                    search.analysis = self.analysis
                    measured = search.measure("adopt")
                    if evidence.stretched(self.comparison["after"], measured):
                        raise Unstable("Hinweis auf Clock-Stretching. Takt und Spannung prüfen.", "stretch")
                    self.analysis["pairs"]["after"].append(measured)
                    evidence.repeat_quality(self.analysis["pairs"], self.analysis, options)
                    decision, reason = evidence.verdict({**self.comparison, "after": measured}, options, self.analysis, False)
                    if decision != "improve":
                        raise RuntimeError(reason)
                    self.analysis["stability"] = evidence.stability(self.comparison, self.analysis, profile, decision)
            else:
                profile = search.run(None if action == "search" else values)
                if action != "search" and evidence.unsteady(search.analysis):
                    raise RuntimeError("Die Messungen schwanken zu stark. Bitte Hintergrundlast reduzieren und erneut prüfen.")
                if action != "search" and (options.max_watts is not None or options.min_rate_pct is not None):
                    measured = search.comparison["after"]
                    if (options.max_watts is not None and (not probe.positive(measured.get("power_w"))
                            or measured["power_w"] > evidence.watt_limit(options, search.analysis))):
                        raise RuntimeError("Das Verbrauchsziel ist nicht bestätigt. Bisherige Einstellungen beibehalten.")
                    if options.min_rate_pct is not None and measured["gops"] < search.comparison["before"]["gops"] * options.floor:
                        raise RuntimeError("Leistungsverlust für das gewählte Ziel zu hoch.")
                self.comparison = search.comparison
                self.records.append({"comparison": self.comparison})
            self.watch(True)
            if self.stop.is_set():
                raise Cancelled("Prüfung abgebrochen.")
            self.active = action in ("apply", "adopt", "login")
        except Unstable as exc:
            self.analysis.update(verdict="rejected", stability={"level": "rejected", "tests": self.analysis.get("tests", []),
                                                               "checks": self.analysis.get("checks", 0)})
            self.unstable = deepcopy(self.expected)
            if exc.cause not in ("known", "performance") and not self.signout.is_set() and self.unstable and self.unstable != search.reference:
                self.archive.reject(self.unstable, exc.cause)
            raise
        finally:
            if not self.active:
                self.rollback()
        self.last_values = deepcopy(profile)
        if (action == "search" and self.analysis.get("verdict") == "improve"
                and self.analysis.get("stability", {}).get("level") == "reliable"):
            self.receipt = dict(analysis=deepcopy(self.analysis), device=device, snapshot=snapshot, values=deepcopy(profile), options=options,
                                driver=self.driver(), comparison=deepcopy(self.comparison), until=time.monotonic() + 1800)
        self.progress("Abgeschlossen", 1, "Prüfstufen abgeschlossen")
        return profile

    def record_outcome(self, action, result, detail=None):
        """One bounded, local report per GPU. No exception strings, path names or user names."""
        if action not in ("search", "apply", "check", "adopt", "login", "single", "restore", "reset", "monitor", "close"):
            return
        if not self.action and action not in ("restore", "reset"):
            return
        event = {"time": time.time(), "action": action, "outcome": result,
                 "active": self.active, "restored": self.restored, "pending": self.journal.path.exists()}
        if detail:
            event["error_type"] = type(detail).__name__
            self.receipt = None
            self.analysis.update(verdict="rejected", reason="", stability={"level": "rejected",
                                 "tests": self.analysis.get("tests", []), "checks": self.analysis.get("checks", 0)})
        self.records.append(event)
        try:
            atomic(self.last_run, {"schema": "sweetspot/run/1", "seed": probe.SEED, "events": list(self.records)})
            if action in ("search", "check", "apply", "adopt", "login", "single", "monitor"):
                verified = (result == "result" and action in ("apply", "check", "adopt", "search")
                            and (action != "search" or self.analysis.get("verdict") == "improve"))
                error = type(detail).__name__ if detail else ""
                if isinstance(detail, Unstable):
                    error = detail.cause
                if detail and action == "monitor":
                    self.archive.reject(self.last_values, "monitor")
                run = dict(time=self.started or time.time(), end=time.time(), action=action, outcome=result,
                           version=VERSION, driver=str((self.vulkan or {}).get("driver", "")), seed=probe.SEED,
                           simulation=self.mock, timing=self.device.timing,
                           samples_seen=self.samples_seen, samples_truncated=self.samples_seen > len(self.series),
                           error=error, error_code=error_code(detail), values=self.last_values or self.unstable, options=asdict(self.options),
                           comparison=self.comparison, analysis=self.analysis, measurement=self.measurement,
                           samples=list(self.series), events=list(self.records), restored=self.restored)
                self.archive.append(self.device, run, verified)
        except (OSError, ValueError) as exc:
            self.emit("log", message=f"Lokaler Prüfbericht konnte nicht gespeichert werden ({type(exc).__name__}).")
        if not self.active:
            self.action = None

    def diagnostics(self):
        names = ("power_w", "hotspot_c", "memory_c", "temp_c", "fan_rpm", "gpu_mhz", "effective_mhz",
                 "vram_mhz", "busy_pct", "ecc_corrected", "ecc_uncorrected", "pcie_errors", "voltage_mv")
        latest = self.history[-1] if self.history else {}
        available = [key for key in names if latest.get(key) is not None]
        warnings = list(self.device.notes)
        if "effective_mhz" not in available or "gpu_mhz" not in available:
            warnings.append("Clock-Stretching ist mit diesen Sensoren nicht prüfbar.")
        if "ecc_corrected" not in available or "ecc_uncorrected" not in available:
            warnings.append("Speicherfehlerzähler sind unvollständig.")
        if "fan_rpm" not in available:
            warnings.append("Lüfterdrehzahl nicht verfügbar.")
        if "power_w" not in available:
            warnings.append("Keine Wattmessung verfügbar. Power-Limit bleibt unverändert.")
        return dict(model=self.device.name, driver=str((self.vulkan or {}).get("driver", "—")), available=available,
                    missing=[key for key in names if key not in available], controls={k: asdict(v) for k, v in self.device.controls.items()},
                    warnings=warnings, simulation=self.mock, version=VERSION)

    def diagnose(self, path):
        self.keepalive()
        try:
            self._diagnose(path)
        finally:
            self.keepalive()

    def _diagnose(self, path):
        latest = list(self.records)
        if not latest and self.last_run.is_file():
            from profiles import read
            try:
                previous = read(self.last_run, maximum=512 * 1024)
                if previous.get("schema") == "sweetspot/run/1":
                    latest = previous["events"]
            except (OSError, ValueError, KeyError):
                self.emit("log", message="Voriger Prüfbericht nicht lesbar.")
        atomic(export_path(path), {"schema": "sweetspot/diagnostics/1", "simulation": self.mock,
                      "device": asdict(self.device), "active": self.active,
                      "pending": self.journal.path.exists(), "seed": probe.SEED,
                      "samples": list(self.history), "tests": latest})

    def close(self):
        try:
            if self.active:
                try:
                    self.rollback()
                except Exception as exc:
                    self.record_outcome("close", "error", exc)
                    raise
                self.record_outcome("close", "ok")
        finally:
            try:
                self.hw.close()
            finally:
                self.journal.close()
