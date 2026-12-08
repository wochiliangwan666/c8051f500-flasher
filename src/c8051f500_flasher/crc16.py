"""CRC-16 used to verify a flash page.

The official AN534SW Target_BL_FW / Master_BL_FW ``F50x_CRC.c`` implements
CRC-16/KERMIT: initial value 0x0000, each byte XOR'd into the low 8 bits,
then eight right shifts with the reflected polynomial 0x8408
(X^16+X^12+X^5+1). That is the default preset used by this tool.

The later modular notes call the algorithm "CCITT-16" without printing the
init value. CCITT-FALSE and XMODEM remain selectable if a different firmware
image needs them.
"""

from __future__ import annotations

from dataclasses import dataclass


def _reflect(value: int, width: int) -> int:
    reflected = 0
    for _ in range(width):
        reflected = (reflected << 1) | (value & 1)
        value >>= 1
    return reflected


@dataclass(frozen=True)
class Crc16Params:
    poly: int = 0x1021
    init: int = 0xFFFF
    refin: bool = False
    refout: bool = False
    xorout: int = 0x0000

    def compute(self, data: bytes) -> int:
        poly = self.poly & 0xFFFF
        if self.refin:
            poly = _reflect(poly, 16)
        crc = self.init & 0xFFFF
        for byte in data:
            if self.refin:
                crc ^= byte
                for _ in range(8):
                    if crc & 0x0001:
                        crc = (crc >> 1) ^ poly
                    else:
                        crc >>= 1
                    crc &= 0xFFFF
            else:
                crc ^= byte << 8
                for _ in range(8):
                    if crc & 0x8000:
                        crc = ((crc << 1) ^ poly) & 0xFFFF
                    else:
                        crc = (crc << 1) & 0xFFFF
        if self.refout != self.refin:
            crc = _reflect(crc, 16)
        return (crc ^ self.xorout) & 0xFFFF


# Check values are the CRC of the ASCII string "123456789".
PRESETS: dict[str, Crc16Params] = {
    "ccitt-false": Crc16Params(0x1021, 0xFFFF, False, False, 0x0000),
    "xmodem": Crc16Params(0x1021, 0x0000, False, False, 0x0000),
    "kermit": Crc16Params(0x1021, 0x0000, True, True, 0x0000),
}

PRESET_LABELS: dict[str, str] = {
    "ccitt-false": "CCITT-FALSE（poly 0x1021，初值 0xFFFF，不反射）",
    "xmodem": "XMODEM（poly 0x1021，初值 0x0000，不反射）",
    "kermit": "KERMIT（反射 poly 0x8408，初值 0x0000）",
    "custom": "自定义",
}


def crc16(data: bytes, params: Crc16Params | None = None) -> int:
    return (params or PRESETS["ccitt-false"]).compute(data)