"""Open the CAN backend named by ``AppConfig.backend``."""

from __future__ import annotations

from ..canbus import CanBus
from ..config import AppConfig


def open_bus(cfg: AppConfig) -> CanBus:
    cfg.validate()
    if cfg.backend == "simulate":
        from .simulate import SimulateBus

        return SimulateBus(cfg)
    if cfg.backend == "socketcan":
        from .socketcan import SocketCanBus

        return SocketCanBus(cfg)
    if cfg.backend == "slcan":
        from .slcan import SlcanBus

        return SlcanBus(cfg)
    if cfg.backend == "python-can":
        from .python_can_bus import PythonCanBus

        return PythonCanBus(cfg)
    if cfg.backend == "zlg":
        from .zlg import ZlgBus

        return ZlgBus(cfg)
    raise RuntimeError(f"未知后端 {cfg.backend}")