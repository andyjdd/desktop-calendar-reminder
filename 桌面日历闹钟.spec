# -*- mode: python ; coding: utf-8 -*-

# 自动从 config.py 读取 APP_NAME / VERSION，使打包产物文件名始终带版号
import os
import re

from PyInstaller.utils.hooks import collect_data_files
_CFG_TEXT = open(os.path.join(SPECPATH, 'config.py'), encoding='utf-8').read()
APP_NAME = re.search(r"APP_NAME\s*=\s*['\"]([^'\"]+)['\"]", _CFG_TEXT).group(1)
VERSION = re.search(r"VERSION\s*=\s*['\"]([^'\"]+)['\"]", _CFG_TEXT).group(1)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('resources', 'resources')] + collect_data_files('tkinterdnd2'),
    hiddenimports=['pystray._win32', 'win32gui', 'win32con', 'win32api',
                   'tkinterdnd2'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f'{APP_NAME}_{VERSION}',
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
