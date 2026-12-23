"""v3.5.32: cold-boot check in the logon script, SpawnItems icon, desktop-shortcut file, CI file."""
import ast
import os
import shutil
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import _isolate  # noqa: F401,E402  (all output paths + SECURE_DIR -> temp folder)


def _read(name, newline=None):
    with open(os.path.join(ROOT, name), encoding="utf-8", newline=newline) as f:
        return f.read()


def _logon_script():
    import windows_logon_script          # v3.5.33: the logon script template moved out of autotuner.py
    return windows_logon_script.TEMPLATE


class TestColdBootCheck(unittest.TestCase):
    def test_values_arm_the_check(self):
        src = _read("autotuner.py")
        self.assertIn('"coldboot_pending": True, "coldboot_attempts": 0, "coldboot_verified": None', src)
        self.assertIn('STRESS_EXE_PATH = os.path.join(WORK_DIR, "rdna4_stress.exe")', src)

    def test_script_braces_balanced(self):
        s = _logon_script()
        self.assertEqual(s.count("{"), s.count("}"))
        self.assertEqual(s.count("("), s.count(")"))

    def test_cold_means_temperature_not_uptime(self):
        """Windows Fast Startup keeps the old LastBootUpTime after a shutdown - the check must not depend on it."""
        s = _logon_script()
        self.assertNotIn("LastBootUpTime", s)
        self.assertIn("$hot -le 50", s)

    def test_attempt_counted_before_the_test_runs(self):
        """A crash during the test itself must still count, or a bad value could be tested forever."""
        s = _logon_script()
        cold = s[s.index("if ($v.coldboot_pending"):]
        self.assertLess(cold.index("coldboot_attempts = [int]$v.coldboot_attempts + 1"), cold.index("Run-Worker $stress"))
        self.assertEqual(cold.count("coldboot_attempts = [int]$v.coldboot_attempts + 1"), 1)

    def test_failure_makes_values_safer_and_three_strikes_end_at_factory(self):
        cold = _logon_script()
        cold = cold[cold.index("if ($v.coldboot_pending"):]
        self.assertIn("$rc -eq 2 -and", cold)
        self.assertIn("$rc -eq 4 -and", cold)
        self.assertIn("$v.coldboot_tool_errors", cold)
        self.assertIn("$v.uv_mv = [math]::Min(0, $v.uv_mv + 10)", cold)
        self.assertIn("$v.vram_mhz - 25", cold)
        self.assertIn("$v.coldboot_failures -ge 3", cold)
        self.assertIn("$v.last_apply = (Get-Date).ToString('o')", cold)   # its own driver reset is not healed twice

    def test_canary_covers_all_four_cold_stages(self):
        s = _logon_script()
        self.assertLess(s.index("New-Item -ItemType File -Path $canary"), s.index("if ($v.coldboot_pending"))
        self.assertLess(s.index("Run-Worker $stress"), s.rindex("Remove-Item -LiteralPath $canary"))

    def test_reset_removes_the_stress_copy(self):
        self.assertIn('"rdna4_stress.exe"):', _read("app_ui.py"))


class TestDriverProfiles(unittest.TestCase):
    """Switching on purpose between known AMD drivers restores that driver's own values (no +15 mV penalty)."""

    def test_known_driver_restores_its_values(self):
        s = _logon_script()
        self.assertIn("$v.driver_profiles.PSObject.Properties[$drvNow]", s)
        known = s[s.index("if ($prof) {"):s.index("$drvChanged = $true")]
        self.assertIn("$v.uv_mv = [int]$q.uv_mv", known)
        self.assertIn("} else {", known)                         # unknown driver -> still the safer values
        self.assertIn("$v.uv_mv + 15", known)

    def test_values_saved_per_driver_everywhere(self):
        s = _logon_script()
        self.assertNotIn("ConvertTo-Json | Set-Content", s)       # every save goes through SaveVals (depth + profile)
        self.assertGreaterEqual(s.count("SaveVals"), 5)          # definition + leaving driver + main + 2 cold-boot saves
        self.assertLess(s.index("function SaveVals"), s.index("$drvNow ="))

    def test_tuner_keeps_other_drivers_profiles(self):
        src = _read("autotuner.py")
        self.assertIn('profiles = dict(old["driver_profiles"])', src)
        self.assertIn('values["driver_profiles"] = profiles', src)


