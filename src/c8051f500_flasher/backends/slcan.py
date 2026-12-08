"""Lawicel SLCAN over a serial port (many USB-CAN dongles, including some candleLight builds).

Bitrate codes follow the SLCAN ``S`` command. The serial baud rate is the
USB-UART rate (default 115200), not the CAN bitrate. Adapters that reset when
the port opens may need a moment; ``reset_delay`` is not applied here, but the
open sequence waits for each command acknowledgement.
"""

from __future__ import annotations

import time
from collections import deque

from ..canbus import BackendError, BackendUnavailable, CanFrame
from ..config import AppConfig

# Lawicel S0–S8. These are CAN bitrates, selected after the port is open.
_SLCAN_CODE = {
    10_000: "0",
    20_000: "1",
    50_000: "2",
    100_000: "3",
    125_000: "4",
    250_000: "5",
    500_000: "6",
    800_000: "7",
    1_000_000: "8",
}


class SlcanBus:
    def __init__(self, cfg: AppConfig) -> None:
        try:
            import serial
        except ImportError as exc:
            raise BackendUnavailable("未安装 pyserial。请执行 pip install pyserial。") from exc
        code = _SLCAN_CODE.get(cfg.bitrate)
        if code is None:
            supported = ", ".join(str(item) for item in sorted(_SLCAN_CODE))
            raise BackendError(f"SLCAN 不支持波特率 {cfg.bitrate}。可选：{supported}。")
        channel = cfg.channel.strip()
        if not channel:
            raise BackendError("请填写串口，例如 /dev/ttyUSB0 或 COM3。")
        try:
            self._ser = serial.Serial(channel, baudrate=cfg.tty_baudrate, timeout=0.05)
        except Exception as exc:
            raise BackendError(f"无法打开串口 {channel}：{exc}") from exc
        self._rx: deque[CanFrame] = deque()
        try:
            self._command(b"C")
            time.sleep(0.05)
            self._ser.reset_input_buffer()
            self._command(f"S{code}".encode())
            self._command(b"O")
        except Exception:
            self._ser.close()
            raise

    def send(self, frame: CanFrame) -> None:
        prefix = "T" if frame.extended else "t"
        width = 8 if frame.extended else 3
        ident = f"{frame.arbitration_id:0{width}X}"
        body = frame.data.hex().upper()
        self._ser.write(f"{prefix}{ident}{len(frame.data):X}{body}\r".encode("ascii"))
        self._take_tx_ack()

    def recv(self, timeout: float) -> CanFrame | None:
        if self._rx:
            return self._rx.popleft()
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            self._ser.timeout = max(0.01, deadline - time.monotonic())
            line = self._read_line()
            frame = _parse_line(line)
            if frame is not None:
                return frame
        return None

    def close(self) -> None:
        try:
            self._ser.write(b"C\r")
        except Exception:
            pass
        self._ser.close()

    def _command(self, payload: bytes) -> None:
        self._ser.write(payload + b"\r")
        self._ser.timeout = 0.3
        line = self._read_line()
        if line.startswith(b"\x07"):
            raise BackendError(f"SLCAN 拒绝命令 {payload!r}")

    def _take_tx_ack(self) -> None:
        self._ser.timeout = 0.2
        line = self._read_line()
        if line.startswith(b"\x07"):
            raise BackendError("SLCAN 发送被适配器拒绝")
        frame = _parse_line(line)
        if frame is not None:
            self._rx.append(frame)

    def _read_line(self) -> bytes:
        raw = self._ser.read_until(b"\r")
        return raw.strip(b"\r\n \t")


def _parse_line(line: bytes) -> CanFrame | None:
    if not line or line[:1] in (b"z", b"Z", b"\x07"):
        return None
    kind = line[:1]
    if kind not in (b"t", b"T"):
        return None
    text = line.decode("ascii", errors="strict")
    extended = text[0] == "T"
    id_len = 8 if extended else 3
    if len(text) < 1 + id_len + 1:
        return None
    ident = int(text[1 : 1 + id_len], 16)
    dlc = int(text[1 + id_len], 16)
    data_hex = text[2 + id_len : 2 + id_len + dlc * 2]
    return CanFrame(ident, bytes.fromhex(data_hex), extended)