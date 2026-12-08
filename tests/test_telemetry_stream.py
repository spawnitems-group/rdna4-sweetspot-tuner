"""v3.5.30: a stalled or exited --monitor stream must not keep feeding its last value to the thermal guard."""
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate  # noqa: F401,E402
import autotuner  # noqa: E402

_REAL_POPEN = subprocess.Popen


def _popen_any_os(cmd, **kw):
    if os.name != "nt":
        kw.pop("creationflags", None)
    return _REAL_POPEN([sys.executable] + list(cmd), **kw)


class TelemetryStreamTest(unittest.TestCase):
    def test_exited_stream_is_not_fresh(self):
        fake = os.path.join(tempfile.mkdtemp(), "fake_bridge.py")
        with open(fake, "w", encoding="utf-8") as f:
            f.write('import json, time\nfor i in range(2):\n'
                    '    print(json.dumps({"gpu_mhz": 3000, "power_w": 250, "hotspot_c": 60}), flush=True)\n'
                    '    time.sleep(0.05)\n')
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        t = autotuner.RDNA4AutoTuner.__new__(autotuner.RDNA4AutoTuner)
        t.gpu_id = None
        t.note_telemetry = lambda d: None
        t.emit_telemetry = lambda **k: None
        with mock.patch.object(autotuner, "BRIDGE_EXE", fake), mock.patch.object(autotuner.subprocess, "Popen", _popen_any_os):
            s = t.smart_telemetry_stream(5, 50)
            self.assertIsNotNone(s)
            deadline = time.time() + 5
            while not s.drain() and time.time() < deadline:
                time.sleep(0.02)
            s._p.wait(timeout=5)
            time.sleep(0.1)
            self.assertFalse(s.fresh())
            self.assertIsNone(s.latest())
            s.close()


if __name__ == "__main__":
    unittest.main()
