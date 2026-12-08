"""Chinese desktop UI for the C8051F500 CAN flasher."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..backends import open_bus
from ..backends.zlg import ZLG_DEVICE_TYPES, uses_setreference
from ..canbus import CanError
from ..config import AppConfig, ConfigError, resource_dir
from ..crc16 import PRESET_LABELS, PRESETS
from ..hexfile import IntelHex, load_intel_hex
from ..image import ImageError, ProgramImage, build_image
from .worker import FlashWorker


class NoWheelComboBox(QComboBox):
    """A combo box that never reacts to the mouse wheel.

    The value can only be changed by clicking the arrow (or the box) and
    picking an entry. Scrolling the page with the cursor over a combo would
    otherwise silently change the selection - and for the device type that
    means silently switching to the wrong adapter.
    """

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt naming
        # Ignore so the wheel goes to the surrounding scroll area instead.
        event.ignore()


def _app_dir() -> Path:
    """Where the config file lives: next to the .exe when frozen, else CWD."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()

_CONFIG_NAME = "c8051f500_flasher_config.json"

_BACKENDS = (
    ("simulate", "仿真（无需硬件）"),
    ("socketcan", "SocketCAN / slcan 内核接口"),
    ("slcan", "SLCAN 串口"),
    ("python-can", "python-can（PCAN、candleLight、CANalyst-II…）"),
    ("zlg", "周立功 ControlCAN（USBCAN-E-U 等）"),
)

_PYCAN = ("pcan", "socketcan", "slcan", "gs_usb", "canalystii", "virtual", "kvaser", "vector")

_UI_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "Segoe UI",
    "Noto Sans CJK SC",
    "WenQuanYi Micro Hei",
)

_LOG_FONT_CANDIDATES = (
    "Cascadia Mono",
    "Consolas",
    "Sarasa Mono SC",
    "Noto Sans Mono CJK SC",
    "WenQuanYi Micro Hei Mono",
    "DejaVu Sans Mono",
)

_STYLE = """
QMainWindow, QSplitter, QSplitter > QWidget { background: #eef1f4; color: #1c2430; }
QWidget { color: #1c2430; }
QScrollArea#connection_scroll, QScrollArea#protocol_scroll,
QScrollArea#connection_scroll > QWidget, QScrollArea#protocol_scroll > QWidget,
QWidget#connection_body, QWidget#protocol_body {
    background: #ffffff;
}
QGroupBox {
    background: #ffffff; border: 1px solid #d3dbe3; border-radius: 8px;
    margin-top: 16px; padding: 18px 10px 10px 10px; font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
}
QLineEdit, QComboBox {
    background: #ffffff; border: 1px solid #c5ced6; border-radius: 4px;
    padding: 4px 6px; min-height: 22px;
}
QPlainTextEdit#log {
    background: #14181d; color: #d7dee6; border: none; border-radius: 6px;
    font-family: "Cascadia Mono", "Consolas", "Sarasa Mono SC",
                 "Noto Sans Mono CJK SC", "WenQuanYi Micro Hei Mono",
                 "DejaVu Sans Mono", monospace;
    min-height: 140px;
}
QPushButton { padding: 6px 12px; border-radius: 4px; border: 1px solid #c5ced6; background: #ffffff; }
QPushButton:disabled { color: #8b95a1; background: #e6eaee; }
QPushButton#primary { background: #0f6e56; color: white; border: none; font-weight: 600; }
QPushButton#danger { background: #8d2f2f; color: white; border: none; }
QProgressBar {
    border: 1px solid #c5ced6; border-radius: 4px; background: #ffffff;
    text-align: center; min-height: 20px;
}
QProgressBar::chunk { background: #0f6e56; }
#header { background: #1b2830; }
#headerTitle { color: #f7f4ee; font-size: 18px; font-weight: 700; background: transparent; }
#headerSub { color: #b7c4ce; background: transparent; }
#hint { color: #3d4c5c; background: transparent; }
#warn { color: #8a4b08; background: transparent; }
"""

