"""Linux SocketCAN. The interface must already be up (``ip link set can0 up``).

SLCAN adapters that the kernel has attached with ``slcand`` also appear here.
This backend does not call ``ip link``; changing the bitrate is a privileged
host setup step and is documented in the README.
"""

from __future__ import annotations

import socket
import struct
import sys
import time

from ..canbus import BackendError, CanFrame
from ..config import AppConfig

_CAN_FRAME = struct.Struct("=IB3x8s")
_CAN_EFF_FLAG = 0x80000000
_CAN_ERR_FLAG = 0x20000000
_SOL_CAN_RAW = 101
_CAN_RAW_FILTER = 1


class SocketCanBus:
    def __init__(self, cfg: AppConfig) -> None:
        if sys.platform != "linux":
            raise BackendError("SocketCAN 只能在 Linux 上使用。Windows 请改用 python-can 的 pcan，或周立功后端。")
        if not hasattr(socket, "AF_CAN"):
            raise BackendError("这份 Python 没有编译 AF_CAN，不能打开 SocketCAN。")
        channel = cfg.channel.strip() or "can0"
        try:
            self._sock = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        except OSError as exc:
            raise BackendError(
                "内核没有提供 SocketCAN（Address family not supported）。"
                "需要 CONFIG_CAN 以及对应的适配器驱动，或改用 SLCAN / python-can / 仿真。"
            ) from exc
        self._install_filter(cfg)
        try:
            self._sock.bind((channel,))
        except OSError as exc:
            self._sock.close()
            raise BackendError(
                f"无法绑定 SocketCAN 接口 {channel}：{exc}。"
                f"请先执行：sudo ip link set {channel} up type can bitrate {cfg.bitrate}"
            ) from exc

    def _install_filter(self, cfg: AppConfig) -> None:
        ident = cfg.device_id | (_CAN_EFF_FLAG if cfg.extended else 0)
        mask = _CAN_EFF_FLAG | (0x1FFFFFFF if cfg.extended else 0x7FF)
        packed = struct.pack("=II", ident, mask)
        try:
            self._sock.setsockopt(_SOL_CAN_RAW, _CAN_RAW_FILTER, packed)
        except OSError:
            pass

    def send(self, frame: CanFrame) -> None:
        ident = frame.arbitration_id
        if frame.extended:
            ident |= _CAN_EFF_FLAG
        payload = frame.data.ljust(8, b"\x00")[:8]
        try:
            self._sock.send(_CAN_FRAME.pack(ident, len(frame.data), payload))
        except OSError as exc:
            raise BackendError(f"SocketCAN 发送失败：{exc}") from exc

    def recv(self, timeout: float) -> CanFrame | None:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._sock.settimeout(remaining)
            try:
                raw = self._sock.recv(16)
            except socket.timeout:
                return None
            except OSError as exc:
                raise BackendError(f"SocketCAN 接收失败：{exc}") from exc
            ident, dlc, data = _CAN_FRAME.unpack(raw)
            if ident & _CAN_ERR_FLAG:
                continue
            extended = bool(ident & _CAN_EFF_FLAG)
            mask = 0x1FFFFFFF if extended else 0x7FF
            return CanFrame(ident & mask, data[:dlc], extended)

    def close(self) -> None:
        self._sock.close()