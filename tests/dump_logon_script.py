"""v3.5.33: writes the Windows sign-in script (apply_sweetspot.ps1) exactly as the tuner installs it, for the PowerShell
syntax check (tests/check_ps_syntax.ps1 - run by verify.ps1 on Windows and by GitLab CI in a PowerShell container).
Usage: python tests/dump_logon_script.py <out.ps1>"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate  # noqa: F401,E402  (folders point into a temp folder)
import autotuner  # noqa: E402

with open(sys.argv[1], "w", encoding="utf-8-sig") as f:
    f.write(autotuner.logon_script_text())
print(f"written: {sys.argv[1]} (logon-script {autotuner.LOGON_SCRIPT_VERSION})")
