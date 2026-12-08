"""v3.5.30: the AI test pack is checked against the SHA-256 list in each wheel's RECORD (no network needed)."""
import base64
import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate  # noqa: F401,E402
import ai_pack  # noqa: E402


def _h(data):
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _wheel(files, corrupt=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        rec = []
        for n, data in files.items():
            z.writestr(n, data if n != corrupt else data + b"x")
            rec.append(f"{n},sha256={_h(data)},{len(data)}")
        z.writestr("pkg-1.0.dist-info/RECORD", "\n".join(rec) + "\n")
    return buf.getvalue()


class AiPackHashTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._orig = (ai_pack._wheel_url, ai_pack._HttpRange, ai_pack._selection)
        open(ai_pack.probe_exe(self.dir), "wb").close()

    def tearDown(self):
        ai_pack._wheel_url, ai_pack._HttpRange, ai_pack._selection = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    def _install(self, corrupt=None):
        whl = _wheel({"lib/a.dll": b"AAAA", "lib/b.dll": b"BBBB"}, corrupt)
        ai_pack._wheel_url = lambda pkg, plat: "mem://" + pkg
        ai_pack._HttpRange = lambda url, counter: io.BytesIO(whl)
        ai_pack._selection = lambda arch, windows: [("pkg", lambda n: n.startswith("lib/"))]
        return ai_pack.install(self.dir, "AMD Radeon RX 9070 XT", log=lambda m: None)

    def test_good_pack_is_ready_and_tamper_is_detected(self):
        ok, msg = self._install()
        self.assertTrue(ok, msg)
        self.assertTrue(ai_pack.ready(self.dir, "AMD Radeon RX 9070 XT"))
        with open(os.path.join(ai_pack.pack_dir(self.dir), "lib", "a.dll"), "ab") as f:
            f.write(b"evil")
        self.assertFalse(ai_pack.ready(self.dir, "AMD Radeon RX 9070 XT"))

    def test_download_not_matching_record_is_rejected(self):
        ok, msg = self._install(corrupt="lib/b.dll")
        self.assertFalse(ok)
        self.assertIn("SHA-256", msg)
        self.assertFalse(os.path.exists(ai_pack.pack_dir(self.dir)))


if __name__ == "__main__":
    unittest.main()
