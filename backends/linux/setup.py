"""Installer for trusted local distributions. No dynamic module imports, shell or user-specified destinations."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

BASE = Path("usr/local/lib/sweetspot-amdgpu")
UNITS = Path("etc/systemd/system")
POLICY = Path("usr/share/polkit-1/actions")
SOCKET = "sweetspot-amdgpu.socket"
FILES = ("backends/__init__.py", "capabilities/__init__.py", "profiles/__init__.py",
         "backends/linux/__init__.py", "backends/linux/amdgpu.py", "backends/linux/health.py",
         "backends/linux/ipc.py", "backends/linux/worker.py")
TOOLS = ("/usr/bin/python3", "/usr/bin/systemctl", "/usr/bin/pkexec", "/usr/bin/pkcheck",
         "/usr/bin/journalctl")
SOURCE = Path(__file__).resolve().parents[2]


def manifest():
    paths = {name: BASE / name for name in FILES}
    for name in (SOCKET, "sweetspot-amdgpu@.service"):
        paths["backends/linux/" + name] = UNITS / name
    policy = "org.spawnitems.sweetspot.policy"
    paths["backends/linux/" + policy] = POLICY / policy
    return paths


def missing():
    absent = [p for p in TOOLS if not os.access(p, os.X_OK)]
    if not Path("/run/systemd/system").is_dir():
        absent.append("systemd")
    absent.extend(src for src in manifest() if not (SOURCE / src).is_file())
    return absent


def command(*args, check=True):
    return subprocess.run(["/usr/bin/systemctl", *args], check=check, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=30, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).returncode


def trusted(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022):
        raise RuntimeError(f"Unsicheres Installationsziel: {path}")


def install(source, root, run):
    # Initial install only. Existing identical assets are kept. Never overwrite local changes.
    payload = {}
    for rel, target in manifest().items():
        src = source / rel
        for item in (src, *src.parents):
            if item.is_symlink() or item.stat().st_mode & 0o022:
                raise RuntimeError(f"Unsichere Installationsquelle: {item}")
            if item == source:
                break
        if not src.is_file() or src.stat().st_size > 512 * 1024:
            raise RuntimeError(f"Installationsdatei ungültig: {rel}")
        content = src.read_bytes()
        dest = root / target
        for parent in reversed(dest.parents):
            if not parent.is_relative_to(root):
                continue
            if parent.exists() or parent.is_symlink():
                trusted(parent)
        if dest.exists() or dest.is_symlink():
            trusted(dest)
            if not dest.is_file() or dest.read_bytes() != content:
                raise RuntimeError(f"Bestehende Datei weicht ab. Bitte manuell aktualisieren: {dest}")
        else:
            payload[dest] = content
    active = run("is-active", "--quiet", SOCKET, check=False) == 0
    enabled = run("is-enabled", "--quiet", SOCKET, check=False) == 0
    if active and payload:
        raise RuntimeError("Der Dienst läuft bereits. Bitte zuerst die Installation prüfen.")
    created = []
    activating = False
    try:
        for dest, content in payload.items():
            dest.parent.mkdir(parents=True, mode=0o755, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
                temp = Path(f.name)
                try:
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
                    temp.chmod(0o644)
                    os.link(temp, dest)
                    created.append(dest)
                finally:
                    temp.unlink(missing_ok=True)
        run("daemon-reload")
        activating = True
        run("enable", "--now", SOCKET)
        run("is-active", "--quiet", SOCKET)
    except Exception as exc:
        incomplete = []

        def undo(*args):
            try:
                if run(*args, check=False):
                    incomplete.append(args[0])
            except (OSError, subprocess.SubprocessError):
                incomplete.append(args[0])

        if activating:
            if not active:
                undo("stop", SOCKET)
            if not enabled:
                undo("disable", SOCKET)
        for dest in reversed(created):
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                incomplete.append(str(dest))
        undo("daemon-reload")
        if incomplete:
            raise RuntimeError("Einrichtung fehlgeschlagen. Rücknahme prüfen: " + ", ".join(incomplete)) from exc
        raise


def main():
    if (sys.platform != "linux" or sys.argv[1:] != ["--install"] or os.geteuid() != 0
            or not sys.flags.isolated or not sys.flags.no_site or sys.version_info < (3, 10)):
        raise SystemExit("Use the SweetSpot setup assistant.")
    if missing():
        raise SystemExit("Fehlende Voraussetzungen: " + ", ".join(missing()))
    os.umask(0o022)
    install(SOURCE, Path("/"), command)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as err:
        raise SystemExit(str(err)) from err
