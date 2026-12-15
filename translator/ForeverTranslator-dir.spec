# -*- mode: python ; coding: utf-8 -*-
import re

from PyInstaller.utils.hooks import collect_all

_HERE = SPECPATH.replace('\\', '/')  # папка translator: сборка работает из любой папки и в CI
from PyInstaller.utils.win32 import versioninfo as vi
from PyInstaller.utils.win32 import winmanifest

# Сведения о файле (Свойства → Подробно): программа без издателя и версии чаще вызывает
# ложную тревогу у антивирусов («файл содержит вирус или потенциально нежелательную программу»).
_SRC = _HERE + '/translator.py'
_VERSION = re.search(r'^APP_VERSION = "([^"]+)"', open(_SRC, encoding='utf-8').read(), re.M).group(1)
_NUMS = tuple((list(map(int, re.findall(r'\d+', _VERSION))) + [0, 0, 0, 0])[:4])
VERSION_INFO = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=_NUMS, prodvers=_NUMS, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1,
                         subtype=0x0, date=(0, 0)),
    kids=[
        vi.StringFileInfo([vi.StringTable('041904B0', [
            vi.StringStruct('CompanyName', 'Forever Translator'),
            vi.StringStruct('FileDescription', 'Forever Translator — переводчик чата WoW'),
            vi.StringStruct('FileVersion', _VERSION),
            vi.StringStruct('InternalName', 'ForeverTranslator'),
            vi.StringStruct('LegalCopyright', '© 2026 Forever Translator'),
            vi.StringStruct('OriginalFilename', 'ForeverTranslator.exe'),
            vi.StringStruct('ProductName', 'Forever Translator'),
            vi.StringStruct('ProductVersion', _VERSION),
        ])]),
        vi.VarFileInfo([vi.VarStruct('Translation', [0x0419, 1200])]),
    ],
)

# Масштаб экрана: тот же режим (system), что main() включает после запуска через SetProcessDpiAwareness(1).
# В самом exe его видит проверка Microsoft Store; координаты окон от этого не меняются.
_DPI = b'<dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true</dpiAware>'
MANIFEST = winmanifest._DEFAULT_MANIFEST_XML.replace(b'<windowsSettings>', b'<windowsSettings>' + _DPI).decode('utf-8')
assert 'dpiAware' in MANIFEST

datas = [(_HERE + '/icon.ico', '.'),
         (_HERE + '/icon_64.png', '.')]  # значок в меню у часов
# Модели сильного распознавания (PP-OCR) и снимок чата для самопроверки → _internal/models
_MODELS = _HERE + '/models'
datas += [(f'{_MODELS}/{name}', 'models') for name in (
    'PP-OCRv6_det_small.onnx', 'cyrillic_PP-OCRv5_rec_mobile.onnx', 'PP-OCRv6_rec_small.onnx',
    'selftest_chat.npz', 'README.txt')]
binaries = []
hiddenimports = ['ocr', 'strong_ocr', 'traymenu', 'gemini', 'clipimage', 'tkinter.filedialog']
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
    # numpy и onnxruntime — отдельными файлами в _internal, а не внутри exe: они не меняются
    # от версии к версии, и умное обновление не тянет их заново (exe остаётся ≈2,5 МБ).
    module_collection_mode={'numpy': 'pyc', 'onnxruntime': 'pyc'},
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

# Сборка папкой: маленький ForeverTranslator.exe (загрузчик + код программы) и _internal\
# с библиотеками. Обновления качают только изменившиеся файлы (обычно — один exe).
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ForeverTranslator',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[_HERE + '/icon.ico'],
    version=VERSION_INFO,
    manifest=MANIFEST,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='ForeverTranslator',
)