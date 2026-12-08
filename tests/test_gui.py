import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QWidget,
)

from c8051f500_flasher.ui.main_window import MainWindow, _UI_FONT_CANDIDATES, _ui_font


def _app():
    return QApplication.instance() or QApplication([])


def _show(window: MainWindow, width: int = 1180, height: int = 820) -> None:
    window.resize(width, height)
    window.show()
    QApplication.processEvents()
    window._apply_splitter_sizes()
    QApplication.processEvents()
    QTest.qWait(20)


def _mapped_rect(widget: QWidget, window: QWidget) -> QRect:
    return QRect(widget.mapTo(window, widget.rect().topLeft()), widget.rect().size())


def _visible_rect(widget: QWidget, window: QWidget) -> QRect:
    rect = _mapped_rect(widget, window)
    current = widget.parentWidget()
    while current is not None:
        if isinstance(current, QAbstractScrollArea):
            vp = current.viewport()
            rect = rect.intersected(QRect(vp.mapTo(window, vp.rect().topLeft()), vp.rect().size()))
        current = current.parentWidget()
    return rect.intersected(window.rect())


def _visible_in_window(widget: QWidget, window: QWidget) -> bool:
    if not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
        return False
    rect = _visible_rect(widget, window)
    return rect.width() >= 8 and rect.height() >= 8


def _leaf_controls(window: QWidget):
    kinds = (QLabel, QLineEdit, QComboBox, QPushButton, QCheckBox, QProgressBar)
    for widget in window.findChildren(QWidget):
        if not isinstance(widget, kinds) or not widget.isVisible():
            continue
        parent = widget.parentWidget()
        if isinstance(parent, (QComboBox, QPushButton, QLineEdit, QProgressBar)):
            continue
        if widget.width() <= 1 or widget.height() <= 1:
            continue
        yield widget


def _overlaps(window: QWidget) -> list[str]:
    leaves = list(_leaf_controls(window))
    found = []
    for index, left in enumerate(leaves):
        left_rect = _visible_rect(left, window)
        for right in leaves[index + 1 :]:
            inter = left_rect.intersected(_visible_rect(right, window))
            if inter.width() > 2 and inter.height() > 2:
                found.append(
                    f"{left.__class__.__name__}:{left.objectName() or left.property('text') or left}"
                    f" overlaps {right.__class__.__name__}:{right.objectName() or right.property('text') or right}"
                    f" at {inter.getRect()}"
                )
    return found


def test_window_parses_sample_and_flashes_in_simulation(monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Ok))
    app = _app()
    assert app is not None

    def dismiss() -> None:
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QMessageBox):
                widget.done(0)

    timer = QTimer()
    timer.timeout.connect(dismiss)
    timer.start(100)
    window = MainWindow()
    assert "还没有选择" in window.hex_path.text()
    window._load_sample()
    assert window.image is not None
    assert "0x1000" in window.hex_summary.text()
    assert window.image.record_count > 0
    window._connect()
    assert "已连接" in window.link_state.text()
    window._start("flash")
    for _ in range(120):
        QTest.qWait(50)
        if "升级完成" in window.log_view.toPlainText():
            break
    log = window.log_view.toPlainText()
    assert "升级完成" in log, log
    assert "TX" in log and "RX" in log
    window.close()


def test_action_bar_fits_at_the_minimum_window_size():
    app = _app()
    assert app is not None
    window = MainWindow()
    _show(window, 960, 700)
    for widget in (window.info_btn, window.start_btn, window.run_btn, window.cancel_btn, window.keep_bl):
        assert _visible_in_window(widget, window), widget.text()
    overlaps = _overlaps(window)
    assert overlaps == [], overlaps
    window.close()


