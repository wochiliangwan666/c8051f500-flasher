"""In-process target that speaks the official Target_BL_FW command set.

No adapter is opened. The UI calls this "仿真（无需硬件）". It is the dry-run
used to demonstrate HEX parsing and the full official erase / write / CRC /
signature / reset order. It is not a cycle-accurate model of the C8051 CAN
controller.
"""

from __future__ import annotations

import time
from collections import deque

from ..canbus import CanFrame
from ..config import LOCK_PAGE_START, AppConfig
from ..crc16 import crc16
from ..image import signature_addresses


class VirtualTarget:
    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.memory = bytearray(b"\xFF" * 0x10000)
        self.history: list[int] = []
        self.erase_addrs: list[int] = []
        self.addressed = False
        self.packet_num = 0
        self.page_addr = cfg.app_end & ~(cfg.page_size - 1)
        self.page_index = 0
        self.key0 = 0x00
        self.key1 = 0x00

    def on_host_frame(self, frame: CanFrame) -> list[CanFrame]:
        if frame.extended != self.cfg.extended:
            return []
        raw = bytes(frame.data).ljust(self.cfg.can_payload, bytes([self.cfg.pad_byte]))
        if frame.arbitration_id == self.cfg.write_id:
            if not self.addressed:
                return []
            self.history.append(self.cfg.cmd_write)
            return self._write_flash(raw)
        if frame.arbitration_id != self.cfg.host_id:
            return []
        if not raw:
            return []
        return self._on_command(raw)

    def _on_command(self, raw: bytes) -> list[CanFrame]:
        command = raw[0]
        cfg = self.cfg
        if command == cfg.cmd_enter:
            if raw[1] != cfg.can_device_addr:
                return []
            self.addressed = True
            self.packet_num = 0
            self.history.append(command)
            return [self._frame(bytes([cfg.rsp_bl_mode]))]
        if not self.addressed:
            return []
        self.history.append(command)
        if command == cfg.cmd_get_info:
            return [self._frame(self._info_packet())]
        if command == cfg.cmd_set_keys:
            self.key0, self.key1 = raw[1], raw[2]
            return self._ok()
        if command == cfg.cmd_set_addr:
            return self._set_addr(raw)
        if command == cfg.cmd_erase:
            return self._erase()
        if command == cfg.cmd_write:
            return self._write_flash(raw)
        if command == cfg.cmd_get_crc:
            return self._crc()
        if command == cfg.cmd_write_sig:
            return self._signature(raw)
        if command == cfg.cmd_reset:
            return []
        return [self._frame(bytes([cfg.rsp_error]))]

    def _set_addr(self, raw: bytes) -> list[CanFrame]:
        address = raw[2] | (raw[3] << 8) | (raw[4] << 16)
        base = address & ~(self.cfg.page_size - 1)
        if not _page_allowed(self.cfg, base):
            return [self._frame(bytes([self.cfg.rsp_error]))]
        self.page_addr = base
        self.page_index = 0
        return self._ok()

    def _erase(self) -> list[CanFrame]:
        if not self._keys_valid():
            return [self._frame(bytes([self.cfg.rsp_error]))]
        base = self.page_addr
        if not _page_allowed(self.cfg, base):
            return [self._frame(bytes([self.cfg.rsp_error]))]
        self.memory[base : base + self.cfg.page_size] = b"\xFF" * self.cfg.page_size
        self.erase_addrs.append(base)
        self.page_index = 0
        return self._ok()

    def _write_flash(self, raw: bytes) -> list[CanFrame]:
        if not self._keys_valid():
            return [self._frame(bytes([self.cfg.rsp_error]))]
        width = min(8, self.cfg.can_payload, len(raw))
        for index in range(width):
            address = self.page_addr + self.page_index
            if not _range_allowed(self.cfg, address, 1):
                return [self._frame(bytes([self.cfg.rsp_error]))]
            self.memory[address] = raw[index]
            self.page_index += 1
        return self._ok()

    def _crc(self) -> list[CanFrame]:
        base = self.page_addr
        if not _page_allowed(self.cfg, base):
            return [self._frame(bytes([self.cfg.rsp_error]))]
        digest = crc16(bytes(self.memory[base : base + self.cfg.page_size]), self.cfg.crc_params())
        return [self._frame(bytes((self.cfg.rsp_ok, digest & 0xFF, (digest >> 8) & 0xFF)))]

    def _signature(self, raw: bytes) -> list[CanFrame]:
        if not self._keys_valid():
            return [self._frame(bytes([self.cfg.rsp_error]))]
        addrs = signature_addresses(self.cfg)
        if not self.cfg.allow_lock_page and max(addrs) >= LOCK_PAGE_START:
            return [self._frame(bytes([self.cfg.rsp_error]))]
        for offset, address in enumerate(addrs):
            self.memory[address] = raw[1 + offset]
        return self._ok()

    def _keys_valid(self) -> bool:
        return self.key0 == self.cfg.key0 and self.key1 == self.cfg.key1

    def _signature_intact(self) -> bool:
        addrs = signature_addresses(self.cfg)
        expect = (self.cfg.sig0, self.cfg.sig1, self.cfg.sig2, self.cfg.sig3)
        return all(self.memory[addr] == value for addr, value in zip(addrs, expect))

    def _info_packet(self) -> bytes:
        if self.packet_num > 3:
            self.packet_num = 0
        block = self._info_block()
        start = self.packet_num * 6
        payload = block[start : start + 6]
        if len(payload) < 6:
            payload += bytes(6 - len(payload))
        frame = bytes((self.cfg.rsp_ok, self.packet_num)) + payload
        self.packet_num += 1
        return frame

    def _info_block(self) -> bytes:
        cfg = self.cfg
        if self._signature_intact():
            app_low, app_high = 0x00, 0x01
        else:
            app_low, app_high = 0x00, 0x00
        # Official page-size code 0x01 means 512; buffer-size code is the size itself.
        page_code = 0x01 if cfg.page_size == 512 else cfg.page_size.bit_length() - 1
        return bytes(
            (
                16,
                0x01,
                0x00,
                0x21,
                0x02,
                page_code,
                cfg.buffer_size & 0xFF,
                0x01,
                0x00,
                cfg.app_start & 0xFF,
                (cfg.app_start >> 8) & 0xFF,
                (cfg.app_start >> 16) & 0xFF,
                cfg.app_end & 0xFF,
                (cfg.app_end >> 8) & 0xFF,
                (cfg.app_end >> 16) & 0xFF,
                cfg.can_device_addr & 0xFF,
                app_low,
                app_high,
            )
        )

    def _ok(self) -> list[CanFrame]:
        return [self._frame(bytes([self.cfg.rsp_ok]))]

    def _frame(self, payload: bytes) -> CanFrame:
        width = self.cfg.can_payload
        body = payload[:width]
        if len(body) < width:
            body += bytes([self.cfg.pad_byte]) * (width - len(body))
        return CanFrame(self.cfg.device_id, body, self.cfg.extended)


class SimulateBus:
    def __init__(self, cfg: AppConfig) -> None:
        self.target = VirtualTarget(cfg)
        self._rx: deque[CanFrame] = deque()

    def send(self, frame: CanFrame) -> None:
        self._rx.extend(self.target.on_host_frame(frame))

    def recv(self, timeout: float) -> CanFrame | None:
        if self._rx:
            return self._rx.popleft()
        if timeout > 0:
            time.sleep(timeout)
        return None

    def close(self) -> None:
        self._rx.clear()


def _page_allowed(cfg: AppConfig, base: int) -> bool:
    if base < cfg.app_start or base + cfg.page_size - 1 > 0xFFFF:
        return False
    if not cfg.allow_lock_page and base + cfg.page_size - 1 >= LOCK_PAGE_START:
        return False
    return True


def _range_allowed(cfg: AppConfig, address: int, length: int) -> bool:
    if length <= 0:
        return False
    last = address + length - 1
    if address < cfg.app_start or last > cfg.app_end or last > 0xFFFF:
        return False
    if not cfg.allow_lock_page and last >= LOCK_PAGE_START:
        return False
    return True
