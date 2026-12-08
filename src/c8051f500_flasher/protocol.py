"""Official AN534SW Master_BL_FW / Target_BL_FW command set on CAN.

Frame layouts, IDs and the upgrade order are taken from the official
``F50x_CAN.c`` / ``F50x_Main.c`` / ``F50x_Master_Interface.h`` sources, not
from AN533 Appendix A. Those PDFs document a later modular command set
(0x10 / 0x20 / …). The package the user flashed uses 0x90–0x98 and three
11-bit IDs:

- 0x0B1  ``MSG_ID_TX_BL_CMD``   all commands except the 8-byte write payload
- 0x1B1  ``MSG_ID_TX_BL_WRITE8`` 8 raw flash data bytes only (no command byte)
- 0x2B1  ``MSG_ID_RX_BL_RSP``    target responses

Unused command bytes are don't-care on the target; this host fills them with
``pad_byte`` (default 0x00). Addresses and the page CRC are little-endian.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .canbus import CanBus, CanFrame, LoggingBus
from .config import AppConfig
from .crc16 import crc16
from .image import ProgramImage, signature_addresses


class ProtocolError(Exception):
    """The target answered, but not with the code this step requires."""


class ResponseTimeout(ProtocolError):
    """No matching frame arrived before the deadline."""


class Cancelled(Exception):
    """The operator pressed 取消."""


ENTER_RETRY_SECONDS = 6.0  # 进引导最多重试这么久
_INFO_PACKETS = 3
_INFO_BYTES_PER_PACKET = 6
_INFO_LENGTH = _INFO_PACKETS * _INFO_BYTES_PER_PACKET


@dataclass
class TargetInfo:
    raw: bytes
    response: int
    bl_length: int
    bl_version: str | None = None
    product_code: int | None = None
    bl_type: int | None = None
    page_size: int | None = None
    buffer_size: int | None = None
    crc_type: int | None = None
    encryption: int | None = None
    app_start: int | None = None
    app_end: int | None = None
    can_device_addr: int | None = None
    app_version: str | None = None

    @property
    def summary(self) -> str:
        bl_name = _BL_TYPES.get(self.bl_type, "未知") if self.bl_type is not None else "未解析"
        lines = [
            f"应答 0x{self.response:02X}，引导信息块 {self.bl_length} 字节",
            f"引导版本 {self.bl_version or '—'}",
            f"MCU 码 {_hex(self.product_code)}，类型 0x{_byte(self.bl_type)}（{bl_name}）",
            f"页大小 {_size_text(self.page_size)}，写缓冲 {_size_text(self.buffer_size)}，"
            f"CRC 类型 {_hex(self.crc_type)}",
            f"设备报告的应用区 {_hex(self.app_start)}–{_hex(self.app_end)}",
            f"CAN 设备地址 {_hex(self.can_device_addr)}",
        ]
        if self.app_version:
            lines.append(f"应用版本 {self.app_version}")
        lines.append("原始信息块 " + self.raw.hex(" ").upper())
        return "\n".join(lines)


_BL_TYPES = {
    0x02: "CAN",
    0x80: "UART",
    0x81: "CAN",
    0x82: "LIN",
    0x83: "I2C",
    0x84: "SPI",
}


def _hex(value: int | None) -> str:
    if value is None:
        return "—"
    return f"0x{value:04X}" if value > 0xFF else f"0x{value:02X}"


def _byte(value: int | None) -> str:
    return "--" if value is None else f"{value:02X}"


def _size_text(value: int | None) -> str:
    return "—" if value is None else str(value)


def _page_size_from_code(code: int) -> int | None:
    # Official comment: "Flash Page Size Code: 1 => 512 bytes".
    if code == 0x01:
        return 512
    if 2 <= code <= 12:
        return 1 << code
    return None


def _buffer_size_from_code(code: int) -> int | None:
    # Official comment: "BL Buffer Size Code: 8 => 8 bytes" (the code is the size).
    if 1 <= code <= 64:
        return code
    return None


def parse_target_info(block: bytes, response: int = 0x60) -> TargetInfo:
    """Parse the 18-byte TGT_Get_Info assembly (3 packets of 6 bytes).

    Packet layout is defined by ``enum Target_Info_Rsp`` and filled by
    ``TGT_Get_Info`` in Target_BL_FW F50x_CAN.c: bytes 0–15 are the bootloader
    InfoBlock in logical (non-Keil-reversed) order; bytes 16–17 are the
    application firmware version.
    """
    if len(block) < 16:
        raise ProtocolError("引导信息短于 16 字节")
    info = TargetInfo(raw=bytes(block), response=response, bl_length=block[0])
    info.bl_version = f"{block[2]}.{block[1]}"
    info.product_code = block[3]
    info.bl_type = block[4]
    info.page_size = _page_size_from_code(block[5])
    info.buffer_size = _buffer_size_from_code(block[6])
    info.crc_type = block[7]
    info.encryption = block[8]
    info.app_start = block[9] | (block[10] << 8) | (block[11] << 16)
    info.app_end = block[12] | (block[13] << 8) | (block[14] << 16)
    info.can_device_addr = block[15]
    if len(block) >= 18:
        info.app_version = f"{block[17]}.{block[16]}"
    return info


class BootloaderSession:
    """One update session. The bus is already open; this object does not close it."""

    def __init__(self, bus: CanBus, cfg: AppConfig, log, progress, cancel) -> None:
        self.cfg = cfg
        self.log = log
        self.progress = progress
        self.cancel = cancel
        self.bus = LoggingBus(bus, log)
        self._done = 0
        self._total = 1

    def read_info(self) -> str:
        self._total = 2
        info = self._enter_and_get_info()
        self._compare_map(info)
        return info.summary

    def flash(self, image: ProgramImage, keep_in_bootloader: bool = True) -> None:
        """Program ``image``.

        ``keep_in_bootloader`` skips the final TGT_SW_Reset so the target stays
        in its bootloader instead of jumping to the application.  That is what
        makes consecutive burns possible: the next session starts with the
        target already listening.  Without it the target resets, runs the new
        application, and can only be reached again during the short power-up
        window.
        """
        self._total = self._plan(image)
        chunk = self._write_chunk()
        self.log(
            f"写数据走 ID 0x{self.cfg.write_id:03X}，每帧 {chunk} 字节"
            f"（官方 TGT_BL_BUFFER_SIZE_CODE=0x08）。应答走 ID 0x{self.cfg.device_id:03X}。"
        )
        info = self._enter_and_get_info(best_effort=True)
        if info is not None:
            self.log(info.summary.replace("\n", "；"))
            self._compare_map(info)
        else:
            self.log(
                f"按本机配置烧写：应用区 0x{self.cfg.app_start:04X}–0x{self.cfg.app_end:04X}，"
                f"页 {self.cfg.page_size}，写缓冲 {self.cfg.buffer_size}。"
            )

        self._step("下发 Flash 密钥")
        self._set_flash_keys(self.cfg.key0, self.cfg.key1)

        sig_page = self.cfg.app_end & ~(self.cfg.page_size - 1)
        self._step(f"先擦除签名页 0x{sig_page:04X}（官方主机：最后一页最先擦、签名最后写）")
        self._set_addr(sig_page)
        self._erase()

        for page in image.pages:
            self._step(f"设置地址并擦除 0x{page.address:04X}")
            self._set_addr(page.address)
            self._erase()
            self._write_page(page)
            self._verify_page(page)

        addrs = signature_addresses(self.cfg)
        self._step(
            "写入签名："
            + "，".join(
                f"0x{address:04X}=0x{value:02X}"
                for address, value in zip(addrs, (self.cfg.sig0, self.cfg.sig1, self.cfg.sig2, self.cfg.sig3))
            )
        )
        self._write_signature()
        self._step("清除 Flash 密钥")
        self._set_flash_keys(0x00, 0x00)
        if keep_in_bootloader:
            self._step("烧录完成，器件留在引导程序，可直接再次烧录")
            self.log(
                "升级完成，器件仍留在引导程序（未发复位）。"
                "可以直接再点开始升级做连烧；若要跑应用，点「运行应用」。"
            )
            return
        self._step("复位器件（官方主机不等待这次应答）")
        self._reset()
        self.log("升级完成。若应用没有启动，用 P1.4（官方例程的强制引脚）按住复位，器件会留在引导程序。")

    def run_application(self) -> None:
        """Send TGT_SW_Reset so the freshly programmed application starts.

        Target_BL_FW only honours TGT_SW_Reset once it has been addressed by
        TGT_Enter_BL_Mode (``BL_Mode_Addressed`` in F50x_Main.c), so re-send the
        enter command first.  A target that is already running an application
        simply ignores both frames.
        """
        self._step("发送复位命令（0x98），跳出引导程序运行应用")
        self.bus.send(self._command_frame(self._enter_command()))
        self._wait(0.05)
        self._reset()

    def enter_bootloader(self) -> None:
        """Ask the target to enter its bootloader, retrying for a few seconds.

        The target bootloader only listens during a short window right after
        power-up (boards without the P1.4 override button), and a board that
        was just powered on needs a moment before it answers.  So instead of
        "send twice and hope", keep asking until TGT_RSP_BL_MODE comes back.
        """
        command = self._enter_command()
        self._drain_rx()
        deadline = time.monotonic() + ENTER_RETRY_SECONDS
        self.log(
            "发送 TGT_Enter_BL_Mode（命令 0x90，地址 "
            f"0x{self.cfg.can_device_addr:02X}）。"
            f"若目标刚上电，会在 {ENTER_RETRY_SECONDS:.0f} 秒内持续重试。"
        )
        attempts = 0
        while time.monotonic() < deadline:
            if self.cancel.is_set():
                raise Cancelled("已取消")
            attempts += 1
            self.bus.send(self._command_frame(command))
            try:
                frame = self._recv(0.25)
            except ResponseTimeout:
                continue
            if len(frame.data) < 1:
                continue
            if frame.data[0] == self.cfg.rsp_bl_mode:
                self.log(f"第 {attempts} 次收到 TGT_RSP_BL_MODE（0x62）")
                self._step("器件已处于引导模式")
                self._confirm_addressed(command)
                return
            self.log(f"第 {attempts} 次应答 0x{frame.data[0]:02X}（继续等待）")
        raise ResponseTimeout(
            f"连续发送 {attempts} 次 TGT_Enter_BL_Mode 都没有收到 0x62。\n"
            "请确认：\n"
            "· 上位机的 CAN 波特率和固件一致；\n"
            f"· 若目标刚上电，请在上电后 {ENTER_RETRY_SECONDS:.0f} 秒内保持上位机连接并重试；\n"
            "· 板子已上电、CAN_H/CAN_L 接好、终端电阻在位（可用「总线自检」确认）。"
        )

    def _confirm_addressed(self, command: bytes) -> None:
        """Make sure the command loop is addressed before sending real commands.

        Target_BL_FW only dispatches commands after 0x90 0x01 has set
        ``BL_Mode_Addressed`` (F50x_Main.c).  A target caught by the power-up
        window consumes that first frame inside the window and then starts its
        command loop un-addressed, so the following 0x91 would be ignored and
        the host would time out.  One more 0x90 0x01 fixes it and is harmless
        when the target is already addressed.
        """
        self.bus.send(self._command_frame(command))
        try:
            frame = self._recv(0.5)
        except ResponseTimeout:
            self.log("补发进入引导命令没有回帧：目标可能不在命令环，后面的命令可能超时。")
            return
        if frame.data and frame.data[0] == self.cfg.rsp_bl_mode:
            self.log("已确认目标命令环处于寻址状态（第二条 0x62）")
        else:
            self.log(f"补发进入引导命令后应答 0x{frame.data[0]:02X}")

    def _drain_rx(self) -> None:
        """Drop stale response frames left over from an earlier session."""
        dropped = 0
        while dropped < 64 and self.bus.recv(0) is not None:
            dropped += 1
        if dropped:
            self.log(
                f"已丢弃 {dropped} 个上次会话残留的应答帧"
                "（避免把旧的 0x62 当成刚刚进入引导）"
            )

    def _enter_and_get_info(self, best_effort: bool = False) -> TargetInfo | None:
        self.enter_bootloader()
        try:
            return self.get_info()
        except ResponseTimeout:
            if best_effort:
                # 信息块只用来核对参数，烧写本身用的是本机配置，所以读不到也能继续。
                self.log(
                    "读取引导信息超时：信息块仅用于核对，跳过它，按本机配置继续烧写。"
                )
                return None
            self.log("读取引导信息没有应答，重新进入引导后再试一次。")
            self.enter_bootloader()
            return self.get_info()

    def get_info(self) -> TargetInfo:
        command = bytes([self.cfg.cmd_get_info])
        packets: dict[int, bytes] = {}
        # Target_BL_FW keeps a static packet_num and only wraps when it is > 3,
        # so a previous TGT_Get_Info in the same session can leave it at 3.
        # Request until packet 0 appears, then collect packets 1 and 2.
        for attempt in range(8):
            response = self._transact(command, self.cfg.timeout_s)
            if response[0] != self.cfg.rsp_ok:
                raise ProtocolError(self._explain(response[0], "读取引导信息"))
            if len(response) < 8:
                raise ProtocolError("引导信息应答短于 8 字节")
            number = response[1]
            packets[number] = bytes(response[2:8])
            self.log(f"收到引导信息包 {number}")
            if 0 in packets and 1 in packets and 2 in packets:
                break
            if attempt >= 3 and 0 not in packets:
                continue
        if not all(index in packets for index in range(_INFO_PACKETS)):
            raise ProtocolError(
                "未能收齐 3 个引导信息包（需要包号 0、1、2）。"
                "请确认设备应答 ID 是 0x2B1，并且器件已进入引导程序。"
            )
        block = b"".join(packets[index] for index in range(_INFO_PACKETS))
        info = parse_target_info(block, self.cfg.rsp_ok)
        self._step("已读取引导信息")
        # Official TGT_Get_Info only wraps when packet_num > 3, so after
        # packets 0/1/2 the static counter sits at 3. One extra request
        # yields packet 3 and leaves packet_num at 4 -> next session starts at 0.
        try:
            self._transact(bytes([self.cfg.cmd_get_info]), self.cfg.timeout_s)
        except ResponseTimeout:
            self.log("补发引导信息请求没有应答（不影响本次已读到的信息）。")
        return info

    def _plan(self, image: ProgramImage) -> int:
        steps = 5  # enter, info, set keys, erase signature page, write sig, clear keys, reset
        steps += 2
        for page in image.pages:
            steps += 2  # set addr + erase
            steps += (len(page.data) + self._write_chunk() - 1) // self._write_chunk()
            steps += 1  # crc
        return steps

    def _write_chunk(self) -> int:
        return min(self.cfg.buffer_size, self.cfg.can_payload, 8)

    def _write_page(self, page) -> None:
        size = self._write_chunk()
        for offset in range(0, len(page.data), size):
            chunk = page.data[offset : offset + size]
            address = page.address + offset
            self._step(f"写入 0x{address:04X}，{len(chunk)} 字节（ID 0x{self.cfg.write_id:03X}）")
            self._write_bytes(chunk)

    def _write_bytes(self, data: bytes) -> None:
        self.bus.send(self._write_frame(data))
        response = self._read_fixed(1, self.cfg.timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], "写入 Flash"))

    def _verify_page(self, page) -> None:
        response = self._transact(bytes([self.cfg.cmd_get_crc]), self.cfg.timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], f"校验 0x{page.address:04X}"))
        if len(response) < 3:
            raise ProtocolError("页 CRC 应答过短")
        reported = response[1] | (response[2] << 8)
        expect = crc16(page.data, self.cfg.crc_params())
        if reported != expect:
            raise ProtocolError(
                f"页 0x{page.address:04X} CRC 不一致：设备 0x{reported:04X}，"
                f"主机 0x{expect:04X}。签名没有写入，器件复位后应停留在引导程序。"
                "官方 F50x_CRC.c 是初值 0、反射多项式 0x8408（CRC-16/KERMIT）。"
            )
        self._step(f"页 0x{page.address:04X} CRC 0x{reported:04X} 相符")

    def _set_flash_keys(self, key0: int, key1: int) -> None:
        response = self._transact(bytes((self.cfg.cmd_set_keys, key0, key1)), self.cfg.timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], "设置 Flash 密钥"))

    def _set_addr(self, address: int, bank: int = 0) -> None:
        command = bytes(
            (
                self.cfg.cmd_set_addr,
                bank,
                address & 0xFF,
                (address >> 8) & 0xFF,
                (address >> 16) & 0xFF,
            )
        )
        response = self._transact(command, self.cfg.timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], f"设置地址 0x{address:04X}"))

    def _erase(self) -> None:
        response = self._transact(bytes([self.cfg.cmd_erase]), self.cfg.erase_timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], "擦除页"))

    def _write_signature(self) -> None:
        command = bytes(
            (
                self.cfg.cmd_write_sig,
                self.cfg.sig0,
                self.cfg.sig1,
                self.cfg.sig2,
                self.cfg.sig3,
            )
        )
        response = self._transact(command, self.cfg.timeout_s)
        if response[0] != self.cfg.rsp_ok:
            raise ProtocolError(self._explain(response[0], "写签名"))

    def _reset(self) -> None:
        self.bus.send(self._command_frame(bytes([self.cfg.cmd_reset])))

    def _enter_command(self) -> bytes:
        return bytes((self.cfg.cmd_enter, self.cfg.can_device_addr))

    def _pad(self, payload: bytes) -> bytes:
        data = bytes(payload)[: self.cfg.can_payload]
        if len(data) < self.cfg.can_payload:
            data += bytes([self.cfg.pad_byte]) * (self.cfg.can_payload - len(data))
        return data

    def _command_frame(self, payload: bytes) -> CanFrame:
        return CanFrame(self.cfg.host_id, self._pad(payload), self.cfg.extended)

    def _write_frame(self, payload: bytes) -> CanFrame:
        return CanFrame(self.cfg.write_id, self._pad(payload), self.cfg.extended)

    def _transact(self, command: bytes, timeout: float) -> bytes:
        self.bus.send(self._command_frame(command))
        return self._read_fixed(8, timeout)

    def _read_fixed(self, size: int, timeout: float) -> bytes:
        frame = self._recv(timeout)
        if len(frame.data) < min(size, 1):
            raise ProtocolError("收到空应答")
        return bytes(frame.data[: max(size, len(frame.data))])

    def _recv(self, timeout: float) -> CanFrame:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if self.cancel.is_set():
                raise Cancelled("已取消")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResponseTimeout(
                    f"等待 ID 0x{self.cfg.device_id:03X} 超时。"
                    "请核对波特率、终端电阻、帧格式，以及目标是否已进入引导程序。"
                    "官方包的设备应答 ID 是 0x2B1，不是写数据 ID 0x1B1。"
                )
            frame = self.bus.recv(min(0.05, remaining))
            if frame is None:
                continue
            if frame.arbitration_id != self.cfg.device_id or frame.extended != self.cfg.extended:
                self.log(f"忽略 ID 0x{frame.arbitration_id:03X}")
                continue
            if not frame.data:
                continue
            return frame

    def _wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.cancel.is_set():
                raise Cancelled("已取消")
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

    def _step(self, text: str) -> None:
        self._done += 1
        self.progress(self._done, self._total, text)
        self.log(text)

    def _compare_map(self, info: TargetInfo) -> None:
        if info.app_start is None or info.app_end is None:
            return
        if info.app_start != self.cfg.app_start or info.app_end != self.cfg.app_end:
            self.log(
                f"注意：设备报告应用区 0x{info.app_start:04X}–0x{info.app_end:04X}，"
                f"本机配置是 0x{self.cfg.app_start:04X}–0x{self.cfg.app_end:04X}。"
                "仍按本机配置擦写。"
            )
        if info.bl_type not in (None, 0x02, 0x81):
            self.log(f"注意：引导类型不是 CAN（官方包为 0x02），设备报告 0x{info.bl_type:02X}。")
        if info.page_size not in (None, self.cfg.page_size):
            self.log(f"注意：设备报告页大小 {info.page_size}，本机配置 {self.cfg.page_size}。")
        if info.buffer_size not in (None, self.cfg.buffer_size):
            self.log(f"注意：设备报告写缓冲 {info.buffer_size}，本机配置 {self.cfg.buffer_size}。")
        if info.can_device_addr not in (None, self.cfg.can_device_addr):
            self.log(
                f"注意：设备报告 CAN 地址 0x{info.can_device_addr:02X}，"
                f"本机配置 0x{self.cfg.can_device_addr:02X}。"
            )

    def _explain(self, code: int, action: str) -> str:
        names = {
            self.cfg.rsp_ok: "TGT_RSP_OK",
            self.cfg.rsp_error: "TGT_RSP_ERROR",
            self.cfg.rsp_bl_mode: "TGT_RSP_BL_MODE 引导模式",
            self.cfg.rsp_app_mode: "TGT_RSP_APP_MODE 应用模式",
        }
        return f"{action}失败，应答 0x{code:02X}（{names.get(code, '未列出的应答码')}）"
