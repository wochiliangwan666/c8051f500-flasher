@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 重新打包 C8051F500 固件升级工具 ===
python -m pip install --quiet pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name C8051F500_Flasher ^
  --paths src ^
  --add-data "src\c8051f500_flasher\resources;c8051f500_flasher\resources" ^
  run_gui.py
echo.
echo 生成结果: dist\C8051F500_Flasher.exe
pause
