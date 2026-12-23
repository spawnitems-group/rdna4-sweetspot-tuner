"""Exercise the Linux HAL against a software amdgpu device, including on Windows."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backends import linux
from backends.linux import amdgpu, health, ipc, worker

OFFSET = """OD_SCLK_OFFSET:
0Mhz
OD_MCLK:
0: 97Mhz
1: 1259MHz
OD_RANGE:
SCLK_OFFSET: -500Mhz 1000Mhz
MCLK: 97Mhz 1500Mhz
VDDGFX_OFFSET: -200mv 0mv
OD_VDDGFX_OFFSET:
0mV
"""
ABSOLUTE = OFFSET.replace("OD_SCLK_OFFSET:\n0Mhz", "OD_SCLK:\n0: 500Mhz\n1: 2615Mhz").replace("SCLK_OFFSET: -500Mhz 1000Mhz", "SCLK: 500Mhz 3000Mhz")
FAN = """OD_FAN_CURVE:
0: 35C 30%
1: 85C 90%
OD_RANGE:
FAN_CURVE(hotspot temp): 30C 95C
FAN_CURVE(fan speed): 20% 100%
"""


class TestSysfs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.device = dev = Path(temp.name)
        self.hwmon = dev / "hwmon/hwmon0"
        self.hwmon.mkdir(parents=True)
        for k, v in (("name", "amdgpu"), ("power1_cap", 304000000), ("power1_cap_default", 304000000),
                     ("power1_cap_min", 220000000), ("power1_cap_max", 334000000), ("temp1_input", 45000),
                     ("temp2_input", 56000), ("temp3_input", 60000), ("in0_input", 950), ("freq1_input", 2400000000),
                     ("freq2_input", 1000000000), ("power1_average", 153500000), ("fan1_input", 1200)):
            (self.hwmon / k).write_text(str(v))
        self.curve = dev / "gpu_od/fan_ctrl/fan_curve"
        self.curve.parent.mkdir(parents=True)
        self.curve.write_text(FAN)
        self.mask = dev / "ppfeaturemask"
        self.mask.write_text("0xfff7ffff")
        self.od = dev / "pp_od_clk_voltage"
        self.od.write_text(OFFSET)
        self.card = amdgpu.Card("card1", dev, "0000:03:00.0-1002-7550", "Radeon RX 9070 XT", 3)
        self.start(patch.object(amdgpu, "select", return_value=self.card))
        self.identity = self.start(patch.object(amdgpu, "fingerprint", return_value=self.card.uid))
        self.start(patch.object(amdgpu, "MASK", self.mask))
        self.euid = self.start(patch.object(os, "geteuid", return_value=0, create=True))
        self.write = self.start(patch.object(linux, "_write", side_effect=self._write))
        self.gpu = linux.Direct()

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _write(self, path, command):
        if path == self.hwmon / "power1_cap":
            path.write_text(command)
        elif path == self.od:
            text = self.od.read_text()
            if command == "r":
                self.od.write_text(OFFSET)
                self.curve.write_text(FAN)
            elif command.startswith("vo "):
                self.od.write_text(text.split("OD_VDDGFX_OFFSET:")[0] + f"OD_VDDGFX_OFFSET:\n{command[3:]}mV\n")
            elif command.startswith("m "):
                head, rest = text.split("OD_MCLK:\n")
                end = rest.split("OD_RANGE:\n")[1]
                self.od.write_text(head + f"OD_MCLK:\n0: 97Mhz\n1: {command[4:]}MHz\nOD_RANGE:\n" + end)
            elif command.startswith("s "):
                rest = text.split("OD_MCLK:\n")[1]
                clock = command.split()[-1]
                prefix = "OD_SCLK:\n0: 500Mhz\n1: " if text.startswith("OD_SCLK:") else "OD_SCLK_OFFSET:\n"
                self.od.write_text(prefix + clock + "Mhz\nOD_MCLK:\n" + rest)
        elif path == self.curve:
            if command == "r":
                self.curve.write_text(FAN)
            elif command != "c":
                i, t, p = command.split()
                lines = self.curve.read_text().splitlines()
                lines[int(i) + 1] = f"{i}: {t}C {p}%"
                self.curve.write_text("\n".join(lines))
        else:
            raise AssertionError(path)

    def test_native_units_and_sensors(self):
        dev = self.gpu.describe()
        self.assertEqual((dev.controls["clock"].mode, dev.controls["vram"].current), ("offset", 1259))
        self.assertIsNone(dev.controls["vram"].default)
        self.assertEqual(self.gpu.sample(), {"temp_c": 45, "hotspot_c": 56, "memory_c": 60, "voltage_mv": 950,
                                            "gpu_mhz": 2400, "vram_mhz": 1000, "power_w": 153.5, "fan_rpm": 1200})
        (self.hwmon / "temp2_input").write_text("?")
        (self.device / "ras").mkdir()
        (self.device / "ras/umc_err_count").write_text("ue: 1\nce: 2")
        data = self.gpu.sample()
        self.assertNotIn("hotspot_c", data)
        self.assertEqual((data["ecc_corrected"], data["ecc_uncorrected"]), (2, 1))

    def test_mask_must_be_verified(self):
        for raw in ("", "garbage", "-1", "0x100004000", "0xfff7bfff"):
            self.mask.write_text(raw)
            dev = self.gpu.describe()
            self.assertFalse(dev.controls)
            self.assertIn("ppfeaturemask", " ".join(dev.notes))
            with self.assertRaises(RuntimeError):
                self.gpu.reset()
        self.assertIn("0xfff7ffff", " ".join(dev.notes))
        self.write.assert_not_called()

    def test_bad_values_and_wrong_board_refused_before_any_mutation(self):
        for values in ({"vram": 1501, "uv": -1}, {"uv": True}, {"uv": 1}, {"power": 10}, {"clock": -501},
                       {"timing": "fast"}, {"fan": [[35, 40], [70, 80]]}):
            with self.assertRaises(RuntimeError):
                self.gpu.apply(values)
        saved = self.gpu.snapshot()
        with self.assertRaises(RuntimeError):
            self.gpu.restore(dict(saved, gpu="other GPU"))
        self.identity.return_value = "other GPU"
        with self.assertRaises(RuntimeError):
            self.gpu.apply({"uv": -10})
        self.write.assert_not_called()

    def test_unprivileged_monitoring(self):
        self.euid.return_value = 1000
        self.gpu = linux.Backend()
        self.assertTrue(self.gpu.sample())
        with patch.object(ipc.Client, "call", side_effect=RuntimeError("Polkit")), self.assertRaisesRegex(RuntimeError, "Polkit"):
            self.gpu.apply({"uv": -10})
        self.write.assert_not_called()

    def test_clock_commands_and_roundtrip(self):
        for source, name, clock, command in ((ABSOLUTE, "6800 XT", 2310, "s 1 2310"),
                                              (ABSOLUTE, "7900 XT", 2310, "s 1 2310"),
                                              (OFFSET, "9070 XT", -120, "s -120")):
            self.od.write_text(source)
            card = amdgpu.Card("card1", self.device, self.card.uid, "Radeon RX " + name, 3)
            with patch.object(amdgpu, "select", return_value=card):
                gpu = linux.Direct()
                saved = json.loads(json.dumps(gpu.snapshot()))
                gpu.apply({"uv": -1, "vram": 1330, "power": -10, "clock": clock})
                self.write.assert_any_call(self.od, command)
                self.write.assert_any_call(self.od, "vo -1")
                self.assertEqual((self.hwmon / "power1_cap").read_text(), "274000000")
                linux.Direct().restore(saved)
                self.assertEqual(gpu.snapshot(), saved)

    def test_no_invented_ranges(self):
        table = ABSOLUTE.replace("VDDGFX_OFFSET: -200mv 0mv", "")
        self.assertNotIn("uv", amdgpu.parse_od(table))
        self.assertNotIn("vram", amdgpu.parse_od(table.replace("MCLK: 97Mhz 1500Mhz", "")))
        self.assertNotIn("clock", amdgpu.parse_od(table.replace("SCLK: 500Mhz 3000Mhz", "")))

    def test_bad_readback(self):
        self.write.side_effect = None
        with patch.object(linux.time, "sleep"), self.assertRaisesRegex(RuntimeError, "Rücklesen"):
            self.gpu.apply({"uv": -10})

    def test_reset_requires_neutral_voltage_even_without_uv_range(self):
        table = ABSOLUTE.replace("VDDGFX_OFFSET: -200mv 0mv", "").replace("\n0mV", "\n-20mV")
        self.od.write_text(table)
        self.write.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "Reset"):
            self.gpu.reset()

    def test_invalid_factory_power_blocks_reset_before_write(self):
        (self.hwmon / "power1_cap_default").write_text("999000000")
        with self.assertRaisesRegex(RuntimeError, "Power"):
            self.gpu.reset()
        self.write.assert_not_called()

    def test_sensor_labels_and_incompatible_clock_model(self):
        (self.hwmon / "temp2_label").write_text("edge")
        (self.hwmon / "temp3_label").write_text("mem")
        sample = self.gpu.sample()
        self.assertNotIn("hotspot_c", sample)
        self.assertEqual(sample["memory_c"], 60)
        self.od.write_text(ABSOLUTE)
        self.assertNotIn("clock", self.gpu.describe().controls)

    def test_fan_session_and_recovery(self):
        self.assertEqual(self.gpu.describe().fan, ())
        self.gpu.reset()
        saved = json.loads(json.dumps(self.gpu.snapshot()))
        with self.assertRaises(RuntimeError):
            self.gpu.apply({"fan": [[35, 25], [105, 80]]})
        self.gpu.apply({"fan": [[35, 25], [90, 75]]})
        self.assertEqual(self.gpu.describe().fan, ((35, 25), (90, 75)))
        recovered = linux.Direct()
        recovered.restore(saved)
        self.write.assert_any_call(self.curve, "r")
        self.assertEqual(recovered.snapshot(), saved)

    def test_worker_restore_on_disconnect(self):
        self.start(patch.object(worker, "RUN", self.device / "test-runtime"))
        self.start(patch.object(worker, "authorize"))
        self.start(patch.object(linux, "check_journal"))
        before = self.gpu.snapshot()
        errors = []
        client, server = socket.socketpair()

        def run():
            with server:
                try:
                    worker.serve(server)
                except EOFError:
                    pass
                except Exception as exc:
                    errors.append(exc)

        thread = threading.Thread(target=run)
        thread.start()
        try:
            with client:
                def call(operation, data):
                    ipc.send(client, {"op": operation, "data": data})
                    return ipc.receive(client, 4)

                self.assertEqual(call("open", {"gpu": self.card.uid, "version": ipc.VERSION}), {"ok": self.card.uid})
                self.assertIn("error", call("apply", {"uv": -10}))
                self.assertEqual(call("snapshot", None), {"ok": before})
                self.assertIn("error", call("apply", {"uv": -3000}))
                self.assertIn("error", call("write", {"path": "/tmp/x"}))
                self.assertEqual(call("apply", {"uv": -12}), {"ok": None})
                self.assertEqual(self.gpu.describe().controls["uv"].current, -12)
                self.assertIn("error", call("restore", {"gpu": self.card.uid, "values": {"uv": -80}}))
        finally:
            thread.join(4)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertEqual(self.gpu.snapshot(), before)

    def test_recover_worker_journal_after_crash(self):
        self.start(patch.object(worker, "RUN", self.device / "test-runtime"))
        self.start(patch.object(linux, "check_journal"))
        guard = worker.Guard(self.gpu)
        saved = guard.call("snapshot", None)
        guard.call("apply", {"uv": -7})
        guard.journal.close()  # abrupt worker death
        recovered = worker.Guard(linux.Direct())
        try:
            recovered.recover()
            self.assertEqual(recovered.hw.snapshot(), saved)
            self.assertFalse(recovered.journal.path.exists())
            self.write.reset_mock()
            recovered.recover()
            recovered.call("restore", saved)
            self.write.assert_not_called()
        finally:
            recovered.close()

    def test_single_writer_and_recovery_latch(self):
        self.start(patch.object(worker, "RUN", self.device / "test-runtime"))
        guard = worker.Guard(self.gpu)
        try:
            with self.assertRaises(RuntimeError):
                worker.Guard(linux.Direct())
            guard.journal.begin(guard.device, self.gpu.snapshot())
            with patch.object(self.gpu, "restore", side_effect=RuntimeError("fault")), self.assertRaises(RuntimeError):
                guard.recover()
            self.assertTrue(guard.failed)
            guard.recover()
            with self.assertRaises(RuntimeError):
                guard.call("snapshot", None)
            self.write.assert_not_called()
            guard.call("reset", None)
            self.assertFalse(guard.journal.path.exists())
        finally:
            guard.close()

    def test_polkit_denial_pid_reuse_and_success(self):
        self.start(patch.object(ipc, "peer", return_value=(99, 1000, 1000)))
        stamp = self.start(patch.object(worker, "_start", return_value=123))
        invoke = self.start(patch.object(worker.subprocess, "run"))
        for code in (1, 2, 3, 127):
            invoke.return_value.returncode = code
            with self.assertRaisesRegex(RuntimeError, "Polkit"):
                worker.authorize(None)
        invoke.return_value.returncode = 0
        worker.authorize(None)
        self.assertIn("99,123,1000", invoke.call_args.args[0])
        stamp.side_effect = [123, 124]
        with self.assertRaisesRegex(RuntimeError, "Auftraggeber"):
            worker.authorize(None)
        self.write.assert_not_called()

    def test_malformed_socket_frames_are_rejected(self):
        for frame in ((ipc.MAX_MESSAGE+1).to_bytes(4, "big"), b"\0\0\0\r" + b'{"a":1,"a":2}'):
            left, right = socket.socketpair()
            with left, right:
                left.sendall(frame)
                with self.assertRaises(ValueError):
                    ipc.receive(right, 1)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux Unix-domain socket")
    def test_linux_client_round_trip_lease_reauth_and_idle_reconnect(self):
        self.start(patch.object(worker, "RUN", self.device / "test-runtime"))
        authorize = self.start(patch.object(worker, "authorize"))
        self.start(patch.object(linux, "check_journal"))
        self.start(patch.object(ipc, "SOCKET", str(self.device / "mock.sock")))
        original_peer = ipc.peer
        peers = []

        def fake_server_identity(sock):
            pid, uid, gid = original_peer(sock)
            peers.append((pid, uid))
            return pid, 0, gid

        self.start(patch.object(ipc, "peer", side_effect=fake_server_identity))
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(ipc.SOCKET)
        server.listen()
        server.settimeout(4)
        problems = []
        sockets = []

        def run():
            try:
                for _ in range(2):
                    conn, _ = server.accept()
                    sockets.append(conn)
                    with conn:
                        try:
                            worker.serve(conn)
                        except (ConnectionError, EOFError):
                            pass
            except Exception as exc:
                problems.append(exc)

        t = threading.Thread(target=run)
        t.start()
        client = linux.Backend()
        try:
            client.check_health(100)
            saved = client.snapshot()
            client.apply({"uv": -7})
            self.assertEqual(client.describe().controls["uv"].current, -7)
            client.restore(saved)
            self.assertEqual(client.snapshot(), saved)
            self.assertEqual(authorize.call_count, 1)
            # A different process can acquire the same GPU immediately after rollback.
            worker.Guard(linux.Direct()).close()
            client.reset()
            self.assertEqual(authorize.call_count, 2)
            self.assertEqual(client.describe().fan, ((35, 30), (85, 90)))
            worker.Guard(linux.Direct()).close()
            sockets[0].shutdown(socket.SHUT_RDWR)
            client.check_health(101)
            self.assertFalse(client.describe().fan)
            self.assertEqual(authorize.call_count, 3)
            self.assertEqual(peers, [(os.getpid(), os.getuid())] * 2)
        finally:
            client.close()
            t.join(5)
        self.assertFalse(t.is_alive())
        self.assertFalse(problems)

    def test_client_does_not_replay_mutations_on_disconnect(self):
        for operation in ("reset", "apply", "restore"):
            client = ipc.Client("mock")
            left, right = socket.socketpair()
            with left, right:
                client.sock = left
                with patch.object(ipc, "receive", side_effect=EOFError) as receive, self.assertRaises(RuntimeError):
                    client.call(operation)
                self.assertEqual(receive.call_count, 1)
                self.assertEqual(ipc.receive(right, 1)["op"], operation)
                with self.assertRaises(EOFError):
                    ipc.receive(right, 1)


class TestDiscovery(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "PCI slot names and sysfs symlinks need POSIX")
    def test_card_paths_ids_and_hot_swap(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            card = root / "drm/card1"
            dev = root / "0000:03:00.0"
            driver = root / "amdgpu"
            driver.mkdir()
            dev.mkdir()
            card.mkdir(parents=True)
            (card / "device").symlink_to(dev)
            (dev / "driver").symlink_to(driver)
            for name, value in (("vendor", "0x1002"), ("device", "0x7550"), ("revision", "0x01"),
                                ("subsystem_vendor", "0x1002"), ("subsystem_device", "0x0031")):
                (dev / name).write_text(value)
            ids = root / "amdgpu.ids"
            ids.write_text("7550, 00, Wrong revision\n7550, 01, AMD Radeon RX 9070 XT\n")
            with patch.object(amdgpu, "DRM", card.parent), patch.object(amdgpu, "IDS", ids):
                gpu = amdgpu.select(None)
                self.assertEqual(gpu.name, "AMD Radeon RX 9070 XT")
                self.assertEqual(amdgpu.select(gpu.uid), gpu)
                self.assertEqual(amdgpu.select("bus:3"), gpu)
                self.assertEqual(amdgpu.select("0000:03:00.0"), gpu)
                (dev / "subsystem_device").write_text("0x0032")
                with self.assertRaises(RuntimeError):
                    gpu.verify()


class TestJournal(unittest.TestCase):
    @staticmethod
    def _entry(t, msg):
        return json.dumps({"__REALTIME_TIMESTAMP": str(int(t * 1e6)), "MESSAGE": msg})

    def test_old_fault_ignored_and_new_fault_stops(self):
        result = subprocess.CompletedProcess([], 0, self._entry(90, "amdgpu GPU reset begin!"), "")
        with patch.object(health.subprocess, "run", return_value=result):
            health.check_journal(100)
            result.stdout += "\n" + self._entry(101, "amdgpu 0000:03:00.0: ring gfx_0 timeout")
            with self.assertRaisesRegex(RuntimeError, "Reset"):
                health.check_journal(100)

    def test_incomplete_or_inaccessible_journal(self):
        for stdout in ("", "malformed", self._entry(101, "amdgpu normal activity")):
            with patch.object(health.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "")), self.assertRaises(RuntimeError):
                health.check_journal(100)
