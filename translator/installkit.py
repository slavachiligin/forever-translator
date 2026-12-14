"""Установка и удаление Forever Translator в Windows — общее для установщика (installer/setup.py)
и самой программы (`ForeverTranslator.exe --uninstall`). Только стандартная библиотека.

Ставим для текущего пользователя, без прав администратора:
- папка        %LOCALAPPDATA%\\Programs\\Forever Translator (там же программа обновляется сама);
- ярлыки        «Пуск → Forever Translator» и (по желанию) на рабочем столе;
- «Приложения»  HKCU\\…\\Uninstall\\ForeverTranslator → кнопка «Удалить» в Параметрах Windows
                и в «Программах и компонентах» запускает `ForeverTranslator.exe --uninstall`.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import time
import winreg
from ctypes import wintypes

APP_NAME = "Forever Translator"
EXE_NAME = "ForeverTranslator.exe"
PUBLISHER = "Forever Translator"
SITE_URL = "https://translator.chilldevs.com/"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ForeverTranslator"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "ForeverTranslator"
SHORTCUT_NAME = "Forever Translator.lnk"
KEEP_FILES = {"config.json"}  # при обновлении поверх — настройки и ключи не трогаем


def default_dir() -> str:
    """C:\\Program Files\\Forever Translator — системный диск, как у обычных программ."""
    base = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    return os.path.join(base, APP_NAME)


def can_write(folder: str) -> bool:
    """Можно ли без прав администратора создать папку и писать в неё."""
    probe = folder
    while probe and not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        test = os.path.join(probe, f".ft-write-test-{os.getpid()}")
        with open(test, "w"):
            pass
        os.remove(test)
        return True
    except OSError:
        return False


def current_user_sid() -> str:
    """SID текущего пользователя («S-1-5-21-…») — ему даём право писать в папку программы."""
    advapi = ctypes.windll.advapi32
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        raise OSError("не удалось узнать пользователя")
    try:
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise OSError("не удалось узнать пользователя")
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(ctypes.c_void_p(sid_ptr), ctypes.byref(text)):
            raise OSError("не удалось узнать пользователя")
        try:
            return text.value
        finally:
            kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel.CloseHandle(token)


def prepare_dir(folder: str, sid: str) -> None:
    """(С правами администратора.) Создать папку и дать пользователю право менять её содержимое:
    программа сама обновляется и хранит настройки рядом с собой — без запросов администратора."""
    os.makedirs(folder, exist_ok=True)
    result = subprocess.run(["icacls", folder, "/grant", f"*{sid}:(OI)(CI)M"], capture_output=True,
                            creationflags=0x08000000)
    if result.returncode != 0:
        raise OSError(f"не удалось выдать права на папку (icacls {result.returncode})")


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def run_elevated(exe: str, params: str) -> int:
    """Запустить с правами администратора (окно UAC) и дождаться. 1223 — пользователь отказал."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.nShow = "runas", exe, params, 0
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        return ctypes.get_last_error() or 1
    kernel = ctypes.windll.kernel32
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel.CloseHandle(info.hProcess)
    return code.value


def backup_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")
    return os.path.join(base, APP_NAME)


# --- особые папки (рабочий стол может быть перенесён в OneDrive) -------------------

CSIDL_PROGRAMS = 0x02
CSIDL_DESKTOPDIRECTORY = 0x10


def special_folder(csidl: int) -> str:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return buf.value


def shortcut_paths() -> dict[str, str]:
    return {"start": os.path.join(special_folder(CSIDL_PROGRAMS), SHORTCUT_NAME),
            "desktop": os.path.join(special_folder(CSIDL_DESKTOPDIRECTORY), SHORTCUT_NAME)}


# --- ярлык .lnk через COM (IShellLinkW + IPersistFile), без pywin32 ------------------

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> GUID:
    guid = GUID()
    ctypes.windll.ole32.CLSIDFromString(text, ctypes.byref(guid))
    return guid


def _call(obj: ctypes.c_void_p, index: int, argtypes: tuple, *args, restype=ctypes.HRESULT):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
    return fn(obj, *args)


