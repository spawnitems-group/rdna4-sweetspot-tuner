"""Offline transactional tests. This module never loads an OS hardware driver."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backends.mock import Backend
from capabilities import Limit, identify
from engine.controller import Controller
from engine.guard import Guardian
from engine.probe import verify, allocation
from engine.search import HARDEN
from engine.session import Session
from profiles import Journal, atomic, load_profile, read, save_profile


class SessionCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.hw = Backend()
        self.hw.apply({"uv": -18, "power": -5})
        self.before = self.hw.snapshot()
        self.cancel = threading.Event()
        self.session = Session(self.hw, self.root, lambda *a, **k: None, self.cancel, True)
        self.addCleanup(self.session.close)

    def verify_restore(self):
        self.assertEqual(self.hw.snapshot(), self.before)
        self.assertFalse(self.session.journal.path.exists())
        self.assertFalse(self.session.active)

    def test_driver_resolution_reaches_exact_edge_and_restores(self):
        result = self.session.execute("search")
        self.assertEqual(result["uv"], -77 + 16)
        self.assertEqual(result["power"], -7)
        self.assertLessEqual(result["vram"], self.before["values"]["vram"] + 148 - 2 * 26)
        records = [r["stage"] for r in self.session.records if "stage" in r]
        self.assertEqual([name for name, _ in HARDEN], records[-len(HARDEN)-3:-3])
        self.verify_restore()

    def test_coarse_voltage_grid(self):
        self.hw.device.controls["uv"] = Limit(-150, 0, 5, 0, 0, "offset")
        self.hw.values["uv"] = 0
        self.assertEqual(self.session.execute("search")["uv"], -55)

    def test_no_fake_voltage_when_unsupported(self):
        del self.hw.device.controls["uv"]
        with patch.object(self.hw, "apply", wraps=self.hw.apply) as writes:
            self.assertNotIn("uv", self.session.execute("search"))
            self.assertTrue(all("uv" not in call.args[0] for call in writes.call_args_list))

    def test_exclusive_owner(self):
        with self.assertRaises(RuntimeError):
            Journal(self.root, self.hw.describe())

    def test_abort_paths(self):
        for fault in ("hot", "reset", "hang", "errors", "write", "ecc"):
            with self.subTest(fault=fault):
                self.hw.fault = fault
                with self.assertRaises(RuntimeError):
                    self.session.execute("search")
                self.verify_restore()

    def test_thermal_reset_and_sensor_loss_after_write(self):
        for fault in ("hot", "reset", "memory_c", "hotspot_c", "ecc_corrected"):
            with self.subTest(fault=fault):
                sample = self.hw.sample

                def broken(fault=fault, sample=sample):
                    data = sample()
                    if self.hw.values["uv"] != -18:
                        if fault in data:
                            del data[fault]
                        else:
                            self.hw.fault = fault
                    return data

                with patch.object(self.hw, "sample", broken), self.assertRaises(RuntimeError):
                    self.session.execute("search")
                self.hw.fault = None
                self.verify_restore()

    def test_abort_in_workload_and_active_close(self):
        with patch.object(self.hw, "probe", side_effect=lambda *a: self.cancel.set()), self.assertRaises(RuntimeError):
            self.session.execute("search")
        self.verify_restore()
        self.cancel.clear()
        self.session.execute("apply", {"uv": -30})
        self.assertTrue(self.session.active)
        self.assertEqual(self.hw.values["uv"], -30)
        with self.assertRaises(RuntimeError):
            self.session.execute("search")
        self.session.close()
        self.verify_restore()

    def test_driver_drift_after_apply(self):
        self.session.execute("apply", {"uv": -40})
        self.hw.values["uv"] = 0
        with self.assertRaisesRegex(RuntimeError, "Treiberwerte"):
            self.session.watch(True)

    def test_unstable_fixed_profile_no_persistence(self):
        with self.assertRaises(RuntimeError):
            self.session.execute("apply", {"uv": -140})
        self.verify_restore()

    def test_regression_rejected_even_without_ecc(self):
        with self.assertRaisesRegex(RuntimeError, "Bandbreite"):
            self.session.execute("apply", {"vram": self.hw.factory["vram"] + 160})
        self.verify_restore()

    def test_no_automatic_writes_on_restart(self):
        self.session.journal.begin(self.session.device, self.before)
        self.hw.apply({"uv": -65})
        with patch.object(self.hw, "restore", wraps=self.hw.restore) as restore:
            self.session.describe()
            self.session.poll()
            with self.assertRaises(RuntimeError):
                self.session.execute("search")
            restore.assert_not_called()
            self.assertTrue(self.session.recover())
            restore.assert_called_once()
        self.verify_restore()

    def test_journal_replay_lockout_and_foreign_device(self):
        self.session.journal.begin(self.session.device, self.before)
        path = self.session.journal.path
        doc = read(path)
        with patch.object(self.hw, "restore") as restore, patch.object(self.hw, "reset") as reset:
            for changed in ({"phase": "restoring"}, {"gpu": {}}, {"snapshot": "broken"}):
                atomic(path, {**doc, **changed})
                with self.assertRaises(RuntimeError):
                    self.session.recover()
            restore.assert_not_called()
            reset.assert_not_called()

    def test_fallback_is_distinct_from_verified_restore(self):
        self.hw.fault = "restore"
        with self.assertRaisesRegex(RuntimeError, "Werksreset bestätigt"):
            self.session.execute("check", {"uv": -30})
        self.assertFalse(self.session.restored)
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_double_fault_keeps_lockout(self):
        self.hw.fault = "restore"
        with patch.object(self.hw, "reset", side_effect=RuntimeError()), self.assertRaisesRegex(RuntimeError, "Werksreset fehlgeschlagen"):
            self.session.execute("check", {"uv": -30})
        self.assertEqual(read(self.session.journal.path)["phase"], "restoring")
        with self.assertRaises(RuntimeError):
            self.session.recover()

    def test_profile_roundtrip_limits_and_diag(self):
        path = self.root / "profile.json"
        device = self.hw.describe()
        values = {"uv": -42, "fan": self.hw.values["fan"]}
        save_profile(path, device, values)
        self.assertEqual(load_profile(path, device), values)
        for other in (Backend(2).describe(), replace(device, uid="other"), replace(device, timing="Fast")):
            with self.assertRaises(ValueError):
                load_profile(path, other)
        for bad in (False, 1, -999, -42.1, "10"):
            with self.assertRaises(ValueError):
                save_profile(path, device, {"uv": bad})
        with self.assertRaises(ValueError):
            self.session.diagnose(self.session.journal.path)
        self.session.diagnose(path)
        self.assertTrue(read(path)["simulation"])
        path.write_text('{"uv":-15,"uv":-42}', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(path, device)

    def test_last_report_survives_reload_without_private_paths(self):
        self.session.execute("search")
        self.session.record_outcome("search", "result")
        self.session.records.clear()
        path = self.root / "diagnose.json"
        self.session.diagnose(path)
        doc = read(path, maximum=256 * 1024)
        self.assertEqual(doc["tests"][-1]["outcome"], "result")
        self.assertNotIn(str(self.root), str(doc))

    def test_vram_busy_never_writes(self):
        info = {"vram_total_gb": 16, "vram_budget_gb": 15, "vram_used_gb": 0}
        self.assertEqual(allocation(info, {"vram_used_mb": 3200}), 10.75)
        with self.assertRaisesRegex(RuntimeError, "VRAM"):
            allocation({**info, "vram_total_gb": 4}, {"vram_used_mb": 2800})
        with patch.object(self.hw, "sample", return_value={"hotspot_c": 62, "busy_pct": 45}), \
                patch.object(self.hw, "apply") as write, self.assertRaisesRegex(RuntimeError, "ausgelastet"):
            self.session.execute("search")
        write.assert_not_called()
        self.verify_restore()

    def test_v3_migration_and_wrong_timing(self):
        device = replace(self.hw.describe(), uid="adlx-7550-12032", timing="Fast")
        path = self.root / "legacy.json"
        data = dict(gpu_id=12032, gpu_name=device.name, pci_bus=device.bus, uv_mv=-60,
                    vram_mhz=2768, fast_timing=1, legacy_abs=False, coldboot_pending=True)
        atomic(path, data)
        self.assertEqual(load_profile(path, device), {"uv": -60, "vram": 2768})
        self.assertEqual(read(path), data)
        for change in ({"gpu_id": 8}, {"fast_timing": 0}, {"legacy_abs": True}, {"pci_bus": "47"}):
            atomic(path, {**data, **change})
            with self.assertRaises(ValueError):
                load_profile(path, device)
        slot = "0000:03:00.0"
        device = replace(device, uid=slot + "-1002-0000", bus=3, timing=None)
        atomic(path, dict(gpu=slot, gpu_name=device.name, pci_bus=3, uv_mv=-60))
        self.assertEqual(load_profile(path, device), {"uv": -60})


class Evidence(unittest.TestCase):
    def test_models(self):
        for name, gen in (("RX 6800 XT", 2), ("RX 7900XTX", 3), ("RX9070", 4), ("RX 7900M", 0),
                          ("RX 8900 XT", 0), ("AMD Radeon Graphics", 0), ("RX 9999", 0)):
            self.assertEqual(identify(name), gen)

    def test_wrong_bus_or_missing_budget_blocks_start(self):
        info = dict(pci_bus=3, vendor=4098, vram_total_gb=16, vram_budget_gb=14, vram_used_gb=.1, memory_budget=True)
        data = dict(protocol=2, tool="rdna4_stress", info=info, errors=0, pcie_errors=0, ok=True,
                    test="info", hang=False, device_lost=False)
        verify(0, data, "info", 0, 3)
        for field in ({"pci_bus": 4}, {"memory_budget": False}, {"vram_budget_gb": 4},
                      {"vram_used_gb": -1}, {"vram_used_gb": 9}):
            with self.assertRaises(RuntimeError):
                verify(0, {**data, "info": {**info, **field}}, "info", 0, 3)

    def test_forged_pass_rejected(self):
        data = dict(protocol=2, tool="rdna4_stress", info=dict(pci_bus=3, vendor=4098, vram_total_gb=16),
                    errors=0, checks=600, pcie_errors=0, ok=True, test="vram", seconds=10, hang=False,
                    device_lost=False, vram_gb=12, vram_gbps=650, parts={"vram": 0})
        verify(0, data, "vram", 10, 3)
        for change in ({"seconds": 9}, {"errors": 1}, {"checks": 0}, {"protocol": 1}, {"hang": True},
                       {"vram_gb": 1}, {"vram_gbps": float("nan")}, {"parts": {"gfx": 0}},
                       {"info": {**data["info"], "pci_bus": 4}}, {"test": "alu"}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                verify(0, {**data, **change}, "vram", 10, 3)
        with self.assertRaises(RuntimeError):
            verify(4, {**data, "ok": False, "device_lost": True}, "vram", 10, 3)


def drain(controller):
    events = []
    while True:
        event = controller.events.get(timeout=10)
        events.append(event)
        if event["kind"] == "busy" and not event["active"]:
            return events


class Dispatch(unittest.TestCase):
    def test_child_process_mock_and_close(self):
        c = Guardian(mock=3)
        try:
            self.assertTrue(any(e.get("mock") for e in drain(c)))
            self.assertTrue(c.submit("search"))
            run = drain(c)
            result = next(e for e in run if e["kind"] == "result")
            self.assertTrue(result["restored"])
            self.assertTrue(c.submit("apply", values=result["values"]))
            self.assertTrue(drain(c)[-1]["applied"])
        finally:
            c.close()
            c.thread.join(timeout=10)
        self.assertEqual(c.process.exitcode, 0)

    def test_automatic_revert_on_idle_tdr(self):
        hw = Backend(2)
        c = Controller(mock=2, factory=lambda *_: hw)
        try:
            drain(c)
            c.submit("apply", values={"uv": -35})
            self.assertTrue(drain(c)[-1]["applied"])
            hw.fault = "reset"
            while True:
                event = c.events.get(timeout=6)
                if event["kind"] == "error":
                    self.assertTrue(event["restored"])
                    break
            self.assertEqual(hw.values, hw.factory)
        finally:
            c.close()
            c.thread.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
