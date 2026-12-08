"""Runs a bootloader session off the UI thread."""

from __future__ import annotations

import traceback

from PyQt6.QtCore import QThread, pyqtSignal

from ..bus_test import run_bus_test
from ..protocol import BootloaderSession, Cancelled


class FlashWorker(QThread):
    logged = pyqtSignal(str)
    progressed = pyqtSignal(int, int, str)
    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, bus, cfg, image, mode: str, cancel, keep_in_bootloader: bool = False) -> None:
        super().__init__()
        self.bus = bus
        self.cfg = cfg
        self.image = image
        self.mode = mode
        self.cancel = cancel
        self.keep_in_bootloader = keep_in_bootloader

    def run(self) -> None:
        try:
            if self.mode == "selftest":
                self.succeeded.emit(
                    run_bus_test(self.bus, self.cfg, self.logged.emit, self.cancel)
                )
                return
            session = BootloaderSession(
                self.bus,
                self.cfg,
                self.logged.emit,
                self.progressed.emit,
                self.cancel,
            )
            if self.mode == "info":
                self.succeeded.emit(session.read_info())
            elif self.mode == "run":
                session.run_application()
                self.succeeded.emit("已发送复位命令（0x98），器件应开始运行应用。")
            else:
                session.flash(self.image, self.keep_in_bootloader)
                self.succeeded.emit(
                    "升级完成，器件仍保持在引导程序，可继续烧录。"
                    if self.keep_in_bootloader
                    else "升级完成。"
                )
        except Cancelled as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.logged.emit(traceback.format_exc())
            self.failed.emit(str(exc))