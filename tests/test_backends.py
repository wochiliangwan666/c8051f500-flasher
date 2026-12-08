import pytest

from c8051f500_flasher.backends import open_bus
from c8051f500_flasher.backends.python_can_bus import parse_kv
from c8051f500_flasher.backends.zlg import (
    ZLG_TIMING_8MHZ,
    setref_baud_value,
    uses_setreference,
)
from c8051f500_flasher.canbus import BackendError, BackendUnavailable, CanFrame
from c8051f500_flasher.config import AppConfig


def test_zlg_timing_table_is_8_mhz_sja1000():
    # 8 MHz / (BRP * quanta). 0x00/0x1C is BRP=1 and 16 quanta → 500 kbit/s.
    assert ZLG_TIMING_8MHZ[500_000] == (0x00, 0x1C)
    assert ZLG_TIMING_8MHZ[1_000_000] == (0x00, 0x14)
    assert ZLG_TIMING_8MHZ[250_000] == (0x01, 0x1C)
    assert ZLG_TIMING_8MHZ[125_000] == (0x03, 0x1C)


def test_missing_controlcan_is_a_clear_error(monkeypatch):
    monkeypatch.setenv("CONTROLCAN_PATH", "/nonexistent/libcontrolcan.so")
    cfg = AppConfig()
    cfg.backend = "zlg"
    with pytest.raises(BackendUnavailable, match="ControlCAN"):
        open_bus(cfg)


def test_socketcan_missing_interface():
    cfg = AppConfig()
    cfg.backend = "socketcan"
    cfg.channel = "can99"
    with pytest.raises(BackendError, match="CAN|can99"):
        open_bus(cfg)


def test_python_can_virtual_sends_a_frame():
    cfg = AppConfig()
    cfg.backend = "python-can"
    cfg.pythoncan_interface = "virtual"
    cfg.channel = "c8051f500-test"
    bus = open_bus(cfg)
    try:
        bus.send(CanFrame(0x0B1, bytes(8), False))
    finally:
        bus.close()


def test_slcan_missing_port():
    cfg = AppConfig()
    cfg.backend = "slcan"
    cfg.channel = "/dev/ttyUSB-not-real"
    with pytest.raises(BackendError, match="串口"):
        open_bus(cfg)


def test_parse_kv():
    assert parse_kv("device=0, tty_baudrate=115200, listen_only=true") == {
        "device": 0,
        "tty_baudrate": 115200,
        "listen_only": True,
    }


def test_usbcan_eu_uses_official_setreference_baud():
    assert uses_setreference(20)
    assert uses_setreference(21)
    assert not uses_setreference(4)
    assert setref_baud_value(1_000_000) == 0x060003
    assert setref_baud_value(500_000) == 0x060007
    assert setref_baud_value(250_000) == 0x1C0008
    assert setref_baud_value(125_000) == 0x1C0011


def test_usbcan_eu_calls_setreference_before_initcan(monkeypatch):
    import ctypes

    calls: list[tuple] = []

    class FakeLib:
        def VCI_OpenDevice(self, typ, index, reserved):
            calls.append(("open", typ, index))
            return 1

        def VCI_SetReference(self, typ, index, channel, ref, ptr):
            value = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint)).contents.value
            calls.append(("setref", typ, index, channel, ref, value))
            return 1

        def VCI_InitCAN(self, typ, index, channel, _cfg):
            calls.append(("init", typ, index, channel))
            return 1

        def VCI_StartCAN(self, typ, index, channel):
            calls.append(("start", typ, index, channel))
            return 1

        def VCI_ResetCAN(self, typ, index, channel):
            calls.append(("reset", typ, index, channel))
            return 1

        def VCI_CloseDevice(self, typ, index):
            calls.append(("close", typ, index))
            return 1

    monkeypatch.setattr("c8051f500_flasher.backends.zlg.load_controlcan", lambda: FakeLib())
    cfg = AppConfig()
    cfg.backend = "zlg"
    cfg.zlg_device_type = 20
    cfg.bitrate = 1_000_000
    bus = open_bus(cfg)
    try:
        names = [item[0] for item in calls]
        assert names[:4] == ["open", "setref", "init", "start"]
        assert ("setref", 20, 0, 0, 0, 0x060003) in calls
    finally:
        bus.close()
