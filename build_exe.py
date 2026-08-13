# -*- coding: utf-8 -*-
"""
以 PyInstaller 打包成單一 EXE。
執行：python build_exe.py
產出：dist/政府電子採購網等標期標案蒐集程式.exe
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "政府電子採購網等標期標案蒐集程式"


def main() -> None:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        f"--name={NAME}",
        "--collect-all=customtkinter",
        "--hidden-import=openpyxl",
        "--hidden-import=bs4",
        "--hidden-import=schedule",
        "--hidden-import=export_utils",
        "--hidden-import=config_store",
        "--hidden-import=scraper",
        str(ROOT / "app.py"),
    ]
    print("執行：", " ".join(cmd))
    subprocess.check_call(cmd, cwd=str(ROOT))
    exe = ROOT / "dist" / f"{NAME}.exe"
    print(f"\n完成：{exe}")
    if exe.exists():
        print(f"大小：{exe.stat().st_size / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    main()
