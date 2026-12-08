"""CAN frame type and the small set of errors every backend shares."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class CanError(Exception):
    """Base class for adapter and link errors."""


class BackendUnavailable(CanError):
    """The selected backend cannot run on this machine."""


class BackendError(CanError):
    """The adapter was selected but open, send or receive failed."""


@dataclass(frozen=True)
class CanFrame:
    arbitration_id: int
    data: bytes
    extended: bool = False

    def __post_init__(self) -> None:
        if not 0 <= len(self.data) <= 8:
            raise ValueError("CAN 经典帧最多 8 个数据字节")


class CanBus(Protocol):
    def send(self, frame: CanFrame) -> None: ...

    def recv(self, timeout: float) -> CanFrame | None: ...

    def close(self) -> None: ...


class LoggingBus:
    """Log every frame, then forward it. ``recv`` returning None is a timeout."""

    def __init__(self, inner: CanBus, log) -> None:
        self.inner = inner
        self.log = log

    def send(self, frame: CanFrame) -> None:
        self.log(
            f"TX  ID 0x{frame.arbitration_id:03X}  DLC {len(frame.data)}  "
            f"{frame.data.hex(' ').upper()}"
        )
        self.inner.send(frame)

    def recv(self, timeout: float) -> CanFrame | None:
        frame = self.inner.recv(timeout)
        if frame is not None:
            self.log(
                f"RX  ID 0x{frame.arbitration_id:03X}  DLC {len(frame.data)}  "
                f"{frame.data.hex(' ').upper()}"
            )
        return frame

    def close(self) -> None:
        self.inner.close()