_HELP = """\
这是 C8051F500 / C8051F50x 的主机侧 CAN 升级工具。默认协议对齐官方
AN534SW 软件包里的 Target_BL_FW / Master_BL_FW，不是 AN533 附录 A 的 0x10/0x20 命令集。

建议顺序
1. 先用「仿真」加载示例 HEX，完整走一遍升级，确认软件本身正常。
2. 接好 CAN 高、CAN 低和共地，总线两端要有 120 Ω 终端。
3. 波特率必须和已经烧进芯片的引导程序一致。本工程固件当前为 500 kbps（CAN0BT=0x1405）；厂商原版例程是 1 Mbps（CAN0BT=0x1402）。
4. 产品型应用固件通常不响应「进入引导」（它里面没有 0x90 的处理），所以只有两种进引导的办法：
   · 上电后约 2 秒的窗口：先点「读取引导信息」或「开始升级」，再在这 6 秒重试期内给器件断电上电；
   · 按住 P1.4 再复位：器件会一直留在引导程序（官方例程的强制引脚）。
5. 先点「读取引导信息」，核对类型是否为 0x02（CAN）、页大小是否为 512、应用区是否为 0x1000–0xF9FF。
6. 再烧写。签名页会最先擦除，4 字节签名最后写入。中途失败时签名保持无效，复位后应留在引导程序。

自检报“0/20 帧 + CAN_BUSERR”时
- 先点「重置 CAN 盒」（ResetCAN + 重新初始化通道，不用拔 USB），再点「总线自检」；
- 还不行就拔插一次 CAN 盒的 USB，并确认 C2 调试器没有和 CAN 盒同时插着；
- 仍失败且板子通电、线也接好：把 CAN 线从板子上拔掉只留盒子 + 120 Ω，再自检一次，
  这次能过说明盒子正常、问题在板子侧；这次也不过说明是盒子/驱动/USB。

连续烧录（同一片板子反复烧）
- 勾上「连续烧录」：烧完不发送复位命令，器件继续停在引导程序，可以立刻再点「开始升级」烧下一轮，不会每片弹一次完成提示；
- 整批烧完点「运行应用」（发送 0x98），器件复位并运行新固件；
- 不勾「连续烧录」：烧完自动复位，器件直接运行新固件，下次再烧就要重新制造一次上电窗口。

三个 CAN ID（标准帧）
- 主机命令 ID 默认 0x0B1：除写数据外的全部命令
- 写数据 ID 默认 0x1B1：只发 8 字节 Flash 数据，不要填到应答栏
- 设备应答 ID 默认 0x2B1：目标回给主机的应答

进入引导命令是 0x90，第 2 字节是 CAN 设备地址（默认 0x01）。不要去改主机 ID 来“变成 0x90”。
CRC 默认是官方 F50x_CRC.c 的 KERMIT（初值 0，反射多项式 0x8408）。签名默认 3D C2 A5 1B。
"""


def _first_available_font(candidates: tuple[str, ...], point_size: int, mono: bool = False) -> QFont:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return QFont(name, point_size)
    font = QFont()
    font.setStyleHint(QFont.StyleHint.Monospace if mono else QFont.StyleHint.SansSerif)
    font.setPointSize(point_size)
    return font


def _ui_font() -> QFont:
    return _first_available_font(_UI_FONT_CANDIDATES, 10)


def _log_font() -> QFont:
    return _first_available_font(_LOG_FONT_CANDIDATES, 9, mono=True)


def _byte_text(value: int) -> str:
    return f"0x{value:02X}"


