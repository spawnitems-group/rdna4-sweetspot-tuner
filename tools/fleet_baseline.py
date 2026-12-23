"""Load the immutable 4.2 search and its dependencies in a private module tree.

No ZIP extraction, global import-path changes, native drivers or verifier calls.
The package hash is pinned independently of later dist/SHA256SUMS.txt files.
"""
from builtins import __import__ as _import
import builtins
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from io import BytesIO
from pathlib import Path
import sys
from types import ModuleType
from zipfile import ZipFile


def source_path(root):
    """Source distributions may omit dist. Never mask a damaged local archive."""
    local = root / "dist" / "SweetSpot-v4.2.0-source.zip"
    if local.exists() or local.is_symlink():
        return local
    return root / "tools" / "baselines" / local.name


SOURCE42 = source_path(Path(__file__).resolve().parents[1])
SHA256_42 = "176418a311886dccd206244acc567019da79df0fc4ee42d7bb39432458d25681"
_PRIVATE = "_sweetspot_fleet_420"
# Explicitly load only modules used by the search. Even positive(), device
# validation, and generation policies must come from the historical release.
_MODULES = ("capabilities", "backends", "gpu_evidence", "engine",
            "engine.probe", "engine.evidence", "engine.options", "engine.search")
_PACKAGES = {"capabilities", "backends", "engine"}


@dataclass(frozen=True)
class Kernel:
    version: str
    search: ModuleType
    options: ModuleType
    capabilities: ModuleType

    def device(self, device):
        """Create an independent copy using this release's actual driver types."""
        controls = {key: self.capabilities.Limit(x.low, x.high, x.step, x.current, x.default, x.mode)
                    for key, x in device.controls.items()}
        return self.capabilities.Device(device.uid, device.name, device.bus, device.generation, controls,
                                        device.notes, device.fan, device.timing)


def current():
    import capabilities
    from engine import options, search
    return Kernel("4.3", search, options, capabilities)


def _private_import(name, globals=None, locals=None, fromlist=(), level=0):
    # The archived probe and HAL use three absolute application imports.
    # Preserve ordinary relative imports and all Python standard library imports.
    if not level and name in ("capabilities", "backends", "gpu_evidence"):
        return sys.modules[_PRIVATE + "." + name]
    return _import(name, globals, locals, fromlist, level)


def verified_source(path):
    payload = Path(path).read_bytes()
    if hashlib.sha256(payload).hexdigest() != SHA256_42:
        raise ValueError("Das Quellarchiv 4.2.0 stimmt nicht mit der Prüfsumme überein. / Wrong 4.2.0 archive checksum.")
    return payload


@lru_cache(maxsize=1)
def baseline(path=SOURCE42):
    """Call once per process before any comparison. Never fall back to the current source."""
    source = verified_source(path)
    if _PRIVATE in sys.modules:
        root = sys.modules[_PRIVATE]
        return Kernel("4.2", root.engine.search, root.engine.options, root.capabilities)
    root = ModuleType(_PRIVATE)
    root.__path__ = []
    sys.modules[_PRIVATE] = root
    loaded = [_PRIVATE]
    try:
        with ZipFile(BytesIO(source)) as archive:
            for name in _MODULES:
                package = name in _PACKAGES
                member = "SweetSpot/" + name.replace(".", "/") + ("/__init__.py" if package else ".py")
                qualified = _PRIVATE + "." + name
                parent, _, child = qualified.rpartition(".")
                module = ModuleType(qualified)
                module.__file__ = str(Path(path) / member)
                module.__package__ = qualified if package else parent
                if package:
                    module.__path__ = []
                module.__builtins__ = dict(vars(builtins), __import__=_private_import)
                sys.modules[qualified] = module
                loaded.append(qualified)
                setattr(sys.modules[parent], child, module)
                # Execute only the named members of the verified in-memory bytes.
                exec(compile(archive.read(member), module.__file__, "exec"), vars(module))
    except BaseException:
        for name in reversed(loaded):
            sys.modules.pop(name, None)
        raise
    return Kernel("4.2", root.engine.search, root.engine.options, root.capabilities)