def make_shortcut(path: str, target: str, workdir: str, description: str, icon: str | None = None,
                  arguments: str = "") -> None:
    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    link = ctypes.c_void_p()
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    hr = ole32.CoCreateInstance(ctypes.byref(_guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                                ctypes.byref(_guid("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(link))
    if hr != 0:
        raise OSError(f"ярлык не создаётся (CoCreateInstance {hr & 0xFFFFFFFF:#x})")
    persist = ctypes.c_void_p()
    try:
        _call(link, 20, (wintypes.LPCWSTR,), target)                      # SetPath
        _call(link, 9, (wintypes.LPCWSTR,), workdir)                      # SetWorkingDirectory
        _call(link, 7, (wintypes.LPCWSTR,), description)                  # SetDescription
        if arguments:
            _call(link, 11, (wintypes.LPCWSTR,), arguments)               # SetArguments
        _call(link, 17, (wintypes.LPCWSTR, ctypes.c_int), icon or target, 0)  # SetIconLocation
        _call(link, 0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)),  # QueryInterface
              ctypes.byref(_guid("{0000010b-0000-0000-C000-000000000046}")), ctypes.byref(persist))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _call(persist, 6, (wintypes.LPCWSTR, wintypes.BOOL), path, True)  # IPersistFile::Save
    finally:
        for obj in (persist, link):
            if obj:
                _call(obj, 2, (), restype=ctypes.c_ulong)                 # Release


def remove_shortcuts() -> None:
    for path in shortcut_paths().values():
        try:
            os.remove(path)
        except OSError:
            pass


# --- реестр: «Приложения», автозапуск --------------------------------------------

def installed_location() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return winreg.QueryValueEx(key, "InstallLocation")[0] or None
    except OSError:
        return None


def installed_version() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return str(winreg.QueryValueEx(key, "DisplayVersion")[0]) or None
    except OSError:
        return None


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except OSError:
        return False


def same_dir(a: str | None, b: str | None) -> bool:
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def folder_size_kb(folder: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total // 1024


def register(install_dir: str, version: str) -> None:
    exe = os.path.join(install_dir, EXE_NAME)
    values = {
        "DisplayName": APP_NAME,
        "DisplayVersion": version,
        "Publisher": PUBLISHER,
        "DisplayIcon": f"{exe},0",
        "InstallLocation": install_dir,
        "UninstallString": f'"{exe}" --uninstall',
        "QuietUninstallString": f'"{exe}" --uninstall --quiet',
        "URLInfoAbout": SITE_URL,
        "HelpLink": SITE_URL,
        "InstallDate": time.strftime("%Y%m%d"),
        "Comments": "Переводчик чата World of Warcraft",
    }
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, folder_size_kb(install_dir))


def set_display_version(app_dir: str, version: str) -> None:
    """Программа обновилась сама — пусть и в «Приложениях» стоит новая версия."""
    if not same_dir(installed_location(), app_dir):
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            if winreg.QueryValueEx(key, "DisplayVersion")[0] != version:
                winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
    except OSError:
        pass


def unregister() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass


def set_autostart(install_dir: str, enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, f'"{os.path.join(install_dir, EXE_NAME)}"')
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except OSError:
                pass


# --- настройки при переустановке -----------------------------------------------

def backup_config(install_dir: str) -> None:
    source = os.path.join(install_dir, "config.json")
    if os.path.exists(source):
        os.makedirs(backup_dir(), exist_ok=True)
        shutil.copy2(source, os.path.join(backup_dir(), "config.backup.json"))


def restore_config(install_dir: str) -> bool:
    source = os.path.join(backup_dir(), "config.backup.json")
    target = os.path.join(install_dir, "config.json")
    if os.path.exists(source) and not os.path.exists(target):
        shutil.copy2(source, target)
        return True
    return False


# --- удаление папки после выхода программы ----------------------------------------

def looks_like_install(folder: str) -> bool:
    """Удаляем только то, что действительно наша установка (а не, например, «Загрузки»)."""
    return (os.path.isfile(os.path.join(folder, EXE_NAME)) and os.path.isdir(os.path.join(folder, "_internal"))
            and same_dir(installed_location(), folder))


# Что программа сама кладёт в свою папку. Удаляется только это — чужие файлы, если кто-то
# поставил программу в обжитую папку, остаются на месте вместе с самой папкой.
OUR_FILES = {"config.json", "translator.log", "activity.log", "activity.log.old", "last_capture.png", "last_ocr.txt",
             "selftest.txt", "инструкция.txt", "forevertranslator.download", "forevertranslator.new.exe"}
OUR_DIRS = {".update"}
_OLD_RE = re.compile(r"^forevertranslator\.old[-\d]*\.exe$|\.old-\d+(\.exe)?$", re.IGNORECASE)


def remove_own_files(folder: str) -> None:
    """Пока программа ещё запущена — стирает всё своё, кроме exe и _internal (они заняты)."""
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        low = name.lower()
        try:
            if os.path.isdir(path) and low in OUR_DIRS:
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.isfile(path) and (low in OUR_FILES or _OLD_RE.search(low)):
                os.remove(path)
        except OSError:
            pass


def schedule_removal(folder: str) -> None:
    """Запущенный exe сам себя удалить не может: exe и _internal удалит cmd через пару секунд после
    выхода, а саму папку — только если она опустела (rmdir без /s чужое не тронет)."""
    remove_own_files(folder)
    flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
    internal = os.path.join(folder, "_internal")
    exe = os.path.join(folder, EXE_NAME)
    subprocess.Popen(f'cmd.exe /c ping 127.0.0.1 -n 4 > nul & rmdir /s /q "{internal}" & del /f /q "{exe}"'
                     f' & rmdir "{folder}"', creationflags=flags, close_fds=True,
                     cwd=os.environ.get("TEMP") or "C:\\")
