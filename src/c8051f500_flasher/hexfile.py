"""Intel HEX parser and writer.

The reader checks record length and the standard two's-complement checksum.
Record types 00 (data), 01 (EOF), 02 (extended segment address), 03 (start
segment), 04 (extended linear address) and 05 (start linear) are accepted.
The C8051F500 CAN bootloader example is not code-banked (AN534,
``CODE_BANKING`` disabled for flash ≤ 64 KB), so an address above 0xFFFF is
rejected by the image builder rather than silently truncated here.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class HexError(Exception):
    """The file is not a usable Intel HEX image."""


@dataclass
class IntelHex:
    """Sparse byte map plus the number of physical records that were parsed."""

    data: dict[int, int] = field(default_factory=dict)
    record_count: int = 0
    start_linear: int | None = None

    @property
    def byte_count(self) -> int:
        return len(self.data)

    @property
    def min_address(self) -> int | None:
        return min(self.data) if self.data else None

    @property
    def max_address(self) -> int | None:
        return max(self.data) if self.data else None

    def byte_sum(self) -> int:
        return sum(self.data.values()) & 0xFFFFFFFF


def parse_intel_hex(text: str) -> IntelHex:
    image = IntelHex()
    upper = 0
    saw_eof = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if saw_eof:
            raise HexError(f"第 {lineno} 行出现在 EOF 记录之后")
        if not line.startswith(":"):
            raise HexError(f"第 {lineno} 行不是 Intel HEX 记录")
        try:
            record = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise HexError(f"第 {lineno} 行含有非十六进制字符") from exc
        if len(record) < 5:
            raise HexError(f"第 {lineno} 行过短")
        count = record[0]
        if len(record) != count + 5:
            raise HexError(f"第 {lineno} 行长度与计数 {count} 不符")
        if sum(record) & 0xFF:
            raise HexError(f"第 {lineno} 行校验和错误")
        offset = (record[1] << 8) | record[2]
        rtype = record[3]
        payload = record[4:-1]
        image.record_count += 1
        if rtype == 0x00:
            base = upper + offset
            for index, value in enumerate(payload):
                image.data[base + index] = value
        elif rtype == 0x01:
            saw_eof = True
        elif rtype == 0x02:
            if count != 2:
                raise HexError(f"第 {lineno} 行扩展段地址长度应为 2")
            upper = ((payload[0] << 8) | payload[1]) << 4
        elif rtype == 0x03:
            continue
        elif rtype == 0x04:
            if count != 2:
                raise HexError(f"第 {lineno} 行扩展线性地址长度应为 2")
            upper = ((payload[0] << 8) | payload[1]) << 16
        elif rtype == 0x05:
            if count != 4:
                raise HexError(f"第 {lineno} 行起始线性地址长度应为 4")
            image.start_linear = int.from_bytes(payload, "big")
        else:
            raise HexError(f"第 {lineno} 行记录类型 0x{rtype:02X} 不受支持")
    if not saw_eof:
        raise HexError("文件缺少 EOF 记录（:00000001FF）")
    return image


def load_intel_hex(path: str) -> IntelHex:
    with open(path, encoding="utf-8", errors="replace") as handle:
        return parse_intel_hex(handle.read())


def _checksum(body: bytes) -> int:
    return (-sum(body)) & 0xFF


def write_intel_hex(data: dict[int, int], width: int = 16) -> str:
    """Encode a sparse byte map as Intel HEX, 16 data bytes per line by default."""
    if not data:
        return ":00000001FF\n"
    lines: list[str] = []
    addresses = sorted(data)
    run_start = addresses[0]
    run: list[int] = [data[run_start]]
    runs: list[tuple[int, list[int]]] = []

    def flush() -> None:
        nonlocal run_start, run
        if run:
            runs.append((run_start, run))
        run = []

    for address in addresses[1:]:
        if address == run_start + len(run) and address >> 16 == run_start >> 16:
            run.append(data[address])
        else:
            flush()
            run_start = address
            run = [data[address]]
    flush()

    current_upper: int | None = None
    for start, values in runs:
        offset = 0
        while offset < len(values):
            absolute = start + offset
            upper = absolute >> 16
            if upper != current_upper:
                # 16-bit 8051 images stay readable without a leading type-04 record.
                if not (upper == 0 and current_upper is None):
                    body = bytes((2, 0, 0, 0x04, (upper >> 8) & 0xFF, upper & 0xFF))
                    lines.append(":" + (body + bytes((_checksum(body),))).hex().upper())
                current_upper = upper
            chunk = values[offset : offset + width]
            addr16 = (absolute & 0xFFFF)
            body = bytes((len(chunk), (addr16 >> 8) & 0xFF, addr16 & 0xFF, 0x00, *chunk))
            lines.append(":" + (body + bytes((_checksum(body),))).hex().upper())
            offset += len(chunk)
    lines.append(":00000001FF")
    return "\n".join(lines) + "\n"