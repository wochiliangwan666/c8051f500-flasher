"""Launch the desktop flasher: ``python -m c8051f500_flasher``."""

from __future__ import annotations

import sys


def main() -> None:
    from PyQt6.QtWidgets import QApplication

    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("C8051F500 CAN 固件升级")
    app.setOrganizationName("c8051f500-flasher")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()