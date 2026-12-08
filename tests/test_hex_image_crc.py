import pytest

from c8051f500_flasher.config import AppConfig, ConfigError
from c8051f500_flasher.crc16 import PRESETS, crc16
from c8051f500_flasher.hexfile import HexError, parse_intel_hex, write_intel_hex
from c8051f500_flasher.image import ImageError, build_image


def test_checksum_and_roundtrip():
    parsed = parse_intel_hex(":01000000AA55\n:00000001FF\n")
    assert parsed.data == {0: 0xAA}
    assert parsed.record_count == 2
    again = parse_intel_hex(write_intel_hex({0x1000: 0x02, 0x0401: 0x00, 0xF9F4: 0x09}))
    assert again.data[0x1000] == 0x02
    assert again.data[0xF9F4] == 0x09
    assert ":02000004" not in write_intel_hex({0x1000: 1})


def test_bad_checksum_and_missing_eof():
    with pytest.raises(HexError, match="校验和"):
        parse_intel_hex(":01000000AA00\n:00000001FF\n")
    with pytest.raises(HexError, match="EOF"):
        parse_intel_hex(":01000000AA55\n")


def test_extended_linear_address_is_rejected_for_this_mcu():
    # Type 04 sets the upper 16 bits. 0x10000 is outside the F500 code space.
    text = ":020000040001F9\n:01000000AA55\n:00000001FF\n"
    parsed = parse_intel_hex(text)
    assert 0x10000 in parsed.data
    with pytest.raises(ImageError, match="64 KB"):
        build_image(parsed, AppConfig())


def test_bootloader_region_is_refused():
    parsed = parse_intel_hex(write_intel_hex({0x0000: 0x02, 0x0600: 0x22}))
    with pytest.raises(ImageError, match="应用区"):
        build_image(parsed, AppConfig())


def test_signature_bytes_are_stripped_from_the_page():
    data = {0x1000: 0xA5, 0xF9F4: 0x11, 0xF9FC: 0x1B, 0xF9FD: 0xA5, 0xF9FE: 0xC2, 0xF9FF: 0x3D}
    image = build_image(parse_intel_hex(write_intel_hex(data)), AppConfig())
    assert image.signature_from_file == (0x3D, 0xC2, 0xA5, 0x1B)
    assert [page.address for page in image.pages] == [0x1000, 0xF800]
    signature_page = image.pages[1].data
    assert signature_page[0xF9F4 - 0xF800] == 0x11
    assert signature_page[0xF9FC - 0xF800] == 0xFF
    assert signature_page[0xF9FD - 0xF800] == 0xFF
    assert signature_page[0xF9FE - 0xF800] == 0xFF
    assert signature_page[0xF9FF - 0xF800] == 0xFF
    assert image.record_count > 0
    assert image.byte_sum == 0xA5 + 0x11


def test_lock_byte_end_address_is_blocked_by_default():
    cfg = AppConfig()
    cfg.app_end = 0xFBFF
    parsed = parse_intel_hex(write_intel_hex({0x1000: 0x22}))
    with pytest.raises(ImageError, match="锁字节"):
        build_image(parsed, cfg)


def test_crc_presets_match_published_check_values():
    sample = b"123456789"
    assert crc16(sample, PRESETS["ccitt-false"]) == 0x29B1
    assert crc16(sample, PRESETS["xmodem"]) == 0x31C3
    assert crc16(sample, PRESETS["kermit"]) == 0x2189


def test_config_roundtrip():
    cfg = AppConfig()
    cfg.channel = "can1"
    cfg.can_device_addr = 0x05
    restored = AppConfig.from_json(cfg.to_json())
    assert restored.channel == "can1"
    assert restored.can_device_addr == 0x05
    assert restored.host_id == 0x0B1
    assert restored.write_id == 0x1B1
    assert restored.device_id == 0x2B1
    assert restored.app_start == 0x1000
    assert restored.buffer_size == 8
    assert restored.cmd_enter == 0x90
    assert restored.crc_preset == "kermit"


def test_old_serial_json_maps_to_can_device_addr():
    cfg = AppConfig.from_dict({"serial": [7, 0, 0, 0, 0, 0, 0]})
    assert cfg.can_device_addr == 7


def test_byte_inside_the_first_application_page_is_accepted():
    parsed = parse_intel_hex(write_intel_hex({0x1100: 0x22}))
    image = build_image(parsed, AppConfig())
    assert image.pages[0].address == 0x1000
    assert image.pages[0].data[0x100] == 0x22


def test_bytes_below_app_start_are_refused():
    parsed = parse_intel_hex(write_intel_hex({0x0FFF: 0x02, 0x1000: 0x22}))
    with pytest.raises(ImageError, match="0x0000–0x0FFF"):
        build_image(parsed, AppConfig())


def test_from_dict_parses_false_strings_and_ignores_method_names():
    cfg = AppConfig.from_dict({"extended": "false", "crc_refin": "0", "validate": 1})
    assert cfg.extended is False
    assert cfg.crc_refin is False
    assert callable(cfg.validate)


def test_from_dict_invalid_values_raise_config_error():
    with pytest.raises(ConfigError, match="host_id"):
        AppConfig.from_dict({"host_id": "xyz"})
    with pytest.raises(ConfigError, match="serial"):
        AppConfig.from_dict({"serial": ["xyz"]})
    with pytest.raises(ConfigError, match="true / false"):
        AppConfig.from_dict({"extended": "maybe"})


def test_app_start_in_bootloader_region_is_rejected():
    with pytest.raises(ConfigError, match="引导区"):
        AppConfig.from_dict({"app_start": 0})
    AppConfig().validate()
    AppConfig.from_dict({"app_start": 0x1000}).validate()
