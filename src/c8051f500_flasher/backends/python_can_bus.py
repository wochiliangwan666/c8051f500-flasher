"""python-can, used for adapters that already have a backend in that library.

Tested import names in python-can 4.6: ``socketcan``, ``slcan``, ``pcan``,
``gs_usb`` (candleLight), ``canalystii`` (CANalyst-II, via the separate
``canalystii`` package and the vendor ControlCAN library), and ``virtual``.
PCAN needs the PEAK driver. ``gs_usb`` needs pyusb. ``canalystii`` needs
``pip install canalystii`` and ControlCAN.dll / libcontrolcan.so on the loader
path. Extra constructor arguments can be typed as ``key=value`` pairs.
"""

from __future__ import annotations

from ..canbus import BackendError, BackendUnavailable, CanFrame
from ..config import AppConfig


def parse_kv(text: str) -> dict:
    extra: dict = {}
    for part in text.split(","):
        item = part.strip()
        if not item:
            continue
        if "=" not in item:
            raise BackendError(f"额外参数需要 key=value，不能是 {item!r}")
        key, value = item.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.lower() in {"true", "false"}:
            extra[key] = value.lower() == "true"
        else:
            try:
                extra[key] = int(value, 0)
            except ValueError:
                extra[key] = value
    return extra


class PythonCanBus:
    def __init__(self, cfg: AppConfig) -> None:
        try:
            import can
        except ImportError as exc:
            raise BackendUnavailable("未安装 python-can。请执行 pip install python-can。") from exc
        interface = cfg.pythoncan_interface.strip() or "socketcan"
        channel: object = cfg.channel.strip()
        if interface in {"gs_usb", "canalystii"} and str(channel).isdigit():
            channel = int(str(channel))
        kwargs: dict = {"bitrate": cfg.bitrate}
        if interface in {"slcan", "serial", "robotell", "seeedstudio"}:
            kwargs["tty_baudrate"] = cfg.tty_baudrate
        try:
            kwargs.update(parse_kv(cfg.pythoncan_extra))
            self._bus = can.Bus(interface=interface, channel=channel, **kwargs)
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(
                f"python-can 无法打开 {interface} / {channel}：{exc}。"
                "PCAN 需要 PEAK 驱动；candleLight 需要 gs_usb 和 pyusb；"
                "CANalyst-II 需要 canalystii 包和周立功 ControlCAN 库。"
            ) from exc

    def send(self, frame: CanFrame) -> None:
        import can

        message = can.Message(
            arbitration_id=frame.arbitration_id,
            data=frame.data,
            is_extended_id=frame.extended,
        )
        try:
            self._bus.send(message, timeout=1.0)
        except Exception as exc:
            raise BackendError(f"python-can 发送失败：{exc}") from exc

    def recv(self, timeout: float) -> CanFrame | None:
        try:
            message = self._bus.recv(timeout=timeout if timeout > 0 else 0)
        except Exception as exc:
            raise BackendError(f"python-can 接收失败：{exc}") from exc
        if message is None:
            return None
        return CanFrame(message.arbitration_id, bytes(message.data), bool(message.is_extended_id))

    def close(self) -> None:
        self._bus.shutdown()