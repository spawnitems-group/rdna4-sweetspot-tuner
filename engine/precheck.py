"""Read-only process check. Never suspend or terminate third-party software."""
import csv
import os
from pathlib import Path
import subprocess

CONFLICTS = frozenset(("msiafterburner", "radeontuner", "moreclocktool", "morepowertool",
                       "gputweak", "trixx", "corectrl", "lact", "lactd", "rdna4_stress",
                       "furmark", "furmark_gui", "occt", "rtss"))
OTHER_LOAD = frozenset(("capframex", "obs", "obs64", "streamlabs obs", "medal", "wallpaper64",
                        "wallpaper32", "ollama", "llama-server", "llama-cli", "blender", "lm studio",
                        "fancontrol", "hwinfo64", "hwinfo32", "gamescope", "mangohud"))


def running():
    if os.name == "nt":
        tasklist = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
        result = subprocess.run([str(tasklist), "/fo", "csv", "/nh"], timeout=4, check=True,
                                capture_output=True, text=True, errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW)
        return {r[0].lower().removesuffix(".exe") for r in csv.reader(result.stdout.splitlines()) if r}
    names = set()
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            names.add(path.read_text(errors="replace").strip().lower())
        except OSError:
            continue
    return names


def check(emit):
    try:
        names = running()
    except (OSError, KeyError, subprocess.SubprocessError):
        emit("log", message="Programmliste nicht lesbar. Bitte andere Tuner und Spiele schließen.")
        return None
    if names & CONFLICTS:
        raise RuntimeError("Bitte diese Programme vor dem Test schließen: " + ", ".join(sorted(names & CONFLICTS)))
    if names & OTHER_LOAD:
        emit("log", message="Mögliche Hintergrundlast: " + ", ".join(sorted(names & OTHER_LOAD)))
    return names & OTHER_LOAD
