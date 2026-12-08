"""Build a page image that the official Target_BL_FW master is allowed to program.

Only pages that contain at least one byte from the HEX file are programmed,
matching the official data-source loop. Gaps inside a touched page are filled
with 0xFF, which is the erased state (AN201). The four signature bytes at
``APP_LAST_PAGE_END_ADDR`` down to ``-3`` are not written with the page data;
``TGT_Write_Signature`` writes them last, after every page CRC has passed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import LOCK_PAGE_START, RESERVED_START, AppConfig
from .hexfile import IntelHex


class ImageError(Exception):
    """The HEX file does not fit the configured application window."""


@dataclass
class FlashPage:
    address: int
    data: bytes


@dataclass
class ProgramImage:
    pages: list[FlashPage]
    min_address: int | None
    max_address: int | None
    data_bytes: int
    record_count: int
    byte_sum: int
    signature_from_file: tuple[int, int, int, int] | None
    warnings: list[str] = field(default_factory=list)

    @property
    def span(self) -> int:
        if self.min_address is None or self.max_address is None:
            return 0
        return self.max_address - self.min_address + 1


def signature_addresses(cfg: AppConfig) -> tuple[int, int, int, int]:
    """Return ``(sig0_addr, sig1_addr, sig2_addr, sig3_addr)``.

    Official Target_BL_FW F50x_Main.h places SIG_BYTE0 at
    ``APP_LAST_PAGE_END_ADDR`` (default 0xF9FF), SIG_BYTE1 at −1, SIG_BYTE2
    at −2 and SIG_BYTE3 at −3. ``TGT_Write_Signature`` sends those four
    bytes in that order.
    """
    end = cfg.app_end
    return end, end - 1, end - 2, end - 3


def build_image(hex_image: IntelHex, cfg: AppConfig) -> ProgramImage:
    cfg.validate()
    sig_addrs = signature_addresses(cfg)
    sig_low = min(sig_addrs)
    sig_high = max(sig_addrs)
    if not cfg.allow_lock_page and sig_high >= LOCK_PAGE_START:
        raise ImageError(
            f"签名地址 0x{sig_low:04X}–0x{sig_high:04X} 落在锁字节页 "
            f"0x{LOCK_PAGE_START:04X}–0x{0xFBFF:04X}。"
            "数据手册把 64 KB 器件的锁字节放在 0xFBFF，AN201 说明该页不能由固件擦除。"
            "官方 Target_BL_FW 把应用放在 0x0400–0xF9FF，签名落在 0xF9FC–0xF9FF。"
            "若确认结束地址就是锁字节，再勾选“允许写锁字节页”。"
        )

    outside: list[int] = []
    above_64k: list[int] = []
    file_sig: dict[int, int] = {}
    touched: dict[int, int] = {}
    for address, value in hex_image.data.items():
        if address > 0xFFFF:
            above_64k.append(address)
            continue
        if address in sig_addrs:
            file_sig[address] = value
            continue
        if address < cfg.app_start or address > cfg.app_end:
            outside.append(address)
            continue
        touched[address] = value

    if above_64k:
        sample = ", ".join(f"0x{item:X}" for item in above_64k[:4])
        raise ImageError(
            "HEX 含有 64 KB 以上的地址"
            f"（{sample}）。AN534 对不超过 64 KB 的器件关闭了 CODE_BANKING，"
            "C8051F500 没有代码分页。请导出不带高位线性地址的 HEX。"
        )
    if outside:
        sample = ", ".join(f"0x{item:04X}" for item in sorted(outside)[:6])
        raise ImageError(
            f"有 {len(outside)} 个字节落在应用区 0x{cfg.app_start:04X}–0x{cfg.app_end:04X} 之外"
            f"（例如 {sample}）。引导区 0x0000–0x{cfg.app_start - 1:04X}、锁字节页和保留区 0x{RESERVED_START:04X}–0xFFFF "
            "不会被写入。请确认这是给引导程序准备的应用 HEX，而不是含 0x0000 复位向量的完整芯片镜像。"
        )
    if not touched and not file_sig:
        raise ImageError("HEX 中没有可写入应用区的数据")

    pages: dict[int, bytearray] = {}
    for address, value in touched.items():
        base = address & ~(cfg.page_size - 1)
        page_end = base + cfg.page_size - 1
        if base < cfg.app_start or (not cfg.allow_lock_page and page_end >= LOCK_PAGE_START):
            raise ImageError(f"地址 0x{address:04X} 所在页 0x{base:04X} 与引导程序或锁字节页重叠")
        slot = pages.get(base)
        if slot is None:
            slot = bytearray(b"\xFF" * cfg.page_size)
            pages[base] = slot
        slot[address - base] = value

    warnings: list[str] = []
    signature_from_file: tuple[int, int, int, int] | None = None
    expect_sig = (cfg.sig0, cfg.sig1, cfg.sig2, cfg.sig3)
    if file_sig:
        found = tuple(file_sig.get(addr) for addr in sig_addrs)
        if any(item is None for item in found):
            warnings.append("HEX 只包含部分签名字节，升级结束时仍按协议参数里的 4 个签名字节写入。")
        else:
            signature_from_file = found  # type: ignore[assignment]
            if found != expect_sig:
                have = " ".join(f"0x{item:02X}" for item in found)
                want = " ".join(f"0x{item:02X}" for item in expect_sig)
                warnings.append(
                    f"HEX 中的签名 {have} 与协议参数 {want} 不同。"
                    "写入设备的是协议参数，不是 HEX 里的值。"
                )
    else:
        warnings.append("HEX 未包含签名字节。签名将在全部页校验通过后，按协议参数单独写入。")

    ordered = [FlashPage(address, bytes(pages[address])) for address in sorted(pages)]
    present = sorted(touched) + sorted(file_sig)
    return ProgramImage(
        pages=ordered,
        min_address=present[0],
        max_address=present[-1],
        data_bytes=len(touched),
        record_count=hex_image.record_count,
        byte_sum=sum(touched.values()) & 0xFFFFFFFF,
        signature_from_file=signature_from_file,
        warnings=warnings,
    )