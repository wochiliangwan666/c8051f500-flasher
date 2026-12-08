import threading

import pytest

from c8051f500_flasher.backends.simulate import SimulateBus
from c8051f500_flasher.config import AppConfig
from c8051f500_flasher.hexfile import parse_intel_hex, write_intel_hex
from c8051f500_flasher.image import build_image, signature_addresses
from c8051f500_flasher.protocol import BootloaderSession, Cancelled, ProtocolError, ResponseTimeout


def _cfg() -> AppConfig:
    cfg = AppConfig()
    cfg.reset_delay_s = 0
    cfg.first_response_timeout_s = 0.3
    cfg.timeout_s = 1
    cfg.erase_timeout_s = 1
    return cfg


def _image(cfg: AppConfig):
    data = {0x1000 + index: index & 0xFF for index in range(40)}
    data[0x1810] = 0x5A
    data[0xF9F4] = 0x09
    addrs = signature_addresses(cfg)
    values = (cfg.sig0, cfg.sig1, cfg.sig2, cfg.sig3)
    for address, value in zip(addrs, values):
        data[address] = value
    return build_image(parse_intel_hex(write_intel_hex(data)), cfg)


def _session(cfg: AppConfig):
    bus = SimulateBus(cfg)
    logs: list[str] = []
    session = BootloaderSession(bus, cfg, logs.append, lambda *_args: None, threading.Event())
    return bus, session, logs


def test_simulated_flash_matches_the_hex_and_the_documented_order():
    cfg = _cfg()
    image = _image(cfg)
    bus, session, logs = _session(cfg)
    session.flash(image)
    session.flash(image)

    memory = bus.target.memory
    for index in range(40):
        assert memory[0x1000 + index] == (index & 0xFF)
    assert memory[0x1810] == 0x5A
    assert memory[0xF9F4] == 0x09
    addrs = signature_addresses(cfg)
    values = (cfg.sig0, cfg.sig1, cfg.sig2, cfg.sig3)
    for address, value in zip(addrs, values):
        assert memory[address] == value
    assert memory[0x0000] == 0xFF
    assert memory[0x0FFF] == 0xFF
    assert memory[0xFA00] == 0xFF
    assert memory[0xFBFF] == 0xFF
    assert bus.target.erase_addrs[0] == 0xF800
    assert bus.target.history[:5] == [
        cfg.cmd_enter,
        cfg.cmd_enter,  # 补发一次，确保命令环已被寻址
        cfg.cmd_get_info,
        cfg.cmd_get_info,
        cfg.cmd_get_info,
    ]
    assert bus.target.history[-3:] == [cfg.cmd_write_sig, cfg.cmd_set_keys, cfg.cmd_reset]
    assert any("引导模式" in line for line in logs)
    assert any("TX  ID 0x0B1" in line and "90 01" in line for line in logs)
    assert any("TX  ID 0x1B1" in line for line in logs)
    assert any("RX  ID 0x2B1" in line for line in logs)


def test_crc_mismatch_does_not_write_the_signature(monkeypatch):
    cfg = _cfg()
    image = _image(cfg)
    bus, session, _logs = _session(cfg)
    monkeypatch.setattr("c8051f500_flasher.protocol.crc16", lambda *_args, **_kwargs: 0xFFFF)
    with pytest.raises(ProtocolError, match="CRC"):
        session.flash(image)
    sig0_addr, *_rest = signature_addresses(cfg)
    assert bus.target.memory[sig0_addr] == 0xFF
    assert cfg.cmd_write_sig not in bus.target.history


def test_read_info_reports_can_bootloader_and_the_configured_window():
    cfg = _cfg()
    bus, session, _logs = _session(cfg)
    text = session.read_info()
    assert "0x02" in text
    assert "CAN" in text
    assert "0x1000" in text
    assert "0xF9FF" in text
    assert bus.target.history == [
        cfg.cmd_enter,
        cfg.cmd_enter,  # 补发一次，确保命令环已被寻址
        cfg.cmd_get_info,
        cfg.cmd_get_info,
        cfg.cmd_get_info,
    ]


def test_mute_bus_times_out():
    class Mute:
        def send(self, _frame):
            return None

        def recv(self, timeout):
            return None

        def close(self):
            return None

    cfg = _cfg()
    cfg.first_response_timeout_s = 0.05
    cfg.reset_delay_s = 0
    cfg.timeout_s = 0.05
    session = BootloaderSession(Mute(), cfg, lambda _line: None, lambda *_args: None, threading.Event())
    with pytest.raises(ResponseTimeout):
        session.enter_bootloader()


def test_cancel_stops_before_erase():
    cfg = _cfg()
    image = _image(cfg)
    bus, session, _logs = _session(cfg)
    session.cancel.set()
    with pytest.raises(Cancelled):
        session.flash(image)
    assert bus.target.erase_addrs == []
    assert bus.target.memory[0x1000] == 0xFF


def test_eight_byte_writes_program_a_page():
    cfg = _cfg()
    assert cfg.buffer_size == 8
    image = _image(cfg)
    bus, session, _logs = _session(cfg)
    session.flash(image)
    assert bus.target.memory[0x1000] == 0
    assert bus.target.memory[0x1000 + 39] == 39


def test_keep_in_bootloader_skips_reset_and_allows_back_to_back_burns():
    """连续烧录：不发送 0x98，器件留在引导程序，可以立刻再烧一轮。"""
    cfg = _cfg()
    image = _image(cfg)
    bus, session, logs = _session(cfg)

    session.flash(image, keep_in_bootloader=True)

    assert cfg.cmd_reset not in bus.target.history
    assert bus.target.history[-1] == cfg.cmd_set_keys
    assert any("连续烧录" in line for line in logs)

    # 器件还停在引导程序：第二轮不需要重新上电，直接就能再进引导并烧写。
    session.flash(image, keep_in_bootloader=True)

    assert bus.target.history.count(cfg.cmd_reset) == 0
    addrs = signature_addresses(cfg)
    assert bus.target.memory[addrs[0]] == cfg.sig0


def test_flash_proceeds_when_the_info_block_is_not_answered():
    """0x91 没应答也不该挡住烧写：信息块只用于核对，烧写用本机配置。"""
    cfg = _cfg()
    image = _image(cfg)
    bus, session, logs = _session(cfg)
    inner_send = bus.send

    def send(frame):
        if frame.data and frame.data[0] == cfg.cmd_get_info:
            return
        return inner_send(frame)

    bus.send = send
    session.flash(image)

    assert any("跳过它" in line for line in logs)
    assert bus.target.memory[0x1000] == 0
    assert bus.target.memory[0x1000 + 39] == 39


def test_run_application_enters_bl_first_then_resets():
    cfg = _cfg()
    bus, session, _logs = _session(cfg)
    session.run_application()
    # 目标只认在“已寻址”状态下的 0x98，所以必须先发 0x90 0x01 再发 0x98。
    assert bus.target.history[-2:] == [cfg.cmd_enter, cfg.cmd_reset]
