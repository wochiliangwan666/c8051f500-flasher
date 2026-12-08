"""User-editable connection, memory-map and protocol settings.

Defaults match the official Silicon Labs AN534SW package that ships as
``Target_BL_FW`` / ``Master_BL_FW`` (F50x_Master_Interface.h, F50x_Main.h,
F50x_CAN.c). The UI and ``default_config.json`` round-trip this dataclass.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .crc16 import PRESETS, Crc16Params


class ConfigError(Exception):
    """A setting is missing or out of range."""


# C8051F50x/F51x datasheet Rev. 1.5 and AN397 Table 3.
FLASH_SIZE_64K = 64 * 1024
PAGE_SIZE = 512
LOCK_BYTE_64K = 0xFBFF
# 512-byte sector that contains the lock byte. Firmware cannot erase it
# (AN201: the page containing the lock byte cannot be erased from application
# code). The official Target_BL_FW reserves the last 1 KB (two pages) plus the
# 1 KB datasheet reserved region, so the last application page ends at 0xF9FF.
LOCK_PAGE_START = 0xFA00
RESERVED_START = 0xFC00
# Target_BL_FW F50x_Main.h: APP_START_ADDR 0x1000（引导程序占 4 KB）, APP_LAST_PAGE_END_ADDR
# (63*1024 - 2*512 - 1) = 0xF9FF.
APP_START = 0x1000
APP_END = 0xF9FF
# Printed in the later modular AN534 Table 1 (not used by this package).
AN534_TABLE_APP_END = 0xFBFF


def _power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def _as_bool(value: object, key: str) -> bool:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "1", "yes", "on"}:
            return True
        if text in {"false", "0", "no", "off"}:
            return False
        raise ConfigError(f"配置项 {key} 需要 true / false，收到 {value!r}")
    return bool(value)


@dataclass
class AppConfig:
    backend: str = "simulate"
    channel: str = "can0"
    bitrate: int = 1_000_000
    tty_baudrate: int = 115200
    pythoncan_interface: str = "pcan"
    pythoncan_extra: str = ""
    host_id: int = 0x0B1
    write_id: int = 0x1B1
    device_id: int = 0x2B1
    extended: bool = False
    zlg_device_type: int = 20
    zlg_device_index: int = 0
    zlg_can_index: int = 0
    # None means "use the 8 MHz CANalyst-II timing table" (not used by USBCAN-E-U).
    zlg_timing0: int | None = None
    zlg_timing1: int | None = None

    app_start: int = APP_START
    app_end: int = APP_END
    page_size: int = PAGE_SIZE
    buffer_size: int = 8
    can_payload: int = 8
    pad_byte: int = 0x00
    allow_lock_page: bool = False

    # Official Target_BL_FW / Master_BL_FW command set (F50x_Master_Interface.h).
    cmd_enter: int = 0x90
    cmd_get_info: int = 0x91
    cmd_set_keys: int = 0x92
    cmd_set_addr: int = 0x93
    cmd_erase: int = 0x94
    cmd_write: int = 0x95
    cmd_get_crc: int = 0x96
    cmd_write_sig: int = 0x97
    cmd_reset: int = 0x98
    rsp_ok: int = 0x60
    rsp_error: int = 0x61
    rsp_bl_mode: int = 0x62
    rsp_app_mode: int = 0x63
    # The official package only defines the four codes above. The following
    # names are kept so an older saved JSON still loads; they are unused.
    rsp_sig_not_erased: int = 0x03
    rsp_addr_invalid: int = 0x04
    rsp_unsupported: int = 0x05
    rsp_param_invalid: int = 0x06

    # C8051F5xx flash keys, also FLASH_KEY0/1 in the official headers.
    key0: int = 0xA5
    key1: int = 0xF1
    # SIG_BYTE0..3 in F50x_Master_Interface.h. Written at 0xF9FF..0xF9FC.
    sig0: int = 0x3D
    sig1: int = 0xC2
    sig2: int = 0xA5
    sig3: int = 0x1B
    # CAN_DEVICE_ADDR, second byte of TGT_Enter_BL_Mode.
    can_device_addr: int = 0x01

    # Official F50x_CRC.c: init 0x0000, reflected poly 0x8408 (CRC-16/KERMIT).
    crc_preset: str = "kermit"
    crc_poly: int = 0x1021
    crc_init: int = 0x0000
    crc_refin: bool = True
    crc_refout: bool = True
    crc_xorout: int = 0x0000

    timeout_s: float = 1.0
    erase_timeout_s: float = 2.0
    reset_delay_s: float = 0.4
    first_response_timeout_s: float = 0.4

    def crc_params(self) -> Crc16Params:
        return Crc16Params(
            poly=self.crc_poly,
            init=self.crc_init,
            refin=self.crc_refin,
            refout=self.crc_refout,
            xorout=self.crc_xorout,
        )

    def apply_crc_preset(self, name: str) -> None:
        params = PRESETS.get(name)
        if params is None:
            self.crc_preset = "custom"
            return
        self.crc_preset = name
        self.crc_poly = params.poly
        self.crc_init = params.init
        self.crc_refin = params.refin
        self.crc_refout = params.refout
        self.crc_xorout = params.xorout

    def validate(self) -> None:
        if self.backend not in {"simulate", "socketcan", "slcan", "python-can", "zlg"}:
            raise ConfigError(f"未知后端：{self.backend}")
        if self.bitrate <= 0:
            raise ConfigError("波特率必须大于 0")
        limit = 0x1FFFFFFF if self.extended else 0x7FF
        ids = (("主机命令 ID", self.host_id), ("写数据 ID", self.write_id), ("设备应答 ID", self.device_id))
        for label, ident in ids:
            if not 0 <= ident <= limit:
                raise ConfigError(f"{label} 超出{'扩展' if self.extended else '标准'}帧范围")
        if len({self.host_id, self.write_id, self.device_id}) != 3:
            raise ConfigError("主机命令 ID、写数据 ID 和设备应答 ID 必须互不相同")
        if not 0 <= self.app_start < self.app_end <= 0xFFFF:
            raise ConfigError("应用地址范围必须满足 0 ≤ 起始 < 结束 ≤ 0xFFFF")
        if self.app_start < APP_START:
            raise ConfigError(
                f"应用起始 0x{self.app_start:04X} 落在官方引导区 "
                f"0x0000–0x{APP_START - 1:04X} 内，擦写会破坏引导程序。"
                "若你的引导程序确实更小，请改 config.py 里的 APP_START 常量。"
            )
        if not _power_of_two(self.page_size) or self.page_size > 1024:
            raise ConfigError("页大小必须是不超过 1024 的 2 的幂（数据手册为 512）")
        if self.app_start % self.page_size:
            raise ConfigError("应用起始地址必须按页对齐")
        if not 1 <= self.buffer_size <= 4096:
            raise ConfigError("接收缓冲区长度无效")
        if not 1 <= self.can_payload <= 8:
            raise ConfigError("CAN 数据长度必须在 1 到 8 之间（官方包为 8）")
        for label, value in (
            ("填充字节", self.pad_byte),
            ("进入引导命令", self.cmd_enter),
            ("密钥 0", self.key0),
            ("密钥 1", self.key1),
            ("签名字节 0", self.sig0),
            ("签名字节 1", self.sig1),
            ("签名字节 2", self.sig2),
            ("签名字节 3", self.sig3),
            ("CAN 设备地址", self.can_device_addr),
        ):
            if not 0 <= value <= 0xFF:
                raise ConfigError(f"{label} 必须是一个字节")
        if self.timeout_s <= 0 or self.erase_timeout_s <= 0:
            raise ConfigError("超时必须大于 0")
        if self.reset_delay_s < 0 or self.first_response_timeout_s < 0:
            raise ConfigError("等待时间不能为负")

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_dict(cls, data: dict) -> AppConfig:
        cfg = cls()
        payload = dict(data)
        valid = {item.name for item in fields(cls)}
        if "can_device_addr" not in payload and "serial" in payload:
            serial = payload["serial"]
            if isinstance(serial, (list, tuple)) and serial:
                first = serial[0]
                try:
                    payload["can_device_addr"] = int(first, 0) if isinstance(first, str) else int(first)
                except (TypeError, ValueError) as exc:
                    raise ConfigError(f"配置项 serial 的值无效：{first!r}") from exc
        payload.pop("serial", None)
        for key, value in payload.items():
            if key not in valid:
                continue
            current = getattr(cfg, key)
            try:
                if isinstance(current, bool):
                    value = _as_bool(value, key)
                elif isinstance(current, int) and not isinstance(value, bool):
                    value = int(value, 0) if isinstance(value, str) else int(value)
                elif isinstance(current, float):
                    value = float(value)
                elif current is None and value is not None and key.startswith("zlg_timing"):
                    value = int(value, 0) if isinstance(value, str) else int(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"配置项 {key} 的值无效：{value!r}") from exc
            setattr(cfg, key, value)
        cfg.validate()
        return cfg

    @classmethod
    def from_json(cls, text: str) -> AppConfig:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"配置文件不是合法 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError("配置文件的顶层必须是对象")
        return cls.from_dict(data)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> AppConfig:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))


def resource_dir() -> Path:
    return Path(__file__).resolve().parent / "resources"
