# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

icon = 'assets/combo-styles/02-frosted-acrylic-app.ico'
version = (0, 10, 0, 0)
version_label = '.'.join(map(str, version[:3]))
metadata = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=version, prodvers=version, mask=0x3f, flags=0,
        OS=0x40004, fileType=0x1, subtype=0, date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'AirNote'),
            StringStruct('FileVersion', version_label),
            StringStruct('InternalName', 'AirNote'),
            StringStruct('OriginalFilename', 'AirNote.exe'),
            StringStruct('ProductName', 'AirNote'),
            StringStruct('ProductVersion', version_label),
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])]),
    ],
)

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[(icon, 'assets/combo-styles')],
    hiddenimports=[],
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
    name='AirNote',
    icon=icon,
    version=metadata,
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
