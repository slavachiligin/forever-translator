"""Версия из Microsoft Store: программа запущена из пакета MSIX.

Отличия от версии с сайта:
- папка программы только для чтения — настройки и журналы лежат в папке данных пакета
  (%LOCALAPPDATA%\\Packages\\<пакет>\\LocalState), Windows удаляет её вместе с программой;
- обновляет программу магазин, своё обновление выключено;
- автозапуск — «задача запуска» пакета (Параметры → Приложения → Автозагрузка), а не ветка Run.

Только стандартная библиотека: WinRT вызывается через ctypes, лишних файлов в сборке нет.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

STARTUP_TASK_ID = "ForeverTranslatorStartup"  # тот же, что в store/AppxManifest.template.xml
STORE_UPDATES_URL = "ms-windows-store://downloadsandupdates"

# Windows.ApplicationModel.StartupTaskState
DISABLED, DISABLED_BY_USER, ENABLED, DISABLED_BY_POLICY, ENABLED_BY_POLICY = range(5)


def package_family_name() -> str | None:
    """Имя пакета MSIX, из которого запущена программа; None — обычный запуск."""
    try:
        query = ctypes.windll.kernel32.GetCurrentPackageFamilyName
    except (AttributeError, OSError):
        return None
    query.argtypes = [ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    query.restype = ctypes.c_long
    length = wintypes.UINT(0)
    if query(ctypes.byref(length), None) != 122 or not length.value:  # ERROR_INSUFFICIENT_BUFFER
        return None  # 15700 — процесс запущен не из пакета
    buf = ctypes.create_unicode_buffer(length.value)
    return buf.value if query(ctypes.byref(length), buf) == 0 else None


def data_dir(family: str) -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    folder = os.path.join(base, "Packages", family, "LocalState")
    os.makedirs(folder, exist_ok=True)
    return folder


# --- автозапуск: Windows.ApplicationModel.StartupTask ----------------------------------

class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _Guid:
    guid = _Guid()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p("{" + text + "}"), ctypes.byref(guid))
    return guid


_IID_STATICS = "ee5b60bd-a148-41a7-b26e-e8b88a1e62f8"     # IStartupTaskStatics
_IID_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"  # IAsyncInfo


def _call(obj: ctypes.c_void_p, index: int, *pointers) -> None:
    """Метод COM-объекта по номеру в таблице; ошибка HRESULT превращается в OSError."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    types = [ctypes.c_void_p] * (len(pointers) + 1)
    ctypes.WINFUNCTYPE(ctypes.HRESULT, *types)(table[index])(obj, *pointers)


def _out(obj: ctypes.c_void_p, index: int, result, *pointers) -> None:
    """Метод с одним выходным значением (оно всегда последнее)."""
    _call(obj, index, *pointers, ctypes.addressof(result))


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)


def _wait(operation: ctypes.c_void_p, timeout: float = 5.0) -> None:
    info, iid = ctypes.c_void_p(), _guid(_IID_ASYNC_INFO)
    _out(operation, 0, info, ctypes.addressof(iid))  # QueryInterface
    try:
        deadline = time.time() + timeout
        while True:
            status = ctypes.c_int()
            _out(info, 7, status)
            if status.value == 1:
                return
            if status.value != 0:
                raise OSError("Windows не выполнила запрос об автозапуске")
            if time.time() > deadline:
                raise OSError("Windows не ответила на запрос об автозапуске")
            time.sleep(0.02)
    finally:
        _release(info)


def _with_task(action):
    """Выполняет action(задача) в отдельном потоке: там свой режим COM, окна Tk не мешают."""
    box: dict = {}

    def work() -> None:
        combase = ctypes.WinDLL("combase")
        combase.WindowsCreateString.argtypes = [wintypes.LPCWSTR, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)]
        combase.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        combase.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        combase.RoGetActivationFactory.restype = ctypes.HRESULT
        strings, objects = [], []

        def hstring(text: str) -> ctypes.c_void_p:
            handle = ctypes.c_void_p()
            combase.WindowsCreateString(text, len(text), ctypes.byref(handle))
            strings.append(handle)
            return handle

        initialized = combase.RoInitialize(1) in (0, 1)
        try:
            factory, iid = ctypes.c_void_p(), _guid(_IID_STATICS)
            combase.RoGetActivationFactory(hstring("Windows.ApplicationModel.StartupTask"), ctypes.byref(iid),
                                           ctypes.byref(factory))
            objects.append(factory)
            operation = ctypes.c_void_p()
            _out(factory, 7, operation, hstring(STARTUP_TASK_ID))  # GetAsync
            objects.append(operation)
            _wait(operation)
            task = ctypes.c_void_p()
            _out(operation, 8, task)  # GetResults
            objects.append(task)
            box["result"] = action(task, objects)
        except Exception as exc:  # noqa: BLE001 — передаём в вызвавший поток
            box["error"] = exc
        finally:
            for obj in reversed(objects):
                _release(obj)
            for handle in strings:
                combase.WindowsDeleteString(handle)
            if initialized:
                combase.RoUninitialize()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(12)
    if "error" in box:
        raise box["error"] if isinstance(box["error"], OSError) else OSError(str(box["error"]))
    if "result" not in box:
        raise OSError("Windows не ответила на запрос об автозапуске")
    return box["result"]


def _state(task: ctypes.c_void_p) -> int:
    value = ctypes.c_int()
    _out(task, 8, value)
    return value.value


def startup_state() -> int:
    return _with_task(lambda task, _objects: _state(task))


def startup_enabled() -> bool:
    try:
        return startup_state() in (ENABLED, ENABLED_BY_POLICY)
    except OSError:
        return False


def set_startup(enabled: bool) -> None:
    def change(task: ctypes.c_void_p, objects: list) -> int:
        if not enabled:
            _call(task, 7)
            return _state(task)
        operation = ctypes.c_void_p()
        _out(task, 6, operation)  # RequestEnableAsync
        objects.append(operation)
        _wait(operation)
        value = ctypes.c_int()
        _out(operation, 8, value)
        return value.value

    state = _with_task(change)
    if enabled and state == DISABLED_BY_USER:
        raise OSError("автозапуск выключен в самой Windows. Включи его там: Параметры → Приложения → "
                      "Автозагрузка → Forever Translator")
    if enabled and state not in (ENABLED, ENABLED_BY_POLICY):
        raise OSError("Windows не разрешила автозапуск")
