# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from runpy import run_path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

project = Path(SPECPATH)
branding = run_path(str(project / 'branding.py'))
app_name = branding['APP_NAME']
icon = str(project / 'assets' / branding['ICON_FILE'])
version = (0, 30, 0, 0)
version_label = '.'.join(map(str, version[:3]))
metadata = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=version, prodvers=version, mask=0x3f, flags=0,
        OS=0x40004, fileType=0x1, subtype=0, date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', app_name),
            StringStruct('FileVersion', version_label),
            StringStruct('InternalName', app_name),
            StringStruct('OriginalFilename', f'{app_name}.exe'),
            StringStruct('ProductName', app_name),
            StringStruct('ProductVersion', version_label),
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])]),
    ],
)

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[(icon, 'assets')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # NotePop draws its own glyphs in memory. The viewer never opens
    # external AVIF or WebP files, so do not unpack those codecs on launch.
    excludes=['PIL.AvifImagePlugin', 'PIL._avif', 'PIL.WebPImagePlugin', 'PIL._webp'],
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
    name=app_name,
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
