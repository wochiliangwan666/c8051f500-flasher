"""周立功 USBCAN / CANalyst-II through the public ControlCAN API.

The vendor library is not shipped here. Download it from the adapter vendor
(https://www.zlg.cn/) and either put ``libcontrolcan.so`` / ``ControlCAN.dll``
on the loader path, or set ``CONTROLCAN_PATH`` to the file. This module only
declares the published C entry points; it does not contain SDK source.

USBCAN-E-U (type 20), USBCAN-2E-U (type 21) and the related *E-U / *5010-U
cards do not use Timing0/Timing1. Per ZLG《CAN 测试软件与接口函数使用手册》,
call ``VCI_SetReference(..., RefType=0, pData=baud_register)`` before
``VCI_InitCAN``. Classic USBCAN-I/II and CANalyst-II still use the 8 MHz
SJA1000 Timing0/Timing1 table.

Newer USBCANFD adapters use ``zlgcan.dll`` and a different API (``ZCAN_*``).
That API is not wrapped.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import c_int, c_ubyte, c_uint, c_void_p
from pathlib import Path

from ..canbus import BackendError, BackendUnavailable, CanFrame
from ..config import AppConfig

# Classic ControlCAN device-type numbers.
ZLG_DEVICE_TYPES = {
    3: "USBCAN1",
    4: "USBCAN2 / CANalyst-II",
    20: "USBCAN-E-U",
    21: "USBCAN-2E-U",
}

# These types set baud rate with VCI_SetReference (RefType=0), not Timing0/1.
# Source: ZLG CAN 测试软件与接口函数使用手册 V3.12, §2.6.3 and §2.6.8.
ZLG_SETREF_DEVICE_TYPES = {19, 20, 21, 22, 31, 34}

# Official BTR register values for USBCAN-E-U / USBCAN-2E-U (36 MHz CAN clock).
ZLG_SETREF_BAUD = {
    1_000_000: 0x060003,
    800_000: 0x060004,
    500_000: 0x060007,
    250_000: 0x1C0008,
    125_000: 0x1C0011,
    100_000: 0x160023,
    50_000: 0x1C002C,
    20_000: 0x1600B3,
    10_000: 0x1C00E0,
    5_000: 0x1C01C1,
}

# 8 MHz SJA1000. 500 kbit/s is Timing0=0x00, Timing1=0x1C.
ZLG_TIMING_8MHZ = {
    1_000_000: (0x00, 0x14),
    800_000: (0x00, 0x16),
    500_000: (0x00, 0x1C),
    250_000: (0x01, 0x1C),
    125_000: (0x03, 0x1C),
    100_000: (0x04, 0x1C),
    50_000: (0x09, 0x1C),
}


class _VciInitConfig(ctypes.Structure):
    _fields_ = (
        ("AccCode", c_uint),
        ("AccMask", c_uint),
        ("Reserved", c_uint),
        ("Filter", c_ubyte),
        ("Timing0", c_ubyte),
        ("Timing1", c_ubyte),
        ("Mode", c_ubyte),
    )


class _VciCanObj(ctypes.Structure):
    _fields_ = (
        ("ID", c_uint),
        ("TimeStamp", c_uint),
        ("TimeFlag", c_ubyte),
        ("SendType", c_ubyte),
        ("RemoteFlag", c_ubyte),
        ("ExternFlag", c_ubyte),
        ("DataLen", c_ubyte),
        ("Data", c_ubyte * 8),
        ("Reserved", c_ubyte * 3),
    )


class _VciErrInfo(ctypes.Structure):
    _fields_ = (
        ("ErrCode", c_uint),
        ("Passive_ErrData", c_ubyte * 3),
        ("ArLost_ErrData", c_ubyte),
    )


_ERR_BITS = (
    (0x0001, "CAN_OVERFLOW 接收溢出"),
    (0x0002, "CAN_ERRALARM 错误报警"),
    (0x0004, "CAN_PASSIVE 错误被动"),
    (0x0008, "CAN_LOSE 仲裁丢失"),
    (0x0010, "CAN_BUSERR 总线错误"),
    (0x0020, "CAN_BUSOFF 总线关闭"),
)


def uses_setreference(device_type: int) -> bool:
    return int(device_type) in ZLG_SETREF_DEVICE_TYPES


def setref_baud_value(bitrate: int) -> int:
    found = ZLG_SETREF_BAUD.get(int(bitrate))
    if found is None:
        raise BackendError(
            f"波特率 {bitrate} 不在周立功 USBCAN-E-U 官方寄存器表里。"
            "请改用手册列出的常用波特率（例如 1 Mbps、500 kbps、250 kbps）。"
        )
    return found


def load_controlcan():
    errors: list[str] = []
    loader = ctypes.WinDLL if sys.platform == "win32" else ctypes.CDLL
    for name in _library_candidates():
        try:
            library = loader(name)
        except OSError as exc:
            errors.append(f"{name}: {exc}")
            continue
        _bind(library)
        return library
    joined = "\n".join(errors)
    raise BackendUnavailable(
        "找不到周立功 ControlCAN 库。请先安装 USBCAN-E-U 官方驱动，再从"
        " https://www.zlg.cn/ 下载与适配器匹配的 ControlCAN.dll（Windows）"
        " 或 libcontrolcan.so（Linux），放到本程序目录或库搜索路径，"
        "或设置环境变量 CONTROLCAN_PATH 指向该文件。\n"
        f"{joined}"
    )


def _library_candidates() -> list[str]:
    override = os.environ.get("CONTROLCAN_PATH", "").strip()
    if override:
        return [override]
    here = Path(__file__).resolve()
    dirs = [Path.cwd()]
    if getattr(sys, "frozen", False):
        # Frozen with PyInstaller: the "program directory" is next to the .exe,
        # so a ControlCAN.dll dropped there must be found regardless of the
        # working directory the user launched from.
        dirs.insert(0, Path(sys.executable).resolve().parent)
    dirs += [
        here.parent,
        here.parents[2] if len(here.parents) >= 3 else here.parent,
    ]
    names: list[str] = []
    if sys.platform == "win32" and sys.maxsize > 2**32:
        # A 32-bit ControlCAN.dll in the project directory will fail to load
        # under 64-bit Python ("not a valid Win32 application"). Prefer the
        # 64-bit library the official USBCAN-E-U driver installs.
        windir = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        dirs = [windir / "System32", *dirs]
        names.extend(["USBCAN_E_64.DLL", "USBCAN_E_64.dll", "ControlCAN_64.dll"])
    if sys.platform == "win32":
        names.extend(["ControlCAN.dll", "controlcan.dll", "libcontrolcan.so"])
    else:
        names.extend(["libcontrolcan.so", "ControlCAN.dll", "controlcan.dll"])
    candidates: list[str] = []
    seen: set[str] = set()
    for folder in dirs:
        for name in names:
            path = str(folder / name)
            if path not in seen:
                seen.add(path)
                candidates.append(path)
    for name in names:
        if name not in seen:
            seen.add(name)
            candidates.append(name)
    return candidates


def _bind(library) -> None:
    uint3 = (c_uint, c_uint, c_uint)
    library.VCI_OpenDevice.argtypes = uint3
    library.VCI_OpenDevice.restype = c_uint
    library.VCI_CloseDevice.argtypes = (c_uint, c_uint)
    library.VCI_CloseDevice.restype = c_uint
    library.VCI_InitCAN.argtypes = (*uint3, ctypes.POINTER(_VciInitConfig))
    library.VCI_InitCAN.restype = c_uint
    library.VCI_StartCAN.argtypes = uint3
    library.VCI_StartCAN.restype = c_uint
    library.VCI_ResetCAN.argtypes = uint3
    library.VCI_ResetCAN.restype = c_uint
    library.VCI_Transmit.argtypes = (*uint3, ctypes.POINTER(_VciCanObj), c_uint)
    library.VCI_Transmit.restype = c_uint
    library.VCI_Receive.argtypes = (*uint3, ctypes.POINTER(_VciCanObj), c_uint, c_int)
    library.VCI_Receive.restype = c_uint
    library.VCI_SetReference.argtypes = (c_uint, c_uint, c_uint, c_uint, c_void_p)
    library.VCI_SetReference.restype = c_uint


class ZlgBus:
    def __init__(self, cfg: AppConfig) -> None:
        self._lib = load_controlcan()
        self._type = cfg.zlg_device_type
        self._index = cfg.zlg_device_index
        self._channel = cfg.zlg_can_index
        self._cfg = cfg
        opened = self._lib.VCI_OpenDevice(self._type, self._index, 0)
        if opened != 1:
            raise BackendError(
                f"VCI_OpenDevice 失败（类型 {self._type}，设备 {self._index}）。"
                "确认型号选的是 USBCAN-E-U（20），设备号一般是 0，"
                "并确认已安装官方驱动、且没有别的程序（例如 CANTest）占用它。"
            )
        try:
            if uses_setreference(self._type):
                self._init_setreference(cfg)
            else:
                self._init_timing(cfg)
            if self._lib.VCI_StartCAN(self._type, self._index, self._channel) != 1:
                raise BackendError("VCI_StartCAN 失败。")
        except Exception:
            self._lib.VCI_CloseDevice(self._type, self._index)
            raise

    def _init_setreference(self, cfg: AppConfig) -> None:
        baud = setref_baud_value(cfg.bitrate)
        value = c_uint(baud)
        if self._lib.VCI_SetReference(
            self._type, self._index, self._channel, 0, ctypes.byref(value)
        ) != 1:
            raise BackendError(
                f"VCI_SetReference 设置波特率失败（寄存器 0x{baud:06X}，{cfg.bitrate} bps）。"
                "请确认已安装与 USBCAN-E-U 匹配的 ControlCAN 库，并且波特率在官方列表中。"
            )
        # For E-U cards only Mode in VCI_INIT_CONFIG is used.
        init = _VciInitConfig(0, 0xFFFFFFFF, 0, 1, 0, 0, 0)
        if self._lib.VCI_InitCAN(self._type, self._index, self._channel, ctypes.byref(init)) != 1:
            raise BackendError("VCI_InitCAN 失败。")

    def _init_timing(self, cfg: AppConfig) -> None:
        timing = _timing(cfg)
        init = _VciInitConfig(0, 0xFFFFFFFF, 0, 1, timing[0], timing[1], 0)
        if self._lib.VCI_InitCAN(self._type, self._index, self._channel, ctypes.byref(init)) != 1:
            raise BackendError(
                f"VCI_InitCAN 失败。当前 Timing0=0x{timing[0]:02X} Timing1=0x{timing[1]:02X}"
                "（按 8 MHz 晶振查表）。若适配器是 16 MHz，请手工填写时序字节。"
            )

    def _restart_channel(self) -> None:
        """Reset and reconfigure the channel *without* closing the device.

        This is the cheap recovery step: it clears the transmit queue and the
        pending bus-off state, and unlike a reopen it can never leave the
        adapter closed.
        """
        try:
            self._lib.VCI_ResetCAN(self._type, self._index, self._channel)
        except Exception:
            pass
        time.sleep(0.05)
        if uses_setreference(self._type):
            self._init_setreference(self._cfg)
        else:
            self._init_timing(self._cfg)
        self._lib.VCI_StartCAN(self._type, self._index, self._channel)

    def _reopen(self) -> None:
        """Close and reopen the adapter - last resort for a stuck bus-off.

        The driver can take a couple of seconds to release the USB device, so
        the reopen is retried over several seconds. Closing and immediately
        reopening (what an earlier version did, after a fixed 0.3 s) fails on
        slower machines and used to leave the adapter closed.
        """
        try:
            self._lib.VCI_ResetCAN(self._type, self._index, self._channel)
        except Exception:
            pass
        self._lib.VCI_CloseDevice(self._type, self._index)
        for delay in (0.2, 0.3, 0.5):
            time.sleep(delay)
            if self._lib.VCI_OpenDevice(self._type, self._index, 0) == 1:
                break
        else:
            raise BackendError(
                "VCI_OpenDevice 失败（自动恢复时重试 5 次仍失败）。"
                "适配器现在处于关闭状态：请点“断开”再重新“连接”；"
                "仍然失败就拔插一次 USB-CAN 盒，并确认 CANTest 等程序已关闭。"
            )
        if uses_setreference(self._type):
            self._init_setreference(self._cfg)
        else:
            self._init_timing(self._cfg)
        self._lib.VCI_StartCAN(self._type, self._index, self._channel)

    def recover(self) -> str:
        """Clear a stuck channel (bus-off, stale transmit queue) without unplugging.

        Used by the UI's 「重置 CAN 盒」 button.  It is the same cheap step the
        transmit path takes on its first failure: ResetCAN, reconfigure the bit
        timing, StartCAN.  The device stays open, so this cannot leave the
        adapter in the closed state a reopen might.
        """
        self._restart_channel()
        return "已重置 CAN 通道：ResetCAN → 重新初始化 → StartCAN（设备未关闭）"

    @staticmethod
    def _make_obj(frame: CanFrame) -> "_VciCanObj":
        obj = _VciCanObj()
        obj.ID = frame.arbitration_id
        obj.SendType = 0
        obj.RemoteFlag = 0
        obj.ExternFlag = 1 if frame.extended else 0
        obj.DataLen = len(frame.data)
        for index, value in enumerate(frame.data):
            obj.Data[index] = value
        return obj

    def send_raw(self, frame: CanFrame) -> int:
        """One transmit attempt, no retry and no recovery.

        Used by the bus self test: it wants to know whether a single frame can
        be put on the bus, not whether the retry logic eventually gives up.
        """
        obj = self._make_obj(frame)
        return int(self._lib.VCI_Transmit(self._type, self._index, self._channel, ctypes.byref(obj), 1))

    def error_info_text(self) -> str:
        """Adapter error code and SJA1000 error counters, for diagnostics."""
        try:
            self._lib.VCI_ReadErrInfo.argtypes = (
                c_uint, c_uint, c_uint, ctypes.POINTER(_VciErrInfo),
            )
            self._lib.VCI_ReadErrInfo.restype = c_uint
            info = _VciErrInfo()
            if self._lib.VCI_ReadErrInfo(
                self._type, self._index, self._channel, ctypes.byref(info)
            ) != 1:
                return ""
        except Exception:
            return ""
        names = [name for bit, name in _ERR_BITS if info.ErrCode & bit]
        code = "0（无错误）" if info.ErrCode == 0 else (
            f"0x{info.ErrCode:08X}（" + "、".join(names) + "）" if names else f"0x{info.ErrCode:08X}"
        )
        tx, rx, _ = info.Passive_ErrData
        return f"适配器错误码 {code}；错误计数器 TX={tx} RX={rx}"

    def send(self, frame: CanFrame) -> None:
        obj = self._make_obj(frame)
        for attempt in range(2):
            sent = self._lib.VCI_Transmit(self._type, self._index, self._channel, ctypes.byref(obj), 1)
            if sent >= 1:
                return
            if attempt == 0:
                # Cheap first: restart the channel, the device stays open.
                time.sleep(0.1)
                self._restart_channel()
            elif attempt == 1:
                # Still stuck: close and reopen, retried over several seconds.
                self._reopen()
            time.sleep(0.2)
        raise BackendError(
            "VCI_Transmit 没有发出帧（已重启通道并重开设备仍失败）。"
            f"当前配置的 CAN 波特率是 {self._cfg.bitrate} bps。"
            "最常见原因是它和固件不一致（固件用 CAN0BT 写死，必须一致）——"
            "请先确认上位机的波特率和引导程序相同，再点连接。"
            "其次是适配器处于 bus-off、总线短路或断线；可以拔插一次 USB-CAN 盒再试。"
        )

    def recv(self, timeout: float) -> CanFrame | None:
        obj = _VciCanObj()
        wait_ms = max(0, int(timeout * 1000))
        count = self._lib.VCI_Receive(
            self._type, self._index, self._channel, ctypes.byref(obj), 1, wait_ms
        )
        if count == 0 or count == 0xFFFFFFFF:
            return None
        return CanFrame(obj.ID, bytes(obj.Data[: obj.DataLen]), bool(obj.ExternFlag))

    def close(self) -> None:
        self._lib.VCI_ResetCAN(self._type, self._index, self._channel)
        self._lib.VCI_CloseDevice(self._type, self._index)


def _timing(cfg: AppConfig) -> tuple[int, int]:
    if cfg.zlg_timing0 is not None or cfg.zlg_timing1 is not None:
        if cfg.zlg_timing0 is None or cfg.zlg_timing1 is None:
            raise BackendError("Timing0 和 Timing1 需要同时填写。")
        return cfg.zlg_timing0 & 0xFF, cfg.zlg_timing1 & 0xFF
    found = ZLG_TIMING_8MHZ.get(cfg.bitrate)
    if found is None:
        raise BackendError(
            f"波特率 {cfg.bitrate} 不在 8 MHz 时序表里。请填写 Timing0 和 Timing1。"
        )
    return found
