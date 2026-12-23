"""Bounded kernel journal inspection. No access is a failure, never an all-clear."""
import json
import re
import subprocess
import time

FAULT = re.compile(r"GPU (?:reset|hang|fault)|ring .+? (?:timed ?out|timeout)|amdgpu_job_timedout"
                   r"|VM_L2_PROTECTION_FAULT|GPU recovery|GPU page fault|(?:MES|SMU).*(?:timed ?out|timeout)", re.I)


def check_journal(since: float) -> None:
    if not 0 < since <= time.time():
        raise RuntimeError("Systemzeit während des Laufs geändert.")
    # Fetch at least one entry even on idle hosts. A successful exit with no kernel entries
    # can also mean the caller only has permission to read the user's own journal.
    for count in (32, 1024):
        try:
            result = subprocess.run(
                ["/usr/bin/journalctl", "-k", "-b", "--no-pager", "-o", "json", "--output-fields=MESSAGE", "-n", str(count)],
                text=True, capture_output=True, timeout=4, check=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
            lines = result.stdout.splitlines()
            if result.stderr.strip() or not lines:
                raise ValueError("unavailable")
            oldest = None
            for line in lines:
                event = json.loads(line)
                stamp = int(event["__REALTIME_TIMESTAMP"]) / 1e6
                oldest = stamp if oldest is None else min(oldest, stamp)
                if stamp < since:
                    continue
                message = event["MESSAGE"]
                if isinstance(message, list):
                    message = bytes(message).decode("utf-8", "replace")
                if not isinstance(message, str):
                    raise ValueError("incomplete")
                # Some scheduler faults do not carry a PCI slot. Stop on any amdgpu reset.
                if ("amdgpu" in message.lower() or "[drm]" in message.lower()) and FAULT.search(message):
                    raise RuntimeError("AMDGPU-Reset, Hänger oder GPU-Fehler im Kernel-Journal.")
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            raise RuntimeError("Kernel-Journal nicht überprüfbar. Leserechte mit journalctl -k -b -n 1 prüfen.") from error
        if oldest <= since:
            return
    raise RuntimeError("Kernel-Journal unvollständig. Der Testzeitraum ist nicht abgedeckt.")
