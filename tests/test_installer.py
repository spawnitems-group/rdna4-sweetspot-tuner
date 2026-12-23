"""Installer tests never use the live filesystem destinations or invoke pkexec."""
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

from backends.linux import setup


@unittest.skipUnless(sys.platform == "linux", "Linux file modes")
class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root, self.source = Path(temp.name) / "system", Path(temp.name) / "pkg"
        self.root.mkdir(mode=0o755)
        self.called = []
        for rel in setup.manifest():
            file = self.source / rel
            file.parent.mkdir(parents=True, mode=0o755, exist_ok=True)
            shutil.copyfile(setup.SOURCE / rel, file)
            file.chmod(0o644)

    def fake(self, *args, check=True):
        self.called.append(args)
        return int(not check and args[0].startswith("is-"))

    def test_exact_files_no_overwrite(self):
        setup.install(self.source, self.root, self.fake)
        self.assertIn(("enable", "--now", setup.SOCKET), self.called)
        self.assertEqual({p.relative_to(self.root) for p in self.root.rglob("*") if p.is_file()},
                         set(setup.manifest().values()))
        for rel, target in setup.manifest().items():
            file = self.root / target
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o644)
            self.assertEqual(file.read_bytes(), (self.source / rel).read_bytes())
        file.write_text("custom")
        with self.assertRaises(RuntimeError):
            setup.install(self.source, self.root, self.fake)
        self.assertEqual(file.read_text(), "custom")

    def test_refuse_symlink_dest_or_source(self):
        path = self.root / "usr"
        path.symlink_to(self.source)
        with self.assertRaises(RuntimeError):
            setup.install(self.source, self.root, self.fake)
        path.unlink()
        (self.source / "profiles").chmod(0o777)
        with self.assertRaises(RuntimeError):
            setup.install(self.source, self.root, self.fake)
        self.assertFalse(self.called)

    def test_partial_install_rollback(self):
        def fake(*args, check=True):
            if args[0] == "enable":
                raise subprocess.CalledProcessError(1, args)
            return self.fake(*args, check=check)

        with self.assertRaises(subprocess.CalledProcessError):
            setup.install(self.source, self.root, fake)
        self.assertFalse([p for p in self.root.rglob("*") if p.is_file()])
        self.assertIn(("disable", setup.SOCKET), self.called)
        self.assertIn(("stop", setup.SOCKET), self.called)

    def test_rollback_timeout_reports_leftovers(self):
        def fake(*args, check=True):
            if args[0] in ("enable", "stop"):
                raise subprocess.TimeoutExpired(args, 1)
            return self.fake(*args, check=check)

        with self.assertRaisesRegex(RuntimeError, "Rücknahme prüfen"):
            setup.install(self.source, self.root, fake)
        self.assertFalse([p for p in self.root.rglob("*") if p.is_file()])
        self.assertIn(("disable", setup.SOCKET), self.called)
