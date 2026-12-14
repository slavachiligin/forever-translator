# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

_HERE = SPECPATH.replace('\\', '/')  # папка translator: сборка работает из любой папки и в CI

datas = [(_HERE + '/icon.ico', '.')]
binaries = []
hiddenimports = ['ocr']
tmp_ret = collect_all('winrt')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    [_HERE + '/translator.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PIL', 'ssl', '_ssl', '_hashlib', 'unicodedata', 'unittest', 'pydoc', 'xmlrpc', 'xml', 'pyexpat', 'lzma', '_lzma', 'bz2', '_bz2', 'decimal', '_decimal', 'sqlite3', 'setuptools', 'pkg_resources', 'distutils', 'lib2to3', 'doctest', 'pdb', 'ftplib', 'tkinter.test', 'test'],
    noarchive=False,
    optimize=0,
)

# Убираем данные Tcl/Tk, которые программе не нужны: часовые пояса, переводы
# диалогов, картинки демо и редкие кодировки (оставляем русские и западные).
_KEEP_ENC = {"cp1251.enc", "cp1252.enc", "cp866.enc", "koi8-r.enc", "koi8-u.enc", "ascii.enc",
             "iso8859-1.enc", "iso8859-5.enc", "iso8859-15.enc", "cp1250.enc", "cp437.enc", "cp850.enc"}

def _keep(entry):
    d = entry[0].replace("\\", "/")
    for prefix in ("_tcl_data/tzdata", "_tcl_data/msgs", "_tk_data/msgs", "_tk_data/images", "_tk_data/demos"):
        if d.startswith(prefix):
            return False
    if d.startswith("_tcl_data/encoding/"):
        return d.rsplit("/", 1)[-1] in _KEEP_ENC
    return True

a.datas = [entry for entry in a.datas if _keep(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ForeverTranslator',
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
    icon=[_HERE + '/icon.ico'],
)