def _addr_text(value: int) -> str:
    return f"0x{value:04X}"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("C8051F500 CAN 固件升级")
        self.resize(1180, 760)
        self.setMinimumSize(720, 480)
        self.setFont(_ui_font())
        self.setStyleSheet(_STYLE)
        self.hex_image: IntelHex | None = None
        self.image: ProgramImage | None = None
        self.bus = None
        self._bus_cfg: AppConfig | None = None
        self.worker: FlashWorker | None = None
        self.cancel = threading.Event()
        self._edits: dict[str, QLineEdit] = {}
        self._checks: dict[str, QCheckBox] = {}
        self._conn_rows: dict[str, list[QWidget]] = {}
        self._splitter_initialized = False
        self._build()
        self._load_initial_config()
        self._refresh_backend()

    def _build(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)
        outer.addWidget(self._header())

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        top = QWidget()
        top.setMinimumHeight(185)
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(8)
        top_layout.addWidget(self._connection_box(), 1)
        top_layout.addWidget(self._firmware_box(), 1)
        self.splitter.addWidget(top)
        protocol = self._protocol_box()
        protocol.setMinimumHeight(160)
        self.splitter.addWidget(protocol)
        log = self._log_box()
        log.setMinimumHeight(170)
        self.splitter.addWidget(log)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setStretchFactor(2, 4)
        outer.addWidget(self.splitter, 1)
        outer.addWidget(self._action_bar())

        # Everything lives inside an outer scroll area. When the window is made
        # smaller than the layout's natural size the content scrolls instead of
        # being squeezed below its minimums - which is what used to make the
        # 连接/断开 buttons overlap the CAN bitrate field.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(root)
        root.setMinimumSize(960, 700)
        self.setCentralWidget(scroll)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._splitter_initialized:
            self._splitter_initialized = True
            QTimer.singleShot(0, self._apply_splitter_sizes)

    def _apply_splitter_sizes(self) -> None:
        total = max(1, self.splitter.size().height())
        # The connection pane needs ~185px: a 80px scroll viewport plus the
        # 连接/断开 footer. Never let it go below that or the footer overlaps
        # the last visible field.
        min_top, min_proto, min_log = 185, 244, 180
        mins = min_top + min_proto + min_log
        if total < mins:
            two_row_proto = 180
            log = min(min_log, max(170, total - min_top - two_row_proto))
            proto = two_row_proto
            top = total - log - proto
            if top < min_top:
                top = min_top
                log = max(170, (total - top) // 2)
                proto = max(160, total - top - log)
            self.splitter.setSizes([top, proto, log])
            return
        # Keep protocol at three complete rows; leftover height goes to
        # the connection pane and the log so more backend fields stay visible.
        extra = total - mins
        top = min_top + int(extra * 0.60)
        proto = min_proto
        log = total - top - proto
        self.splitter.setSizes([top, proto, log])

    def _prepare_scroll(self, scroll: QScrollArea, body: QWidget) -> None:
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.viewport().setAutoFillBackground(True)
        body.setAutoFillBackground(True)

    def _header(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("header")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 12, 16, 12)
        title = QLabel("C8051F500 CAN 固件升级")
        title.setObjectName("headerTitle")
        sub = QLabel("Silicon Labs AN534 / AN533 · 64 KB C8051F50x · Intel HEX")
        sub.setObjectName("headerSub")
        layout.addWidget(title)
        layout.addWidget(sub)
        return frame

    def _add_conn_row(self, grid: QGridLayout, key: str, label_text: str, widget: QWidget) -> None:
        row = grid.rowCount()
        label = QLabel(label_text)
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setWordWrap(False)
        label.setBuddy(widget)
        grid.addWidget(label, row, 0)
        grid.addWidget(widget, row, 1)
        self._conn_rows[key] = [label, widget]

    def _add_conn_span(self, grid: QGridLayout, key: str, widget: QWidget) -> None:
        row = grid.rowCount()
        grid.addWidget(widget, row, 0, 1, 2)
        self._conn_rows[key] = [widget]

    def _set_conn_row_visible(self, key: str, visible: bool) -> None:
        for widget in self._conn_rows[key]:
            widget.setVisible(visible)

    def _connection_box(self) -> QGroupBox:
        box = QGroupBox("连接")
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(6)

        self.backend = NoWheelComboBox()
        for key, label in _BACKENDS:
            self.backend.addItem(label, key)
        self.backend.currentIndexChanged.connect(self._refresh_backend)
        self.pcan_iface = NoWheelComboBox()
        self.pcan_iface.addItems(_PYCAN)
        self.pcan_iface.setCurrentText("pcan")
        self.channel = QLineEdit("can0")
        self.bitrate = NoWheelComboBox()
        self.bitrate.setEditable(True)
        self.bitrate.addItems(["125000", "250000", "500000", "1000000"])
        self.bitrate.setCurrentText("1000000")
        self.tty_baud = QLineEdit("115200")
        self.extra = QLineEdit()
        self.extra.setPlaceholderText("例如 tty_baudrate=115200 或 device=0")
        self.host_id = QLineEdit("0x0B1")
        self.write_id = QLineEdit("0x1B1")
        self.device_id = QLineEdit("0x2B1")
        self.extended = QCheckBox("使用扩展帧（29 位 ID）")
        self.backend_hint = QLabel()
        self.backend_hint.setObjectName("hint")
        self.backend_hint.setWordWrap(True)
        self.zlg_type = NoWheelComboBox()
        for value, name in ZLG_DEVICE_TYPES.items():
            self.zlg_type.addItem(f"{name}（{value}）", value)
        eu = self.zlg_type.findData(20)
        self.zlg_type.setCurrentIndex(eu if eu >= 0 else 0)
        self.zlg_type.currentIndexChanged.connect(self._refresh_backend)
        self.zlg_device = QLineEdit("0")
        self.zlg_channel = QLineEdit("0")
        self.zlg_t0 = QLineEdit()
        self.zlg_t1 = QLineEdit()
        self.zlg_t0.setPlaceholderText("留空则按 8 MHz 查表")
        self.zlg_t1.setPlaceholderText("留空则按 8 MHz 查表")

        scroll = QScrollArea()
        scroll.setObjectName("connection_scroll")
        scroll.setMinimumHeight(80)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        body = QWidget()
        body.setObjectName("connection_body")
        self._prepare_scroll(scroll, body)
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 6, 10)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)
        self._add_conn_row(grid, "backend", "后端", self.backend)
        self._add_conn_row(grid, "pcan_iface", "python-can 接口", self.pcan_iface)
        self._add_conn_row(grid, "channel", "通道 / 串口", self.channel)
        self._add_conn_row(grid, "bitrate", "CAN 波特率", self.bitrate)
        self._add_conn_row(grid, "tty_baud", "串口波特率", self.tty_baud)
        self._add_conn_row(grid, "extra", "额外参数", self.extra)
        self._add_conn_row(grid, "host_id", "主机命令 ID", self.host_id)
        self._add_conn_row(grid, "write_id", "写数据 ID", self.write_id)
        self._add_conn_row(grid, "device_id", "设备应答 ID", self.device_id)
        self._add_conn_span(grid, "extended", self.extended)
        self._add_conn_row(grid, "zlg_type", "周立功型号", self.zlg_type)
        self._add_conn_row(grid, "zlg_device", "设备号", self.zlg_device)
        self._add_conn_row(grid, "zlg_channel", "CAN 通道", self.zlg_channel)
        self._add_conn_row(grid, "zlg_t0", "Timing0", self.zlg_t0)
        self._add_conn_row(grid, "zlg_t1", "Timing1", self.zlg_t1)
        self._add_conn_span(grid, "hint", self.backend_hint)
        scroll.setWidget(body)
        self.connection_scroll = scroll
        layout.addWidget(scroll, 1)

        footer = QWidget()
        footer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(8)
        self.connect_btn = QPushButton("连接")
        self.disconnect_btn = QPushButton("断开")
        self.selftest_btn = QPushButton("总线自检")
        self.selftest_btn.setToolTip(
            "连发 20 个中性帧，检查 CAN 盒、接线、终端电阻和波特率是否正常。\n"
            "不会改动目标芯片里的任何内容。"
        )
        self.reset_btn = QPushButton("重置 CAN 盒")
        self.reset_btn.setToolTip(
            "CAN 盒卡在总线错误 / bus-off 时，一键 ResetCAN 并重新初始化通道，不用拔插 USB。\n"
            "设备不会被关闭；重置后建议再点一次「总线自检」确认。"
        )
        self.connect_btn.clicked.connect(self._connect)
        self.disconnect_btn.clicked.connect(self._disconnect)
        self.selftest_btn.clicked.connect(self._self_test)
        self.reset_btn.clicked.connect(self._reset_adapter)
        self.link_state = QLabel("未连接")
        status_caption = QLabel("状态")
        footer_layout.addWidget(self.connect_btn)
        footer_layout.addWidget(self.disconnect_btn)
        footer_layout.addWidget(self.selftest_btn)
        footer_layout.addWidget(self.reset_btn)
        footer_layout.addSpacing(8)
        footer_layout.addWidget(status_caption)
        footer_layout.addWidget(self.link_state, 1)
        layout.addWidget(footer)
        return box

    def _firmware_box(self) -> QGroupBox:
        box = QGroupBox("固件镜像")
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        pick = QPushButton("选择 HEX…")
        sample = QPushButton("加载示例")
        pick.clicked.connect(self._pick_hex)
        sample.clicked.connect(self._load_sample)
        row.addWidget(pick)
        row.addWidget(sample)
        layout.addLayout(row)
        self.hex_path = QLabel("还没有选择文件")
        self.hex_path.setWordWrap(True)
        self.hex_summary = QLabel("解析结果会显示在这里。")
        self.hex_summary.setWordWrap(True)
        self.hex_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hex_warn = QLabel("")
        self.hex_warn.setObjectName("warn")
        self.hex_warn.setWordWrap(True)
        layout.addWidget(self.hex_path)
        layout.addWidget(self.hex_summary)
        layout.addWidget(self.hex_warn)
        layout.addStretch(1)
        return box

    def _protocol_box(self) -> QGroupBox:
        box = QGroupBox("协议与内存（默认同官方 Target_BL_FW）")
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        outer = QVBoxLayout(box)
        outer.setContentsMargins(8, 6, 8, 6)
        scroll = QScrollArea()
        scroll.setObjectName("protocol_scroll")
        scroll.setMinimumHeight(120)
        body = QWidget()
        body.setObjectName("protocol_body")
        self._prepare_scroll(scroll, body)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        inner = QVBoxLayout(body)
        inner.setContentsMargins(6, 6, 10, 16)
        inner.setSpacing(8)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(4, 2, 8, 8)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        specs = [
            ("app_start", "应用起始", "addr"),
            ("app_end", "应用结束（含签名字节 0）", "addr"),
            ("page_size", "页大小", "int"),
            ("buffer_size", "写缓冲（字节）", "int"),
            ("can_payload", "CAN 数据长度", "int"),
            ("pad_byte", "填充字节", "byte"),
            ("cmd_enter", "进入引导", "byte"),
            ("cmd_get_info", "读信息", "byte"),
            ("cmd_set_keys", "设置密钥", "byte"),
            ("cmd_set_addr", "设置地址", "byte"),
            ("cmd_erase", "擦除页", "byte"),
            ("cmd_write", "写 Flash 命令码", "byte"),
            ("cmd_get_crc", "读页 CRC", "byte"),
            ("cmd_write_sig", "写签名", "byte"),
            ("cmd_reset", "复位", "byte"),
            ("rsp_ok", "应答 OK", "byte"),
            ("rsp_error", "应答 错误", "byte"),
            ("rsp_bl_mode", "应答 引导模式", "byte"),
            ("key0", "Flash 密钥 0", "byte"),
            ("key1", "Flash 密钥 1", "byte"),
            ("sig0", "签名字节 0", "byte"),
            ("sig1", "签名字节 1", "byte"),
            ("sig2", "签名字节 2", "byte"),
            ("sig3", "签名字节 3", "byte"),
            ("timeout_s", "命令超时（秒）", "float"),
            ("erase_timeout_s", "擦除超时（秒）", "float"),
            ("reset_delay_s", "复位等待（秒）", "float"),
            ("first_response_timeout_s", "首次应答超时（秒）", "float"),
            ("crc_poly", "CRC 多项式", "word"),
            ("crc_init", "CRC 初值", "word"),
            ("crc_xorout", "CRC 结果异或", "word"),
        ]
        for index, (attr, label, kind) in enumerate(specs):
            edit = QLineEdit()
            edit.setObjectName(attr)
            self._edits[attr] = edit
            row, col = divmod(index, 3)
            cell = QWidget()
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(4, 1, 4, 2)
            cell_layout.setSpacing(1)
            caption = QLabel(label)
            cell_layout.addWidget(caption)
            cell_layout.addWidget(edit)
            grid.addWidget(cell, row, col)
        self._edits["app_end"].setToolTip(
            "官方 Target_BL_FW 的 APP_LAST_PAGE_END_ADDR 是 0xF9FF，签名 4 字节在 0xF9FC–0xF9FF。"
        )
        flags = QHBoxLayout()
        self.crc_preset = NoWheelComboBox()
        for key, label in PRESET_LABELS.items():
            self.crc_preset.addItem(label, key)
        self.crc_preset.currentIndexChanged.connect(self._apply_preset_from_ui)
        self._checks["crc_refin"] = QCheckBox("CRC 输入反射")
        self._checks["crc_refout"] = QCheckBox("CRC 输出反射")
        self._checks["allow_lock_page"] = QCheckBox("允许写锁字节页（危险）")
        flags.addWidget(QLabel("CRC 预设"))
        flags.addWidget(self.crc_preset, 1)
        flags.addWidget(self._checks["crc_refin"])
        flags.addWidget(self._checks["crc_refout"])
        flags.addWidget(self._checks["allow_lock_page"])
        serial_row = QHBoxLayout()
        self.can_addr_edit = QLineEdit("0x01")
        self.can_addr_edit.setToolTip("TGT_Enter_BL_Mode 的第 2 字节，官方 CAN_DEVICE_ADDR，默认 0x01。")
        save = QPushButton("保存配置")
        load = QPushButton("加载配置")
        save.clicked.connect(self._save_config)
        load.clicked.connect(self._load_config_dialog)
        serial_row.addWidget(QLabel("CAN 设备地址"))
        serial_row.addWidget(self.can_addr_edit, 1)
        serial_row.addWidget(save)
        serial_row.addWidget(load)
        inner.addWidget(grid_host)
        inner.addLayout(flags)
        inner.addLayout(serial_row)
        self.protocol_scroll = scroll
        outer.addWidget(scroll, 1)
        scroll.setWidget(body)
        return box

    def _log_box(self) -> QGroupBox:
        box = QGroupBox("日志")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 10, 8, 8)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(8000)
        self.log_view.setMinimumHeight(140)
        self.log_view.setFont(_log_font())
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.log_view)
        return box

    def _action_bar(self) -> QWidget:
        bar = QWidget()
        bar.setMinimumHeight(40)
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(8)
        self.info_btn = QPushButton("读取引导信息")
        self.start_btn = QPushButton("开始升级")
        self.start_btn.setObjectName("primary")
        self.run_btn = QPushButton("运行应用")
        self.run_btn.setToolTip("发送复位命令（0x98），让器件跳出引导程序运行刚烧好的应用。")
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("danger")
        self.keep_bl = QCheckBox("连续烧录")
        self.keep_bl.setChecked(True)
        self.keep_bl.setToolTip(
            "勾上后，烧录完成不发送复位命令，器件继续停在引导程序，可以立刻再点「开始升级」烧下一轮；\n"
            "整批烧完再点「运行应用」让新固件跑起来。"
        )
        help_btn = QPushButton("使用说明")
        self.info_btn.clicked.connect(lambda: self._start("info"))
        self.start_btn.clicked.connect(lambda: self._start("flash"))
        self.run_btn.clicked.connect(lambda: self._start("run"))
        self.cancel_btn.clicked.connect(self._cancel)
        help_btn.clicked.connect(self._show_help)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setMinimumHeight(22)
        self.progress.setMinimumWidth(160)
        self.progress.setTextVisible(True)
        self.step_label = QLabel("空闲")
        self.step_label.setMinimumWidth(48)
        row.addWidget(self.info_btn)
        row.addWidget(self.start_btn)
        row.addWidget(self.run_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.keep_bl)
        row.addWidget(help_btn)
        row.addWidget(self.progress, 1)
        row.addWidget(self.step_label)
        self._set_running(False)
        return bar

    def _load_initial_config(self) -> None:
        path = _app_dir() / _CONFIG_NAME
        if path.is_file():
            try:
                self._apply_config(AppConfig.load(path))
                self._log(f"已加载 {path}")
                return
            except (OSError, ConfigError, TypeError, ValueError) as exc:
                self._log(f"忽略无法读取的配置：{exc}")
        self._apply_config(AppConfig())

    def _apply_config(self, cfg: AppConfig) -> None:
        index = self.backend.findData(cfg.backend)
        if index >= 0:
            self.backend.setCurrentIndex(index)
        self.pcan_iface.setCurrentText(cfg.pythoncan_interface)
        self.channel.setText(cfg.channel)
        self.bitrate.setCurrentText(str(cfg.bitrate))
        self.tty_baud.setText(str(cfg.tty_baudrate))
        self.extra.setText(cfg.pythoncan_extra)
        self.host_id.setText(f"0x{cfg.host_id:03X}")
        self.write_id.setText(f"0x{cfg.write_id:03X}")
        self.device_id.setText(f"0x{cfg.device_id:03X}")
        self.extended.setChecked(cfg.extended)
        type_index = self.zlg_type.findData(cfg.zlg_device_type)
        if type_index >= 0:
            self.zlg_type.setCurrentIndex(type_index)
        self.zlg_device.setText(str(cfg.zlg_device_index))
        self.zlg_channel.setText(str(cfg.zlg_can_index))
        self.zlg_t0.setText("" if cfg.zlg_timing0 is None else _byte_text(cfg.zlg_timing0))
        self.zlg_t1.setText("" if cfg.zlg_timing1 is None else _byte_text(cfg.zlg_timing1))
        for attr, edit in self._edits.items():
            value = getattr(cfg, attr)
            if attr in {"app_start", "app_end"}:
                edit.setText(_addr_text(value))
            elif attr in {"crc_poly", "crc_init", "crc_xorout", "pad_byte", "key0", "key1", "sig0", "sig1", "sig2", "sig3"} or attr.startswith(("cmd_", "rsp_")):
                edit.setText(_byte_text(value) if value <= 0xFF else f"0x{value:04X}")
            elif isinstance(value, float):
                edit.setText(f"{value:g}")
            else:
                edit.setText(str(value))
        self.can_addr_edit.setText(_byte_text(cfg.can_device_addr))
        for attr, box in self._checks.items():
            box.setChecked(bool(getattr(cfg, attr)))
        preset = self.crc_preset.findData(cfg.crc_preset)
        self.crc_preset.blockSignals(True)
        self.crc_preset.setCurrentIndex(preset if preset >= 0 else self.crc_preset.findData("custom"))
        self.crc_preset.blockSignals(False)

    def _collect_config(self) -> AppConfig:
        def integer(text: str, label: str) -> int:
            try:
                return int(text.strip(), 0)
            except ValueError as exc:
                raise ConfigError(f"{label} 不是整数：{text}") from exc

        cfg = AppConfig()
        cfg.backend = self.backend.currentData()
        cfg.pythoncan_interface = self.pcan_iface.currentText().strip()
        cfg.channel = self.channel.text().strip()
        cfg.bitrate = integer(self.bitrate.currentText(), "波特率")
        cfg.tty_baudrate = integer(self.tty_baud.text(), "串口波特率")
        cfg.pythoncan_extra = self.extra.text().strip()
        cfg.host_id = integer(self.host_id.text(), "主机命令 ID")
        cfg.write_id = integer(self.write_id.text(), "写数据 ID")
        cfg.device_id = integer(self.device_id.text(), "设备应答 ID")
        cfg.extended = self.extended.isChecked()
        cfg.zlg_device_type = int(self.zlg_type.currentData())
        cfg.zlg_device_index = integer(self.zlg_device.text(), "设备号")
        cfg.zlg_can_index = integer(self.zlg_channel.text(), "CAN 通道")
        cfg.zlg_timing0 = None if not self.zlg_t0.text().strip() else integer(self.zlg_t0.text(), "Timing0")
        cfg.zlg_timing1 = None if not self.zlg_t1.text().strip() else integer(self.zlg_t1.text(), "Timing1")
        for attr, edit in self._edits.items():
            label = edit.objectName()
            text = edit.text()
            current = getattr(cfg, attr)
            if isinstance(current, float):
                try:
                    value = float(text)
                except ValueError as exc:
                    raise ConfigError(f"{label} 不是数字") from exc
            else:
                value = integer(text, label)
            setattr(cfg, attr, value)
        cfg.can_device_addr = integer(self.can_addr_edit.text(), "CAN 设备地址")
        for attr, box in self._checks.items():
            setattr(cfg, attr, box.isChecked())
        cfg.crc_preset = self.crc_preset.currentData() or "custom"
        known = PRESETS.get(cfg.crc_preset)
        if known is None or cfg.crc_params() != known:
            cfg.crc_preset = "custom"
        cfg.validate()
        return cfg

    def _apply_preset_from_ui(self) -> None:
        name = self.crc_preset.currentData()
        params = PRESETS.get(name)
        if params is None:
            return
        self._edits["crc_poly"].setText(f"0x{params.poly:04X}")
        self._edits["crc_init"].setText(f"0x{params.init:04X}")
        self._edits["crc_xorout"].setText(f"0x{params.xorout:04X}")
        self._checks["crc_refin"].setChecked(params.refin)
        self._checks["crc_refout"].setChecked(params.refout)

    def _refresh_backend(self) -> None:
        kind = self.backend.currentData()
        hints = {
            "simulate": "虚拟目标会回答 AN533 命令。用来确认 HEX 和升级顺序，不会访问适配器。",
            "socketcan": "接口要先 up。本页波特率不会改内核设置，请用 ip link 配成和目标一致。",
            "slcan": "通道填 /dev/ttyUSB0 或 COM3。CAN 波特率用 S 命令设置，串口波特率默认 115200。",
            "python-can": "PCAN 通道一般是 PCAN_USBBUS1；candleLight 选 gs_usb、通道 0；CANalyst-II 选 canalystii。",
            "zlg": "请先安装官方驱动，并把 ControlCAN.dll 放到程序目录或设置 CONTROLCAN_PATH。USBCAN-E-U 用 VCI_SetReference 设波特率，不必填 Timing0/1。",
        }
        placeholders = {
            "simulate": "仿真不使用",
            "socketcan": "can0",
            "slcan": "/dev/ttyUSB0",
            "python-can": "PCAN_USBBUS1 / can0 / 0",
            "zlg": "由下方设备号决定",
        }
        self.backend_hint.setText(hints.get(kind, ""))
        self.channel.setPlaceholderText(placeholders.get(kind, ""))
        zlg = kind == "zlg"
        self._set_conn_row_visible("pcan_iface", kind == "python-can")
        self._set_conn_row_visible("channel", kind in {"socketcan", "slcan", "python-can"})
        self._set_conn_row_visible("tty_baud", kind in {"slcan", "python-can"})
        self._set_conn_row_visible("extra", kind == "python-can")
        self._set_conn_row_visible("zlg_type", zlg)
        self._set_conn_row_visible("zlg_device", zlg)
        self._set_conn_row_visible("zlg_channel", zlg)
        timing = zlg and not uses_setreference(int(self.zlg_type.currentData() or 20))
        self._set_conn_row_visible("zlg_t0", timing)
        self._set_conn_row_visible("zlg_t1", timing)
        if zlg and not timing:
            self.backend_hint.setText(
                "当前型号是 USBCAN-E-U 一类设备：先安装官方驱动，将 ControlCAN.dll 放到程序目录，"
                "型号选 USBCAN-E-U（20），设备号和通道填 0。波特率按上方 CAN 波特率通过 VCI_SetReference 设置，不用填 Timing0/1。"
            )

    def _connect(self) -> None:
        try:
            cfg = self._collect_config()
            self._disconnect()
            self.bus = open_bus(cfg)
        except (ConfigError, CanError, OSError, ValueError) as exc:
            QMessageBox.critical(self, "无法连接", str(exc))
            self.link_state.setText("未连接")
            return
        label = self.backend.currentText()
        self.link_state.setText(f"已连接 · {label} · {cfg.bitrate} bps")
        self._bus_cfg = cfg
        self._log(f"已连接：{label}，CAN 波特率 {cfg.bitrate} bps（必须与固件的 CAN0BT 一致）")
        self._update_actions()

    def _disconnect(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        if self.bus is not None:
            try:
                self.bus.close()
            except Exception as exc:
                self._log(f"关闭适配器时出错：{exc}")
            self.bus = None
        self.link_state.setText("未连接")
        self._bus_cfg = None
        self._update_actions()

    def _pick_hex(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Intel HEX", str(Path.cwd()), "Intel HEX (*.hex *.ihx);;所有文件 (*)")
        if path:
            self._load_hex(path)

    def _load_sample(self) -> None:
        path = resource_dir() / "sample_app.hex"
        self._load_hex(str(path))

    def _load_hex(self, path: str) -> None:
        try:
            parsed = load_intel_hex(path)
            cfg = self._collect_config()
            image = build_image(parsed, cfg)
        except (OSError, ConfigError, ImageError, ValueError) as exc:
            QMessageBox.warning(self, "HEX 无法使用", str(exc))
            return
        self.hex_image = parsed
        self.image = image
        self.hex_path.setText(path)
        self._show_image(image)
        self._log(f"已解析 {path}")
        self._update_actions()

    def _show_image(self, image: ProgramImage) -> None:
        if image.min_address is None:
            span = "无"
        else:
            span = f"0x{image.min_address:04X} – 0x{image.max_address:04X}"
        pages = ", ".join(f"0x{page.address:04X}" for page in image.pages[:8])
        if len(image.pages) > 8:
            pages += " …"
        self.hex_summary.setText(
            f"地址范围 {span}\n"
            f"数据 {image.data_bytes} 字节，记录 {image.record_count} 条，"
            f"累加和 0x{image.byte_sum:08X}\n"
            f"将编程 {len(image.pages)} 页：{pages or '（仅签名）'}"
        )
        self.hex_warn.setText("\n".join(image.warnings))

    def _start(self, mode: str) -> None:
        if self.worker and self.worker.isRunning():
            return
        try:
            cfg = self._collect_config()
            image = None
            if mode == "flash":
                if self.hex_image is None:
                    raise ConfigError("请先选择 HEX 文件")
                image = build_image(self.hex_image, cfg)
                self.image = image
                self._show_image(image)
            if self.bus is not None and self._bus_cfg != cfg:
                self._log("连接参数已改动，重新打开适配器。")
                self._disconnect()
            if self.bus is None:
                self.bus = open_bus(cfg)
                self._bus_cfg = cfg
                self.link_state.setText(f"已连接 · {self.backend.currentText()}")
        except (ConfigError, ImageError, CanError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "不能开始", str(exc))
            return
        self.cancel = threading.Event()
        self.progress.setValue(0)
        keep_in_bootloader = mode == "flash" and self.keep_bl.isChecked()
        if keep_in_bootloader:
            self._log(
                "连续烧录已勾选：本轮烧完不复位器件，烧完可直接再点「开始升级」；"
                "整批结束点「运行应用」让新固件运行。"
            )
        self.worker = FlashWorker(
            self.bus, cfg, image, mode, self.cancel, keep_in_bootloader
        )
        self.worker.logged.connect(self._log)
        self.worker.progressed.connect(self._on_progress)
        self.worker.succeeded.connect(self._on_success)
        self.worker.failed.connect(self._on_failure)
        self._set_running(True)
        self.worker.start()

    def _self_test(self) -> None:
        if self.bus is None:
            QMessageBox.information(self, "总线自检", "请先点“连接”，再运行自检。")
            return
        self._start("selftest")

    def _reset_adapter(self) -> None:
        if self.bus is None:
            QMessageBox.information(self, "重置 CAN 盒", "请先点「连接」，再重置适配器。")
            return
        recover = getattr(self.bus, "recover", None)
        if not callable(recover):
            message = "当前后端不支持在线重置，请点「断开」再「连接」，或拔插一次 CAN 盒。"
        else:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                message = str(recover())
            except Exception as exc:  # 直接把原因告诉操作员
                message = f"重置失败：{exc}\n请点「断开」再「连接」，或拔插一次 CAN 盒。"
            finally:
                QApplication.restoreOverrideCursor()
        self._log(message.replace("\n", " "))
        self._log("重置后建议再点一次「总线自检」确认。")
        QMessageBox.information(self, "重置 CAN 盒", message)

    def _cancel(self) -> None:
        self.cancel.set()
        self._log("正在取消，当前这一帧结束后停止。")

    def _on_progress(self, done: int, total: int, text: str) -> None:
        if total:
            self.progress.setValue(min(1000, int(done * 1000 / total)))
        self.step_label.setText(text)

    def _on_success(self, message: str) -> None:
        mode = self.worker.mode if self.worker else ""
        keep = bool(self.worker and self.worker.keep_in_bootloader)
        self._set_running(False)
        if mode == "selftest":
            self.step_label.setText("自检完成")
        else:
            self.progress.setValue(1000)
            self.step_label.setText("就绪 · 可继续烧录" if keep else "完成")
        self._log(message)
        if keep:
            # 连续烧录时不弹窗，免得每烧一片都要多点一次“OK”。
            return
        QMessageBox.information(self, "总线自检" if mode == "selftest" else "完成", message)

    def _on_failure(self, message: str) -> None:
        self._set_running(False)
        self.step_label.setText("停止")
        self._log(message)
        if message != "已取消":
            QMessageBox.warning(self, "升级没有完成", message)

    def _set_running(self, running: bool) -> None:
        self.connect_btn.setEnabled(not running)
        self.disconnect_btn.setEnabled(not running)
        self.selftest_btn.setEnabled(not running)
        self.reset_btn.setEnabled(not running)
        self.info_btn.setEnabled(not running)
        self.run_btn.setEnabled(not running)
        self.keep_bl.setEnabled(not running)
        self.start_btn.setEnabled(not running and self.hex_image is not None)
        self.cancel_btn.setEnabled(running)
        if running:
            self.step_label.setText("进行中")

    def _update_actions(self) -> None:
        running = bool(self.worker and self.worker.isRunning())
        self._set_running(running)

    def _save_config(self) -> None:
        try:
            cfg = self._collect_config()
        except ConfigError as exc:
            QMessageBox.warning(self, "配置无效", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存配置", str(_app_dir() / _CONFIG_NAME), "JSON (*.json)")
        if not path:
            return
        try:
            cfg.save(path)
        except OSError as exc:
            QMessageBox.warning(self, "无法保存", f"{path}\n{exc}")
            return
        self._log(f"配置已写入 {path}")

    def _load_config_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "加载配置", str(Path.cwd()), "JSON (*.json)")
        if not path:
            return
        try:
            cfg = AppConfig.load(path)
        except (OSError, ConfigError, TypeError, ValueError) as exc:
            QMessageBox.warning(self, "配置无效", str(exc))
            return
        self._apply_config(cfg)
        self._refresh_backend()
        self._log(f"已加载配置 {path}")
        if self.hex_image is not None:
            self._load_hex(self.hex_path.text())

    def _show_help(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("使用说明")
        box.setText("台架上先读引导信息，再烧写。")
        box.setDetailedText(_HELP)
        box.exec()

    def _log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        for line in str(text).splitlines() or [""]:
            self.log_view.appendPlainText(f"{stamp}  {line}")

    def closeEvent(self, event) -> None:
        if self.worker and self.worker.isRunning():
            self.cancel.set()
            self.worker.wait(3000)
        if self.bus is not None:
            try:
                self.bus.close()
            except Exception:
                pass
        event.accept()