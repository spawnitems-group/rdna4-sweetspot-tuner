"""Per-GPU named copies of the validated interchange format."""
from hashlib import sha256
from pathlib import Path
import unicodedata
import time
import uuid

from . import atomic, read, profile_data, decode_profile


class Library:
    def __init__(self, directory, device):
        self.device = device
        token = sha256(device.uid.encode()).hexdigest()[:20]
        self.root = Path(directory) / "profiles" / token

    @staticmethod
    def normalize(name):
        if not isinstance(name, str):
            raise ValueError("Ungültiger Profilname.")
        name = unicodedata.normalize("NFC", name.strip())
        if (not 1 <= len(name) <= 64 or name in (".", "..") or "/" in name or "\\" in name
                or any(unicodedata.category(c).startswith("C") for c in name)):
            raise ValueError("Bitte einen Profilnamen mit 1 bis 64 Zeichen ohne Schrägstriche angeben.")
        return name

    def path(self, name):
        return self.root / (sha256(self.normalize(name).encode()).hexdigest() + ".json")

    def read_item(self, path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Profil nicht gefunden.")
        data = read(path)
        if self.path(data.get("name")) != path or type(data.get("profile")) is not dict:
            raise ValueError("Ungültiges Bibliotheksprofil.")
        return data

    def names(self):
        result = []
        for path in self.root.glob("*.json"):
            try:
                result.append(self.read_item(path)["name"])
            except (OSError, ValueError, RecursionError):
                continue
        return sorted(result, key=str.casefold)

    def save(self, name, values):
        name = self.normalize(name)
        path = self.path(name)
        profile = profile_data(self.device, values)
        if self.root.is_symlink() or path.is_symlink():
            raise ValueError("Ungültiges Bibliotheksprofil.")
        versions = []
        if path.exists():
            previous = self.read_item(path)
            if previous["profile"] == profile:
                return
            versions = previous.get("versions", [])
            if not isinstance(versions, list):
                raise ValueError("Ungültiges Bibliotheksprofil.")
            entry = {"id": uuid.uuid4().hex, "time": previous.get("time", path.stat().st_mtime),
                     "profile": previous["profile"]}
            versions = [entry, *versions[:9]]
        atomic(path, {"name": name, "time": time.time(), "profile": profile, "versions": versions})

    def versions(self, name):
        data = self.read_item(self.path(name))
        versions = data.get("versions", [])
        if not isinstance(versions, list):
            raise ValueError("Ungültiges Bibliotheksprofil.")
        result = []
        for v in versions[:10]:
            if (not isinstance(v, dict) or type(v.get("id")) is not str or len(v["id"]) != 32
                    or type(v.get("time")) not in (int, float) or not isinstance(v.get("profile"), dict)):
                continue
            try:
                values = decode_profile(v["profile"], self.device)
            except (ValueError, KeyError, TypeError):
                continue
            result.append({"id": v["id"], "time": v["time"], "values": values})
        return result

    def load(self, name, revision=None):
        if revision is not None:
            for entry in self.versions(name):
                if entry["id"] == revision:
                    return entry["values"]
            raise ValueError("Profilversion nicht gefunden.")
        return decode_profile(self.read_item(self.path(name))["profile"], self.device)

    def delete(self, name):
        path = self.path(name)
        self.read_item(path)
        path.unlink()
