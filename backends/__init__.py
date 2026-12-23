"""One synchronous hardware owner per device. No UI or policy in the drivers."""
from typing import Protocol
import sys
from pathlib import Path
from capabilities import Device

if getattr(sys, "frozen", False):
    BIN = Path(sys.executable).parent
else:
    BIN = Path(__file__).resolve().parents[1]
    if sys.platform == "win32" and (BIN / "dist" / "SweetSpot").is_dir():
        BIN = BIN / "dist" / "SweetSpot"


class SensorDelay(RuntimeError):
    """No reading arrived in time. Says nothing about the GPU; a load test may be repeated."""


class Hardware(Protocol):
    def describe(self) -> Device: ...
    def sample(self) -> dict: ...
    def snapshot(self) -> dict: ...
    def apply(self, values: dict) -> None: ...
    def restore(self, snapshot: dict) -> None: ...
    def reset(self) -> None: ...
    def check_health(self, since: float) -> None: ...
    def close(self) -> None: ...


def platform_driver():
    if sys.platform == "win32":
        from . import windows as driver
    elif sys.platform == "linux":
        from . import linux as driver
    else:
        raise RuntimeError("Für dieses Betriebssystem ist nur --dry-run verfügbar.")
    return driver


def connect(gpu=None, mock=None):
    if mock is not None:
        from .mock import Backend
        return Backend(mock)
    return platform_driver().Backend(gpu)
