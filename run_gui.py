"""PyInstaller entry point for the desktop flasher.

``python -m c8051f500_flasher`` still works for development; this file only
exists so the whole package can be frozen into a single .exe.
"""

from c8051f500_flasher.__main__ import main

if __name__ == "__main__":
    main()
