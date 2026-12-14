# -*- mode: python ; coding: utf-8 -*-
# Установщик Forever Translator: один exe (окно установки + архив программы внутри).
# Собирается из build_setup.py, который кладёт payload.zip и payload_version.txt в build/installer.
import os
import re

from PyInstaller.utils.win32 import versioninfo as vi

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))
STAGE = os.path.join(ROOT, 'build', 'installer')
_VERSION = open(os.path.join(STAGE, 'payload_version.txt'), encoding='utf-8').read().strip()
_NUMS = tuple((list(map(int, re.findall(r'\d+', _VERSION))) + [0, 0, 0, 0])[:4])
VERSION_INFO = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=_NUMS, prodvers=_NUMS, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1,
                         subtype=0x0, date=(0, 0)),
    kids=[
        vi.StringFileInfo([vi.StringTable('041904B0', [
            vi.StringStruct('CompanyName', 'Forever Translator'),
            vi.StringStruct('FileDescription', 'Установка Forever Translator — переводчик чата WoW'),
            vi.StringStruct('FileVersion', _VERSION),
            vi.StringStruct('InternalName', 'ForeverTranslatorSetup'),
            vi.StringStruct('LegalCopyright', '© 2026 Forever Translator'),
            vi.StringStruct('OriginalFilename', 'ForeverTranslatorSetup.exe'),
            vi.StringStruct('ProductName', 'Forever Translator'),
            vi.StringStruct('ProductVersion', _VERSION),
        ])]),
        vi.VarFileInfo([vi.VarStruct('Translation', [0x0419, 1200])]),
    ],
)

a = Analysis(
    [os.path.join(ROOT, 'installer', 'setup.py')],
    pathex=[os.path.join(ROOT, 'translator')],
    datas=[(os.path.join(STAGE, 'payload.zip'), '.'), (os.path.join(STAGE, 'payload_version.txt'), '.'),
           (os.path.join(ROOT, 'translator', 'icon.ico'), '.'), (os.path.join(ROOT, 'translator', 'icon_64.png'), '.'),
           (os.path.join(ROOT, 'installer', 'privacy_ru.txt'), '.')],
    hiddenimports=['installkit'],
    excludes=['numpy', 'onnxruntime', 'PIL', 'winrt', 'unittest', 'pydoc', 'xmlrpc', 'sqlite3', 'lzma', 'bz2',
              'decimal', 'ssl', '_ssl', 'setuptools', 'pkg_resources', 'distutils', 'lib2to3', 'doctest', 'pdb'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='ForeverTranslatorSetup',
    debug=False, strip=False, upx=False, console=False,
    icon=os.path.join(ROOT, 'translator', 'icon.ico'),
    version=VERSION_INFO,
)