class TestLogonScriptRefresh(unittest.TestCase):
    """An installed older logon script is replaced at app start - no re-tuning needed after an update."""

    def test_marker_and_refresh(self):
        import autotuner
        self.assertIn("# logon-script " + autotuner.LOGON_SCRIPT_VERSION, autotuner.logon_script_text()[:300])
        self.assertNotIn("__DIR__", autotuner.logon_script_text())
        work = tempfile.mkdtemp(prefix="sst_work_")
        old = (os.name, autotuner.WORK_DIR, autotuner.BRIDGE_EXE, autotuner.STRESS_EXE_PATH)
        try:
            autotuner.WORK_DIR = work
            autotuner.BRIDGE_EXE = os.path.join(work, "rdna4_adlx_bridge.exe")
            autotuner.STRESS_EXE_PATH = os.path.join(work, "rdna4_stress.exe")
            os.name = "nt"
            os.makedirs(autotuner.SECURE_DIR, exist_ok=True)
            ps1 = os.path.join(autotuner.SECURE_DIR, "apply_sweetspot.ps1")
            if os.path.exists(ps1):
                os.remove(ps1)
            self.assertIsNone(autotuner.refresh_logon_script())          # no task installed -> nothing to do
            with open(ps1, "w", encoding="utf-8-sig") as f:
                f.write("# old v3.5.30 script\n")
            with open(os.path.join(work, "sweetspot_values.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            for exe in ("rdna4_adlx_bridge.exe", "rdna4_stress.exe"):
                with open(os.path.join(work, exe), "wb") as f:
                    f.write(b"MZ")
            self.assertIn("updated", autotuner.refresh_logon_script())
            with open(ps1, encoding="utf-8-sig") as f:
                self.assertIn("function SaveVals", f.read())
            self.assertTrue(os.path.exists(os.path.join(autotuner.SECURE_DIR, "rdna4_stress.exe")))
            self.assertIsNone(autotuner.refresh_logon_script())          # current version -> untouched
        finally:
            os.name, autotuner.WORK_DIR, autotuner.BRIDGE_EXE, autotuner.STRESS_EXE_PATH = old
            shutil.rmtree(work, ignore_errors=True)


class TestIcon(unittest.TestCase):
    def test_ico_has_small_and_large_sizes(self):
        with open(os.path.join(ROOT, "assets", "spawnitems.ico"), "rb") as f:
            data = f.read()
        reserved, typ, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual((reserved, typ), (0, 1))
        sizes = {(data[6 + 16 * i] or 256) for i in range(count)}
        self.assertTrue({16, 32, 48, 256} <= sizes, sizes)
        self.assertTrue(os.path.exists(os.path.join(ROOT, "assets", "spawnitems_256.png")))

    def test_app_sets_icon_and_taskbar_identity(self):
        src = _read("app_ui.py")
        names = {n.name for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}
        self.assertTrue({"_resource", "apply_app_icon"} <= names)
        self.assertIn("SetCurrentProcessExplicitAppUserModelID", src)
        self.assertLess(src.index("SetCurrentProcessExplicitAppUserModelID(\"SpawnItems"), src.rindex("apply_app_icon(root)"))

    def test_build_embeds_icon_and_ships_assets(self):
        b = _read("Build_Windows.bat")
        self.assertIn(r"--icon assets\spawnitems.ico", b)
        self.assertIn('--add-data "assets;assets"', b)
        for v in ("RES_BRIDGE", "RES_STRESS", "RES_AIPROBE"):
            self.assertIn("%" + v + "%", b)
        m = _read("make_version_info.py")
        self.assertIn('1 ICON "assets\\\\spawnitems.ico"', m)


class TestShortcutAndRelease(unittest.TestCase):
    def test_shortcut_file(self):
        s = _read("CREATE_DESKTOP_SHORTCUT.bat", newline="")
        self.assertIn("*.bat text eol=crlf", _read(".gitattributes"))   # cmd.exe misreads LF-only batch files
        if "\r\n" in s:                                          # (a checkout without .gitattributes may have LF)
            self.assertNotIn("\n", s.replace("\r\n", ""))
        self.assertIn("RX9070XT_SweetSpot_Tuner.exe", s)
        self.assertIn("$env:SST_DIR", s)                         # path via environment: apostrophes in folder names are safe
        self.assertIn("GetFolderPath('Desktop')", s)
        self.assertIn("GetFolderPath('Programs')", s)
        self.assertIn("WorkingDirectory", s)

    def test_publish_ships_shortcut_ci_and_assets(self):
        if not os.path.exists(os.path.join(ROOT, "Publish_GitLab.bat")):
            self.skipTest("Publish_GitLab.bat is a local tool, not part of the public repository")
        p = _read("Publish_GitLab.bat")
        self.assertIn(".gitlab-ci.yml .gitattributes CREATE_DESKTOP_SHORTCUT.bat", p)
        self.assertIn("'CREATE_DESKTOP_SHORTCUT.bat'", p)
        self.assertIn("tests assets)", p)

    def test_ci_file(self):
        c = _read(".gitlab-ci.yml")
        for job in ("unit_tests:", "build_windows:", "release:"):
            self.assertIn(job, c)
        self.assertIn("python -m unittest discover -s tests", c)
        self.assertNotIn("git push", c)                         # CI never pushes (no force-push anywhere)


if __name__ == "__main__":
    unittest.main()