def test_reset_adapter_button_reports_and_calls_recover(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda _parent, _title, text, *_a, **_k: seen.append(text)),
    )
    app = _app()
    assert app is not None
    window = MainWindow()

    window._reset_adapter()  # 还没连接
    assert any("请先点" in text for text in seen), seen

    class FakeBus:
        def __init__(self) -> None:
            self.recovered = 0

        def recover(self) -> str:
            self.recovered += 1
            return "已重置 CAN 通道：ResetCAN → 重新初始化 → StartCAN（设备未关闭）"

        def send(self, _frame) -> None:
            return None

        def recv(self, _timeout):
            return None

        def close(self) -> None:
            return None

    bus = FakeBus()
    window.bus = bus
    window._reset_adapter()
    assert bus.recovered == 1
    assert "已重置 CAN 通道" in window.log_view.toPlainText()
    window.close()


def test_layout_keeps_controls_visible_and_hides_irrelevant_rows():
    app = _app()
    assert app is not None
    window = MainWindow()
    font = window.font()
    assert font.family() in _UI_FONT_CANDIDATES or font.family() == _ui_font().family()
    assert font.family() != "WenQuanYi Micro Hei" or font.family() == _ui_font().family()

    _show(window, 1180, 820)
    assert window.connect_btn.isVisible()
    assert window.disconnect_btn.isVisible()
    assert _visible_in_window(window.connect_btn, window)
    assert _visible_in_window(window.disconnect_btn, window)
    assert window.log_view.minimumHeight() >= 140
    assert window.log_view.height() >= 140
    assert window.progress.isVisible()
    assert window.progress.height() >= 18
    assert _visible_in_window(window.progress, window)
    assert window.step_label.isVisible()
    assert "空闲" in window.step_label.text()
    assert _visible_in_window(window.step_label, window)
    overlaps = _overlaps(window)
    assert overlaps == [], overlaps

    # Default backend is simulate: hide python-can / ZLG / serial-only rows.
    assert not window.pcan_iface.isVisible()
    assert not window.channel.isVisible()
    assert not window.tty_baud.isVisible()
    assert not window.extra.isVisible()
    assert not window.zlg_type.isVisible()
    assert window.bitrate.isVisible()
    assert window.host_id.isVisible()
    assert window.write_id.isVisible()
    assert window.device_id.isVisible()
    assert window.extended.isVisible()
    assert window.write_id.text().startswith("0x1B1")
    assert window.device_id.text().startswith("0x2B1")

    index = window.backend.findData("zlg")
    window.backend.setCurrentIndex(index)
    QApplication.processEvents()
    assert window.zlg_type.isVisible()
    assert window.zlg_device.isVisible()
    assert window.zlg_channel.isVisible()
    assert not window.pcan_iface.isVisible()
    assert not window.channel.isVisible()
    assert not window.tty_baud.isVisible()
    assert not window.extra.isVisible()
    assert window.zlg_type.currentData() == 20
    assert not window.zlg_t0.isVisible()
    assert not window.zlg_t1.isVisible()
    assert window.connect_btn.isVisible()
    assert _visible_in_window(window.connect_btn, window)
    overlaps = _overlaps(window)
    assert overlaps == [], overlaps

    # Classic USBCAN2 still uses Timing0/Timing1.
    usbcan2 = window.zlg_type.findData(4)
    window.zlg_type.setCurrentIndex(usbcan2)
    QApplication.processEvents()
    assert window.zlg_t0.isVisible()
    assert window.zlg_t1.isVisible()

    index = window.backend.findData("python-can")
    window.backend.setCurrentIndex(index)
    QApplication.processEvents()
    assert window.pcan_iface.isVisible()
    assert window.channel.isVisible()
    assert window.tty_baud.isVisible()
    assert window.extra.isVisible()
    assert not window.zlg_type.isVisible()

    # A shorter window must keep connect buttons, progress, and a usable log.
    window.backend.setCurrentIndex(window.backend.findData("zlg"))
    _show(window, 1180, 700)
    assert _visible_in_window(window.connect_btn, window)
    assert _visible_in_window(window.disconnect_btn, window)
    assert window.log_view.height() >= 140
    assert _visible_in_window(window.progress, window)
    assert _visible_in_window(window.step_label, window)
    overlaps = _overlaps(window)
    assert overlaps == [], overlaps
    window.close()
