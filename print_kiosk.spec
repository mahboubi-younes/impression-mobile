# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec pour Impression Mobile
# Créé par Younes Mahboubi. Copyright © 2026 Younes Mahboubi. All rights reserved.

from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = collect_all("customtkinter")
datas += [("kiosk/assets/*", "kiosk/assets")]
hiddenimports += [
    "win32timezone",
    "win32print",
    "win32gui",
    "win32ui",
    "win32con",
    "win32com.client",
    "pythoncom",
    "fitz",
    "waitress",
    "flask",
    "qrcode",
]

a = Analysis(
    ["run_kiosk.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ImpressionMobile",
    icon="kiosk/assets/icon.ico",
    version="version_info.txt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
