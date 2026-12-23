"""v3.5.33: the Linux bridge against a simulated sysfs tree (no AMD card needed) - runs in CI on every push.

The pp_od_clk_voltage text is the exact format of the Linux amdgpu driver for RDNA 4 (smu_v14_0_2_ppt.c, read order of
amdgpu_get_pp_od_clk_voltage: OD_SCLK_OFFSET, OD_MCLK, OD_RANGE, OD_VDDGFX_OFFSET) and RDNA 3 (smu_v13_0_0_ppt.c)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate  # noqa: F401,E402
import linux_sysfs_bridge as lb  # noqa: E402

# The fake /sys tree needs Linux file names ("0000:03:00.0", "pci0000:00" - ":" is not allowed on Windows) and
# symlinks. The Linux CI runs all of these tests; on Windows (local test run, Release_OneClick) they are skipped.
if os.name == "nt":
    raise unittest.SkipTest("Linux sysfs tests need Linux file names and symlinks (run in the Linux CI)")

RDNA4_OD = """OD_SCLK_OFFSET:
0Mhz
OD_MCLK:
0: 97Mhz
1: 1259MHz
OD_RANGE:
SCLK_OFFSET:    -500Mhz       1000Mhz
MCLK:      97Mhz       1500Mhz
VDDGFX_OFFSET:    -200mv          0mv
OD_VDDGFX_OFFSET:
0mV
"""

RDNA3_OD = """OD_SCLK:
0: 500Mhz
1: 2615Mhz
OD_MCLK:
0: 97Mhz
1: 1250MHz
OD_RANGE:
SCLK:     500Mhz       3000Mhz
MCLK:      97Mhz       1500Mhz
VDDGFX_OFFSET:    -450mv          0mv
OD_VDDGFX_OFFSET:
0mV
"""


class FakeSysfs:
    """/sys/class/drm with an iGPU (card0, no OverDrive) and an RX 9070 XT (card1, bus 0x03, OverDrive + hwmon)."""

    def __init__(self, od_text=RDNA4_OD, dgpu_name="AMD Radeon RX 9070 XT", ppfeaturemask="0xfff7ffff"):
        self.root = tempfile.mkdtemp(prefix="fake_sysfs_")
        self.drm = os.path.join(self.root, "class", "drm")
        self.mod = os.path.join(self.root, "module", "amdgpu")
        os.makedirs(os.path.join(self.mod, "parameters"))
        self._w(os.path.join(self.mod, "parameters", "ppfeaturemask"), ppfeaturemask)
        self.igpu = self._card("card0", "0000:7a:00.0", "AMD Radeon(TM) Graphics", 512)
        self.dgpu = self._card("card1", "0000:03:00.0", dgpu_name, 16304, od_text)
        self.hwmon = os.path.join(self.dgpu, "hwmon", "hwmon4")
        os.makedirs(self.hwmon)
        for name, val in (("temp1_input", 52000), ("temp2_input", 61000), ("freq1_input", 3150000000),
                          ("freq2_input", 1259000000), ("power1_average", 304000000), ("fan1_input", 1480),
                          ("power1_cap", 304000000), ("power1_cap_default", 304000000), ("power1_cap_max", 334000000),
                          ("power1_cap_min", 220000000), ("pwm1_enable", 2), ("pwm1", 90), ("pwm1_max", 255)):
            self._w(os.path.join(self.hwmon, name), str(val))
        self.patches = [mock.patch.object(lb, "SYSFS_DRM", self.drm), mock.patch.object(lb, "SYSFS_AMDGPU_MODULE", self.mod),
                        mock.patch.object(lb.subprocess, "run", side_effect=FileNotFoundError("no lspci in tests"))]

    @staticmethod
    def _w(path, text):
        with open(path, "w") as f:
            f.write(text + ("" if text.endswith("\n") else "\n"))

    def _card(self, card, slot, name, vram_mb, od_text=None):
        dev = os.path.join(self.root, "devices", "pci0000:00", slot)
        os.makedirs(dev)
        self._w(os.path.join(dev, "vendor"), "0x1002")
        self._w(os.path.join(dev, "product_name"), name)
        self._w(os.path.join(dev, "mem_info_vram_total"), str(vram_mb * 1024 * 1024))
        if od_text is not None:
            self._w(os.path.join(dev, "pp_od_clk_voltage"), od_text)
        os.makedirs(os.path.join(self.drm, card))
        os.symlink(dev, os.path.join(self.drm, card, "device"))
        return os.path.join(self.drm, card, "device")

    def od(self):
        with open(os.path.join(self.dgpu, "pp_od_clk_voltage")) as f:
            return f.read()

    def read(self, name):
        with open(os.path.join(self.hwmon, name)) as f:
            return f.read().strip()

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.root, ignore_errors=True)


def _as_root():
    return mock.patch.object(lb.os, "geteuid", return_value=0, create=True)


class TestDetection(unittest.TestCase):
    def test_discrete_overdrive_card_first(self):
        with FakeSysfs():
            gpus = lb.list_amd_gpus()
            self.assertEqual([g["card"] for g in gpus], ["card1", "card0"])
            self.assertEqual(gpus[0]["pci_bus"], 3)
            self.assertEqual(gpus[0]["type"], "discrete")
            self.assertTrue(gpus[0]["overdrive"])
            self.assertEqual(gpus[1]["type"], "integrated")

    def test_gpu_selection_specs(self):
        with FakeSysfs() as fs:
            self.assertEqual(lb.find_amd_gpu(), fs.dgpu)
            for spec in ("card1", "bus:3", "3", "0000:03:00.0"):
                self.assertEqual(lb.find_amd_gpu(spec), fs.dgpu, spec)
            self.assertIsNone(lb.find_amd_gpu("card0"))        # iGPU: no OverDrive -> never selected
            self.assertIsNone(lb.find_amd_gpu("bus:99"))

    def test_no_card(self):
        with FakeSysfs() as fs:
            shutil.rmtree(fs.drm)
            os.makedirs(fs.drm)
            self.assertEqual(lb.list_amd_gpus(), [])
            self.assertIn("ppfeaturemask", lb.RDNA4LinuxSysfsBridge().get_telemetry()["error"])


class TestOverDriveParsing(unittest.TestCase):
    def test_rdna4_ranges(self):
        with FakeSysfs() as fs:
            r = lb.get_od_ranges(fs.dgpu)
            self.assertEqual((r["vo_min"], r["vo_max"]), (-200, 0))
            self.assertEqual((r["vram_min"], r["vram_max"]), (97, 1500))
            self.assertEqual(r["mclk_cur"], 1259)        # "1: 1259MHz" - the driver writes MHz here, Mhz elsewhere

    def test_rdna4_clock_cap_is_offset(self):
        with FakeSysfs():
            info = lb.RDNA4LinuxSysfsBridge().clock_cap_info()
            self.assertEqual(info, {"supported": True, "mode": "offset", "min": -500, "max": 1000, "default": 0, "current": 0})

    def test_rdna3_clock_cap_is_absolute(self):
        with FakeSysfs(od_text=RDNA3_OD, dgpu_name="AMD Radeon RX 7900 XTX"):
            info = lb.RDNA4LinuxSysfsBridge().clock_cap_info()
            self.assertEqual((info["mode"], info["min"], info["max"], info["default"]), ("absolute", 500, 3000, 2615))
            self.assertEqual(lb.get_od_ranges(lb.find_amd_gpu())["vo_min"], -450)


class TestWrites(unittest.TestCase):
    def test_writes_need_root(self):
        with FakeSysfs(), mock.patch.object(lb.os, "geteuid", return_value=1000, create=True):
            self.assertIn("Root", lb.RDNA4LinuxSysfsBridge().set_uv(-50)["error"])

    def test_undervolt_command_and_commit(self):
        with FakeSysfs() as fs, _as_root():
            self.assertEqual(lb.RDNA4LinuxSysfsBridge().set_uv(-50), {"status": "ok"})
            self.assertEqual(fs.od(), "vo -50\nc\n")

    def test_undervolt_below_driver_minimum_refused(self):
        with FakeSysfs() as fs, _as_root():
            self.assertIn("minimum", lb.RDNA4LinuxSysfsBridge().set_uv(-250)["error"])
            self.assertEqual(fs.od(), RDNA4_OD)          # nothing written

    def test_vram_above_driver_maximum_refused(self):
        with FakeSysfs() as fs, _as_root():
            self.assertIn("maximum", lb.RDNA4LinuxSysfsBridge().set_vram(1600)["error"])
            self.assertEqual(fs.od(), RDNA4_OD)

    def test_vram_readback_retries_once_then_reports(self):
        with FakeSysfs(), _as_root(), mock.patch.object(lb.time, "sleep"):
            b = lb.RDNA4LinuxSysfsBridge()
            stuck = {"vram_min": 97, "vram_max": 1500, "vo_min": -200, "vo_max": 0, "mclk_cur": 1259}
            with mock.patch.object(lb, "get_od_ranges", return_value=stuck):
                self.assertIn("did not take effect", b.set_vram(1325)["error"])
            took = [stuck, dict(stuck), dict(stuck, mclk_cur=1325)]     # limits, 1st readback (stock), after retry (ok)
            with mock.patch.object(lb, "get_od_ranges", side_effect=took):
                self.assertEqual(b.set_vram(1325), {"status": "ok"})

    def test_power_limit_rejects_out_of_range_without_changing_cap(self):
        with FakeSysfs() as fs, _as_root():
            b = lb.RDNA4LinuxSysfsBridge()
            self.assertEqual(b.set_power_limit(-10)["power_cap_w"], 273)
            self.assertEqual(fs.read("power1_cap"), "273600000")
            for pct in (+50, -50):
                self.assertIn("error", b.set_power_limit(pct))
                self.assertEqual(fs.read("power1_cap"), "273600000")
            self.assertTrue(b.power_matches(-10))

    def test_snapshot_on_rdna4(self):
        with FakeSysfs() as fs:
            b = lb.RDNA4LinuxSysfsBridge()
            self.assertEqual(b.snapshot_tuning(), ("0000:03:00.0", 3, 0, 1259, 0, 304000000))
            self.assertEqual(fs.read("power1_cap"), "304000000")

    def test_fan_boost_restores_the_users_mode(self):
        with FakeSysfs() as fs, _as_root():
            b = lb.RDNA4LinuxSysfsBridge()
            b.set_fan_boost(True)
            self.assertEqual((fs.read("pwm1_enable"), fs.read("pwm1")), ("1", "255"))
            b.set_fan_boost(True)                                    # a second boost must not overwrite the saved state
            b.set_fan_boost(False)
            self.assertEqual(fs.read("pwm1_enable"), "2")            # back to automatic

    def test_reset_restores_factory_and_power_limit(self):
        with FakeSysfs() as fs, _as_root():
            b = lb.RDNA4LinuxSysfsBridge()
            b.set_power_limit(-10)
            self.assertEqual(b.reset()["action"], "reset_to_factory")
            self.assertEqual(fs.od(), "r\nc\n")
            self.assertEqual(fs.read("power1_cap"), "304000000")

    def test_telemetry(self):
        with FakeSysfs():
            t = lb.RDNA4LinuxSysfsBridge().get_telemetry()
            self.assertEqual((t["hotspot_c"], t["gpu_mhz"], t["power_w"], t["fan_rpm"], t["pci_bus"]), (61, 3150, 304, 1480, 3))
            self.assertEqual(t["gpu_name"], "AMD Radeon RX 9070 XT")


class TestDiagnose(unittest.TestCase):
    def _checks(self, d):
        return {c["name"]: c for c in d["checks"]}

    def test_ready_system(self):
        with FakeSysfs(), _as_root(), mock.patch.object(lb.os, "access", return_value=True), \
                mock.patch.object(lb.os.path, "isfile", side_effect=lambda p: True if p.endswith("rdna4_stress") else os.path.exists(p)):
            d = lb.diagnose()
            c = self._checks(d)
            self.assertTrue(c["OverDrive unlocked (ppfeaturemask)"]["ok"])
            self.assertTrue(c["RDNA 4 card"]["ok"])
            self.assertEqual(c["Voltage offset range"]["detail"], "-200 .. 0 mV")
            self.assertTrue(d["ready"], json.dumps(d, indent=1))
            self.assertIn("Ready to tune.", lb.format_diagnose(d))

    def test_overdrive_locked_gives_the_fix(self):
        with FakeSysfs(ppfeaturemask="0xfff7bfff"):
            d = lb.diagnose()
            c = self._checks(d)["OverDrive unlocked (ppfeaturemask)"]
            self.assertFalse(c["ok"])
            self.assertIn("amdgpu.ppfeaturemask=0xffffffff", c["fix"])
            self.assertFalse(d["ready"])
            self.assertIn("[X]   OverDrive unlocked", lb.format_diagnose(d))

    def test_report_has_no_private_paths(self):
        with FakeSysfs():
            txt = lb.format_diagnose(lb.diagnose())
            for private in (os.path.expanduser("~"), tempfile.gettempdir()):
                self.assertNotIn(private, txt)


if __name__ == "__main__":
    unittest.main()
