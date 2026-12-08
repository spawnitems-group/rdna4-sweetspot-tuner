"""v3.5.30: tests must never touch the real tuner files (tuner_debug.log, tuner_state.json, ...) next to the program.
Every test module imports this first; all output paths of autotuner / autotuner_linux point into a temp folder."""
import atexit
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TMP = tempfile.mkdtemp(prefix="sweetspot_tests_")
atexit.register(shutil.rmtree, TMP, True)

import autotuner  # noqa: E402
import autotuner_linux  # noqa: E402

for _mod in (autotuner, autotuner_linux):
    for _name in ("LOG_FILE", "STATE_FILE", "SUMMARY_PATH", "XML_PROFILE_PATH", "CHEATSHEET_PATH",
                  "AI_STRESS_RESULT", "TELEMETRY_CSV"):
        if hasattr(_mod, _name):
            setattr(_mod, _name, os.path.join(TMP, os.path.basename(getattr(_mod, _name))))
autotuner_linux.SYSTEMD_SERVICE_PATH = os.path.join(TMP, "rdna4-sweetspot.service")
autotuner_linux.PERSIST_DIR = os.path.join(TMP, "persist")
autotuner.SECURE_DIR = os.path.join(TMP, "secure")
