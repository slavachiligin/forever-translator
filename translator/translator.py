"""Forever Translator — переводчик чата WoW Forever поверх игры.

Раз в секунду снимает область экрана с чатом WoW, распознаёт текст встроенным
OCR Windows, переводит иностранные сообщения на русский и переводит твои ответы
на язык группы, кладя результат в буфер обмена.

Два вида окна (config.json → "mode"):
  overlay — прозрачный текст без рамки над чатом WoW, клики проходят в игру;
  window  — обычное окно поверх игры.

Запуск:  pythonw translator.py
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import ctypes
import glob
import base64
import hashlib
import platform
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
import tkinter as tk
import tkinter.font as tkfont
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass
from tkinter import ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402
import installkit  # noqa: E402
import updsign  # noqa: E402
import gemini  # noqa: E402
import slang  # noqa: E402
import clipimage  # noqa: E402
import traymenu  # noqa: E402
import wowslang  # noqa: E402

# В собранном .exe настройки и журналы лежат рядом с самим .exe.
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
ERROR_LOG_PATH = os.path.join(APP_DIR, "translator.log")
DEBUG_IMAGE_PATH = os.path.join(APP_DIR, "last_capture.png")
DEBUG_TEXT_PATH = os.path.join(APP_DIR, "last_ocr.txt")
ACTIVITY_LOG_PATH = os.path.join(APP_DIR, "activity.log")

APP_VERSION = "1.5.63"
FROZEN = bool(getattr(sys, "frozen", False))

DEFAULT_CONFIG = {
    # stable.json — канал с версии 1.2.3. Старый latest.json заморожен: версии 1.2.0–1.2.2
    # неправильно перезапускались после обновления, поэтому они больше ничего не скачивают.
    "update_url": "https://translator.chilldevs.com/stable.json",
    # С 1.4.0 — умные обновления: список файлов, скачиваются только изменившиеся.
    "modules_url": "https://translator.chilldevs.com/modules.json",
    # Крошечный файл с номером последней версии: его программа проверяет раз в ~10 минут.
    "version_url": "https://translator.chilldevs.com/version.json",
    "check_updates_on_start": True,
    "auto_update": True,
    "reply_channel_prefix": True,
    # свои сообщения в окне переводов: off — не показывать; original — что ты написал по-русски
    # (из памяти программы); translation — что ушло в чат, переведённое обратно (как поймут другие)
    "own_messages": "off",
    "translator_mode": "smart",  # smart — по приоритету с автозаменой; strict — только первый из списка
    "translators": ["yandex", "google", "mymemory", "deepl"],  # порядок приоритета
    "deepl_key": "",  # ключ DeepL API Free (необязательно)
    "gemini_key": "",  # бесплатный ключ Gemini из Google AI Studio (необязательно)
    "use_gemini": True,  # с ключом: сначала переводит Gemini (с контекстом игры), при сбое — обычные
    "feedback_url": "https://translator.chilldevs.com/feedback",
    "my_language": "ru",
    "reply_language": "auto",
    "mode": "overlay",
    "hotkey": "shift+enter",
    "setup_hotkey": "ctrl+enter",
    "toggle_hotkey": "f11",  # выключить / включить перевод, не закрывая программу
    "history_hotkey": "",  # прошлые переводы — мышью над чатом; у новых отдельной клавиши нет
    # горячие клавиши работают, только когда активно окно WoW (или окно самой программы):
    # свернул игру — сочетания снова работают в других программах
    "hotkeys_only_in_game": True,
    "profanity": True,  # мат переводить матом (выкл — мягкие слова: damn, vaya, блин, чёрт)
    "translate_addon_messages": False,  # «LFG Forever: …», «DBM: …» — по умолчанию не переводим
    "explain_slang": True,  # игровые сокращения — с пояснением в скобках; выкл — остаются как написаны (np, thx… переводятся)
    "skip_yells": True,  # «Не переводить крики»: красные /крик («[Имя] кричит: …») не переводятся
    "anonymous_stats": True,  # раз в несколько часов: случайный номер установки, версия, число переводов
    "install_id": "",  # случайный номер установки (не связан с игроком) — создаётся при первом запуске
    "reveal_on_hover": True,  # мышь над чатом или окном переводов — показать прошлые переводы
    "return_focus_to_game": True,
    "translate_numbered_channels": False,
    "chat_region": "",
    "show_in_screenshots": True,
    "show_status_icon": False,  # значок «● FT» поверх игры — по умолчанию выключен (с 1.5.61)
    "status_icon_off_once": False,  # значок уже один раз выключили при обновлении (см. load_config)
    "status_icon_geometry": "",
    "show_layout_indicator": False,  # прямоугольник «РУС»/«ENG» поверх WoW — по умолчанию выключен
    "layout_indicator_geometry": "",
    "hide_when_not_in_game": True,
    "ocr_interval": 0.8,
    # auto — сильное распознавание (PP-OCR, офлайн), при сбое — встроенное в Windows; windows — только оно
    "ocr_engine": "auto",
    "save_debug_capture": True,
    "overlay_geometry": "",
    "input_geometry": "",  # своё место строки ответа; пусто — внизу окна переводов и ездит вместе с ним
    "overlay_font_size": 12,
    "fade_seconds": 30,
    "show_original": False,
    "mirror_chat": True,  # окно переводов повторяет то, что сейчас видно в чате (с переключением вкладок)
    "show_time": False,   # время у переводов (из чата или «~ЧЧ:ММ»)
    "show_language": False,  # язык оригинала у переводов: «[Pablo] (ES): …»
    "font_family": "Segoe UI Semibold",
    "opacity": 0.92,
    "font_size": 11,
    "geometry": "480x380+40+380",
}

REPLY_LANGS = ["en", "es", "de", "fr", "pt", "it", "pl", "tr", "uk"]
# Языки для кнопки выбора в поле ответа (сверх них — те, на которых недавно писали)
PICK_LANGS = ["en", "es", "de", "fr", "pt", "it", "pl", "tr", "uk", "nl", "sv", "cs", "ro", "el", "zh-CN", "ja", "ko"]
LANG_TITLES = {"ja": "日本語", "zh-CN": "中文", "ko": "한국어"}
# Сразу видны только самые частые в WoW языки (и те, на которых недавно писали), остальные — под «Ещё ▾»
POPULAR_LANGS = ["en", "es", "de", "fr", "pt"]
WOW_MAX_MESSAGE = 255

COLORS = {
    # тот же стиль, что у меню у часов (traymenu.py): тёмные карточки и фиолетовый акцент
    "bg": "#16171e",
    "panel": "#1e2030",
    "fg": "#eceef4",
    "muted": "#8b90a7",
    "accent": "#7c5cff",
    "border": "#30344a",
    "link": "#a99bff",
    "header": "#8ab4ff",
    "lang": "#ffcc66",
    "me": "#7ddc7d",
    "error": "#ff6b6b",
    "status_ok": "#7ddc7d",
    "status_warn": "#ffb454",
    "system": "#ffd200",
}

# Цвета каналов как в чате WoW (подписи бывают русские и английские).
CHANNEL_COLORS = [
    (("[лидер группы]", "[party leader]"), "#76c8ff"),
    (("[группа]", "[party]"), "#aaaaff"),
    (("[лидер подземелья]", "[instance leader]"), "#ff4709"),
    (("[подземелье]", "[instance]"), "#ff7d00"),
    (("[объявление рейду]", "[raid warning]"), "#ff4800"),
    (("[лидер рейда]", "[raid leader]"), "#ff4809"),
    (("[рейд]", "[raid]"), "#ff7f00"),
    (("[гильдия]", "[guild]"), "#40ff40"),
    (("[офицер]", "[officer]"), "#40c040"),
    ((" шепчет", " whispers", "<bnet>"), "#ff80ff"),
    ((" кричит", " yells"), "#ff4040"),
]


def channel_color(header: str) -> str:
    if core.is_whisper_header(header):
        return "#ff80ff"  # шёпот — розовый, даже если распознавание исказило «шепчет»
    low = header.lower()
    for keys, color in CHANNEL_COLORS:
        if any(key in low for key in keys):
            return color
    if core.is_yell_header(header):
        return "#ff4040"  # «кричит» с ошибками распознавания
    return "#ffc0c0" if _NUMBERED_CHANNEL_RE.match(header) else "#ffffff"


def own_message_color(header: str) -> str:
    """Твоё сообщение — цветом канала, куда оно ушло (как в самой игре): шёпот розовый, группа голубая."""
    _time, head = core.split_timestamp(header)
    if core.is_own_whisper(head):
        return "#ff80ff"
    color = channel_color(header)
    return COLORS["me"] if color == "#ffffff" else color


CHANNEL_COMMANDS = [
    ((" шепчет", " whispers", "<bnet>"), "/r "),  # ответить тому, кто шептал (имя с распознавания не нужно)
    (("[лидер группы]", "[группа]", "[party"), "/p "),
    (("[лидер подземелья]", "[подземелье]", "[instance"), "/i "),
    (("[объявление рейду]", "[лидер рейда]", "[рейд]", "[raid"), "/ra "),
    (("[гильдия]", "[guild]"), "/g "),
    (("[офицер]", "[officer]"), "/o "),
    ((" кричит", " yells"), "/y "),
    ((" говорит", " says"), "/s "),
]
_NUMBERED_CHANNEL_RE = re.compile(r"^\[(\d{1,2})\.")


def channel_command(header: str) -> str:
    """Команда чата WoW, чтобы ответ ушёл туда же, откуда пришло сообщение («/p », «/r »…)."""
    if core.is_whisper_header(header):
        return "/r "
    low = header.lower()
    for keys, command in CHANNEL_COMMANDS:
        if any(key in low for key in keys):
            return command
    match = _NUMBERED_CHANNEL_RE.match(header)
    return f"/{match.group(1)} " if match else ""


_REALM_RE = re.compile(r"([^\s\[\]\-]+)-[^\s\[\]]+")
_TWO_BRACKETS_RE = re.compile(r"^(\[[^\]]+\]) \[([^\]]+)\]$")
_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")


def short_header(header: str) -> str:
    """«[Группа] [Pablo-Sanguino]» → «[Группа] Pablo»."""
    header = _REALM_RE.sub(r"\1", header)
    match = _TWO_BRACKETS_RE.match(header)
    if match:
        header = f"{match.group(1)} {match.group(2)}"
    return header


def speaker_parts(header: str) -> tuple[str, str, str]:
    """Как подписать перевод: (до имени, имя, после имени) — «[», «Pablo», «]». Канала и «говорит» нет:
    канал виден по цвету, как в игре. Твой исходящий шёпот — «→ [Marie]». Аддон — просто название."""
    name = _REALM_RE.sub(r"\1", core.player_name(header))
    if core.is_addon_header(header):
        return "", name, ""
    return ("→ [" if core.is_own_whisper(header) else "["), name, "]"


_BRACKETS_RE = re.compile(r"\[([^\]]+)\]")
_ONE_NAME_RE = re.compile(r"^\[([^\]\[]+)\]$")
# кириллица, похожая на латиницу в никах после распознавания: «Maпieиs Chocen» ~ «Mariéus Chosen»
_NAME_FOLD = str.maketrans("аеорсухкмтвнипгліїјӏ", "aeopcyxkmtbhunrniijl")


# Буквы с ударениями → без них. Без модуля unicodedata: в сборку он не входит (экономия места),
# и в 1.5.30–1.5.41 его импорт ронял разбор кадра в установленной программе.
_ACCENT_FOLD = str.maketrans({**{ch: base for base, chars in (
    ("a", "àáâãäåāăą"), ("c", "çćĉċč"), ("d", "ďđð"), ("e", "èéêëēĕėęě"), ("g", "ĝğġģ"), ("h", "ĥħ"),
    ("i", "ìíîïĩīĭįı"), ("j", "ĵ"), ("k", "ķ"), ("l", "ĺļľŀł"), ("n", "ñńņňŉ"), ("o", "òóôõöøōŏő"),
    ("r", "ŕŗř"), ("s", "śŝşšș"), ("t", "ţťŧț"), ("u", "ùúûüũūŭůűų"), ("w", "ŵ"), ("y", "ýÿŷ"), ("z", "źżž"))
    for ch in chars}, "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def _fold_name(name: str) -> str:
    plain = name.lower().translate(_NAME_FOLD).translate(_ACCENT_FOLD)
    return "".join(ch for ch in plain if ch.isalnum() or ch == " ").strip()
_CHAT_VERBS = {"шепчет", "говорит", "кричит", "whispers", "says", "yells"}


# Подпись общего канала с зоной: «[1. Общий: Оргриммар]», «[1. General - Elwynn Forest]»
ZONE_RE = re.compile(r"\[\s*\d{1,2}\s*\.\s*(?:общий|general|оборона|local\s*defense|allgemein|général|generale|geral)"
                     r"\s*[:\-–—]\s*([^\]\[]{2,40}?)\s*\]", re.IGNORECASE)
CITY_WORDS = {"город", "city", "stadt", "ville", "ciudad", "cidade", "città"}
LEFT_CHANNEL_RE = re.compile(r"покину|выход из канала|left channel|verlassen|quitté|abandon", re.IGNORECASE)


def provider_title(result: core.Translation) -> str:
    """Кто перевёл — для журнала: «Яндекс», «Gemini gemma-4-31b-it», «словарь»."""
    if result.provider == "gemini":
        return f"Gemini {result.detail or ''}".strip()
    if result.provider == "sent":
        return "твой текст"
    return core.PROVIDERS.get(result.provider or "", ("словарь",))[0]


def sender_name(header: str) -> str | None:
    """Имя автора из заголовка: «[Группа] [Pablo-Sanguino]» → «Pablo», «[Marie] шепчет» → «Marie»."""
    groups = _BRACKETS_RE.findall(header)
    if len(groups) >= 2:
        name = groups[-1]
    elif len(groups) == 1 and any(verb in header.lower() for verb in _CHAT_VERBS):
        name = groups[0]
    else:
        words = [w for w in _BRACKETS_RE.sub(" ", header).split() if w.lower() not in _CHAT_VERBS]
        name = words[0] if words else ""
    words = name.split()
    name = words[0].split("-")[0].strip() if words else ""
    return name or None


def parse_geometry(geometry: str) -> tuple[int, int, int, int] | None:
    """«440x190+30+830» → (x, y, ширина, высота)."""
    match = _GEOMETRY_RE.match(geometry or "")
    if not match:
        return None
    w, h, x, y = map(int, match.groups())
    return (x, y, w, h) if w > 20 and h > 20 else None


def log_error(text: str) -> None:
    try:
        with open(ERROR_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass


_activity_lock = threading.Lock()


def log_activity(text: str) -> None:
    """Журнал: какие сообщения найдены на экране и что с ними сделано."""
    with _activity_lock:
        try:
            if os.path.exists(ACTIVITY_LOG_PATH) and os.path.getsize(ACTIVITY_LOG_PATH) > 300_000:
                os.replace(ACTIVITY_LOG_PATH, ACTIVITY_LOG_PATH + ".old")
            with open(ACTIVITY_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')}  {text}\n")
        except OSError:
            pass


# Клавиши по умолчанию до 1.5.34. Новые (Shift+Enter, Ctrl+Enter, F11) — только для новых установок:
# у тех, кто уже пользуется программой, сочетания остаются прежними, даже если в config.json их нет.
LEGACY_HOTKEYS = {"hotkey": "ctrl+shift+t", "setup_hotkey": "ctrl+shift+y", "toggle_hotkey": "ctrl+shift+p",
                  "history_hotkey": "ctrl+shift+h"}


def load_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            saved = json.load(fh)
        for key, legacy in LEGACY_HOTKEYS.items():
            saved.setdefault(key, legacy)
        config.update(saved)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log_error(f"config.json не прочитан: {exc}")
    config.pop("wow_path", None)  # от старой версии, читавшей файл чата
    if not config.get("status_icon_off_once"):
        # 1.5.61: значок «● FT» стал по умолчанию выключен — один раз выключаем его и у тех, кто поставил
        # программу раньше. Кто включит его снова галочкой «значок FT», у того он так и останется.
        config["show_status_icon"] = False
        config["status_icon_off_once"] = True
        if os.path.exists(CONFIG_PATH):
            save_config(config)
    choices_path = os.path.join(APP_DIR, "install_choices.json")  # выбор в окне установки (статистика)
    if os.path.exists(choices_path):
        try:
            with open(choices_path, encoding="utf-8") as fh:
                choices = json.load(fh)
            if "anonymous_stats" in choices:
                config["anonymous_stats"] = bool(choices["anonymous_stats"])
            save_config(config)
            os.remove(choices_path)
        except (OSError, ValueError) as exc:
            log_error(f"install_choices.json: {exc}")
    if str(config.get("update_url", "")).endswith("/forever-translator/latest.json"):
        config["update_url"] = DEFAULT_CONFIG["update_url"]  # переезд на новый канал обновлений
    if not config.get("install_id"):
        config["install_id"] = uuid.uuid4().hex  # случайный номер установки — только для подсчёта пользователей
        try:
            save_config(config)
        except OSError:
            pass
    return config


def save_config(config: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False, indent=2)
    except OSError as exc:
        log_error(f"config.json не сохранён: {exc}")


# ---------------------------------------------------------------------------
# WinAPI: горячие клавиши, фокус окон, «прозрачность» для мыши и для снимков экрана
# ---------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

WM_HOTKEY = 0x0312
MOD_KEYS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20
WS_EX_TOOLWINDOW = 0x80
WS_EX_LAYERED = 0x80000
ERROR_ALREADY_EXISTS = 183
WDA_EXCLUDEFROMCAPTURE = 0x11


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    mods, vk = 0, None
    for part in spec.lower().replace(" ", "").split("+"):
        if part in MOD_KEYS:
            mods |= MOD_KEYS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part in ("enter", "return"):
            vk = 0x0D
        else:
            return None
    if vk is None:
        return None
    return mods | MOD_NOREPEAT, vk


def force_foreground(hwnd: int) -> bool:
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.SetForegroundWindow(hwnd):
        return True
    # Windows не всегда даёт сменить фокус — пробуем через привязку ввода к активному окну.
    foreground = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    my_thread = kernel32.GetCurrentThreadId()
    if fg_thread and fg_thread != my_thread:
        user32.AttachThreadInput(my_thread, fg_thread, True)
        user32.BringWindowToTop(hwnd)
        ok = user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(my_thread, fg_thread, False)
        return bool(ok)
    return False


def set_click_through(hwnd: int, enabled: bool) -> None:
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
    style = style | WS_EX_TRANSPARENT if enabled else style & ~WS_EX_TRANSPARENT
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def exclude_from_capture(hwnd: int) -> None:
    """Окно не попадает на снимки экрана, скриншоты и трансляции."""
    user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)


def frame_hwnd(win: tk.Misc) -> int:
    return int(win.wm_frame(), 16)


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def monitor_work_area(x: int, y: int, whole: bool = False) -> tuple[int, int, int, int]:
    """Рабочая область (без панели задач; whole — вместе с ней) монитора, на котором точка x, y или
    ближайшего к ней: left, top, right, bottom."""
    try:
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 2)  # MONITOR_DEFAULTTONEAREST
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work = info.rcMonitor if whole else info.rcWork
            if work.right > work.left and work.bottom > work.top:
                return work.left, work.top, work.right, work.bottom
    except Exception:  # noqa: BLE001
        pass
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def _frame_extra(win: tk.Misc) -> tuple[int, int, int]:
    """Сколько добавляет рамка окна Windows к размеру содержимого: ширина, высота, отступ от края экрана."""
    scale = win.winfo_fpixels("1i") / 96
    return int(16 * scale), int(40 * scale), int(8 * scale)


def show_near_cursor(win: tk.Toplevel) -> None:
    """Показывает окно рядом с курсором — обычно это меню у часов — целиком на экране того же монитора,
    не под панелью задач. Окно должно быть скрыто (withdraw), чтобы не мелькнуло в углу экрана."""
    win.update_idletasks()
    px, py = win.winfo_pointerxy()
    left, top, right, bottom = monitor_work_area(px, py)
    extra_w, extra_h, margin = _frame_extra(win)
    width, height = win.winfo_reqwidth() + extra_w, win.winfo_reqheight() + extra_h
    x = px - width + 4 * margin   # левее курсора: у часов места справа нет
    y = py - height - margin      # над курсором
    x = max(left + margin, min(x, right - width - margin))
    y = max(top + margin, min(y, bottom - height - margin))
    win.geometry(f"+{x}+{y}")
    win.deiconify()


def keep_on_screen(win: tk.Toplevel) -> None:
    """Окно выросло (например, добавились вложения) — если низ ушёл под панель задач, поднимаем его."""
    try:
        win.update_idletasks()
        x, y = win.winfo_x(), win.winfo_y()
        left, top, right, bottom = monitor_work_area(x + 20, y + 20)
        extra_w, extra_h, margin = _frame_extra(win)
        overflow = y + win.winfo_reqheight() + extra_h - (bottom - margin)
        if overflow > 0:
            win.geometry(f"+{x}+{max(top + margin, y - overflow)}")
    except tk.TclError:
        pass


def window_rect(win: tk.Misc) -> tuple[int, int, int, int]:
    """Настоящее положение окна по данным Windows: (x, y, ширина, высота)."""
    rect = wintypes.RECT()
    user32.GetWindowRect(frame_hwnd(win), ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def rect_to_geometry(rect: tuple[int, int, int, int]) -> str:
    x, y, w, h = rect
    return f"{w}x{h}+{x}+{y}"


class DragMover:
    """Перетаскивание и растягивание окна без рамки.

    Исходное положение берётся у Windows, а не у Tk: у окна, которое прятали и снова
    показали, Tk может вернуть устаревшие координаты, и окно уезжает в другой угол экрана.
    """

    CORNERS = {"nw": ("◤", "size_nw_se"), "ne": ("◥", "size_ne_sw"),
               "sw": ("◣", "size_ne_sw"), "se": ("◢", "size_nw_se")}

    def __init__(self, win: tk.Misc, handles: list[tk.Misc], grips: dict[str, tk.Misc] | None = None,
                 min_size: tuple[int, int] = (160, 60), on_moved=None, slack: int = 0):
        self.win = win
        self.min_size = min_size
        self.on_moved = on_moved  # вызывается при каждом сдвиге мышью
        self.slack = slack        # на столько точек мышь может дрогнуть при щелчке — это ещё не перетаскивание
        self._moving = False
        self._mode = "move"
        self._start = (0, 0, 0, 0, 0, 0)
        for handle in handles:
            handle.bind("<ButtonPress-1>", lambda e: self._press(e, "move"))
            handle.bind("<B1-Motion>", self._drag)
        for corner, grip in (grips or {}).items():
            grip.bind("<ButtonPress-1>", lambda e, c=corner: self._press(e, c))
            grip.bind("<B1-Motion>", self._drag)

    @classmethod
    def make_grips(cls, parent: tk.Misc, bg: str, fg: str, size: int = 13) -> dict[str, tk.Label]:
        """Четыре уголка-стрелки для растягивания (размещает их place_grips)."""
        return {corner: tk.Label(parent, text=arrow, bg=bg, fg=fg, font=("Segoe UI", size), cursor=cursor,
                                 padx=1, pady=0)
                for corner, (arrow, cursor) in cls.CORNERS.items()}

    @staticmethod
    def place_grips(grips: dict[str, tk.Misc]) -> None:
        anchors = {"nw": (0, 0), "ne": (1, 0), "sw": (0, 1), "se": (1, 1)}
        for corner, grip in grips.items():
            relx, rely = anchors[corner]
            grip.place(relx=relx, rely=rely, anchor=corner)
            grip.lift()

    @staticmethod
    def hide_grips(grips: dict[str, tk.Misc]) -> None:
        for grip in grips.values():
            grip.place_forget()

    def _press(self, event, mode: str) -> str:
        self._mode = mode
        self._moving = False
        self._start = (event.x_root, event.y_root, *window_rect(self.win))
        # «break»: событие не должно дойти до привязок самого окна (иначе растягивание
        # заодно двигает окно — так и был баг с уехавшим левым верхним углом).
        return "break"

    def _drag(self, event) -> str:
        sx, sy, x, y, w, h = self._start
        dx, dy = event.x_root - sx, event.y_root - sy
        if not self._moving and max(abs(dx), abs(dy)) < self.slack:
            return "break"
        self._moving = True
        if self.on_moved is not None:
            self.on_moved()
        if self._mode == "move":
            self.win.geometry(f"+{x + dx}+{y + dy}")
            return "break"
        # Растягивание за угол: противоположный угол стоит на месте.
        min_w, min_h = self.min_size
        left, top, right, bottom = x, y, x + w, y + h
        if "w" in self._mode:
            left = min(left + dx, right - min_w)
        if "e" in self._mode:
            right = max(right + dx, left + min_w)
        if "n" in self._mode:
            top = min(top + dy, bottom - min_h)
        if "s" in self._mode:
            bottom = max(bottom + dy, top + min_h)
        self.win.geometry(f"{right - left}x{bottom - top}+{left}+{top}")
        return "break"


def input_row_rect(own: tuple[int, int, int, int] | None, overlay: tuple[int, int, int, int], height: int,
                   screen: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Где показать строку ответа высотой height: (x, y, ширина, высота).

    own — место, куда её утащили в настройке (None — не трогали: внизу окна переводов overlay, во всю ширину).
    Низ строки стоит на месте, список языков раскрывается вверх. screen — монитор: left, top, right, bottom."""
    x, y, w, h = own or overlay
    bottom = y + h
    left, top, right, low = screen
    if own and not (left <= x + w // 2 < right and top <= y + h // 2 < low):
        # монитора, где она стояла, больше нет — возвращаем строку на ближайший
        w = min(w, right - left)
        x = min(max(x, left), right - w)
        bottom = min(max(bottom, top + height), low)
    return x, max(top, bottom - height), w, height


def intersect(a: tuple[int, int, int, int] | None, b: tuple[int, int, int, int] | None):
    """Пересечение прямоугольников (x, y, ширина, высота) или None."""
    if not a or not b:
        return None
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def window_process_name(hwnd) -> str:
    """Имя exe, которому принадлежит окно, в нижнем регистре; «<self>» — окно самой программы."""
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return "<self>"
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
            return ""
        return os.path.basename(buffer.value).lower()
    finally:
        kernel32.CloseHandle(process)


def foreground_process_name() -> str:
    return window_process_name(user32.GetForegroundWindow())


def is_game_process(name: str) -> bool:
    return name.startswith("wow") and name.endswith(".exe") and "voiceproxy" not in name


def game_is_active() -> bool:
    """Активно окно WoW (Wow.exe, WowClassic.exe…) или окно самой программы."""
    name = foreground_process_name()
    return name == "<self>" or is_game_process(name)


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL


def find_game_window() -> int | None:
    """Окно WoW среди открытых окон — куда вернуть фокус, если неизвестно, откуда пришли."""
    found: list[int] = []

    def check(hwnd, _param):
        if user32.IsWindowVisible(hwnd) and is_game_process(window_process_name(hwnd)):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(check), 0)
    return found[0] if found else None


# --- раскладка клавиатуры: только узнаём у Windows, ничего не переключаем ----

user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
user32.GetKeyboardLayout.restype = ctypes.c_void_p  # HKL: в младшем слове — язык раскладки
kernel32.GetLocaleInfoW.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPWSTR, ctypes.c_int]
kernel32.GetLocaleInfoW.restype = ctypes.c_int
LOCALE_SISO639LANGNAME2 = 0x67  # трёхбуквенный код языка: deu, pol, fra

# Как на значке языка у часов в русской Windows; остальные языки — трёхбуквенным кодом (DEU, POL…)
LAYOUT_LABELS = {0x19: "РУС", 0x09: "ENG", 0x22: "УКР", 0x23: "БЕЛ", 0x3F: "КАЗ"}


def layout_label(langid: int, iso3: str = "") -> str:
    """Подпись раскладки по её языку (LANGID из HKL): «РУС», «ENG», для прочих — «DEU», «POL»…"""
    primary = langid & 0x3FF
    if primary in LAYOUT_LABELS:
        return LAYOUT_LABELS[primary]
    code = "".join(ch for ch in iso3 if ch.isalpha())[:3].upper()
    return code or "?"


def hkl_label(hkl: int) -> str:
    """Подпись раскладки по её HKL (то, что отдаёт GetKeyboardLayout)."""
    langid = hkl & 0xFFFF
    iso3 = ""
    if langid & 0x3FF not in LAYOUT_LABELS:
        buffer = ctypes.create_unicode_buffer(9)
        if kernel32.GetLocaleInfoW(langid, LOCALE_SISO639LANGNAME2, buffer, len(buffer)):
            iso3 = buffer.value
    return layout_label(langid, iso3)


def current_layout_label() -> str:
    """Раскладка активного окна (WoW или строки ответа самой программы). Пусто — Windows не ответила."""
    hwnd = user32.GetForegroundWindow()
    thread = user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
    hkl = user32.GetKeyboardLayout(thread) if thread else None
    return hkl_label(hkl) if hkl else ""


def fit_font_px(width: int, height: int, measure, pad: int = 4) -> int:
    """Самый крупный шрифт (высота в точках экрана), с которым надпись влезает в прямоугольник
    width×height; measure(размер) — ширина надписи этим шрифтом."""
    px = max(6, int(height * 0.6))
    while px > 6 and measure(px) > width - 2 * pad:
        px -= 1
    return px


# --- автозапуск вместе с Windows (HKCU\...\Run, без прав администратора) -------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "ForeverTranslator"


def autostart_command() -> str:
    if FROZEN:
        return f'"{sys.executable}"'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw if os.path.exists(pythonw) else sys.executable}" "{os.path.abspath(__file__)}"'


def autostart_value() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0]
    except OSError:
        return None


def autostart_enabled() -> bool:
    return autostart_value() is not None


def set_autostart(enabled: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def refresh_autostart() -> None:
    """Если автозапуск включён, а программа переехала в другую папку — поправить путь."""
    try:
        value = autostart_value()
        if value is not None and value != autostart_command():
            set_autostart(True)
    except OSError:
        log_error(traceback.format_exc())


def resource_path(name: str) -> str:
    """Файл, упакованный вместе с программой (в .exe — во временной папке PyInstaller)."""
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), name)


# --- значок в трее (справа внизу, у часов) -----------------------------------

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WndClass(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8)]


def _make_guid(text: str) -> _Guid:
    import uuid
    raw = uuid.UUID(text).bytes_le
    guid = _Guid()
    ctypes.memmove(ctypes.byref(guid), raw, 16)
    return guid


# Постоянный идентификатор значка: новая копия программы по нему находит и убирает значок,
# оставшийся от убитой или упавшей копии (иначе он висит, пока не наведёшь мышь).
TRAY_GUID = "6f1b3c2a-9e47-4d8b-a1c5-3b2f7e9d0a14"
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_GUID = 0x1, 0x2, 0x4, 0x20
NIM_ADD, NIM_DELETE = 0, 2


class _NotifyIconData(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", _Guid), ("hBalloonIcon", wintypes.HICON)]


shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NotifyIconData)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
user32.RegisterClassW.argtypes = [ctypes.POINTER(_WndClass)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wintypes.HICON
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND

WM_TRAY = 0x8001
WM_APP_QUIT = 0x8003  # «закройся» от `ForeverTranslator --quit`
WM_APP_NATIVE_MENU = 0x8004  # показать стандартное меню Windows (если своё меню не открылось)
TRAY_CLASS = "ForeverTranslatorTray"
WM_CLOSE, WM_DESTROY = 0x0010, 0x0002
WM_LBUTTONUP, WM_RBUTTONUP, WM_LBUTTONDBLCLK = 0x0202, 0x0205, 0x0203


OWN_MODES = [("off", "Не показывать"), ("original", "Показывать, что я написал"),
             ("translation", "Показывать перевод — как увидят другие")]


class TrayIcon(threading.Thread):
    """Значок у часов с меню. Шлёт ("tray", действие) в очередь событий интерфейса."""

    MENU_SETUP, MENU_EXIT, MENU_HOTKEYS, MENU_UPDATE, MENU_AUTO_UPDATE, MENU_AUTOSTART, MENU_FEEDBACK = range(1, 8)
    MENU_CHANNEL_PREFIX = 8
    MENU_REVEAL_HOVER = 9
    MENU_PROFANITY = 10
    MENU_ADDONS = 11
    MENU_GEMINI = 12
    MENU_GEMINI_KEY = 13
    MENU_YELLS = 14
    MENU_TRANSLATION = 15
    MENU_OWN_BASE = 300  # 300+i — режим своих сообщений из OWN_MODES
    MENU_PROVIDER_BASE = 200  # 200+i — выбрать основной переводчик из PROVIDER_MENU

    def __init__(self, events: queue.Queue, setup_key: str):
        super().__init__(daemon=True)
        self.events = events
        self.setup_key = setup_key
        self.update_label: str | None = None  # «Обновить до версии …», когда есть новая
        self.auto_update = True
        self.channel_prefix = True  # «/p », «/r »… перед переводом ответа
        self.reveal_on_hover = True
        self.own_messages = "off"
        self.profanity = True
        self.translate_addons = False
        self.skip_yells = True
        self.primary_provider = "yandex"
        self.translator_mode = "smart"
        self.deepl_key = ""
        self.gemini_on = True
        self.gemini_key_set = False
        self.translation_on = True
        self.custom_menu = True  # своё красивое меню; False — стандартное меню Windows
        self.hwnd = None
        self._proc = WNDPROC(self._wndproc)  # ссылку держим, иначе сборщик мусора её удалит
        self._nid = _NotifyIconData()
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

    def _add_icon(self) -> None:
        nid = self._nid
        # Значок от прошлой копии с тем же идентификатором (убитой, упавшей) — убрать.
        stale = _NotifyIconData(cbSize=ctypes.sizeof(_NotifyIconData), uFlags=NIF_GUID, guidItem=nid.guidItem)
        if shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(stale)):
            log_activity("значок у часов: убран оставшийся от прошлого запуска")
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)) and nid.uFlags & NIF_GUID:
            # Идентификатор привязан к другому пути exe (программу перенесли) — без него.
            nid.uFlags &= ~NIF_GUID
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def run(self) -> None:
        try:
            instance = kernel32.GetModuleHandleW(None)
            window_class = _WndClass(lpfnWndProc=self._proc, hInstance=instance, lpszClassName=TRAY_CLASS)
            user32.RegisterClassW(ctypes.byref(window_class))
            self.hwnd = user32.CreateWindowExW(0, TRAY_CLASS, "Forever Translator", 0,
                                               0, 0, 0, 0, None, None, instance, None)
            icon = user32.LoadImageW(None, resource_path("icon.ico"), 1, 16, 16, 0x10)  # из файла
            if not icon:
                icon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # стандартный значок программы
            nid = self._nid
            nid.cbSize = ctypes.sizeof(_NotifyIconData)
            nid.hWnd, nid.uID = self.hwnd, 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_GUID
            nid.uCallbackMessage, nid.hIcon = WM_TRAY, icon
            nid.guidItem = _make_guid(TRAY_GUID)
            nid.szTip = f"Forever Translator {APP_VERSION} — переводчик чата"
            self._add_icon()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            log_error(traceback.format_exc())

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam in (WM_LBUTTONUP, WM_RBUTTONUP):
                if self.custom_menu:
                    point = wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(point))
                    self.events.put(("tray_menu", point.x, point.y))  # своё меню рисует окно программы
                else:
                    self._show_menu()
            elif lparam == WM_LBUTTONDBLCLK:
                self.events.put(("tray", "setup"))
            return 0
        if msg == WM_APP_NATIVE_MENU:
            self._show_menu()
            return 0
        if msg == WM_APP_QUIT:
            self.events.put(("tray", "exit"))  # закрыться как через «Выход»: со значком и настройками
            return 0
        if msg == self._taskbar_created and msg:
            self._add_icon()  # Проводник перезапустился — значок надо добавить заново
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, 0x8 if self.translation_on else 0, self.MENU_TRANSLATION,
                           "Перевод включён" if self.translation_on else "Перевод выключен — включить")
        user32.AppendMenuW(menu, 0, self.MENU_SETUP, f"Настройка / передвинуть окна  ({self.setup_key})")
        user32.AppendMenuW(menu, 0, self.MENU_HOTKEYS, "Горячие клавиши…")
        providers_menu = user32.CreatePopupMenu()
        smart = self.translator_mode != "strict"
        gemini_active = self.gemini_on and self.gemini_key_set
        gemini_title = "Gemini — нейросеть: понимает игру, сленг и кто кому пишет"
        if not self.gemini_key_set:
            gemini_title += " (нужен бесплатный ключ…)"
        user32.AppendMenuW(providers_menu, 0x8 if gemini_active else 0, self.MENU_GEMINI, gemini_title)
        if self.gemini_key_set:
            user32.AppendMenuW(providers_menu, 0, self.MENU_GEMINI_KEY, "Ключ Gemini…")
        user32.AppendMenuW(providers_menu, 0x800, 0, None)
        chain_text = " → ".join(core.PROVIDERS[n][0] for n in core.DEFAULT_PROVIDER_ORDER if n != "deepl")
        user32.AppendMenuW(providers_menu, 0x8 if smart else 0, self.MENU_PROVIDER_BASE,
                           f"Умный выбор: {chain_text} (→ DeepL), при сбое — следующий; испанский — Google")
        user32.AppendMenuW(providers_menu, 0x800, 0, None)
        for index, name in enumerate(core.DEFAULT_PROVIDER_ORDER):
            title = f"Только {core.PROVIDERS[name][0]}"
            if name == "deepl":
                title += " (ключ…)" if self.deepl_key else " (нужен ключ…)"
            checked = not smart and name == self.primary_provider
            user32.AppendMenuW(providers_menu, 0x8 if checked else 0, self.MENU_PROVIDER_BASE + 1 + index, title)
        current = "умный выбор" if smart else f"только {core.PROVIDERS.get(self.primary_provider, ('?',))[0]}"
        if gemini_active:
            current = f"Gemini (запасной — {current})"
        user32.AppendMenuW(menu, 0x10, providers_menu, f"Переводчик: {current}")
        user32.AppendMenuW(menu, 0x8 if self.channel_prefix else 0, self.MENU_CHANNEL_PREFIX,
                           "Ответ сразу в канал сообщения (/p, /r… в начале)")
        user32.AppendMenuW(menu, 0x8 if self.reveal_on_hover else 0, self.MENU_REVEAL_HOVER,
                           "Мышь над чатом — показать прошлые переводы")
        own_menu = user32.CreatePopupMenu()
        for index, (mode, title) in enumerate(OWN_MODES):
            user32.AppendMenuW(own_menu, 0x8 if mode == self.own_messages else 0, self.MENU_OWN_BASE + index, title)
        current_own = dict(OWN_MODES).get(self.own_messages, OWN_MODES[0][1]).lower()
        user32.AppendMenuW(menu, 0x10, own_menu, f"Свои сообщения: {current_own}")
        user32.AppendMenuW(menu, 0x8 if self.profanity else 0, self.MENU_PROFANITY,
                           "Мат — переводить матом (иначе мягко: damn, блин)")
        user32.AppendMenuW(menu, 0x8 if self.translate_addons else 0, self.MENU_ADDONS,
                           "Переводить сообщения аддонов («LFG Forever: …»)")
        user32.AppendMenuW(menu, 0x8 if self.skip_yells else 0, self.MENU_YELLS,
                           "Не переводить крики (красные «… кричит: …»)")
        user32.AppendMenuW(menu, 0, self.MENU_UPDATE,
                           f"★ {self.update_label}" if self.update_label else f"Проверить обновления (у тебя {APP_VERSION})")
        user32.AppendMenuW(menu, 0x8 if self.auto_update else 0, self.MENU_AUTO_UPDATE,  # 0x8 — галочка
                           "Обновлять автоматически")
        user32.AppendMenuW(menu, 0x8 if autostart_enabled() else 0, self.MENU_AUTOSTART,
                           "Запускать вместе с Windows")
        user32.AppendMenuW(menu, 0x800, 0, None)  # разделитель
        user32.AppendMenuW(menu, 0, self.MENU_FEEDBACK, "Сообщить о проблеме…")
        user32.AppendMenuW(menu, 0x800, 0, None)  # разделитель
        user32.AppendMenuW(menu, 0, self.MENU_EXIT, "Выход")
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        user32.SetForegroundWindow(self.hwnd)  # без этого меню не закрывается кликом мимо
        command = user32.TrackPopupMenu(menu, 0x100 | 0x2 | 0x80, point.x, point.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)
        actions = {self.MENU_SETUP: "setup", self.MENU_HOTKEYS: "hotkeys", self.MENU_EXIT: "exit",
                   self.MENU_UPDATE: "install_update" if self.update_label else "check_update",
                   self.MENU_AUTO_UPDATE: "toggle_auto_update", self.MENU_AUTOSTART: "toggle_autostart",
                   self.MENU_FEEDBACK: "feedback", self.MENU_CHANNEL_PREFIX: "toggle_channel_prefix",
                   self.MENU_REVEAL_HOVER: "toggle_reveal_hover", self.MENU_PROFANITY: "toggle_profanity",
                   self.MENU_ADDONS: "toggle_addons", self.MENU_YELLS: "toggle_yells",
                   self.MENU_TRANSLATION: "toggle_translation",
                   self.MENU_GEMINI: "gemini_toggle",
                   self.MENU_GEMINI_KEY: "gemini_key"}
        actions[self.MENU_PROVIDER_BASE] = "provider:smart"
        for index, (mode, _title) in enumerate(OWN_MODES):
            actions[self.MENU_OWN_BASE + index] = f"own:{mode}"
        for index, name in enumerate(core.DEFAULT_PROVIDER_ORDER):
            actions[self.MENU_PROVIDER_BASE + 1 + index] = f"provider:{name}"
        if command in actions:
            self.events.put(("tray", actions[command]))

    def stop(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            self.join(timeout=1.5)


_instance_mutex = None
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def already_running() -> bool:
    """Занят ли «замок» другой копией. Свой замок держим до выхода из программы."""
    global _instance_mutex
    handle = kernel32.CreateMutexW(None, False, "Local\\ForeverTranslatorSingleInstance")
    if handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)  # не держим чужой замок, иначе он не освободится
        return True
    _instance_mutex = handle
    return False


def release_instance_lock() -> None:
    global _instance_mutex
    if _instance_mutex:
        kernel32.CloseHandle(_instance_mutex)
        _instance_mutex = None


user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                wintypes.UINT]
WM_APP_RELOAD_HOTKEYS = 0x8002


def hotkey_label(spec: str) -> str:
    """«ctrl+shift+t» → «Ctrl+Shift+T»."""
    names = {"ctrl": "Ctrl", "control": "Ctrl", "shift": "Shift", "alt": "Alt", "win": "Win",
             "enter": "Enter", "return": "Enter"}
    return "+".join(names.get(part, part.upper()) for part in spec.lower().replace(" ", "").split("+") if part)


class HotkeyThread(threading.Thread):
    """Регистрирует глобальные горячие клавиши и шлёт ("hotkey", вид, окно_до_нажатия).
    Набор клавиш можно сменить на ходу: set_hotkeys([...]); пустой список — временно отключить."""

    def __init__(self, hotkeys: list[tuple[str, str]], events: queue.Queue, activate_hwnd: int | None = None):
        super().__init__(daemon=True)
        self._pending = list(hotkeys)
        self.events = events
        self.thread_id = 0
        self._kinds: dict[int, str] = {}
        # Windows разрешает забрать фокус у игры только потоку, получившему горячую клавишу,
        # поэтому окно активируется прямо здесь, а не из потока интерфейса.
        self.activate_hwnd = activate_hwnd
        self.allowed = None  # функция: можно ли сейчас реагировать на нажатие (окно WoW активно?)

    def set_hotkeys(self, hotkeys: list[tuple[str, str]]) -> None:
        self._pending = list(hotkeys)
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_APP_RELOAD_HOTKEYS, 0, 0)

    def _register(self) -> None:
        for hotkey_id in self._kinds:
            user32.UnregisterHotKey(None, hotkey_id)
        self._kinds = {}
        for hotkey_id, (kind, spec) in enumerate(self._pending, start=1):
            parsed = parse_hotkey(spec)
            if not parsed:
                self.events.put(("hotkey_status", kind, f"не понял горячую клавишу «{spec}»"))
            elif not user32.RegisterHotKey(None, hotkey_id, *parsed):
                self.events.put(("hotkey_status", kind, f"{hotkey_label(spec)} занята другой программой"))
            else:
                self._kinds[hotkey_id] = kind

    def run(self) -> None:
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # создаём очередь сообщений потока
        self.thread_id = kernel32.GetCurrentThreadId()
        self._register()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_APP_RELOAD_HOTKEYS:
                self._register()
            elif msg.message == WM_HOTKEY and msg.wParam in self._kinds:
                if self.allowed is not None and not self.allowed():
                    continue  # WoW свёрнут: клавиши вот-вот отпустим, а это нажатие не наше
                previous = user32.GetForegroundWindow()
                kind = self._kinds[msg.wParam]
                if self.activate_hwnd and previous != self.activate_hwnd and kind not in NO_FOCUS_HOTKEYS:
                    force_foreground(self.activate_hwnd)
                self.events.put(("hotkey", kind, previous))


# ---------------------------------------------------------------------------
# Движок: чтение чата с экрана и перевод в фоновых потоках
# ---------------------------------------------------------------------------


# Заголовок без единой буквы имени («[ ] [ ]», «[ [ ]») — строку распознавание порвало
_NO_SENDER_RE = re.compile(r"^[\s\[\]\.:;,'\-|]*$")
_SHORT_WORDS = {"i", "a", "u", "im", "me", "we", "us", "my", "go", "no", "ok", "so", "on", "in", "up", "to", "is", "it",
                "at", "be", "do", "gg", "ty", "np", "gz", "gl", "hf", "wp", "lf", "mc", "bg", "kk", "or", "of", "if",
                "he", "an", "as", "by", "oh", "hi", "yo", "ya", "ye", "rn", "dc", "cd", "hp", "xp", "pl", "ez", "ur"}


def _is_fragment(text: str) -> bool:
    """«r d loot», «g nd loot», «e roll*» — обрывки: больше половины слов из 1–2 букв."""
    words = re.findall(r"[^\W\d_]+", text)
    if len(words) < 2 or len(words) > 5:
        return False
    tiny = [w for w in words if len(w) <= 2 and w.lower() not in _SHORT_WORDS]
    return len(tiny) * 2 > len(words)


class Engine:
    def __init__(self, config: dict, events: queue.Queue):
        self.config = config
        self._own_variants: dict[str, int] = {}  # как распознавались твои сообщения → сколько раз
        self.my_lang = config["my_language"]
        self.events = events
        # Цепочка переводчиков: Яндекс → Google → MyMemory (→ DeepL с ключом), с автозаменой.
        self.chain = core.ProviderChain(order_fn=self.provider_order,
                                        deepl_key_fn=lambda: str(self.config.get("deepl_key", "")).strip())
        self.translator = core.Translator(translate_fn=self.chain)
        self.tracker = core.LanguageTracker(my_language=self.my_lang)
        self.diff = core.ChatDiff()
        self.book = core.MessageBook()  # все виденные сообщения и их переводы
        self.name_colors = core.NameColors()  # цвета ников (классов), снятые с чата
        self._recent_readings: deque = deque(maxlen=3)  # прочтения последних снимков (для подтверждения)
        self._last_visible: list[int] = []
        # сколько ближайших снимков считать «возвращением»: после запуска программы и после паузы
        # (ты был не в игре) сообщения, пришедшие за это время, — новые, а не смена вкладки
        self._resume_grace = 3
        self.incoming: queue.Queue = queue.Queue()
        self.paused = False
        self.user_paused = False  # перевод выключен игроком (меню у часов / горячая клавиша)
        self.translated_count = 0  # переведено с прошлой анонимной отметки
        # Где на экране окно программы: если оно видно на снимках, это место
        # закрашивается перед распознаванием, чтобы не читать свои же переводы.
        self.own_window_rect: tuple[int, int, int, int] | None = None
        self.reply_row_rect: tuple[int, int, int, int] | None = None  # открытая строка ответа на своём месте
        self.indicator_rect: tuple[int, int, int, int] | None = None  # индикатор раскладки, пока он виден
        self._sent_lock = threading.Lock()
        # (ключ ушедшего перевода, что ты написал, язык, когда, что ушло в чат)
        self._sent: deque = deque(maxlen=30)
        # Gemini — нейросеть: переводит с учётом обстановки (чат, кто кому пишет, где ты)
        self.gemini = gemini.GeminiClient(lambda: str(self.config.get("gemini_key", "")).strip())
        self._gemini_reported: set[str] = set()
        self.location: tuple[str, float] | None = None  # зона из подписи общего канала и когда видели

    def provider_order(self) -> list[str]:
        """Умный выбор — все по приоритету (сбоящий заменяется следующим); строгий — только один."""
        order = [n for n in (self.config.get("translators") or core.DEFAULT_PROVIDER_ORDER) if n in core.PROVIDERS]
        return order[:1] if self.config.get("translator_mode") == "strict" else order

    def start(self) -> None:
        threading.Thread(target=self._ocr_loop, daemon=True).start()
        threading.Thread(target=self._incoming_loop, daemon=True).start()
        threading.Thread(target=self._stats_loop, daemon=True).start()

    # --- анонимная статистика: сколько людей пользуется ---------------------------

    STATS_FIRST = 90          # первая отметка — через полторы минуты после запуска
    STATS_EVERY = 3 * 3600    # потом раз в 3 часа

    def _stats_loop(self) -> None:
        """Анонимная отметка «программой пользуются»: случайный номер установки, версия и сколько
        сообщений переведено с прошлой отметки. Ни ника, ни текста чата, ни ключей."""
        time.sleep(self.STATS_FIRST)
        while True:
            try:
                self._send_stats()
            except Exception as exc:  # noqa: BLE001 — статистика не должна мешать
                log_error(f"статистика: {exc!r}")
            time.sleep(self.STATS_EVERY + random.uniform(-300, 300))

    def _send_stats(self) -> None:
        if not self.config.get("anonymous_stats", True):
            return
        install_id = str(self.config.get("install_id") or "")
        base = str(self.config.get("version_url") or DEFAULT_CONFIG["version_url"])
        if not install_id or not base.endswith("/version.json"):
            return
        sent = self.translated_count
        url = (base[: -len("version.json")] + "ping?" +
               urllib.parse.urlencode({"id": install_id, "v": APP_VERSION + ("" if FROZEN else "-src"), "n": sent}))
        core.http_get(url, 15)
        self.translated_count -= sent

    # --- редкое предупреждение: переводчик или нейросеть тормозит ---------------------

    SLOW_SECONDS = 4.0        # перевод дольше — «медленно»
    WARN_EVERY = 30 * 60      # одно и то же предупреждение — не чаще раза в полчаса

    def _note_latency(self, seconds: float, failed: bool) -> None:
        recent = self.__dict__.setdefault("_latencies", [])
        recent.append((seconds, failed))
        del recent[:-5]
        slow = [s for s, bad in recent if bad or s > self.SLOW_SECONDS]
        if len(recent) >= 5 and len(slow) >= 3:
            typical = sorted(s for s, _bad in recent)[2]
            self._warn("slow", f"Переводчик сейчас отвечает медленно (около {typical:.0f} с на сообщение) — "
                               "проверь интернет или VPN. Переводы придут, просто с задержкой.")
            recent.clear()

    def _note_gemini_miss(self) -> None:
        now = time.time()
        misses = [t for t in self.__dict__.setdefault("_gemini_misses", []) if now - t < 600] + [now]
        self._gemini_misses = misses
        if len(misses) >= 3:
            self._warn("gemini", "Gemini сейчас перегружен и не успевает — пока переводят Яндекс и Google, "
                                 "чуть проще. Нейросеть вернётся сама.")
            misses.clear()

    def _warn(self, kind: str, text: str) -> None:
        warned = self.__dict__.setdefault("_warned_at", {})
        now = time.time()
        if now - warned.get(kind, 0.0) < self.WARN_EVERY:
            return
        warned[kind] = now
        log_activity(f"предупреждение: {text}")
        self.events.put(("gemini_status", text))

    menu_open = False

    def pause(self) -> None:
        self.paused = True

    def set_translation(self, on: bool) -> None:
        """Выключить/включить перевод, не закрывая программу: чат не читается и не переводится."""
        if on and self.user_paused:
            self.diff.reset()  # пришедшее за время паузы — история, а не «новые» сообщения
        self.user_paused = not on

    def resume(self) -> None:
        self.diff.reset()  # область могла смениться: первый снимок снова считаем историей
        self.paused = False

    def remember_sent(self, text: str, original: str = "", lang: str = "") -> None:
        with self._sent_lock:
            self._sent.append((core.message_key(text), original, lang, time.time(), text))

    def _sent_match(self, text: str) -> tuple[str, str] | None:
        """Это ушедший через программу ответ? → (что ты написал, язык перевода) или None."""
        key = core.message_key(text)
        with self._sent_lock:
            for sent_key, original, lang, _at, _text in reversed(self._sent):
                if core.similar(key, sent_key, 0.8):
                    return original, lang
        return None

    def _is_sent(self, text: str) -> bool:
        return self._sent_match(text) is not None

    def explain_error(self, result: core.Translation) -> core.Translation:
        """В строгом режиме («Только DeepL» и т. п.) замены нет — объясняем, что делать.
        Частый случай: в России DeepL заблокирован, и при «Только DeepL» не переводится ничего."""
        if not result.error or self.config.get("translator_mode") != "strict":
            return result
        name = (self.config.get("translators") or core.DEFAULT_PROVIDER_ORDER)[0]
        title = core.PROVIDERS.get(name, (name,))[0]
        detail = str(result.detail or "")
        fix = "включи «Умный выбор»: значок у часов → Переводчик"
        if name == "deepl" and "403" in detail:
            text = f"DeepL отказал: неверный ключ или DeepL недоступен в твоей стране — проверь ключ или {fix}"
        elif name == "deepl":
            text = f"DeepL не отвечает (в России он заблокирован) — {fix}"
        else:
            text = f"{title} не отвечает ({result.error}) — {fix}"
        return dataclasses.replace(result, error=text)

    # --- Gemini: нейросеть с контекстом игры ---------------------------------------

    GEMINI_WAIT = 2.5       # сек: дольше входящий перевод нейросеть не ждёт — переводят обычные переводчики
    GEMINI_PAUSE = 30.0     # сек: после опоздания/сбоя нейросети её не ждём — сразу обычные переводчики
    HISTORY_LINES = 8       # сколько последних сообщений чата видит нейросеть
    HISTORY_SECONDS = 900   # и не старше 15 минут

    def gemini_enabled(self) -> bool:
        return bool(self.config.get("use_gemini", True)) and bool(str(self.config.get("gemini_key", "")).strip())

    def _report_gemini(self, exc: Exception) -> None:
        """Ключ не подошёл / страна не та — говорим в окне один раз, дальше молча переводят обычные."""
        kind = getattr(exc, "kind", "")
        if kind in ("key", "region") and kind not in self._gemini_reported:
            self._gemini_reported.add(kind)
            self.events.put(("gemini_status", f"Gemini: {exc}. Пока переводят Яндекс и Google."))

    def _gemini_translate(self, text: str, target: str, source: str,
                          context: gemini.ChatContext) -> core.Translation | None:
        """Перевод нейросетью; None — Gemini выключен или не смог (тогда переводят обычные переводчики)."""
        if not self.gemini_enabled():
            return None
        profanity = bool(self.config.get("profanity", True))
        try:
            translated, lang, model = self.gemini.translate(text, target, source, context, profanity=profanity)
        except gemini.GeminiError as exc:
            log_activity(f"   → Gemini: {exc} — переводят обычные переводчики")
            self._report_gemini(exc)
            return None
        except Exception:
            log_error(traceback.format_exc())
            return None
        if not profanity:
            translated = slang.soften_output(translated, target)
        return core.Translation(text, translated, lang or None, provider="gemini", detail=model)

    def _gemini_with_deadline(self, text: str, target: str, source: str, context: gemini.ChatContext,
                              wait: float) -> core.Translation | None:
        """Нейросеть в фоне: успела за `wait` секунд — её перевод, нет — None (сразу обычные переводчики).
        Опоздавший ответ не пропадает: он остаётся в памяти нейросети на случай повтора сообщения."""
        if not self.gemini_enabled():
            return None
        if time.time() < getattr(self, "_gemini_pause_until", 0.0):
            return None  # нейросеть только что тормозила — не ждём её, переводим сразу
        box: dict = {}
        worker = threading.Thread(target=lambda: box.update(result=self._gemini_translate(text, target, source,
                                                                                          context)), daemon=True)
        worker.start()
        worker.join(wait)
        if worker.is_alive():
            log_activity(f"   → Gemini не успел за {wait:g} с — {self.GEMINI_PAUSE:g} с переводят обычные переводчики")
            self._gemini_pause_until = time.time() + self.GEMINI_PAUSE
            self._note_gemini_miss()
            return None
        if box.get("result") is None:  # сбой (перегружена, нет связи) — тоже передышка
            self._gemini_pause_until = time.time() + self.GEMINI_PAUSE
            self._note_gemini_miss()
        return box.get("result")

    def _chat_history(self, before: core.ChatEntry | None = None) -> list[str]:
        """Последние сообщения чата для нейросети: «[Группа] Pablo: текст», от старых к новым."""
        now = time.time()
        items: list[tuple[float, str, str]] = []  # (когда, строка, ключ текста)
        for entry in self.book.recent(40):
            if before is not None and entry.id >= before.id:
                continue
            if now - entry.first_seen > self.HISTORY_SECONDS:
                continue
            who = short_header(entry.header)
            if entry.own or entry.skip_reason == "own":
                who += " (me)"
            items.append((entry.first_seen, f"{who}: {entry.line.text[:200]}", core.message_key(entry.line.text)))
        with self._sent_lock:
            sent = list(self._sent)
        for key, _original, _lang, at, text in sent:
            if now - at > self.HISTORY_SECONDS or (before is not None and at > before.first_seen):
                continue
            if any(core.similar(key, other, 0.8) for _at, _line, other in items):
                continue  # твой ответ уже виден в чате (например, в группе) — второй раз не нужен
            items.append((at, f"(me, sent): {text[:200]}", key))
        items.sort(key=lambda item: item[0])
        return [line for _at, line, _key in items[-self.HISTORY_LINES:]]

    def _update_location(self, messages: list[str], now: float) -> None:
        """Зона — из подписи общего канала: «[1. Общий: Оргриммар]», «Смена канала: [1. General - Durotar]»."""
        for text in messages:
            match = ZONE_RE.search(text)
            if not match:
                continue
            zone = match.group(1).strip(" .")
            if LEFT_CHANNEL_RE.search(text[:match.start()]):
                if self.location and core.similar(self.location[0], zone, 0.8):
                    self.location = None  # ушёл из этой зоны (например, зашёл в подземелье)
            elif zone.lower() not in CITY_WORDS:
                self.location = (zone, now)

    def _situation(self) -> str:
        """Где ты: зона (если видна в чате) и в какой группе (по каналам последних сообщений)."""
        now = time.time()
        parts = []
        if self.location and now - self.location[1] < 1800:
            parts.append(f"zone {self.location[0]} (from the General channel name)")
        group = ""
        for entry in self.book.recent(40):  # от старых к новым: побеждает самое свежее
            if now - entry.first_seen > 600:
                continue
            low = entry.header.lower()
            if any(k in low for k in ("[подземелье", "[лидер подземелья", "[instance")):
                group = "in a dungeon group (instance chat)"
            elif any(k in low for k in ("[рейд", "[лидер рейда", "[объявление рейду", "[raid")):
                group = "in a raid group"
            elif any(k in low for k in ("[группа", "[лидер группы", "[party")):
                group = "in a party"
        if group:
            parts.append(group)
        return "; ".join(parts)

    def _incoming_context(self, entry: core.ChatEntry) -> gemini.ChatContext:
        return gemini.ChatContext(header=short_header(entry.header), history=self._chat_history(before=entry),
                                  situation=self._situation(),
                                  keep_slang=not self.config.get("explain_slang", True))

    def _gemini_reply(self, text: str, target: str, reply_to: int | None, channel: str) -> core.Translation | None:
        if not self.gemini_enabled():
            return None
        entry = self.book.get(reply_to) if reply_to else None
        context = gemini.ChatContext(
            channel=channel, history=self._chat_history(), situation=self._situation(),
            reply_to=f"{short_header(entry.header)}: {entry.line.text[:200]}" if entry is not None else "")
        result = self._gemini_translate(text, target, self.my_lang, context)
        if result is not None and self.my_lang == "ru" and slang.leftover_russian(result.translated, target):
            log_activity(f"   → Gemini оставил русские слова ({result.translated}) — переводят обычные")
            return None
        return result

    def _translate_incoming_part(self, part: str) -> core.Translation:
        """Игровые сокращения (UBRS, HR, lock…) переводчик не видит — они вернутся как есть, с пояснением."""
        explain = bool(self.config.get("explain_slang", True))
        protected, kept = wowslang.protect_incoming(part, keep_all=not explain)
        if not kept:
            return self._translate_incoming_part_raw(part)
        if not re.sub(r"\{\d+\}", "", protected).strip(" ,.!?:;-"):
            return core.Translation(part, part, "en")  # одни сокращения — переводить нечего, только пояснить
        result = self._translate_incoming_part_raw(protected)
        return dataclasses.replace(result, original=part, translated=wowslang.restore(result.translated, kept))

    def _translate_incoming_part_raw(self, part: str) -> core.Translation:
        """Перевод входящего; если переводчик вернул фразу как есть («Holla amigos» — опечатка,
        Яндекс не понял), спрашиваем остальных: пропускаем, только если никто не перевёл."""
        result = self.translator.translate(part, self.my_lang)
        if result.error or result.from_glossary or core.normalize(result.translated) != core.normalize(part):
            return result
        if len(core.normalize(part).split()) < 2:
            return result  # одно слово без перевода — обычно имя или ник
        for name in self.chain.available():
            if name == result.provider:
                continue
            try:
                answer = self.chain.translate_with(name, part, self.my_lang, "auto")
            except Exception as exc:
                log_error(f"запасной перевод ({name}): {exc!r}")
                continue
            if answer[0].strip() and core.normalize(answer[0]) != core.normalize(part):
                log_activity(f"   → {core.PROVIDERS[result.provider or 'yandex'][0]} вернул как есть, "
                             f"перевёл {core.PROVIDERS[name][0]}")
                return core.Translation(part, answer[0], answer[1] or result.source_lang, provider=name)
        return result

    def _translate_reply_part(self, part: str, target: str) -> core.Translation:
        """Перевод ответа; если переводчик оставил русские слова — пробуем остальных по очереди.
        Латинские сокращения и имена (FS, HR, BRD…) уходят как написаны — переводчик их не видит."""
        protected, kept = wowslang.protect(part)
        if kept:
            result = self._translate_reply_part_raw(protected, target)
            return dataclasses.replace(result, original=part, translated=wowslang.restore(result.translated, kept))
        return self._translate_reply_part_raw(part, target)

    def _translate_reply_part_raw(self, part: str, target: str) -> core.Translation:
        result = self.translator.translate(part, target, use_glossary=False)
        if result.error or not slang.leftover_russian(result.translated, target):
            return result
        for name in self.chain.available():
            if name == result.provider:
                continue
            try:
                answer = self.chain.translate_with(name, part, target, "ru")
            except Exception as exc:
                log_error(f"запасной перевод ({name}): {exc!r}")
                continue
            if answer[0].strip() and not slang.leftover_russian(answer[0], target):
                log_activity(f"   → {core.PROVIDERS[result.provider or 'yandex'][0]} оставил русские слова, "
                             f"перевёл {core.PROVIDERS[name][0]}")
                return core.Translation(part, answer[0], answer[1] or "ru", provider=name)
        return result

    def translate_reply_async(self, text: str, target: str, reply_to: int | None = None, channel: str = "") -> None:
        """reply_to — id сообщения, на которое отвечаешь; channel — куда уйдёт ответ (для нейросети)."""
        def work() -> None:
            result = self._gemini_reply(text, target, reply_to, channel)
            if result is not None:
                log_activity(f"ответ ({target}, Gemini {result.detail}): {result.translated}")
            elif self.my_lang == "ru":  # мат и сленг — по смыслу, перевод — в стиле чата
                result = slang.translate_outgoing(text, target, self._translate_reply_part,
                                                  profanity=bool(self.config.get("profanity", True)))
            else:
                result = self.translator.translate(text, target, use_glossary=False)
            result.original = text  # что ты написал (до раскрытия сленга) — для «своих сообщений»
            if result.provider != "gemini":  # перевод нейросетью уже записан выше
                log_activity(f"ответ ({target}, {result.provider or 'словарь'}): {text} → "
                             f"{result.translated if not result.error else 'ошибка: ' + str(result.error)}")
            self.events.put(("reply", self.explain_error(result), target))

        threading.Thread(target=work, daemon=True).start()

    def _ocr_loop(self) -> None:
        try:
            import ocr  # тяжёлые зависимости (модели, winrt) грузим уже в фоне
            reader = ocr.ScreenOCR(str(self.config.get("ocr_engine", "auto")))
        except Exception as exc:
            log_error(traceback.format_exc())
            self.events.put(("reader_status", False, f"распознавание текста не запустилось: {exc}"))
            return
        if reader.strong_error:
            log_error(f"сильное распознавание не запустилось, работает распознавание Windows: {reader.strong_error}")
        log_activity(f"распознавание текста: {reader.engine_name}")

        reported_ok = False
        last_error_report = 0.0
        last_debug_save = 0.0
        read_cost = 0.0  # сколько в среднем занимает распознавание снимка
        while True:
            # Распознавание не должно занимать больше ~40% времени: на слабом компьютере
            # снимки делаются реже, но игра не тормозит.
            time.sleep(max(float(self.config["ocr_interval"]), read_cost * 1.5))
            region = parse_geometry(self.config.get("chat_region", ""))
            if self.paused or self.user_paused or self.menu_open or not region:
                # меню у часов открыто — ты в нём, а не в чате; распознавание (≈0,4 с работы) отнимало бы
                # процессор у анимации меню. Пришедшее за это время покажем после закрытия как новое.
                self._resume_grace = 3
                continue
            if self.config["hide_when_not_in_game"] and not game_is_active():
                self._resume_grace = 3  # вернёшься — пришедшее за это время покажем как новое
                continue  # ты не в WoW — на месте чата другое окно, читать нечего
            try:
                frame = ocr.grab(region)
                if self.config["show_in_screenshots"]:
                    row = intersect(region, self.reply_row_rect)
                    if row and row[3] > ROW_OVER_CHAT:
                        self._resume_grace = 3  # закроют строку — пришедшее за это время покажем как новое
                        continue  # строка ответа закрыла сообщения: обрезанные прочитались бы как новые
                    # индикатор раскладки поставили на чат — «РУС» не должно прочитаться как текст сообщения
                    for overlap in (intersect(region, self.own_window_rect), intersect(region, self.indicator_rect),
                                    row):
                        if overlap:
                            frame.fill_rect(overlap[0] - region[0], overlap[1] - region[1], overlap[2], overlap[3])
                engine_before = reader.engine_name
                started = time.perf_counter()
                try:
                    lines = reader.read(frame)
                    read_cost = 0.7 * read_cost + 0.3 * (time.perf_counter() - started)
                finally:
                    if reader.engine_name != engine_before:
                        log_activity(f"распознавание текста: {reader.engine_name} ({reader.strong_error})")
                messages = core.assemble_messages(lines, frame.width, self.name_colors)
                if not reported_ok:
                    reported_ok = True
                    self.events.put(("reader_status", True, None))
                now = time.time()
                if self.config["save_debug_capture"] and now - last_debug_save > 2:
                    last_debug_save = now
                    self._save_debug(ocr, frame, lines, messages)

                self.process_frame(messages, now)
            except Exception as exc:
                log_error(traceback.format_exc())
                if time.time() - last_error_report > 60:
                    last_error_report = time.time()
                    self.events.put(("reader_status", False, f"ошибка чтения экрана: {exc}"))

    def process_frame(self, messages: list[str], now: float) -> None:
        """Один снимок чата: что видно (для зеркала), что переводить, что пришло при тебе."""
        self._update_location(messages, now)
        allow_numbered = bool(self.config["translate_numbered_channels"])
        # 1) Что сейчас видно в чате (в его порядке) — каждое сообщение переводится один раз.
        visible: list[int] = []
        by_text: dict[str, core.ChatEntry] = {}
        frame_keys: list[tuple[str, str]] = []
        readings: list[tuple[tuple[str, str], core.ChatLine]] = []
        show_own = self.config.get("own_messages", "off") != "off"
        for text in messages:
            line = core.parse_line(text)
            if not line:
                continue
            line = self._restore_channel(line, now)
            skip = core.classify_header(line.header)
            if skip and not (show_own and skip == core.OWN_MESSAGE):
                continue
            if self.config.get("skip_yells", True) and core.is_yell_header(line.header):
                continue  # крик — не переводится, если включено «Не переводить крики» (меню у часов)
            if core.is_addon_header(line.header) and not self.config.get("translate_addon_messages", False):
                continue  # сообщение аддона — переводится, только если включено в меню у часов
            if line.numbered_channel and not allow_numbered:
                continue
            keys = core.MessageBook.keys_for(line)
            if any(core.same_message(keys, other) for other in frame_keys):
                continue  # одна строка чата, прочитанная дважды
            frame_keys.append(keys)
            readings.append((keys, line))
            if self.book.find(line) is None:
                # Новое сообщение принимаем, только если похожее прочтение было и на одном из
                # последних снимков: на пёстром фоне одна фраза читается каждый раз чуть иначе,
                # а случайный мусор не повторяется. Переводим самое «среднее» прочтение.
                similar_before = [old_line for frame in self._recent_readings for old_keys, old_line in frame
                                  if core.same_message(keys, old_keys)]
                if not similar_before:
                    continue
                line = core.best_reading(similar_before + [line])
                # ник потерял букву во всех прочтениях, а игрок только что писал — берём его полный ник
                known = [core.player_name(entry.header) for entry in self.book.recent(150)]
                line = dataclasses.replace(line, header=core.restore_clipped_name(line.header, known))
            entry, created = self.book.lookup(line, now)
            retry = (entry.state == "done" and entry.result is not None and entry.result.error
                     and now - entry.done_at > 20)
            if created or retry:
                entry.state = "pending"
                if created:
                    log_activity(f"сообщение: {text}")
                self.incoming.put(entry)
            visible.append(entry.id)
            by_text[text] = entry
        self._recent_readings.append(readings)
        previous = set(self._last_visible)
        if visible != self._last_visible:
            self._last_visible = visible
            self.events.put(("visible", visible))

        # 2) Что пришло при тебе. Смена вкладки — когда сразу много «новых» И прежние сообщения
        # пропали с экрана. Если прежние на месте, а снизу добавилось несколько — это просто
        # пришли сообщения (например, пока ты был не в игре), их надо показать.
        fresh = self.diff.update(messages)
        resumed = self._resume_grace > 0
        self._resume_grace = max(0, self._resume_grace - 1)
        gone = len(previous - set(visible))
        content_changed = not previous or gone >= max(1, len(previous) // 2)
        if len(fresh) >= core.TAB_SWITCH_MIN_FRESH and content_changed and not resumed:
            log_activity(f"смена вкладки чата: стало видно {len(fresh)} сообщений")
            self.events.put(("tab_switch", visible))
        else:
            for text in fresh:
                entry = by_text.get(text)
                if entry is not None and not entry.fresh:
                    entry.fresh = True
                    self.events.put(("fresh", entry.id))

    @staticmethod
    def _save_debug(ocr_module, frame, lines, messages) -> None:
        try:
            ocr_module.save_png(frame, DEBUG_IMAGE_PATH)
            with open(DEBUG_TEXT_PATH, "w", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')}\n--- строки ---\n")
                fh.writelines(f"{l.text}   [x {l.left:.0f}-{l.right:.0f}]\n" for l in lines)
                fh.write("--- сообщения ---\n")
                fh.writelines(f"{m}\n" for m in messages)
        except OSError:
            pass

    DONE_CACHE_SECONDS = 1800  # сек: то же сообщение (смена вкладки, прокрутка) не переводим заново

    def _classify_and_translate(self, entry: core.ChatEntry) -> None:
        """Заполняет entry.result или entry.skip_reason; повтор того же сообщения — из памяти, без запросов."""
        cfg = self.config
        key = (core.normalize(short_header(entry.header)), entry.line.text, self.my_lang,
               bool(cfg.get("explain_slang", True)), bool(cfg.get("profanity", True)), cfg.get("own_messages", "off"))
        cache = self.__dict__.setdefault("_done_cache", {})
        now = time.time()
        hit = cache.get(key)
        if hit is not None and now - hit[0] < self.DONE_CACHE_SECONDS and hit[2] != "own":
            entry.result, entry.skip_reason = hit[1], hit[2]
            return
        self._classify_and_translate_raw(entry)
        if not (entry.result and entry.result.error):
            cache[key] = (now, entry.result, entry.skip_reason)
            while len(cache) > 600:
                cache.pop(next(iter(cache)))

    CHANNEL_MEMORY = 900  # сек: сколько помним, в каком канале писал игрок

    def _restore_channel(self, line: core.ChatLine, now: float) -> core.ChatLine:
        """«[Mariéus Chosen]: loot pls» — распознавание потеряло «[Рейд]» целиком. Если этот игрок
        недавно писал с подписью канала, возвращаем её: цвет и ответ (/ra) будут правильными."""
        match = _ONE_NAME_RE.match(line.header)
        if not match or match.group(1).strip().lower() in core.CHANNEL_LABELS:
            return line
        name = _fold_name(match.group(1))
        if len(name) < 4:
            return line
        for entry in reversed(self.book.recent(80)):
            if now - entry.first_seen > self.CHANNEL_MEMORY:
                continue
            two = _TWO_BRACKETS_RE.match(entry.header or "")
            if not two or two.group(1).strip("[]").lower() not in core.CHANNEL_LABELS:
                continue
            if core.similar(name, _fold_name(two.group(2)), 0.75):
                return dataclasses.replace(line, header=f"{two.group(1)} {line.header}")
        return line

    def _is_player_name(self, text: str) -> bool:
        """«Brann Oakley» одной строкой — ник игрока из чата (позвали, пригласили), переводить нечего."""
        words = text.split()
        if not 1 <= len(words) <= 3 or not all(w[:1].isupper() for w in words):
            return False
        key = core.normalize(text)
        for entry in self.book.recent(200):
            for name in _BRACKETS_RE.findall(entry.header or ""):
                name = _REALM_RE.sub(r"\1", f"[{name}]").strip("[]")
                if core.similar(key, core.normalize(name), 0.85):
                    return True
        return False

    def _clean_own_text(self, text: str) -> str:
        """Одно и то же своё сообщение (разослано пяти игрокам) распознаётся по-разному: «enh shaman, 60»
        и «enn snaman, bu», иногда с мусором в хвосте. Показываем вариант, который встречался чаще всего."""
        variants = self._own_variants
        variants[text] = variants.get(text, 0) + 1
        low = text.lower()
        best, best_count = text, variants[text]
        for other, count in variants.items():
            if other == text or count <= best_count:
                continue
            if difflib.SequenceMatcher(None, low, other.lower(), autojunk=False).ratio() >= 0.8:
                best, best_count = other, count
        if len(variants) > 60:  # хватает последних; старые редкие варианты выкидываем
            for key in sorted(variants, key=variants.get)[:20]:
                variants.pop(key, None)
        return best

    def _classify_and_translate_raw(self, entry: core.ChatEntry) -> None:
        text = entry.line.text
        entry.result, entry.skip_reason = None, None
        sent = self._sent_match(text)
        if sent is not None or core.classify_header(entry.line.header) == core.OWN_MESSAGE:
            mode = self.config.get("own_messages", "off")
            if mode == "off":
                entry.skip_reason = "own"
                return
            entry.own = True
            if mode == "original":
                # что ты сам написал: из окна ответа программы — твой русский текст, а набранное прямо
                # в игре — как есть. Переводчик не нужен: свои слова переводить себе же незачем.
                if (sent is None or not sent[0]) and core.looks_like_language(text, self.my_lang):
                    # набрал прямо в игре и уже по-русски — в чате оно и так видно, дублировать незачем
                    entry.skip_reason = "own"
                    return
                written = sent[0] if sent is not None and sent[0] else self._clean_own_text(text)
                entry.result = core.Translation(text, written, (sent[1] if sent else None) or None, provider="sent")
                return
            # иначе — обратный перевод того, что ушло в чат (как его поймут другие)
        in_glossary = self.my_lang == "ru" and core.glossary_lookup(text)
        if (self.my_lang == "ru" and not core.worth_translating(text) and wowslang.terms_in(text)
                and self.config.get("explain_slang", True)):
            # «123» в рейде — просьба о призыве: переводить нечего, но пояснить стоит
            entry.result = core.Translation(text, wowslang.annotate(text, text), "en")
            return
        if not in_glossary:
            if not core.worth_translating(text):
                entry.skip_reason = "нечего переводить"
                return
            if _NO_SENDER_RE.match(entry.header) or _is_fragment(text):
                entry.skip_reason = "обрывок строки — не разобрал"  # «[ ] [ ]: r d loot» → «научноисследовательская»
                return
            if core.looks_like_language(text, self.my_lang):
                entry.skip_reason = "уже на русском"
                return
            if self._is_player_name(text):
                entry.skip_reason = "это ник игрока"
                return
        result = None
        if not in_glossary:  # «gg», «ty»… — из словаря, не тратим запросы нейросети
            result = self._gemini_with_deadline(text, self.my_lang, "auto", self._incoming_context(entry),
                                                self.GEMINI_WAIT)
        if result is None and self.my_lang == "ru":
            result = slang.translate_incoming(text, self._translate_incoming_part,
                                              profanity=bool(self.config.get("profanity", True)))
        elif result is None:
            result = self.translator.translate(text, self.my_lang)
        if result.error:
            entry.result = self.explain_error(result)
            return
        if result.source_lang == self.my_lang:
            entry.skip_reason = "переводчик считает, что это русский"
        elif not result.from_glossary and result.source_lang not in core.PLAYER_LANGS:
            entry.skip_reason = f"мусор распознавания (переводчик: язык {result.source_lang})"
        else:
            annotated = result.translated
            if (self.my_lang == "ru" and not result.from_glossary and not entry.own
                    and self.config.get("explain_slang", True)):
                # игровые сокращения — с пояснением в скобках: «FS (Felstriker — кинжал) HR (жёсткий резерв…)»
                annotated = wowslang.annotate(result.translated, text)
            if core.normalize(result.translated) == core.normalize(text) and annotated == result.translated:
                entry.skip_reason = f"перевод совпал с оригиналом ({result.source_lang})"  # имена, ники
            else:
                entry.result = dataclasses.replace(result, translated=annotated)

    def _incoming_loop(self) -> None:
        while True:
            entry: core.ChatEntry = self.incoming.get()
            started = time.time()
            try:
                self._classify_and_translate(entry)
                took = time.time() - started
                if entry.result and not entry.skip_reason and took > 0.05:  # из памяти — не считаем
                    self._note_latency(took, bool(entry.result.error))
                if entry.result and not entry.result.error and not entry.skip_reason:
                    self.translated_count += 1
                if entry.skip_reason == "own":
                    log_activity(f"   → это твой отправленный ответ: {entry.line.text}")
                elif entry.skip_reason:
                    log_activity(f"   → пропуск ({entry.skip_reason}): {entry.line.text}")
                elif entry.result and entry.result.error:
                    log_activity(f"   → ошибка перевода: {entry.result.error} | подробно: {entry.result.detail}")
                elif entry.result:
                    who = provider_title(entry.result)
                    log_activity(f"   → перевёл ({entry.result.source_lang}, {who}): {entry.result.translated}")
            except Exception:
                log_error(traceback.format_exc())
            entry.state = "done"
            entry.done_at = time.time()
            self.events.put(("translated", entry.id))


# ---------------------------------------------------------------------------
# Рамка «где на экране чат WoW»
# ---------------------------------------------------------------------------


class RegionPicker:
    BG = "#6d4cff"

    def __init__(self, root: tk.Tk, config: dict, on_done):
        self.config = config
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.45)
        self.win.configure(bg=self.BG, highlightthickness=2, highlightbackground="#ffffff")
        font = ("Segoe UI Semibold", 11)
        label = tk.Label(self.win, text="Область чата WoW\nтяни за середину — двигать, за уголки — растягивать",
                         bg=self.BG, fg="#ffffff", font=font, cursor="fleur")
        label.pack(expand=True, fill="both")
        tk.Button(self.win, text="Готово", command=on_done, bg="#7c5cff", fg="#ffffff", relief="flat",
                  font=("Segoe UI", 10), padx=6).place(relx=0.5, rely=1, anchor="s", y=-4)
        self.grips = DragMover.make_grips(self.win, self.BG, "#ffffff", size=15)
        DragMover.place_grips(self.grips)
        self.mover = DragMover(self.win, [self.win, label], self.grips, min_size=(160, 60))

    def _default_geometry(self) -> str:
        screen_h = self.win.winfo_screenheight()
        return f"440x190+30+{max(0, screen_h - 260)}"

    def show(self) -> None:
        self.win.geometry(self.config.get("chat_region") or self._default_geometry())
        self.win.deiconify()
        self.win.lift()
        self.win.update_idletasks()

    def hide(self) -> None:
        if self.win.winfo_viewable():
            self.config["chat_region"] = rect_to_geometry(window_rect(self.win))
        self.win.withdraw()


# ---------------------------------------------------------------------------
# Обновление по кнопке
# ---------------------------------------------------------------------------
# На сервере лежит latest.json: {"version": "1.2.0", "url": ".../ForeverTranslator-1.2.0.exe",
# "sha256": "…", "notes": "что нового"}. Программа скачивает новый exe, сверяет контрольную
# сумму, переименовывает себя в *.old.exe (запущенный exe переименовать можно, а перезаписать
# нельзя), ставит новый на своё место и перезапускается.

DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP = 0x00000008, 0x00000200
MB_YESNO, MB_ICONQUESTION, MB_ICONINFO, MB_ICONERROR = 0x4, 0x20, 0x40, 0x10
MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x40000, 0x10000, 6


def version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(version))[:3])


def message_box(text: str, flags: int = MB_ICONINFO) -> int:
    return user32.MessageBoxW(None, text, "Forever Translator", flags | MB_TOPMOST | MB_SETFOREGROUND)


_OLD_FILE_RE = re.compile(r"\.old-\d+(\.exe)?$|\.old\d*\.exe$")
STAGING_DIR = os.path.join(APP_DIR, ".update")


def app_layout() -> str:
    """source — запуск из исходников; onefile — один exe; onedir — exe + папка _internal."""
    if not FROZEN:
        return "source"
    meipass = os.path.normcase(os.path.abspath(getattr(sys, "_MEIPASS", "")))
    return "onedir" if meipass == os.path.normcase(os.path.join(APP_DIR, "_internal")) else "onefile"


def _old_files() -> list[str]:
    """Файлы, отложенные прошлым обновлением: в папке программы и внутри _internal."""
    found = [os.path.join(APP_DIR, n) for n in os.listdir(APP_DIR) if _OLD_FILE_RE.search(n)]
    internal = os.path.join(APP_DIR, "_internal")
    for root, _dirs, names in os.walk(internal) if os.path.isdir(internal) else []:
        found += [os.path.join(root, n) for n in names if _OLD_FILE_RE.search(n)]
    return found


def remove_old_executables(attempts: int = 180) -> None:
    """Удаляет файлы, отложенные прошлым обновлением (старый процесс может ещё пару секунд их держать)."""
    if not FROZEN:
        return

    def work() -> None:
        for leftover in ("ForeverTranslator.new.exe", "ForeverTranslator.download"):
            try:  # недокачанное или неустановленное обновление — скачается заново
                os.remove(os.path.join(APP_DIR, leftover))
            except OSError:
                pass
        shutil.rmtree(STAGING_DIR, ignore_errors=True)
        for _ in range(attempts):
            leftovers = _old_files()
            for path in leftovers:
                try:
                    os.remove(path)
                except OSError:
                    pass
            if not _old_files():
                return
            time.sleep(1)

    threading.Thread(target=work, daemon=True).start()


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


_BAD_REL_RE = re.compile(r'[\\:*?"<>|\x00-\x1f]')


def check_manifest_paths(manifest: dict) -> None:
    """Пути в списке файлов — только внутри папки программы: без «..», дисков и абсолютных путей."""
    root = os.path.normcase(os.path.abspath(APP_DIR))
    for rel, info in manifest["files"].items():
        parts = rel.split("/")
        target = os.path.normcase(os.path.abspath(os.path.join(APP_DIR, *parts)))
        if (_BAD_REL_RE.search(rel) or any(part.strip() in ("", ".", "..") for part in parts)
                or not target.startswith(root + os.sep)
                or not re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256", "")))):
            raise RuntimeError(f"в списке обновления недопустимый путь: {rel!r}")


def plan_module_update(manifest: dict) -> list[str]:
    """Какие файлы из списка новой версии отличаются от наших (их и надо скачать)."""
    changed = []
    for rel, info in manifest["files"].items():
        local = os.path.join(APP_DIR, *rel.split("/"))
        try:
            if os.path.getsize(local) == info["size"] and file_sha256(local) == info["sha256"]:
                continue
        except OSError:
            pass
        changed.append(rel)
    return changed


def update_size_text(data: dict) -> str:
    """«2,5 МБ из 16,9 МБ» для умного обновления, «новую версию» — для целого exe."""
    if "files" not in data:
        return "новую версию"

    def mb(size: int) -> str:
        return f"{size / 1048576:.1f}".replace(".", ",") + " МБ"

    part, total = data.get("_download", 0), data.get("_total", 0)
    return mb(part) if part >= total else f"{mb(part)} из {mb(total)}"


UPDATE_POLL_SECONDS = 600  # как часто заглядывать в version.json
FULL_CHECK_SECONDS = 3 * 3600  # полная проверка, если version.json недоступен


class Updater:
    def __init__(self, config: dict, events: queue.Queue):
        self.config = config
        self.events = events
        self.available: dict | None = None
        self.busy = False
        self.seen_version: str | None = None  # о какой версии уже знаем (чтобы не дёргать заново)
        self.downloaded_version: str | None = None  # скачана и ждёт установки
        self.last_full_check = 0.0
        self.last_checked = 0.0  # когда сервер обновлений последний раз ответил (для меню)

    def poll_async(self) -> None:
        """Лёгкая проверка: version.json (~60 байт). Полный список файлов — только если вышла
        новая версия. 1000 программ раз в 10 минут — это ~2 запроса в секунду крошечного файла,
        серверу незаметно; а обновление приходит не позже чем через ~10 минут после выпуска."""
        if self.busy or self.downloaded_version:
            return

        def work() -> None:
            try:
                data = json.loads(core.http_get(self.config.get("version_url", DEFAULT_CONFIG["version_url"]),
                                                10).decode("utf-8"))
                version = str(data["version"])
                self.last_checked = time.time()
            except Exception as exc:
                log_error(f"проверка version.json: {exc!r}")
                if time.time() - self.last_full_check > FULL_CHECK_SECONDS:
                    self.check_async(manual=False)
                return
            if version_tuple(version) > version_tuple(APP_VERSION) and version != self.seen_version:
                self.check_async(manual=False)

        threading.Thread(target=work, daemon=True).start()

    def _check_modules(self) -> dict | None:
        """Умное обновление: список файлов новой версии и что из них скачать. None — не нужно."""
        url = self.config.get("modules_url", DEFAULT_CONFIG["modules_url"])
        raw = core.http_get(url, 15)
        manifest = json.loads(raw.decode("utf-8"))
        if version_tuple(manifest["version"]) <= version_tuple(APP_VERSION) and app_layout() != "onefile":
            return None
        # Ставим только то, что подписано ключом автора: взлом сервера не превратится в вирус у игроков.
        signature = core.http_get(url + ".sig", 15).decode("ascii", "replace")
        if not updsign.verify_update(raw, signature):
            log_activity("обновление отклонено: цифровая подпись не сошлась")
            raise RuntimeError("обновление отклонено: цифровая подпись не сошлась")
        check_manifest_paths(manifest)
        newer = version_tuple(manifest["version"]) > version_tuple(APP_VERSION)
        # Однофайловая версия переезжает в папку, даже если номер версии тот же.
        migrate = app_layout() == "onefile" and version_tuple(manifest["version"]) >= version_tuple(APP_VERSION)
        if not (newer or migrate):
            return None
        manifest["_migrate"] = not newer
        manifest["_plan"] = plan_module_update(manifest)
        manifest["_download"] = sum(manifest["files"][rel]["size"] for rel in manifest["_plan"])
        manifest["_total"] = sum(f["size"] for f in manifest["files"].values())
        return manifest

    def check_async(self, manual: bool) -> None:
        self.last_full_check = time.time()

        def work() -> None:
            if FROZEN:
                try:
                    manifest = self._check_modules()
                    self.last_checked = time.time()
                    if manifest is None:
                        self.events.put(("update", "latest", manual))
                    else:
                        self.available = manifest
                        self.seen_version = str(manifest["version"])
                        self.events.put(("update", "available", manifest, manual))
                    return
                except Exception as exc:
                    log_error(f"проверка модулей: {exc!r}")
                    if app_layout() == "onedir":  # exe-целиком в папочную версию ставить нельзя
                        self.events.put(("update", "error", f"Не удалось проверить обновления: {exc}", manual))
                        return
                    # однофайловая версия: модульного списка нет/не читается — старый способ
            url = self.config.get("update_url", "")
            if not url:
                self.events.put(("update", "no_url", manual))
                return
            try:
                data = json.loads(core.http_get(url, 10).decode("utf-8"))
                if version_tuple(data["version"]) > version_tuple(APP_VERSION):
                    self.available = data
                    self.seen_version = str(data["version"])
                    self.events.put(("update", "available", data, manual))
                else:
                    self.events.put(("update", "latest", manual))
            except Exception as exc:
                log_error(f"проверка обновлений: {exc!r}")
                self.events.put(("update", "error", f"Не удалось проверить обновления: {exc}", manual))

        threading.Thread(target=work, daemon=True).start()

    def install_async(self, data: dict, auto: bool = False) -> None:
        if self.busy:
            return
        self.busy = True

        def work_modules() -> None:
            try:
                shutil.rmtree(STAGING_DIR, ignore_errors=True)
                downloaded = 0
                for rel in data["_plan"]:
                    info = data["files"][rel]
                    payload = core.http_get(data["files_url"] + info["sha256"], 180)
                    if hashlib.sha256(payload).hexdigest() != info["sha256"]:
                        raise RuntimeError(f"{rel} скачался повреждённым (не совпала контрольная сумма)")
                    target = os.path.join(STAGING_DIR, *rel.split("/"))
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as fh:
                        fh.write(payload)
                    downloaded += len(payload)
                log_activity(f"обновление {data['version']}: скачано {len(data['_plan'])} файлов, "
                             f"{downloaded / 1048576:.1f} МБ из {data['_total'] / 1048576:.1f} МБ")
                self.downloaded_version = str(data["version"])
                self.events.put(("update", "ready_modules", data, auto))
            except Exception as exc:
                log_error(f"установка обновления: {exc!r}")
                self.events.put(("update", "error", f"Обновление не установилось: {exc}", not auto))
            finally:
                self.busy = False

        def work() -> None:
            try:
                payload = core.http_get(data["url"], 180)
                digest = hashlib.sha256(payload).hexdigest()
                if digest.lower() != str(data.get("sha256", "")).lower():
                    raise RuntimeError("файл скачался повреждённым (не совпала контрольная сумма)")
                # Сначала во временный файл, потом переименование: недокачанный
                # ForeverTranslator.new.exe никогда не появится в папке.
                part_path = os.path.join(APP_DIR, "ForeverTranslator.download")
                new_path = os.path.join(APP_DIR, "ForeverTranslator.new.exe")
                with open(part_path, "wb") as fh:
                    fh.write(payload)
                replace_with_retries(part_path, new_path)
                self.downloaded_version = str(data["version"])
                self.events.put(("update", "ready", new_path, auto))
            except Exception as exc:
                log_error(f"установка обновления: {exc!r}")
                self.events.put(("update", "error", f"Обновление не установилось: {exc}", not auto))
            finally:
                self.busy = False

        threading.Thread(target=work_modules if "files" in data else work, daemon=True).start()


def replace_with_retries(src: str, dst: str, attempts: int = 20) -> None:
    """os.replace с повторами: OneDrive и антивирус ненадолго блокируют свежие файлы."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.5)


def clean_child_environment() -> dict[str, str]:
    """Окружение для запуска новой версии. Без этого новый exe решает, что он — часть
    текущего, и запускается из ЕГО временной папки _MEI (старый код; потом папка удаляется
    и всё падает с «Failed to start embedded python interpreter»)."""
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("_PYI_") and key not in ("_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def swap_modules_and_restart(manifest: dict) -> None:
    """Ставит скачанные файлы на место (старые — в *.old-<время>, удалятся при следующем
    запуске: запущенные exe и dll переименовать можно, а перезаписать нельзя) и запускает новую версию."""
    stamp = int(time.time())
    for rel in manifest["_plan"]:
        staged = os.path.join(STAGING_DIR, *rel.split("/"))
        target = os.path.join(APP_DIR, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.exists(target):
            replace_with_retries(target, f"{target}.old-{stamp}")
        replace_with_retries(staged, target)
    # Файлы, которых в новой версии нет (только в _internal — настройки и журналы не трогаем).
    wanted = {rel.lower() for rel in manifest["files"]}
    internal = os.path.join(APP_DIR, "_internal")
    for root, _dirs, names in os.walk(internal) if os.path.isdir(internal) else []:
        for name in names:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, APP_DIR).replace("\\", "/").lower()
            if rel not in wanted and not _OLD_FILE_RE.search(name):
                replace_with_retries(path, f"{path}.old-{stamp}")
    shutil.rmtree(STAGING_DIR, ignore_errors=True)
    exe = os.path.join(APP_DIR, "ForeverTranslator.exe")
    subprocess.Popen([exe, "--after-update"], cwd=APP_DIR, close_fds=True, env=clean_child_environment(),
                     creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)


def swap_and_restart(new_path: str) -> None:
    """Ставит скачанный exe на место текущего и запускает его. Текущий процесс после этого надо закрыть."""
    current = sys.executable
    old = os.path.join(APP_DIR, f"ForeverTranslator.old-{int(time.time())}.exe")
    replace_with_retries(current, old)
    try:
        replace_with_retries(new_path, current)
    except OSError:
        replace_with_retries(old, current)  # вернуть как было
        raise
    subprocess.Popen([current, "--after-update"], cwd=APP_DIR, close_fds=True, env=clean_child_environment(),
                     creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)


# ---------------------------------------------------------------------------
# Окно «Горячие клавиши»
# ---------------------------------------------------------------------------

_MODIFIER_KEYSYMS = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Win_L", "Win_R",
                     "Meta_L", "Meta_R", "Super_L", "Super_R", "Caps_Lock", "Num_Lock"}
HOTKEY_FIELDS = [("hotkey", "Написать ответ"), ("setup_hotkey", "Настройка окон"),
                 ("toggle_hotkey", "Выключить / включить перевод"), ("history_hotkey", "Показать прошлые переводы")]
DEFAULT_HOTKEYS = {"hotkey": "shift+enter", "setup_hotkey": "ctrl+enter", "toggle_hotkey": "f11", "history_hotkey": ""}
# Эти клавиши не забирают фокус у игры: сработали — и ты дальше играешь
NO_FOCUS_HOTKEYS = {"history", "toggle"}


_MODIFIER_VKS = {0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, 0x90, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}


def keysym_from_keycode(keysym: str, keycode: int | None) -> str:
    """Клавиша по её коду (одинаков в любой раскладке): при русской раскладке Tk присылает вместо
    «t» символ «Cyrillic_ie», а код клавиши тот же — 0x54 (T)."""
    if keycode is None:
        return keysym
    if 0x41 <= keycode <= 0x5A or 0x30 <= keycode <= 0x39:
        return chr(keycode).lower()
    if 0x70 <= keycode <= 0x87:
        return f"F{keycode - 0x6F}"
    if keycode == 0x0D and keysym not in ("Return", "KP_Enter"):
        return "Return"
    return keysym


_EDIT_SHORTCUTS = {0x56: "<<Paste>>", 0x43: "<<Copy>>", 0x58: "<<Cut>>", 0x41: "<<SelectAll>>", 0x5A: "<<Undo>>"}


def layout_shortcut(event):
    """Ctrl+V / C / X / A / Z в полях ввода — в любой раскладке. Tk понимает их только в
    английской: в русской он видит не «v», а «Cyrillic_em», и вставка (например, ключа DeepL) молчит."""
    if len(event.keysym) == 1 and event.keysym.isascii():
        return None  # латинская раскладка — сработает обычная привязка Tk
    action = _EDIT_SHORTCUTS.get(getattr(event, "keycode", None))
    widget = event.widget
    if not action or not isinstance(widget, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox)):
        return None
    if action == "<<SelectAll>>" and isinstance(widget, (tk.Entry, ttk.Entry, ttk.Combobox)):
        widget.select_range(0, "end")
        widget.icursor("end")
    else:
        widget.event_generate(action)
    return "break"


BUTTON_HOVER = {"#7c5cff": "#8f73ff", "#2a2d3d": "#363a50", "#4a2633": "#5e3040", "#1e2030": "#2a2d40"}


def apply_theme(root: tk.Misc) -> None:
    """Стиль всех окон программы: выпадающие списки, подсветка кнопок при наведении, курсор-рука."""
    c = COLORS
    try:
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=c["panel"], background=c["panel"], foreground=c["fg"],
                        arrowcolor=c["link"], bordercolor=c["border"], lightcolor=c["panel"], darkcolor=c["panel"],
                        selectbackground=c["panel"], selectforeground=c["fg"], padding=3)
        style.map("TCombobox", fieldbackground=[("readonly", c["panel"])], foreground=[("readonly", c["fg"])],
                  background=[("active", "#2a2d40"), ("readonly", c["panel"])],
                  bordercolor=[("focus", c["accent"])])
        root.option_add("*TCombobox*Listbox.background", c["panel"])
        root.option_add("*TCombobox*Listbox.foreground", c["fg"])
        root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
        root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))
    except tk.TclError:
        pass
    root.option_add("*Button.cursor", "hand2")
    root.option_add("*Checkbutton.cursor", "hand2")

    def enter(event):
        widget = event.widget
        base = widget.cget("bg")
        hover = BUTTON_HOVER.get(base.lower())
        if hover and str(widget.cget("state")) != "disabled":
            widget._base_bg = base
            widget.configure(bg=hover, activebackground=hover)

    def leave(event):
        widget = event.widget
        base = getattr(widget, "_base_bg", None)
        if base:
            widget.configure(bg=base)

    root.bind_class("Button", "<Enter>", enter, add="+")
    root.bind_class("Button", "<Leave>", leave, add="+")


def install_layout_shortcuts(root: tk.Misc) -> None:
    root.bind_all("<Control-KeyPress>", layout_shortcut, add="+")


def spec_from_key_event(state: int, keysym: str, keycode: int | None = None) -> tuple[str | None, str | None]:
    """Сочетание из нажатия в Tk → («ctrl+shift+t», None) или (None, «почему нельзя»)."""
    if keysym in _MODIFIER_KEYSYMS or keycode in _MODIFIER_VKS:
        return None, None  # ждём основную клавишу
    keysym = keysym_from_keycode(keysym, keycode)
    mods = []
    if state & 0x4:
        mods.append("ctrl")
    if state & 0x20000:  # Alt в Tk под Windows
        mods.append("alt")
    if state & 0x1:
        mods.append("shift")
    if re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", keysym):
        key = keysym.lower()
    elif len(keysym) == 1 and keysym.isascii() and keysym.isalnum():
        key = keysym.lower()
        if not mods:
            return None, "буква или цифра — только вместе с Ctrl, Alt или Shift (иначе не напечатать в игре)"
    elif keysym in ("Return", "KP_Enter"):
        key = "enter"
        if not mods:
            return None, ("просто Enter забрать нельзя: он перестанет работать в игре (не откроешь чат) "
                          "и во всех программах. Подойдёт Ctrl+Enter или Shift+Enter")
        if mods == ["alt"]:
            return None, "Alt+Enter в WoW переключает полноэкранный режим — выбери Ctrl+Enter или Shift+Enter"
    else:
        return None, f"клавишу «{keysym}» назначить нельзя: подойдут буквы, цифры, F1–F24 и Ctrl/Shift+Enter"
    return "+".join(mods + [key]), None


class HotkeyDialog:
    """Выбор горячих клавиш: нажимаешь на кнопку и жмёшь нужное сочетание."""

    def __init__(self, ui: "BaseUI"):
        self.ui = ui
        self.values = {key: ui.config[key] for key, _ in HOTKEY_FIELDS}
        self.waiting_for: str | None = None
        c = COLORS
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()  # покажем рядом с курсором, когда всё построено
        self.win.title("Горячие клавиши")
        self.win.configure(bg=c["bg"], padx=14, pady=12)
        self.win.attributes("-topmost", True)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self.cancel)
        font = ("Segoe UI", 10)
        self.buttons = {}
        for row, (key, title) in enumerate(HOTKEY_FIELDS):
            tk.Label(self.win, text=title, bg=c["bg"], fg=c["fg"], font=font, anchor="w").grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            button = tk.Button(self.win, width=18, font=("Segoe UI Semibold", 10), relief="flat",
                               bg=c["panel"], fg=c["fg"], activebackground="#363a50", activeforeground=c["fg"],
                               command=lambda k=key: self.start_capture(k))
            button.grid(row=row, column=1, pady=4)
            self.buttons[key] = button
        self.info = tk.Label(self.win, text="Нажми на кнопку, потом нужное сочетание клавиш.", bg=c["bg"],
                             fg=c["muted"], font=("Segoe UI", 9), wraplength=360, justify="left")
        self.info.grid(row=len(HOTKEY_FIELDS), column=0, columnspan=2, sticky="w", pady=(8, 8))
        bottom = tk.Frame(self.win, bg=c["bg"])
        bottom.grid(row=len(HOTKEY_FIELDS) + 1, column=0, columnspan=2, sticky="e")
        tk.Button(bottom, text="Отмена", command=self.cancel, relief="flat", bg="#2a2d3d", fg=c["fg"],
                  font=font, padx=10).pack(side="right")
        tk.Button(bottom, text="Сохранить", command=self.save, relief="flat", bg="#7c5cff", fg=c["fg"],
                  font=font, padx=10).pack(side="right", padx=6)
        self.win.bind("<KeyPress>", self._on_key)
        self._refresh()
        ui.suspend_hotkeys()  # иначе нажатое сочетание перехватит сама программа
        self.win.update_idletasks()
        show_near_cursor(self.win)
        force_foreground(frame_hwnd(self.win))
        self.win.focus_force()

    def _refresh(self) -> None:
        for key, button in self.buttons.items():
            button.configure(text="… нажми сочетание" if key == self.waiting_for else hotkey_label(self.values[key]))

    def start_capture(self, key: str) -> None:
        self.waiting_for = key
        self.info.configure(text="Жми сочетание, например Shift+Enter или F9. Esc — отмена.",
                            fg=COLORS["lang"])
        self._refresh()
        self.win.focus_force()

    def _on_key(self, event) -> str | None:
        if not self.waiting_for:
            return None
        if event.keysym == "Escape":
            self.waiting_for = None
            self.info.configure(text="Нажми на кнопку, потом нужное сочетание клавиш.", fg=COLORS["muted"])
            self._refresh()
            return "break"
        spec, problem = spec_from_key_event(event.state, event.keysym, getattr(event, "keycode", None))
        if problem:
            self.info.configure(text=problem, fg=COLORS["error"])
        elif spec:
            self.values[self.waiting_for] = spec
            self.waiting_for = None
            self.info.configure(text="Готово. Нажми «Сохранить».", fg=COLORS["status_ok"])
            self._refresh()
        return "break"

    def save(self) -> None:
        if len(set(self.values.values())) < len(self.values):
            self.info.configure(text="У разных действий должны быть разные сочетания.", fg=COLORS["error"])
            return
        for key, value in self.values.items():
            self.ui.config[key] = value
        save_config(self.ui.config)
        self.win.destroy()
        self.ui.apply_hotkeys(announce=True)

    def cancel(self) -> None:
        self.win.destroy()
        self.ui.apply_hotkeys(announce=False)


# ---------------------------------------------------------------------------
# Окно ключа DeepL
# ---------------------------------------------------------------------------


DEEPL_SIGNUP_URL = "https://www.deepl.com/ru/pro#developer"   # тариф «DeepL API Free»
DEEPL_KEYS_URL = "https://www.deepl.com/ru/your-account/keys"   # «Ключи API» в аккаунте


def open_url(url: str) -> None:
    try:
        os.startfile(url)  # откроется в браузере по умолчанию
    except OSError as exc:
        log_error(f"не открылась ссылка {url}: {exc!r}")


class DeepLKeyDialog:
    def __init__(self, ui: "BaseUI"):
        self.ui = ui
        c = COLORS
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()  # покажем рядом с курсором, когда всё построено
        self.win.title("Ключ DeepL")
        self.win.configure(bg=c["bg"], padx=14, pady=12)
        self.win.attributes("-topmost", True)
        self.win.resizable(False, False)
        font, small = ("Segoe UI", 10), ("Segoe UI", 9)
        tk.Label(self.win, justify="left", wraplength=440, bg=c["bg"], fg=c["fg"], font=small, anchor="w",
                 text="DeepL переводит только со своим ключом. Бесплатный ключ — 500 000 символов в месяц.").pack(
            fill="x")
        tk.Label(self.win, justify="left", wraplength=440, bg=c["bg"], fg=COLORS["error"], font=small, anchor="w",
                 text="В России DeepL заблокирован — там он переводить не будет, оставь «Умный выбор» "
                      "(Яндекс и Google).").pack(fill="x", pady=(4, 0))

        def link(text: str, url: str) -> None:
            label = tk.Label(self.win, text=text, bg=c["bg"], fg="#a99bff", cursor="hand2", justify="left",
                             font=(small[0], small[1], "underline"), anchor="w", wraplength=440)
            label.pack(fill="x", pady=(6, 0))
            label.bind("<Button-1>", lambda _e: open_url(url))

        link("1. Подключить бесплатный тариф: «DeepL API Free» → «Зарегистрироваться бесплатно»",
             DEEPL_SIGNUP_URL)
        tk.Label(self.win, justify="left", wraplength=440, bg=c["bg"], fg=c["muted"], font=small, anchor="w",
                 text="    Обычный аккаунт переводчика DeepL ключа не даёт — нужен именно тариф API Free. "
                      "DeepL может попросить банковскую карту для проверки — с бесплатного тарифа "
                      "деньги не списываются.").pack(fill="x")
        link("2. Открыть страницу «Ключи API» (после входа в аккаунт DeepL) и скопировать ключ",
             DEEPL_KEYS_URL)
        tk.Label(self.win, justify="left", wraplength=440, bg=c["bg"], fg=c["muted"], font=small, anchor="w",
                 text="    Открылась «Сводка» аккаунта, а вкладки «Ключи API» нет? Значит, тариф API Free "
                      "ещё не подключён — сначала пункт 1, после этого вкладка появится.").pack(fill="x")
        tk.Label(self.win, justify="left", wraplength=440, bg=c["bg"], fg=c["fg"], font=small, anchor="w",
                 text="3. Вставь ключ сюда (он заканчивается на «:fx») и нажми «Сохранить».").pack(
            fill="x", pady=(6, 0))
        self.entry = tk.Entry(self.win, width=50, font=font, bg=c["panel"], fg=c["fg"], insertbackground=c["fg"],
                              relief="flat")
        self.entry.insert(0, str(ui.config.get("deepl_key", "")))
        self.entry.pack(fill="x", pady=8, ipady=3)
        self.status = tk.Label(self.win, text="", bg=c["bg"], fg=c["muted"], font=small, anchor="w")
        self.status.pack(fill="x")
        bottom = tk.Frame(self.win, bg=c["bg"])
        bottom.pack(fill="x", pady=(6, 0))
        tk.Button(bottom, text="Отмена", command=self.win.destroy, relief="flat", bg="#2a2d3d", fg=c["fg"],
                  font=font, padx=10).pack(side="right")
        tk.Button(bottom, text="Сохранить и переводить через DeepL", command=self.save, relief="flat", bg="#7c5cff",
                  fg=c["fg"], font=font, padx=10).pack(side="right", padx=6)
        self.win.update_idletasks()
        show_near_cursor(self.win)
        force_foreground(frame_hwnd(self.win))
        self.entry.focus_force()

    def save(self) -> None:
        key = self.entry.get().strip()
        if not key:
            self.status.configure(text="Вставь ключ — без него DeepL не переведёт.", fg=COLORS["error"])
            return
        self.ui.config["deepl_key"] = key
        self.win.destroy()
        self.ui._set_translator("deepl")


# ---------------------------------------------------------------------------
# Окно ключа Gemini
# ---------------------------------------------------------------------------


GEMINI_KEY_PROBLEMS = {
    "key": "Ключ не подошёл — скопируй его в AI Studio заново, целиком.",
    "region": "Gemini недоступен из твоей страны (например, из России) — оставь «Умный выбор».",
    "network": "Нет связи с Google — проверь интернет и попробуй ещё раз.",
}


def check_gemini_key(engine: "Engine", key: str) -> tuple[bool, str, str]:
    """Проверка ключа Gemini (в фоновом потоке): (подошёл?, подробности, вид ошибки)."""
    try:
        return True, engine.gemini.check(key), ""
    except gemini.GeminiError as exc:
        return False, str(exc), exc.kind
    except Exception as exc:  # noqa: BLE001 — покажем как есть
        log_error(traceback.format_exc())
        return False, str(exc), ""


class GeminiKeyDialog:
    def __init__(self, ui: "BaseUI"):
        self.ui = ui
        self._result: tuple | None = None
        c = COLORS
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()  # покажем рядом с курсором, когда всё построено
        self.win.title("Gemini — нейросеть для перевода")
        self.win.configure(bg=c["bg"], padx=14, pady=12)
        self.win.attributes("-topmost", True)
        self.win.resizable(False, False)
        font, small = ("Segoe UI", 10), ("Segoe UI", 9)

        def text(value: str, color: str | None = None, top: int = 0) -> None:
            tk.Label(self.win, justify="left", wraplength=460, bg=c["bg"], fg=color or c["fg"], font=small,
                     anchor="w", text=value).pack(fill="x", pady=(top, 0))

        text("Gemini — нейросеть Google. Она знает, что это чат WoW, видит последние сообщения, кому ты "
             "отвечаешь и где ты (зону, подземелье, рейд), поэтому сленг, сокращения и мат переводит по смыслу.")
        text("Нужен свой бесплатный ключ — банковская карта не нужна. Бесплатных запросов хватает на сотни "
             "переводов в день; если они кончатся, переводят Яндекс и Google, а позже — снова Gemini.", top=4)
        text("В России Gemini недоступен (как и DeepL) — там его включать не нужно, работает «Умный выбор».",
             COLORS["error"], top=4)
        link = tk.Label(self.win, text="1. Открыть Google AI Studio, войти в Google-аккаунт и нажать «Create API key»",
                        bg=c["bg"], fg="#a99bff", cursor="hand2", justify="left", anchor="w", wraplength=460,
                        font=(small[0], small[1], "underline"))
        link.pack(fill="x", pady=(8, 0))
        link.bind("<Button-1>", lambda _e: open_url(gemini.KEY_URL))
        text("    Спросит про проект — подойдёт любой («Create API key in new project»). "
             "Скопируй ключ целиком (кнопка копирования рядом с ним).", c["muted"])
        text("2. Вставь ключ сюда и нажми «Проверить и включить».", top=6)
        self.entry = tk.Entry(self.win, width=52, font=font, bg=c["panel"], fg=c["fg"], insertbackground=c["fg"],
                              relief="flat")
        self.entry.insert(0, str(ui.config.get("gemini_key", "")))
        self.entry.pack(fill="x", pady=8, ipady=3)
        self.status = tk.Label(self.win, text="", bg=c["bg"], fg=c["muted"], font=small, anchor="w",
                               justify="left", wraplength=460)
        self.status.pack(fill="x")
        text("На бесплатном тарифе Google может использовать тексты запросов для улучшения своих моделей.",
             c["muted"], top=4)
        bottom = tk.Frame(self.win, bg=c["bg"])
        bottom.pack(fill="x", pady=(8, 0))
        tk.Button(bottom, text="Отмена", command=self.win.destroy, relief="flat", bg="#2a2d3d", fg=c["fg"],
                  font=font, padx=10).pack(side="right")
        self.save_button = tk.Button(bottom, text="Проверить и включить", command=self.save, relief="flat",
                                     bg="#7c5cff", fg=c["fg"], font=font, padx=10)
        self.save_button.pack(side="right", padx=6)
        if str(ui.config.get("gemini_key", "")).strip() and ui.config.get("use_gemini", True):
            tk.Button(bottom, text="Выключить Gemini", command=self.turn_off, relief="flat", bg="#4a2633",
                      fg=c["fg"], font=font, padx=10).pack(side="left")
        self.win.update_idletasks()
        show_near_cursor(self.win)
        force_foreground(frame_hwnd(self.win))
        self.entry.focus_force()

    def turn_off(self) -> None:
        self.win.destroy()
        self.ui.set_gemini(False)

    def save(self) -> None:
        key = self.entry.get().strip()
        if not key:
            self.status.configure(text="Вставь ключ — без него Gemini не переведёт.", fg=COLORS["error"])
            return
        self.status.configure(text="Проверяю ключ…", fg=COLORS["muted"])
        self.save_button.configure(state="disabled")

        def work() -> None:
            try:
                self._result = (True, self.ui.engine.gemini.check(key), "")
            except gemini.GeminiError as exc:
                self._result = (False, str(exc), exc.kind)
            except Exception as exc:  # noqa: BLE001 — покажем как есть
                log_error(traceback.format_exc())
                self._result = (False, str(exc), "")

        threading.Thread(target=work, daemon=True).start()
        self.win.after(200, lambda: self._wait(key))

    def _wait(self, key: str) -> None:
        if not self.win.winfo_exists():
            return
        if self._result is None:
            self.win.after(200, lambda: self._wait(key))
            return
        ok, detail, kind = self._result
        self._result = None
        if ok or kind in ("limit", "busy"):  # ключ рабочий (лимит на сейчас кончился — вернётся сам)
            self.ui.config["gemini_key"] = key
            log_activity(f"Gemini включён: {detail if ok else kind}")
            self.win.destroy()
            self.ui.set_gemini(True, detail if ok else "")
            return
        self.save_button.configure(state="normal")
        messages = {
            "key": "Ключ не подошёл — скопируй его в AI Studio заново, целиком.",
            "region": "Gemini недоступен из твоей страны (например, из России) — оставь «Умный выбор».",
            "network": "Нет связи с Google — проверь интернет и попробуй ещё раз.",
        }
        self.status.configure(text=messages.get(kind) or f"Не получилось: {detail}", fg=COLORS["error"])


# ---------------------------------------------------------------------------
# Окно «Сообщить о проблеме» — отчёт уходит на сервер (служба ft-feedback)
# ---------------------------------------------------------------------------

FEEDBACK_KEY = "ft-feedback-v1"
# Что прикладывать, если стоит галочка, и сколько байт с конца файла брать.
FEEDBACK_FILES = [("activity.log", 200_000), ("translator.log", 200_000), ("last_ocr.txt", 50_000),
                  ("config.json", 50_000), ("last_capture.png", 1_500_000)]
# Свои файлы и скриншоты к отчёту (кнопка «Прикрепить файл…» и Ctrl+V). Те же пределы проверяет сервер.
FEEDBACK_MAX_FILES = 5
FEEDBACK_MAX_FILE = 5 * 1024 * 1024
FEEDBACK_MAX_TOTAL = 10 * 1024 * 1024
FEEDBACK_FILE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".mp4", ".webm",
                       ".txt", ".log", ".json", ".csv")


def _read_tail(path: str, limit: int) -> bytes:
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - limit))
        return fh.read()


_KEY_FIELDS_RE = re.compile(rb'("(?:deepl|gemini)_key"\s*:\s*")[^"]*(")')


def redact_keys(data: bytes) -> bytes:
    return _KEY_FIELDS_RE.sub(lambda m: m.group(1) + (b"***" if m.end(1) != m.start(2) else b"") + m.group(2), data)


def build_feedback(config: dict, text: str, contact: str, attach: bool,
                   files: list[tuple[str, bytes]] | tuple = ()) -> dict:
    system = {
        "windows": platform.platform(),
        "exe": FROZEN,
        "mode": config.get("mode"),
        "in_onedrive": "onedrive" in APP_DIR.lower(),
        "chat_region": config.get("chat_region"),
        "hotkeys": [config.get("hotkey"), config.get("setup_hotkey")],
        "auto_update": config.get("auto_update"),
        "translators": config.get("translators"),
        "deepl_key_set": bool(str(config.get("deepl_key", "")).strip()),
        "gemini_key_set": bool(str(config.get("gemini_key", "")).strip()),
        "use_gemini": config.get("use_gemini"),
        "skip_yells": config.get("skip_yells"),
        "explain_slang": config.get("explain_slang"),
    }
    attachments = {}
    if attach:
        for name, limit in FEEDBACK_FILES:
            path = os.path.join(APP_DIR, name)
            if not os.path.exists(path):
                continue
            if name.endswith(".png") and os.path.getsize(path) > limit:
                continue  # картинку обрезать нельзя
            try:
                data = _read_tail(path, limit)
                if name == "config.json":
                    data = redact_keys(data)  # ключи DeepL и Gemini — личные, в отчёт не уходят
                attachments[name] = base64.b64encode(data).decode("ascii")
            except OSError:
                pass
    return {"app_version": APP_VERSION, "text": text, "contact": contact, "system": system,
            "attachments": attachments,
            "files": [{"name": name, "data": base64.b64encode(data).decode("ascii")} for name, data in files]}


def send_feedback_async(config: dict, events: queue.Queue, payload: dict) -> None:
    def work() -> None:
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            timeout = min(300.0, max(30.0, len(body) / 50_000))  # большие скриншоты на медленном интернете
            status, answer = core.http_post(config.get("feedback_url", DEFAULT_CONFIG["feedback_url"]), body,
                                            {"Content-Type": "application/json; charset=utf-8",
                                             "X-FT-Key": FEEDBACK_KEY}, timeout=timeout)
            data = json.loads(answer.decode("utf-8") or "{}")
            if status == 200 and data.get("ok"):
                events.put(("feedback_result", True, data.get("id", "")))
            else:
                events.put(("feedback_result", False, data.get("error") or f"сервер ответил {status}"))
        except Exception as exc:
            log_error(f"отправка отзыва: {exc!r}")
            events.put(("feedback_result", False, str(exc)))

    threading.Thread(target=work, daemon=True).start()


class FeedbackDialog:
    def __init__(self, ui: "BaseUI"):
        self.ui = ui
        c = COLORS
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()  # покажем рядом с курсором, когда всё построено
        self.win.title("Сообщить о проблеме")
        self.win.configure(bg=c["bg"], padx=14, pady=12)
        self.win.attributes("-topmost", True)
        self.win.resizable(False, False)
        font, small = ("Segoe UI", 10), ("Segoe UI", 9)
        tk.Label(self.win, text="Что случилось? Опиши, что делал и что пошло не так:", bg=c["bg"], fg=c["fg"],
                 font=font, anchor="w").pack(fill="x")
        self.text = tk.Text(self.win, width=58, height=8, wrap="word", font=font, bg=c["panel"], fg=c["fg"],
                            insertbackground=c["fg"], relief="flat", padx=6, pady=4)
        self.text.pack(fill="x", pady=(4, 6))
        self.files: list[dict] = []  # свои вложения: {"name", "data", "thumb"}
        self.image_count = 0
        self.tools = tk.Frame(self.win, bg=c["bg"])
        self.tools.pack(fill="x", pady=(0, 8))
        tk.Label(self.tools, text="Скриншот можно вставить прямо сюда — Ctrl+V", bg=c["bg"], fg=c["muted"],
                 font=small).pack(side="left")
        tk.Button(self.tools, text="Прикрепить файл…", command=self.pick_files, relief="flat", bg="#2a2d3d",
                  fg=c["fg"], activebackground="#363a50", activeforeground=c["fg"], font=small, padx=10,
                  cursor="hand2").pack(side="right")
        self.files_box = tk.Frame(self.win, bg=c["bg"])  # показывается, когда есть вложения
        row = tk.Frame(self.win, bg=c["bg"])
        row.pack(fill="x")
        tk.Label(row, text="Как с тобой связаться (необязательно):", bg=c["bg"], fg=c["muted"],
                 font=small).pack(side="left")
        self.contact = tk.Entry(row, font=font, bg=c["panel"], fg=c["fg"], insertbackground=c["fg"],
                                relief="flat")
        self.contact.pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=2)
        self.attach = tk.BooleanVar(value=True)
        tk.Checkbutton(self.win, variable=self.attach, bg=c["bg"], fg=c["fg"], selectcolor=c["panel"],
                       activebackground=c["bg"], activeforeground=c["fg"], font=small, justify="left",
                       anchor="w", wraplength=440,
                       text="Приложить журналы и последний снимок чата — так проще найти причину. "
                            "В них могут быть сообщения из чата игры.").pack(fill="x", pady=(8, 4))
        self.status = tk.Label(self.win, text=f"Версия {APP_VERSION}. Отчёт уйдёт разработчику.", bg=c["bg"],
                               fg=c["muted"], font=small, anchor="w", wraplength=440, justify="left")
        self.status.pack(fill="x", pady=(2, 8))
        bottom = tk.Frame(self.win, bg=c["bg"])
        bottom.pack(fill="x")
        tk.Button(bottom, text="Отмена", command=self.win.destroy, relief="flat", bg="#2a2d3d", fg=c["fg"],
                  font=font, padx=10).pack(side="right")
        self.send_button = tk.Button(bottom, text="Отправить", command=self.send, relief="flat", bg="#7c5cff",
                                     fg=c["fg"], font=font, padx=10)
        self.send_button.pack(side="right", padx=6)
        for widget in (self.win, self.text, self.contact):
            widget.bind("<Control-KeyPress>", self._on_ctrl_key)
        self.win.update_idletasks()
        show_near_cursor(self.win)
        force_foreground(frame_hwnd(self.win))
        self.text.focus_force()

    # --- вложения ------------------------------------------------------------

    def _say(self, text: str, error: bool = False) -> None:
        self.status.configure(text=text, fg=COLORS["error"] if error else COLORS["muted"])

    def _on_ctrl_key(self, event):
        """Ctrl+V/C/X/A по коду клавиши — работают и в русской раскладке (у Tk там другие символы клавиш)."""
        widget = event.widget
        if event.keycode == 86:
            return self.on_paste(widget)
        if not isinstance(widget, (tk.Text, tk.Entry)):
            return None
        if event.keycode in (67, 88):
            widget.event_generate("<<Copy>>" if event.keycode == 67 else "<<Cut>>")
            return "break"
        if event.keycode == 65:
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
            else:
                widget.select_range(0, "end")
            return "break"
        return None

    def on_paste(self, widget=None) -> str:
        try:
            kind, value = clipimage.read_clipboard(FEEDBACK_MAX_FILE)
        except Exception as exc:
            log_error(f"вставка из буфера обмена: {exc!r}")
            self._say(f"Не получилось взять картинку из буфера: {exc}", error=True)
            return "break"
        if kind == "image":
            self.image_count += 1
            self.add_file(f"скриншот-{self.image_count}.png", value)
        elif kind == "files":
            for path in value:
                self.add_path(path)
        elif isinstance(widget, (tk.Text, tk.Entry)):
            widget.event_generate("<<Paste>>")  # обычный текст
        return "break"

    def pick_files(self) -> None:
        from tkinter import filedialog
        types = " ".join("*" + ext for ext in FEEDBACK_FILE_TYPES)
        paths = filedialog.askopenfilenames(parent=self.win, title="Прикрепить файлы к отчёту",
                                            filetypes=[("Скриншоты, видео и текст", types), ("Все файлы", "*.*")])
        for path in paths or ():
            self.add_path(path)
        self.text.focus_set()

    def add_path(self, path: str) -> None:
        name = os.path.basename(path)
        if os.path.isdir(path):
            self._say(f"«{name}» — это папка. Прикрепи файлы из неё.", error=True)
            return
        if not name.lower().endswith(FEEDBACK_FILE_TYPES):
            self._say(f"«{name}»: можно прикреплять скриншоты, видео и текстовые файлы "
                      f"({', '.join(ext[1:] for ext in FEEDBACK_FILE_TYPES)}).", error=True)
            return
        try:
            if os.path.getsize(path) > FEEDBACK_MAX_FILE:
                self._say(f"«{name}» больше {FEEDBACK_MAX_FILE // 1048576} МБ — такой файл не отправить.", error=True)
                return
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            self._say(f"Не открылся «{name}»: {exc.strerror or exc}", error=True)
            return
        self.add_file(name, data)

    def add_file(self, name: str, data: bytes) -> None:
        if len(self.files) >= FEEDBACK_MAX_FILES:
            self._say(f"Можно приложить не больше {FEEDBACK_MAX_FILES} файлов.", error=True)
            return
        if len(data) > FEEDBACK_MAX_FILE:
            self._say(f"«{name}» больше {FEEDBACK_MAX_FILE // 1048576} МБ — такой файл не отправить.", error=True)
            return
        if sum(len(f["data"]) for f in self.files) + len(data) > FEEDBACK_MAX_TOTAL:
            self._say(f"Вместе вложения больше {FEEDBACK_MAX_TOTAL // 1048576} МБ — убери что-нибудь.", error=True)
            return
        stem, dot, ext = name.rpartition(".")
        taken = {f["name"] for f in self.files}
        number = 2
        while name in taken:
            name = f"{stem or ext} ({number}){dot}{ext if stem else ''}"
            number += 1
        self.files.append({"name": name, "data": data, "thumb": self._thumbnail(name, data)})
        self._render_files()
        self._say(f"Прикреплено: {name}")

    def _thumbnail(self, name: str, data: bytes):
        if not name.lower().endswith((".png", ".gif")):
            return None  # JPEG и прочее Tk показать не умеет — будет просто строка с именем
        try:
            full = tk.PhotoImage(master=self.win, data=base64.b64encode(data).decode("ascii"))
            factor = max(1, -(-full.height() // 34), -(-full.width() // 90))
            return full.subsample(factor) if factor > 1 else full
        except tk.TclError:
            return None

    def remove_file(self, index: int) -> None:
        if 0 <= index < len(self.files):
            removed = self.files.pop(index)
            self._render_files()
            self._say(f"Убрано: {removed['name']}")

    def _render_files(self) -> None:
        c = COLORS
        for child in self.files_box.winfo_children():
            child.destroy()
        if not self.files:
            self.files_box.pack_forget()
            return
        for index, item in enumerate(self.files):
            chip = tk.Frame(self.files_box, bg=c["panel"], padx=6, pady=4)
            chip.pack(fill="x", pady=(0, 4))
            if item["thumb"] is not None:
                tk.Label(chip, image=item["thumb"], bg=c["panel"]).pack(side="left", padx=(0, 8))
            size = len(item["data"])
            size_text = f"{size / 1048576:.1f} МБ".replace(".", ",") if size >= 1048576 else f"{max(1, size // 1024)} КБ"
            tk.Label(chip, text=f"{item['name']}  ·  {size_text}", bg=c["panel"], fg=c["fg"],
                     font=("Segoe UI", 9), anchor="w").pack(side="left", fill="x", expand=True)
            tk.Button(chip, text="✕", command=lambda i=index: self.remove_file(i), relief="flat", bg=c["panel"],
                      fg=c["muted"], activebackground="#3a2030", activeforeground="#ff8a8a",
                      font=("Segoe UI", 9), padx=6, bd=0, cursor="hand2").pack(side="right")
        self.files_box.pack(fill="x", after=self.tools, pady=(0, 6))
        keep_on_screen(self.win)

    def send(self) -> None:
        text = self.text.get("1.0", "end").strip()
        if len(text) < 3:
            self.status.configure(text="Напиши хотя бы пару слов о проблеме.", fg=COLORS["error"])
            return
        self.send_button.configure(state="disabled")
        self.status.configure(text="Отправляю…", fg=COLORS["lang"])
        payload = build_feedback(self.ui.config, text, self.contact.get().strip(), self.attach.get(),
                                 files=[(item["name"], item["data"]) for item in self.files])
        if self.files:
            total = sum(len(item["data"]) for item in self.files)
            self.status.configure(text=f"Отправляю… вложения {total / 1048576:.1f} МБ".replace(".", ","),
                                  fg=COLORS["lang"])
        send_feedback_async(self.ui.config, self.ui.events, payload)

    def on_result(self, ok: bool, detail: str) -> None:
        if ok:
            self.status.configure(text=f"Отправлено, спасибо! Номер отчёта: {detail}", fg=COLORS["status_ok"])
            self.win.after(2500, self.win.destroy)
        else:
            self.status.configure(text=f"Не отправилось: {detail}", fg=COLORS["error"])
            self.send_button.configure(state="normal")


# ---------------------------------------------------------------------------
# Общая часть обоих окон
# ---------------------------------------------------------------------------


class BaseUI:
    def __init__(self, root: tk.Tk, config: dict, engine: Engine, events: queue.Queue):
        self.root = root
        self.config = config
        self.engine = engine
        self.events = events
        self.prev_hwnd: int | None = None
        # Язык, выбранный клавишей Tab; держится, пока не придёт новое сообщение.
        self.reply_override: str | None = None
        self.input_history: list[str] = []   # что ты отправлял — листается стрелками ↑/↓
        self.history_pos: int | None = None
        self._history_draft = ""
        self.last_channel_by_lang: dict[str, str] = {}  # язык → «/p », «/r »… последнего сообщения
        self.last_entry_by_lang: dict[str, int] = {}    # язык → id последнего сообщения (на что отвечаешь)
        self.translation_on = True  # выключается в меню у часов или клавишей (до перезапуска программы)
        self.tray_menu: traymenu.TrayMenu | None = None
        self.visible_ids: list[int] = []      # сообщения, видимые сейчас в чате (в его порядке)
        self._tab_switch_ids: set[int] = set()
        self.pending_channel = ""
        self.reply_key = hotkey_label(config["hotkey"])
        self.setup_key = hotkey_label(config["setup_hotkey"])
        self.hotkeys: HotkeyThread | None = None  # задаётся в main()
        self.tray: TrayIcon | None = None
        self.hotkey_dialog: HotkeyDialog | None = None
        self.feedback_dialog: FeedbackDialog | None = None
        self.updater = Updater(config, events)
        self.region_picker = RegionPicker(root, config, on_done=self.toggle_setup)
        root.report_callback_exception = lambda *exc: log_error("".join(traceback.format_exception(*exc)))
        root.after(100, self._process_events)
        root.after(500, self._track_window)

    # --- горячие клавиши -----------------------------------------------------

    def hotkey_list(self) -> list[tuple[str, str]]:
        keys = [("reply", self.config["hotkey"]), ("setup", self.config["setup_hotkey"]),
                ("toggle", self.config["toggle_hotkey"]), ("history", self.config.get("history_hotkey", ""))]
        return [(kind, spec) for kind, spec in keys if str(spec or "").strip()]

    def suspend_hotkeys(self) -> None:
        if self.hotkeys:
            self.hotkeys.set_hotkeys([])
            self._hotkeys_on = False

    def start_hotkey_gate(self) -> None:
        """Горячие клавиши — только пока активно окно WoW или окно программы. Иначе они
        отпускаются, и те же сочетания работают в браузере, Discord и т. д."""
        self._hotkeys_on = True
        if self.hotkeys:
            self.hotkeys.allowed = lambda: (not self.config.get("hotkeys_only_in_game", True)
                                            or game_is_active())
        self._hotkey_gate()

    def _hotkey_gate(self) -> None:
        try:
            dialog_open = (bool(self.hotkey_dialog and self.hotkey_dialog.win.winfo_exists())
                           or getattr(self, "hotkey_capturing", False))  # ждём сочетание в меню у часов
            if self.hotkeys and not dialog_open:
                wanted = not self.config.get("hotkeys_only_in_game", True) or game_is_active()
                if wanted != self._hotkeys_on:
                    self._hotkeys_on = wanted
                    self.hotkeys.set_hotkeys(self.hotkey_list() if wanted else [])
        except Exception:
            log_error(traceback.format_exc())
        self.root.after(300, self._hotkey_gate)

    def apply_hotkeys(self, announce: bool) -> None:
        self.hotkey_dialog = None
        self.reply_key = hotkey_label(self.config["hotkey"])
        self.setup_key = hotkey_label(self.config["setup_hotkey"])
        if self.hotkeys:
            self.hotkeys.set_hotkeys(self.hotkey_list())
            self._hotkeys_on = True  # если игра не активна — через миг отпустим (см. _hotkey_gate)
        self._hotkey_problems = set()
        if self.tray:
            self.tray.setup_key = self.setup_key
        self.on_hotkeys_changed()
        if announce:
            history = str(self.config.get("history_hotkey", "") or "")
            self.show_notice(f"Горячие клавиши: ответ — {self.reply_key}, настройка — {self.setup_key}, "
                             f"выкл/вкл перевод — {hotkey_label(self.config['toggle_hotkey'])}"
                             + (f", прошлые переводы — {hotkey_label(history)}" if history else ""))

    def open_feedback_dialog(self) -> None:
        if self.feedback_dialog and self.feedback_dialog.win.winfo_exists():
            self.feedback_dialog.win.lift()
            return
        self.feedback_dialog = FeedbackDialog(self)

    def open_hotkey_dialog(self) -> None:
        if self.hotkey_dialog and self.hotkey_dialog.win.winfo_exists():
            self.hotkey_dialog.win.lift()
            return
        self.hotkey_dialog = HotkeyDialog(self)

    def on_hotkeys_changed(self) -> None: ...

    # --- история отправленного: ↑/↓ (или Alt+↑/↓) в поле ввода ----------------

    def remember_input(self, text: str) -> None:
        if not self.input_history or self.input_history[-1] != text:
            self.input_history.append(text)
            del self.input_history[:-30]
        self.history_pos = None

    def bind_history_keys(self, entry: tk.Entry) -> None:
        for key, step in (("<Up>", -1), ("<Down>", 1), ("<Alt-Up>", -1), ("<Alt-Down>", 1)):
            entry.bind(key, lambda _e, s=step: self.history_step(entry, s) or "break")

    def history_step(self, entry: tk.Entry, step: int) -> None:
        """↑ — более раннее сообщение, ↓ — более позднее; после последнего — то, что начал набирать."""
        if not self.input_history or str(entry.cget("state")) == "disabled":
            return
        if self.history_pos is None:
            if step > 0:
                return
            self._history_draft = entry.get()
            self.history_pos = len(self.input_history)
        self.history_pos = max(0, min(len(self.input_history), self.history_pos + step))
        if self.history_pos == len(self.input_history):
            text, self.history_pos = self._history_draft, None
        else:
            text = self.input_history[self.history_pos]
        entry.delete(0, "end")
        entry.insert(0, text)
        entry.icursor("end")

    # --- обновления ------------------------------------------------------------

    def check_updates_inline(self, listener) -> None:
        """Проверка из меню у часов: итог рисует само меню (галочка / кнопка), без окон-сообщений."""
        self.update_listener = listener
        self.updater.check_async(manual=True)

    def install_update_inline(self, listener) -> None:
        data = self.updater.available
        if not data:
            self.check_updates_inline(listener)
            return
        if not FROZEN:
            listener("error", "обновление кнопкой — только в установленной программе")
            return
        self.update_listener = listener
        self.show_notice("Скачиваю обновление…")
        self.updater.install_async(data)

    def _tell_update_listener(self, *result) -> bool:
        listener, self.update_listener = getattr(self, "update_listener", None), None
        if listener is None:
            return False
        try:
            listener(*result)
        except Exception:
            log_error(traceback.format_exc())
        return True

    def handle_update_event(self, args: tuple) -> None:
        kind = args[0]
        if kind == "available":
            data, manual = args[1], args[2]
            if self.tray:
                self.tray.update_label = ("Перейти на умные обновления" if data.get("_migrate")
                                          else f"Обновить до версии {data['version']}")
            if manual and self._tell_update_listener("available", str(data["version"]), update_size_text(data)):
                pass
            elif manual:
                self.confirm_update()
            elif FROZEN and self.config.get("auto_update", True):
                if data.get("_migrate"):
                    self.show_notice(f"Перехожу на умные обновления — скачиваю {update_size_text(data)}…")
                else:
                    self.show_notice(f"Вышла версия {data['version']} — скачиваю {update_size_text(data)}…")
                self.updater.install_async(data, auto=True)
            else:
                self.show_notice(f"Доступна версия {data['version']} — значок FT у часов → «Обновить»")
        elif kind == "latest" and args[1]:
            if not self._tell_update_listener("latest"):
                message_box(f"У тебя последняя версия ({APP_VERSION}).")
        elif kind == "no_url" and args[1]:
            if not self._tell_update_listener("error", "адрес обновлений не настроен"):
                message_box("Адрес обновлений не настроен (update_url в config.json).", MB_ICONERROR)
        elif kind == "error" and args[2]:
            if not self._tell_update_listener("error", str(args[1])):
                message_box(args[1], MB_ICONERROR)
        elif kind in ("ready", "ready_modules"):
            # ready — скачан целый exe (путь к нему), ready_modules — скачанные файлы лежат в .update
            payload, auto = args[1], args[2]
            if kind == "ready":
                apply = lambda: swap_and_restart(payload)  # noqa: E731
            else:
                apply = lambda: swap_modules_and_restart(payload)  # noqa: E731
            if auto and game_is_active():
                # Не перезапускаемся посреди боя: поставим, когда свернёшь игру.
                self.show_notice("Обновление скачано — установится, когда свернёшь WoW")
                self.root.after(5000, lambda: self._apply_update_when_idle(apply))
            else:
                self._apply_update(apply)

    def _apply_update_when_idle(self, apply) -> None:
        if game_is_active():
            self.root.after(5000, lambda: self._apply_update_when_idle(apply))
        else:
            self._apply_update(apply)

    def _apply_update(self, apply) -> None:
        try:
            save_config(self.config)
            apply()
        except Exception as exc:
            log_error(traceback.format_exc())
            message_box(f"Не получилось заменить программу новой версией: {exc}", MB_ICONERROR)
            return
        release_instance_lock()
        self.close()

    def open_tray_menu(self, x: int, y: int) -> None:
        try:
            if self.tray_menu is None:
                self.tray_menu = traymenu.TrayMenu(self, {
                    "hotkey_label": hotkey_label, "autostart_enabled": autostart_enabled, "own_modes": OWN_MODES,
                    "providers": core.PROVIDERS, "provider_order": core.DEFAULT_PROVIDER_ORDER,
                    "frame_hwnd": frame_hwnd, "icon_path": resource_path("icon_64.png"), "version": APP_VERSION,
                    "last_update_check": lambda: self.updater.last_checked,
                    "menu_state": lambda on: setattr(self.engine, "menu_open", on),
                    "log": log_activity,
                    "check_updates_inline": self.check_updates_inline,
                    "install_update_inline": self.install_update_inline,
                    "update_available": lambda: (self.updater.available or {}).get("version"),
                    "force_foreground": force_foreground, "foreground": lambda: user32.GetForegroundWindow(),
                    "hotkey_fields": HOTKEY_FIELDS, "default_hotkeys": DEFAULT_HOTKEYS,
                    "spec_from_key_event": spec_from_key_event, "save_config": save_config, "open_url": open_url,
                    "check_gemini": lambda key: check_gemini_key(self.engine, key),
                    "gemini_problems": GEMINI_KEY_PROBLEMS, "gemini_key_url": gemini.KEY_URL,
                    "deepl_signup_url": DEEPL_SIGNUP_URL, "deepl_keys_url": DEEPL_KEYS_URL})
            self.tray_menu.toggle(x, y)
        except Exception:
            log_error(traceback.format_exc())
            if self.tray and self.tray.hwnd:
                self.tray.custom_menu = False  # своё меню сломалось — дальше стандартное
                user32.PostMessageW(self.tray.hwnd, WM_APP_NATIVE_MENU, 0, 0)

    def toggle_translation(self) -> None:
        self.set_translation(not self.translation_on)

    def set_translation(self, on: bool) -> None:
        self.translation_on = on
        self.engine.set_translation(on)
        if self.tray:
            self.tray.translation_on = on
        self.on_translation_changed()
        key = hotkey_label(self.config["toggle_hotkey"])
        if on:
            self.show_notice("Перевод включён")
        else:
            log_activity(f"перевод выключен ({key} — включить)")  # окно переводов спрятано, значок «○ FT»

    def on_translation_changed(self) -> None: ...

    def toggle_gemini(self) -> None:
        if not str(self.config.get("gemini_key", "")).strip():
            GeminiKeyDialog(self)  # сначала ключ — без него Gemini не работает
            return
        self.set_gemini(not self.config.get("use_gemini", True))

    def set_gemini(self, on: bool, model: str = "") -> None:
        self.config["use_gemini"] = on
        save_config(self.config)
        self.engine._gemini_reported.clear()
        if self.tray:
            self.tray.gemini_on = on
            self.tray.gemini_key_set = bool(str(self.config.get("gemini_key", "")).strip())
        if on:
            self.show_notice("Переводит Gemini — с учётом игры и чата" + (f" ({model})" if model else "")
                             + "; если не сможет — Яндекс и Google")
        else:
            self.show_notice("Gemini выключен — переводят обычные переводчики")

    def choose_provider(self, name: str) -> None:
        """«smart» — умный выбор по приоритету; имя переводчика — строго только он."""
        if name == "smart":
            self._set_translator(None)
        elif name == "deepl":
            DeepLKeyDialog(self)  # сначала ключ — без него DeepL не работает
        else:
            self._set_translator(name)

    def _set_translator(self, strict_name: str | None) -> None:
        """None — умный выбор (Яндекс → Google → MyMemory → DeepL); имя — только этот переводчик."""
        if strict_name is None:
            self.config["translator_mode"] = "smart"
            self.config["translators"] = list(core.DEFAULT_PROVIDER_ORDER)
            text = "Переводчик: умный выбор — Яндекс (испанский — Google), при сбое — следующий"
        else:
            self.config["translator_mode"] = "strict"
            self.config["translators"] = [strict_name] + [n for n in core.DEFAULT_PROVIDER_ORDER if n != strict_name]
            self.engine.chain.rest_until.pop(strict_name, None)
            self.engine.chain.failures.pop(strict_name, None)
            text = f"Переводчик: только {core.PROVIDERS[strict_name][0]} (без замены другими)"
        save_config(self.config)
        if self.tray:
            self.tray.translator_mode = self.config["translator_mode"]
            self.tray.primary_provider = self.config["translators"][0]
            self.tray.deepl_key = str(self.config.get("deepl_key", ""))
        self.show_notice(text)

    def toggle_autostart(self) -> None:
        try:
            enable = not autostart_enabled()
            set_autostart(enable)
        except OSError as exc:
            log_error(traceback.format_exc())
            message_box(f"Не получилось изменить автозапуск: {exc}", MB_ICONERROR)
            return
        self.show_notice("Программа будет запускаться вместе с Windows" if enable
                         else "Автозапуск вместе с Windows выключен")

    def set_channel_prefix(self, enabled: bool) -> None:
        """Вкл: в буфер «/p перевод» — вставил, и ответ ушёл в канал сообщения.
        Выкл: в буфер только перевод — вставляй в любой канал сам."""
        self.config["reply_channel_prefix"] = bool(enabled)
        save_config(self.config)
        if self.tray:
            self.tray.channel_prefix = bool(enabled)
        self.on_channel_prefix_changed()
        self.show_notice("Ответ уйдёт в канал сообщения (/p, /r… в начале)" if enabled
                         else "Копируется только перевод — вставляй в любой канал")

    def on_channel_prefix_changed(self) -> None: ...

    def set_own_messages(self, mode: str) -> None:
        self.config["own_messages"] = mode
        save_config(self.config)
        if self.tray:
            self.tray.own_messages = mode
        self.show_notice(f"Свои сообщения: {dict(OWN_MODES).get(mode, mode).lower()}")

    def toggle_auto_update(self) -> None:
        self.config["auto_update"] = not self.config.get("auto_update", True)
        save_config(self.config)
        if self.tray:
            self.tray.auto_update = self.config["auto_update"]
        self.show_notice("Автообновление " + ("включено" if self.config["auto_update"] else "выключено"))

    def schedule_update_checks(self) -> None:
        """Полная проверка при запуске (через 8 с), потом раз в ~10 минут — лёгкая (version.json).
        Интервал слегка случайный, чтобы программы у всех не стучались на сервер одновременно."""
        if not (FROZEN and self.config.get("check_updates_on_start", True)):
            return

        def first() -> None:
            if not self.updater.busy:
                self.updater.check_async(manual=False)
            self.root.after(next_delay(), poll)

        def poll() -> None:
            self.updater.poll_async()
            self.root.after(next_delay(), poll)

        def next_delay() -> int:
            return int((UPDATE_POLL_SECONDS + random.uniform(-60, 60)) * 1000)

        self.root.after(8000, first)

    def confirm_update(self) -> None:
        data = self.updater.available
        if not data:
            self.updater.check_async(manual=True)
            return
        if not FROZEN:
            message_box(f"Доступна версия {data['version']}.\n\nОбновление по кнопке работает только "
                        "в exe-версии; эту копию обнови из исходников.")
            return
        notes = str(data.get("notes", "")).strip()
        if data.get("_migrate"):
            text = ("Программа переходит на умные обновления: дальше будут скачиваться только "
                    f"изменившиеся части, а не вся программа. Сейчас один раз скачается {update_size_text(data)}.")
        else:
            text = f"Доступна версия {data['version']} (у тебя {APP_VERSION})."
            if "files" in data:
                text += f" Скачать нужно {update_size_text(data)}."
            if notes:
                text += f"\n\nЧто нового:\n{notes}"
        text += "\n\nОбновить сейчас? Программа сама перезапустится."
        if message_box(text, MB_YESNO | MB_ICONQUESTION) == IDYES:
            self.show_notice("Скачиваю обновление…")
            self.updater.install_async(data)

    def apply_capture_visibility(self) -> None:
        if not self.config["show_in_screenshots"]:
            exclude_from_capture(self.hwnd())

    def _window_rect(self) -> tuple[int, int, int, int]:
        r = self.root
        return (r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height())

    def _reply_row_rect(self) -> tuple[int, int, int, int] | None:
        return None

    def own_hwnds(self) -> set[int]:
        return {self.hwnd()}

    def _track_window(self) -> None:
        try:
            self.engine.own_window_rect = self._window_rect()
            self.engine.reply_row_rect = self._reply_row_rect()
        except tk.TclError:
            pass
        self.root.after(500, self._track_window)

    def show_notice(self, text: str) -> None: ...

    # что показывать — решают наследники
    def show_incoming(self, line: core.ChatLine, result: core.Translation) -> None: ...
    def show_incoming_error(self, line: core.ChatLine, result: core.Translation) -> None: ...
    def show_sent_seen(self) -> None: ...
    def show_reader_status(self, ok: bool, error: str | None) -> None: ...
    def show_hotkey_problem(self, kind: str, problem: str) -> None: ...
    def show_reply_pending(self, text: str, target: str) -> None: ...
    def show_reply(self, translated: str, target: str) -> None: ...
    def show_reply_error(self, error: str) -> None: ...
    def open_input(self) -> None: ...

    def toggle_input(self) -> None:
        """Клавиша ответа: открыть поле ввода, а если оно уже открыто — закрыть и вернуться в игру."""
        self.open_input()
    def toggle_setup(self) -> None: ...
    def toggle_history(self) -> None: ...

    def return_focus_after_setup(self) -> None:
        """Настройка закрыта — фокус обратно в игру (как после ответа), а не на окно программы."""
        target = getattr(self, "setup_prev_hwnd", None)
        self.setup_prev_hwnd = None
        if not self.config["return_focus_to_game"]:
            return
        if not target or not user32.IsWindow(target):
            target = find_game_window()
        if target:
            force_foreground(target)
    def dump_text(self) -> str: return ""

    def hwnd(self) -> int:
        return int(self.root.wm_frame(), 16)

    def reply_options(self) -> list[tuple[str, str | None]]:
        """Варианты языка ответа, первый — по умолчанию: [(язык, кто на нём писал), …]."""
        options = self.engine.tracker.recent()
        fixed = self.config.get("reply_language", "auto")
        if fixed in REPLY_LANGS:  # язык закреплён в настройке — он первый
            options = [(fixed, None)] + [o for o in options if o[0] != fixed]
        if all(code != "en" for code, _ in options):
            options.append(("en", None))
        return options[:5]

    def reply_language(self) -> str:
        options = self.reply_options()
        if self.reply_override and (self.reply_override in PICK_LANGS
                                    or any(code == self.reply_override for code, _ in options)):
            return self.reply_override
        return options[0][0]

    @staticmethod
    def _option_label(option: tuple[str, str | None]) -> str:
        code, who = option
        return f"{core.lang_name(code)} ({who})" if who else core.lang_name(code)

    def reply_language_label(self) -> str:
        current = self.reply_language()
        option = next((o for o in self.reply_options() if o[0] == current), (current, None))
        return self._option_label(option) if current not in LANG_TITLES else LANG_TITLES[current]

    def next_reply_label(self) -> str | None:
        """Подпись языка, на который переключит Tab (None, если вариант один)."""
        options = self.reply_options()
        if len(options) < 2:
            return None
        codes = [code for code, _ in options]
        current = self.reply_language()
        index = (codes.index(current) + 1) % len(codes) if current in codes else 0
        return self._option_label(options[index])

    def cycle_reply_language(self) -> None:
        options = self.reply_options()
        codes = [code for code, _ in options]
        current = self.reply_language()
        self.reply_override = codes[(codes.index(current) + 1) % len(codes)] if current in codes else codes[0]
        self.on_reply_language_changed()

    def on_reply_language_changed(self) -> None: ...

    def is_typing(self) -> bool:
        return False

    def reply_channel(self) -> str:
        """Куда уйдёт ответ: канал последнего сообщения на выбранном языке («/p », «/r »… или текущий)."""
        if not self.config.get("reply_channel_prefix", True):
            return ""
        return self.last_channel_by_lang.get(self.reply_language(), "")

    def reply_channel_label(self) -> str:
        names = {"/r ": "ответ на шёпот", "/p ": "группа", "/i ": "подземелье", "/ra ": "рейд",
                 "/g ": "гильдия", "/o ": "офицеры", "/s ": "сказать", "/y ": "крикнуть"}
        command = self.reply_channel()
        if not command:
            return "текущий канал чата"
        return names.get(command, command.strip())

    def send_reply(self, text: str) -> None:
        target = self.reply_language()
        self.pending_channel = self.reply_channel()
        self.show_reply_pending(text, target)
        self.engine.translate_reply_async(text, target, self.last_entry_by_lang.get(target),
                                          self.reply_channel_label())


    def return_focus(self) -> None:
        """Вернуть фокус туда, откуда пришли по горячей клавише; если неизвестно — в окно WoW."""
        if self.config["return_focus_to_game"]:
            target = self.prev_hwnd if self.prev_hwnd and user32.IsWindow(self.prev_hwnd) else find_game_window()
            if target:
                force_foreground(target)
        self.prev_hwnd = None

    def begin_region_setup(self) -> None:
        self.engine.pause()
        self.region_picker.show()

    def end_region_setup(self) -> None:
        self.region_picker.hide()
        save_config(self.config)
        self.engine.own_window_rect = self._window_rect()
        self.engine.resume()
        region = parse_geometry(self.config.get("chat_region", ""))
        if self.config["show_in_screenshots"] and intersect(region, self.engine.own_window_rect):
            self.show_notice("Окно переводов заходит на область чата — эта часть чата не будет читаться. "
                             f"Передвинь окно переводов выше ({self.setup_key}).")

    def close(self) -> None:
        self.region_picker.hide()
        save_config(self.config)
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.stop()  # иначе значок у часов висит, пока не наведёшь мышь
        self.root.destroy()

    def _process_events(self) -> None:
        try:
            while True:
                self._handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            log_error(traceback.format_exc())
        self.root.after(100, self._process_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "reader_status":
            self.show_reader_status(event[1], event[2])
        elif kind == "visible":
            self.visible_ids = event[1]
            self.on_visible_changed()
        elif kind == "translated":
            entry = self.engine.book.get(event[1])
            if entry is not None:
                if entry.fresh and not entry.announced:
                    self._announce(entry)
                if entry.id in self._tab_switch_ids:
                    self._target_latest_visible()
                self.on_visible_changed()
        elif kind == "fresh":
            entry = self.engine.book.get(event[1])
            if entry is not None and entry.state == "done" and not entry.announced:
                self._announce(entry)
        elif kind == "tab_switch":
            # Сменил вкладку чата: старые сообщения стали видны, но «новыми» не считаются.
            # Отвечать по умолчанию будем самому свежему иностранному сообщению этой вкладки.
            self._tab_switch_ids = set(event[1])
            self._target_latest_visible()
        elif kind == "reply":
            self._reply_ready(event[1], event[2])
        elif kind == "hotkey":
            if event[1] == "reply":
                previous = event[2]
                if previous and previous not in self.own_hwnds():
                    self.prev_hwnd = previous
                self.toggle_input()  # второе нажатие закрывает поле ввода, как Esc
            elif event[1] == "setup":
                previous = event[2]
                if previous and previous not in self.own_hwnds() and not self.setup_mode:
                    self.setup_prev_hwnd = previous  # куда вернуть фокус после настройки
                self.toggle_setup()
            elif event[1] == "history":
                self.toggle_history()
            elif event[1] == "toggle":
                self.toggle_translation()
        elif kind == "hotkey_status":
            # клавиши регистрируются заново при каждом возвращении в игру — о проблеме говорим один раз
            problems = getattr(self, "_hotkey_problems", set())
            self._hotkey_problems = problems
            if (event[1], event[2]) not in problems:
                problems.add((event[1], event[2]))
                self.show_hotkey_problem(event[1], event[2])
        elif kind == "tray_menu":
            self.open_tray_menu(event[1], event[2])
        elif kind == "tray":
            if event[1] == "setup":
                if self.tray_menu and self.tray_menu.is_open():
                    self.tray_menu.close()
                self.toggle_setup()
            elif event[1] == "toggle_translation":
                self.toggle_translation()
            elif event[1] == "hotkeys":
                self.open_hotkey_dialog()
            elif event[1] == "check_update":
                self.updater.check_async(manual=True)
            elif event[1] == "install_update":
                self.confirm_update()
            elif event[1] == "toggle_auto_update":
                self.toggle_auto_update()
            elif event[1].startswith("provider:"):
                self.choose_provider(event[1].split(":", 1)[1])
            elif event[1] == "gemini_toggle":
                self.toggle_gemini()
            elif event[1] == "gemini_key":
                GeminiKeyDialog(self)
            elif event[1] == "toggle_addons":
                self.config["translate_addon_messages"] = not self.config.get("translate_addon_messages", False)
                save_config(self.config)
                if self.tray:
                    self.tray.translate_addons = self.config["translate_addon_messages"]
                self.show_notice("Сообщения аддонов переводятся" if self.config["translate_addon_messages"]
                                 else "Сообщения аддонов не переводятся")
            elif event[1] == "toggle_slang_notes":
                self.config["explain_slang"] = not self.config.get("explain_slang", True)
                save_config(self.config)
                self.show_notice("Сокращения поясняются в скобках" if self.config["explain_slang"]
                                 else "Игровые сокращения остаются как написаны, без пояснений")
            elif event[1] == "toggle_language":
                self.config["show_language"] = not self.config.get("show_language", False)
                save_config(self.config)
                self.show_notice("У переводов виден язык: (EN), (ES)…" if self.config["show_language"]
                                 else "Язык у переводов не показывается")
            elif event[1] == "toggle_stats":
                self.config["anonymous_stats"] = not self.config.get("anonymous_stats", True)
                save_config(self.config)
                self.show_notice("Анонимная статистика включена — спасибо!" if self.config["anonymous_stats"]
                                 else "Анонимная статистика выключена: программа ничего не отправляет")
            elif event[1] == "toggle_yells":
                self.config["skip_yells"] = not self.config.get("skip_yells", True)
                save_config(self.config)
                if self.tray:
                    self.tray.skip_yells = self.config["skip_yells"]
                self.show_notice("Крики не переводятся" if self.config["skip_yells"] else "Крики снова переводятся")
            elif event[1] == "toggle_profanity":
                self.config["profanity"] = not self.config.get("profanity", True)
                save_config(self.config)
                if self.tray:
                    self.tray.profanity = self.config["profanity"]
                self.show_notice("Мат переводится матом" if self.config["profanity"]
                                 else "Мат переводится мягко (damn, vaya, блин, чёрт)")
            elif event[1].startswith("own:"):
                self.set_own_messages(event[1].split(":", 1)[1])
            elif event[1] == "feedback":
                self.open_feedback_dialog()
            elif event[1] == "toggle_autostart":
                self.toggle_autostart()
            elif event[1] == "toggle_channel_prefix":
                self.set_channel_prefix(not self.config.get("reply_channel_prefix", True))
            elif event[1] == "toggle_reveal_hover":
                self.config["reveal_on_hover"] = not self.config.get("reveal_on_hover", True)
                save_config(self.config)
                if self.tray:
                    self.tray.reveal_on_hover = self.config["reveal_on_hover"]
                self.show_notice("Мышь над чатом показывает прошлые переводы" if self.config["reveal_on_hover"]
                                 else "Прошлые переводы при наведении мыши больше не показываются"
                                 + (f" (остаётся {hotkey_label(self.config['history_hotkey'])})"
                                    if self.config.get("history_hotkey") else ""))
            elif event[1] == "exit":
                self.close()
        elif kind == "gemini_status":
            self.show_notice(event[1])
        elif kind == "feedback_result":
            if self.feedback_dialog and self.feedback_dialog.win.winfo_exists():
                self.feedback_dialog.on_result(event[1], event[2])
        elif kind == "update":
            self.handle_update_event(event[1:])

    # --- сообщения чата -----------------------------------------------------

    def on_visible_changed(self) -> None: ...

    def _remember_reply_target(self, entry: core.ChatEntry) -> None:
        lang = entry.result.source_lang
        if core.is_addon_header(entry.header):
            return  # сообщение аддона («LFG Forever: …») — переводим, но отвечать ему некому
        self.engine.tracker.add(lang, who=sender_name(entry.header))
        if lang:
            self.last_channel_by_lang[lang] = channel_command(entry.header)
            self.last_entry_by_lang[lang] = entry.id

    def _announce(self, entry: core.ChatEntry) -> None:
        """Сообщение пришло при тебе и уже обработано: язык ответа, лента, отметка «ушло в чат»."""
        entry.announced = True
        if entry.skip_reason == "own" or entry.own:
            self.show_sent_seen()
        elif entry.result is not None and entry.result.error:
            self.show_incoming_error(entry.line, entry.result)
        elif entry.shown:
            self._remember_reply_target(entry)
            if not self.is_typing():
                self.reply_override = None  # новое сообщение — по умолчанию отвечаем ему
            self.show_incoming(entry.line, entry.result)
            self.on_reply_language_changed()

    def _target_latest_visible(self) -> None:
        """После смены вкладки: язык ответа — по самому нижнему (свежему) иностранному сообщению."""
        for entry_id in reversed(self.visible_ids):
            entry = self.engine.book.get(entry_id)
            if entry is not None and entry.shown and not entry.own and not entry.result.error:
                self._remember_reply_target(entry)
                if not self.is_typing():
                    self.reply_override = None
                self.on_reply_language_changed()
                return

    def _reply_ready(self, result: core.Translation, target: str) -> None:
        if result.error:
            self.show_reply_error(result.error)
            return
        translated = result.translated.strip()
        leftover = slang.leftover_russian(translated, target)
        if leftover:  # ни один переводчик не знает слова — пусть игрок увидит до отправки
            self.show_notice(f"Не перевелось: {', '.join(leftover[:3])} — проверь перед отправкой")
        # «/p текст», «/r текст»… — при вставке в чат WoW сам отправит ответ в нужный канал.
        prefix = self.pending_channel if self.config.get("reply_channel_prefix", True) else ""
        self.root.clipboard_clear()
        self.root.clipboard_append(prefix + translated)
        self.root.update_idletasks()
        self.engine.remember_sent(translated, result.original, target)
        self.show_reply(prefix + translated, target)
        self.return_focus()


# ---------------------------------------------------------------------------
# Режим overlay: прозрачный текст поверх игры
# ---------------------------------------------------------------------------

KEY_COLOR = "#010203"  # этот цвет Windows делает полностью прозрачным
MIRROR_EMPTY_GRACE = 2.5  # сек: столько держим переводы, если в чате вдруг ничего не видно
ROW_OVER_CHAT = 24  # строка ответа заходит на чат не больше чем на строчку — остальной чат читаем дальше
REVEAL_SECONDS = 20.0  # сколько показываются прошлые переводы по горячей клавише
HOVER_LINGER = 0.25    # сек: мышь ушла с чата — прошлые переводы прячутся сразу (≈ один кадр)
OUTLINE_OFFSETS = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]


@dataclass
class OverlayMessage:
    text: str
    color: str
    created: float
    ttl: float
    small: bool = False
    fade: float = 1.0  # 1 — видно полностью, 0 — погасло
    name_at: tuple[int, int] | None = None  # где в text имя автора — оно своего цвета
    name_color: str | None = None


FADE_DURATION = 2.0  # сек: за сколько перевод плавно гаснет в конце
FADE_CHOICES = [("10 с", 10), ("20 с", 20), ("30 с", 30), ("1 мин", 60), ("2 мин", 120), ("5 мин", 300),
                ("никогда", 0)]


def blend_color(color: str, toward: str, amount: float) -> str:
    """Смешать цвет «#rrggbb» с другим: amount 0 — исходный, 1 — целиком второй."""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(toward[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


class StatusIcon:
    """Значок «● FT» — программа работает. Отдельное окошко: можно утащить
    куда угодно (например, к миникарте) в режиме настройки или выключить."""

    TEXT = "● FT"
    TEXT_PAUSED = "○ FT"  # перевод выключен

    def __init__(self, root: tk.Tk, config: dict, font: tkfont.Font, default_pos: tuple[int, int]):
        self.config = config
        self.font = font
        self.color = COLORS["muted"]
        self.setup = False
        self.paused = False
        self.hidden = False  # спрятан, потому что ты не в игре
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", KEY_COLOR)
        self.win.configure(bg=KEY_COLOR)
        width, height = font.measure(self.TEXT) + 14, font.metrics("linespace") + 8
        self.canvas = tk.Canvas(self.win, bg=KEY_COLOR, highlightthickness=0, bd=0, width=width, height=height)
        self.canvas.pack(fill="both", expand=True)
        geometry = config.get("status_icon_geometry") or f"{width}x{height}+{default_pos[0]}+{default_pos[1]}"
        x, y = parse_geometry(geometry)[:2] if parse_geometry(geometry) else default_pos
        self.win.geometry(f"{width}x{height}+{x}+{y}")
        self.mover = DragMover(self.win, [self.canvas], min_size=(width, height))
        self.win.update_idletasks()
        set_click_through(frame_hwnd(self.win), True)
        self.draw()
        self._apply_visibility()

    def _apply_visibility(self) -> None:
        if self.setup or (self.config["show_status_icon"] and not self.hidden):
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.lift()
            set_click_through(frame_hwnd(self.win), not self.setup)
        else:
            self.win.withdraw()

    def set_hidden(self, hidden: bool) -> None:
        if hidden != self.hidden:
            self.hidden = hidden
            self._apply_visibility()

    def draw(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        x, y = 7, 4
        dim = (self.setup and not self.config["show_status_icon"]) or self.paused
        text = self.TEXT_PAUSED if self.paused else self.TEXT
        for dx, dy in OUTLINE_OFFSETS:
            canvas.create_text(x + dx, y + dy, text=text, fill="#000000", font=self.font, anchor="nw")
        canvas.create_text(x, y, text=text, fill=COLORS["muted"] if dim else self.color,
                           font=self.font, anchor="nw")

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.draw()

    def set_color(self, color: str) -> None:
        self.color = color
        self.draw()

    def set_enabled(self, enabled: bool) -> None:
        self.config["show_status_icon"] = enabled
        self._apply_visibility()
        self.draw()

    def set_setup(self, on: bool) -> None:
        self.setup = on
        self.canvas.configure(bg="#1e2030" if on else KEY_COLOR, cursor="fleur" if on else "")
        set_click_through(frame_hwnd(self.win), not on)
        if not on and self.win.winfo_viewable():
            self.config["status_icon_geometry"] = rect_to_geometry(window_rect(self.win))
        self._apply_visibility()
        self.draw()

    def rect(self) -> tuple[int, int, int, int] | None:
        return window_rect(self.win) if self.win.winfo_viewable() else None


class LayoutIndicator:
    """Текущая раскладка клавиатуры («РУС», «ENG») — маленький прямоугольник поверх WoW.

    Только показывает: раскладку программа узнаёт у Windows, как значок языка у часов, ничего
    не нажимает и в игру не отправляет. Виден, только когда активно окно WoW (или строка ответа
    самой программы — тогда показывает её раскладку). По умолчанию выключен: галочка «раскладка»
    в настройке; там же его можно утащить куда угодно и растянуть за уголок ◢ — надпись растёт с ним.
    """

    BG = "#101118"
    MIN_SIZE = (24, 14)
    DEFAULT_SIZE = (44, 24)
    POLL_MS = 200  # раскладка меняется по Alt+Shift — подпись должна успеть до первой буквы

    def __init__(self, root: tk.Tk, config: dict, default_pos, on_rect=None):
        self.config = config
        self.default_pos = default_pos  # (ширина, высота) → (x, y): где поставить в первый раз
        self.on_rect = on_rect or (lambda rect: None)  # где он сейчас виден (None — спрятан): чтение чата его закрасит
        self.setup = False
        self.shown = False
        self.placed = False
        self.label = ""
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.92)
        self.win.configure(bg=self.BG)
        self.canvas = tk.Canvas(self.win, bg=self.BG, highlightthickness=1,
                                highlightbackground=COLORS["border"], bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.font = tkfont.Font(root=root, family="Segoe UI Semibold", size=-13)
        self._measure_font = tkfont.Font(root=root, family="Segoe UI Semibold", size=-13)
        self.grip = tk.Label(self.win, text="◢", bg=self.BG, fg=COLORS["fg"], font=("Segoe UI", 6),
                             cursor="size_nw_se", padx=0, pady=0, bd=0)
        self.mover = DragMover(self.win, [self.canvas], {"se": self.grip}, min_size=self.MIN_SIZE)
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.win.after(self.POLL_MS, self._poll)

    def enabled(self) -> bool:
        return bool(self.config.get("show_layout_indicator"))

    def _saved_rect(self) -> tuple[int, int, int, int] | None:
        match = _GEOMETRY_RE.match(self.config.get("layout_indicator_geometry") or "")
        if not match:
            return None
        w, h, x, y = map(int, match.groups())
        return (x, y, w, h) if w >= self.MIN_SIZE[0] and h >= self.MIN_SIZE[1] else None

    def _place(self) -> None:
        rect = self._saved_rect()
        if rect is None:
            w, h = self.DEFAULT_SIZE
            rect = (*self.default_pos(w, h), w, h)
        self.win.geometry(rect_to_geometry(rect))
        self.placed = True

    def _remember(self) -> None:
        if self.shown and self.placed:
            self.config["layout_indicator_geometry"] = rect_to_geometry(window_rect(self.win))

    def _wanted(self) -> bool:
        return self.enabled() and (self.setup or game_is_active())

    def _show(self, show: bool) -> None:
        if show == self.shown:
            return
        self.shown = show
        if not show:
            self.win.withdraw()
            self.on_rect(None)
            return
        if not self.placed:
            self._place()
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.win.lift()
        set_click_through(frame_hwnd(self.win), not self.setup)
        if not self.config.get("show_in_screenshots", True):
            exclude_from_capture(frame_hwnd(self.win))
        self.win.update_idletasks()
        self.on_rect(window_rect(self.win))

    def _refresh_label(self) -> None:
        label = current_layout_label()
        if label and label != self.label:
            self.label = label
            self.draw()

    def _poll(self) -> None:
        try:
            show = self._wanted()
            if show:
                self._refresh_label()  # подпись — до показа, чтобы не мелькнула старая
            self._show(show)
        except Exception:
            log_error(traceback.format_exc())
        self.win.after(self.POLL_MS if self.enabled() else 1000, self._poll)

    def _measure(self, text: str, px: int) -> int:
        self._measure_font.configure(size=-px)
        return self._measure_font.measure(text)

    def draw(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if w < 8 or h < 8:
            return
        text = self.label or "…"
        self.font.configure(size=-fit_font_px(w, h, lambda px: self._measure(text, px)))
        canvas.create_text(w // 2, h // 2, text=text, fill=COLORS["fg"], font=self.font)

    def set_enabled(self, enabled: bool) -> None:
        if not enabled:
            self._remember()
        self.config["show_layout_indicator"] = enabled
        if enabled:
            self._refresh_label()
        self._show(self._wanted())

    def set_setup(self, on: bool) -> None:
        if not on and self.setup:
            self._remember()
        self.setup = on
        self.canvas.configure(cursor="fleur" if on else "",
                              highlightbackground=COLORS["accent"] if on else COLORS["border"])
        if on:
            self.grip.place(relx=1, rely=1, anchor="se")
            self.grip.lift()
        else:
            self.grip.place_forget()
        if self.shown:
            set_click_through(frame_hwnd(self.win), not on)
            self.on_rect(window_rect(self.win))  # его могли передвинуть
        self._show(self._wanted())


class OverlayUI(BaseUI):
    def __init__(self, root: tk.Tk, config: dict, engine: Engine, events: queue.Queue):
        super().__init__(root, config, engine, events)
        self.messages: list[OverlayMessage] = []   # служебные строки (подсказки, ответы), гаснут сами
        self._mirror_ids: list[int] = []            # что показываем в зеркале чата
        self._view_since: dict[int, float] = {}     # когда сообщение появилось на экране (для угасания)
        self._reveal_until = 0.0   # прошлые переводы показаны по горячей клавише до этого времени
        self._hover_until = 0.0    # … или потому что мышь над чатом
        self._mirror_signature: tuple = ()
        self._mirror_empty_since = 0.0
        self.setup_mode = False
        self.input_open = False
        self.translating = False

        size = int(config["overlay_font_size"])
        family = config["font_family"]
        self.font = tkfont.Font(root=root, family=family, size=size)
        self.small_font = tkfont.Font(root=root, family=family, size=max(size - 2, 8))
        self.ui_font = ("Segoe UI", max(size - 2, 9))

        root.title("Forever Translator")
        root.overrideredirect(True)
        root.configure(bg=KEY_COLOR)
        root.geometry(config["overlay_geometry"] or self._default_geometry())
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", KEY_COLOR)

        self.canvas = tk.Canvas(root, bg=KEY_COLOR, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._on_overlay_resized())

        self._build_input()
        self._build_setup_controls()
        root.bind("<Configure>", self._on_overlay_moved, add="+")

        root.update_idletasks()
        set_click_through(self.hwnd(), True)
        self.apply_capture_visibility()

        ox, oy, ow, _ = window_rect(root)
        self.status_icon = StatusIcon(root, config, self.small_font, default_pos=(ox + ow - 60, oy))
        self.layout_indicator = LayoutIndicator(root, config, self._layout_default_pos,
                                                on_rect=lambda rect: setattr(engine, "indicator_rect", rect))
        self.game_visible = True
        self.root.after(500, self._check_game_focus)
        self.root.after(150, self._animate)

        self.add_message(f"Forever Translator: {self.reply_key} — ответить, {self.setup_key} — настройка",
                         COLORS["system"], ttl=25, small=True)
        if not config["overlay_geometry"] or not config.get("chat_region"):
            self.toggle_setup()
        self.root.after(1000, self._tick)

    # --- прятать переводы и значок, когда ты не в WoW ----------------------

    def _set_visible(self, visible: bool, icon_visible: bool | None = None) -> None:
        # значок «FT» прячется, только когда ты не в игре; при выключенном переводе он виден («○ FT»)
        self.status_icon.set_hidden(not (visible if icon_visible is None else icon_visible))
        if visible == self.game_visible:
            return
        self.game_visible = visible
        if visible:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self.root.lift()
            set_click_through(self.hwnd(), not self.setup_mode)
        else:
            self.root.withdraw()

    def _apply_visibility(self) -> None:
        in_game = (not self.config["hide_when_not_in_game"] or self.setup_mode or self.input_open
                   or game_is_active())
        # перевод выключен — окно переводов целиком спрятано (поле ответа и настройка всё равно открываются)
        overlay = in_game and (self.translation_on or self.setup_mode or self.input_open)
        self._set_visible(overlay, icon_visible=in_game)

    def _check_game_focus(self) -> None:
        try:
            self._apply_visibility()
        except Exception:
            log_error(traceback.format_exc())
        self.root.after(500, self._check_game_focus)

    def _layout_default_pos(self, width: int, height: int) -> tuple[int, int]:
        """Где впервые появится индикатор раскладки: справа от низа чата — рядом со строкой ввода игры."""
        region = parse_geometry(self.config.get("chat_region", "")) or window_rect(self.root)
        x, y, w, h = region
        x, y = x + w + 6, y + h - height
        left, top, right, bottom = monitor_work_area(x, y, whole=True)
        return max(left, min(x, right - width)), max(top, min(y, bottom - height))

    def _default_geometry(self) -> str:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width, height = min(560, screen_w // 3), 260
        return f"{width}x{height}+20+{max(0, screen_h - height - 330)}"

    # --- поле ввода ответа -------------------------------------------------

    def _build_input(self) -> None:
        """Строка ответа — отдельное окошко: обычно стоит внизу окна переводов, но в настройке
        её можно утащить в любое место экрана (например, к строке ввода самой игры)."""
        c = COLORS
        self.input_own = parse_geometry(self.config.get("input_geometry", ""))  # None — внизу окна переводов
        self.input_win = tk.Toplevel(self.root)
        self.input_win.withdraw()
        self.input_win.overrideredirect(True)
        self.input_win.attributes("-topmost", True)
        self.input_win.configure(bg=c["bg"])
        # Alt+F4 в строке ответа закрывает только её
        self.input_win.protocol("WM_DELETE_WINDOW", lambda: self.toggle_setup() if self.setup_mode
                                else self.close_input(return_focus=True))
        self.input_frame = tk.Frame(self.input_win, bg=c["bg"], padx=6, pady=4)
        self.input_frame.pack(fill="both", expand=True)
        self.input_hint = tk.Label(self.input_frame, bg=c["bg"], fg=c["muted"], font=self.ui_font, anchor="w")
        self.input_hint.pack(fill="x")
        # Список языков — раскрывается кнопкой слева от поля (в этом же окне, фокус не уходит)
        self.lang_panel = tk.Frame(self.input_frame, bg=c["bg"])
        self.lang_panel_open = False
        row = tk.Frame(self.input_frame, bg=c["bg"])
        row.pack(fill="x")
        self.lang_button = tk.Button(row, text="EN ▾", command=self.toggle_lang_panel, relief="flat",
                                     bg="#1e2030", fg=c["header"], activebackground="#363a50",
                                     activeforeground=c["header"], font=self.ui_font, padx=6, cursor="hand2")
        self.lang_button.pack(side="left", padx=(0, 4), fill="y")
        self.entry = tk.Entry(row, bg=c["panel"], fg=c["fg"], insertbackground=c["fg"],
                              font=self.font, relief="flat", highlightthickness=1,
                              highlightbackground="#30344a", highlightcolor=c["accent"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=3)
        self.entry.bind("<Return>", self._on_enter)
        self.entry.bind("<Escape>", lambda _e: self.close_input(return_focus=True) or "break")
        self.entry.bind("<Tab>", self._on_tab)
        self.bind_history_keys(self.entry)
        self.entry.bind("<FocusOut>", lambda _e: self.root.after(300, self._check_focus_lost))

    def _place_input(self) -> None:
        """Ставит строку ответа на её место; высота — по содержимому (со списком языков она выше)."""
        self.input_frame.update_idletasks()
        overlay = window_rect(self.root)
        x, y, w, h = self.input_own or overlay
        screen = monitor_work_area(x + w // 2, y + h // 2, whole=True)
        rect = input_row_rect(self.input_own, overlay, self.input_frame.winfo_reqheight(), screen)
        if self.setup_mode and not self.input_own:
            # В настройке под ней видны уголки окна переводов, а кнопки настройки она не закрывает.
            x, y, w, h = rect
            side = self.grips["sw"].winfo_reqwidth()
            rect = x + side, max(y, overlay[1] + self.setup_bar.winfo_reqheight()), w - 2 * side, h
        self.input_win.geometry(rect_to_geometry(rect))

    def _show_input_win(self) -> None:
        self._place_input()
        self.input_win.update_idletasks()
        self.input_win.deiconify()
        self.input_win.attributes("-topmost", True)
        self.input_win.lift()
        if not self.config["show_in_screenshots"]:
            exclude_from_capture(frame_hwnd(self.input_win))

    def _hide_input_win(self) -> None:
        if user32.GetForegroundWindow() == frame_hwnd(self.input_win):
            # Спрятать активное окно — Windows отдаст фокус кому попало, и вернуть его игре будет нельзя.
            force_foreground(self.hwnd())
        self.input_win.withdraw()

    def _on_overlay_resized(self) -> None:
        self._on_overlay_moved()
        self.redraw()

    def _on_overlay_moved(self, event=None) -> None:
        """Окно переводов двигают в настройке — неотцепленная строка ответа едет вместе с ним."""
        if (event is None or event.widget is self.root) and self.setup_mode and not self.input_own:
            self._place_input()

    def _reply_row_rect(self) -> tuple[int, int, int, int] | None:
        """Где сейчас открыта утащенная строка ответа. Неутащенная стоит внутри окна переводов — его хватает."""
        return window_rect(self.input_win) if self.input_open and self.input_own else None

    def own_hwnds(self) -> set[int]:
        return super().own_hwnds() | {frame_hwnd(self.input_win)}

    def toggle_lang_panel(self) -> None:
        """Кнопка языка: раскрыть/свернуть список языков над полем ввода."""
        if self.lang_panel_open:
            self._close_lang_panel()
        else:
            self._open_lang_panel()
        self.entry.focus_force()

    def _open_lang_panel(self) -> None:
        c = COLORS
        for child in self.lang_panel.winfo_children():
            child.destroy()
        current = self.reply_language()
        recent = [code for code, _ in self.reply_options()]
        main = ["auto"] + recent + [code for code in POPULAR_LANGS if code not in recent]
        if self.reply_override and self.reply_override not in main:
            main.append(self.reply_override)  # выбранный из «Ещё» язык остаётся на виду
        extra = [code for code in PICK_LANGS if code not in main]
        more = getattr(self, "lang_more_open", False)
        codes = main + (extra + ["less"] if more else ["more"] if extra else [])
        per_row = 6
        for index, code in enumerate(codes):
            if code == "auto":
                title = "Авто"
            elif code == "more":
                title = "Ещё ▾"
            elif code == "less":
                title = "Свернуть ▴"
            else:
                title = LANG_TITLES.get(code) or core.lang_name(code)
            chosen = (code == "auto" and not self.reply_override) or code == self.reply_override
            if code in ("more", "less"):
                command, bg, fg = self._toggle_more_langs, "#1e2030", c["link"]
            else:
                command = lambda code=code: self.choose_reply_language(None if code == "auto" else code)
                bg, fg = ("#7c5cff" if chosen else ("#363a50" if code == current else "#2a2d3d")), c["fg"]
            button = tk.Button(self.lang_panel, text=title, relief="flat", font=self.ui_font, padx=4, pady=0,
                               bg=bg, fg=fg, activebackground="#363a50", activeforeground=c["fg"], cursor="hand2",
                               command=command)
            button.grid(row=index // per_row, column=index % per_row, sticky="ew", padx=1, pady=1)
        for column in range(per_row):
            self.lang_panel.grid_columnconfigure(column, weight=1)
        self.lang_panel.pack(fill="x", pady=(2, 3), before=self.lang_button.master)
        self.lang_panel_open = True
        self._place_input()

    def _toggle_more_langs(self) -> None:
        """«Ещё ▾» — раскрыть редкие языки; «Свернуть ▴» — снова только популярные."""
        self.lang_more_open = not getattr(self, "lang_more_open", False)
        self._open_lang_panel()
        self.entry.focus_force()

    def _close_lang_panel(self) -> None:
        was_open = self.lang_panel_open
        self.lang_panel.pack_forget()
        self.lang_panel_open = False
        self.lang_more_open = False
        if was_open:
            self._place_input()

    def choose_reply_language(self, code: str | None) -> None:
        """Язык ответа выбран вручную (None — авто: язык последнего сообщения)."""
        self.reply_override = code
        self._close_lang_panel()
        self.on_reply_language_changed()
        self.entry.focus_force()

    def _update_input_hint(self) -> None:
        if hasattr(self, "lang_button"):
            code = self.reply_language()
            self.lang_button.configure(text=f"{code.split('-')[0].upper()} ▾")
        if not self.input_open or self.translating:
            return
        text = f"Ответ на: {self.reply_language_label()} → {self.reply_channel_label()}"
        upcoming = self.next_reply_label()
        if upcoming:
            text += f"  ·  Tab — {upcoming}"
        self.input_hint.configure(text=text + "  ·  Enter — перевести  ·  Esc — отмена")

    def _on_tab(self, _event=None) -> str:
        if not self.translating:
            self.cycle_reply_language()
        return "break"

    def on_reply_language_changed(self) -> None:
        self._update_input_hint()

    def is_typing(self) -> bool:
        return self.input_open

    def open_input(self) -> None:
        if self.setup_mode:
            self.toggle_setup(return_focus=False)  # сразу откроем поле ввода — фокус нужен здесь
        self._set_visible(True)
        self.input_open = True
        self.translating = False
        self._update_input_hint()
        self.entry.configure(state="normal")
        self.root.lift()
        self._show_input_win()
        self.engine.reply_row_rect = self._reply_row_rect()  # сразу: иначе её текст прочитало бы как чат
        force_foreground(frame_hwnd(self.input_win))
        self.entry.focus_force()
        self.redraw()

    def toggle_input(self) -> None:
        if self.input_open:
            self.close_input(return_focus=True)
        else:
            self.open_input()

    def close_input(self, return_focus: bool, forget_prev: bool = True) -> None:
        if not self.input_open:
            return
        self.input_open = False
        self.translating = False
        self.entry.configure(state="normal")  # заблокированное поле Tk не даёт очистить
        self.entry.delete(0, "end")
        self.history_pos = None
        self._close_lang_panel()
        self._hide_input_win()
        if return_focus:
            self.return_focus()
        elif forget_prev:
            self.prev_hwnd = None
        self.redraw()

    def _check_focus_lost(self) -> None:
        if self.input_open and not self.translating and self.root.focus_get() is None:
            self.close_input(return_focus=False)  # ушёл в игру сам — не мешаем

    def _on_enter(self, _event=None) -> str:
        text = self.entry.get().strip()
        if not text or self.translating:
            return "break"
        self.remember_input(text)
        self.translating = True
        self.entry.configure(state="disabled")
        self.input_hint.configure(text="Перевожу…")
        self.send_reply(text)
        return "break"

    # --- режим настройки: двигать и растягивать окно ----------------------

    def _build_setup_controls(self) -> None:
        c = COLORS
        bar_bg = "#1e2030"
        # Поля по бокам — место для уголков-стрелок, чтобы они не закрывали кнопки.
        self.setup_bar = tk.Frame(self.root, bg=bar_bg, padx=22, pady=3)
        # Верхний ряд: за что тянуть окно и главные кнопки.
        row1 = tk.Frame(self.setup_bar, bg=bar_bg)
        row1.pack(fill="x")
        grab = tk.Label(row1, text="✥ Переводы — тяни отсюда", bg=bar_bg, fg=c["fg"], font=self.ui_font,
                        cursor="fleur")
        grab.pack(side="left")
        tk.Button(row1, text="Выход", command=self.close, bg="#4a2633", fg=c["fg"],
                  relief="flat", font=self.ui_font, padx=6).pack(side="right")
        tk.Button(row1, text="Готово", command=self.toggle_setup, bg="#7c5cff", fg=c["fg"],
                  relief="flat", font=self.ui_font, padx=6).pack(side="right", padx=4)
        # Нижний ряд: настройки.
        row2 = tk.Frame(self.setup_bar, bg=bar_bg)
        row2.pack(fill="x", pady=(3, 0))
        tk.Label(row2, text="ответ:", bg=bar_bg, fg=c["muted"], font=self.ui_font).pack(side="left")
        self.lang_choice = ttk.Combobox(row2, state="readonly", width=10, font=self.ui_font,
                                        values=["Авто"] + [core.lang_name(code) for code in REPLY_LANGS])
        saved = self.config.get("reply_language", "auto")
        self.lang_choice.current(REPLY_LANGS.index(saved) + 1 if saved in REPLY_LANGS else 0)
        self.lang_choice.bind("<<ComboboxSelected>>", self._on_lang_changed)
        self.lang_choice.pack(side="left", padx=4)
        tk.Label(row2, text="гаснут через:", bg=bar_bg, fg=c["muted"], font=self.ui_font).pack(side="left",
                                                                                              padx=(8, 0))
        self.fade_choice = ttk.Combobox(row2, state="readonly", width=8, font=self.ui_font,
                                        values=[label for label, _ in FADE_CHOICES])
        seconds = [value for _, value in FADE_CHOICES]
        current = int(self.config.get("fade_seconds", 30))
        self.fade_choice.current(seconds.index(current) if current in seconds else 2)
        self.fade_choice.bind("<<ComboboxSelected>>", self._on_fade_changed)
        self.fade_choice.pack(side="left", padx=4)
        # Третий ряд: галочки и клавиши.
        row3 = tk.Frame(self.setup_bar, bg=bar_bg)
        row3.pack(fill="x", pady=(3, 0))
        check = dict(bg=bar_bg, fg=c["fg"], selectcolor=c["panel"], activebackground=bar_bg,
                     activeforeground=c["fg"], font=self.ui_font)
        self.icon_var = tk.BooleanVar(value=bool(self.config["show_status_icon"]))
        tk.Checkbutton(row3, text="значок FT", variable=self.icon_var, command=self._on_icon_toggled,
                       **check).pack(side="left", padx=(0, 4))
        self.time_var = tk.BooleanVar(value=bool(self.config.get("show_time")))
        tk.Checkbutton(row3, text="время у сообщений", variable=self.time_var, command=self._on_time_toggled,
                       **check).pack(side="left", padx=4)
        self.layout_var = tk.BooleanVar(value=bool(self.config.get("show_layout_indicator")))
        layout_check = dict(text="раскладка", variable=self.layout_var,
                            command=lambda: self.layout_indicator.set_enabled(self.layout_var.get()), **check)
        self.layout_check = tk.Checkbutton(row3, **layout_check)
        self.layout_check.pack(side="left", padx=4)
        # Узкое окно переводов: «раскладка» не влезает в ряд — тогда она на своей строке (см. _fit_setup_rows).
        self.row3, self._row3_need, self._row3_wrapped = row3, 0, False
        self.row3_wrap = tk.Frame(self.setup_bar, bg=bar_bg)
        tk.Checkbutton(self.row3_wrap, **layout_check).pack(side="left", padx=(0, 4))
        self.setup_bar.bind("<Configure>", self._fit_setup_rows, add="+")
        # Четвёртый ряд: куда уходит ответ и клавиши.
        row4 = tk.Frame(self.setup_bar, bg=bar_bg)
        row4.pack(fill="x", pady=(3, 0))
        self.prefix_var = tk.BooleanVar(value=bool(self.config.get("reply_channel_prefix", True)))
        tk.Checkbutton(row4, text="ответ сразу в канал (/p, /r…)", variable=self.prefix_var,
                       command=lambda: self.set_channel_prefix(self.prefix_var.get()),
                       **check).pack(side="left", padx=(0, 4))
        tk.Button(row4, text="Клавиши…", command=self.open_hotkey_dialog, bg="#2a2d3d", fg=c["fg"],
                  relief="flat", font=self.ui_font, padx=6).pack(side="right")

        self.grips = DragMover.make_grips(self.root, bar_bg, c["fg"])
        # Высота не меньше 170: в узком окне полоса настройки — в 5 рядов (галочка «раскладка» на своей строке).
        self.mover = DragMover(self.root, [self.setup_bar, row1, grab], self.grips, min_size=(360, 170))
        self._build_input_setup()

    def _build_input_setup(self) -> None:
        """Строка ответа в настройке: вместо поля ввода — «тяни отсюда», по бокам стрелки ширины."""
        c = COLORS
        bar_bg = "#1e2030"
        self.input_setup = tk.Frame(self.input_win, bg=bar_bg, highlightthickness=1, highlightbackground=c["accent"])
        grips = {side: tk.Label(self.input_setup, text=arrow, bg=bar_bg, fg=c["fg"], font=("Segoe UI", 13),
                                cursor="sb_h_double_arrow", padx=3)
                 for side, arrow in (("w", "◀"), ("e", "▶"))}
        grips["w"].pack(side="left", fill="y")
        grips["e"].pack(side="right", fill="y")
        self.input_reset = tk.Button(self.input_setup, text="Вернуть на место", command=self._reset_input_place,
                                     bg="#2a2d3d", fg=c["fg"], relief="flat", font=self.ui_font, padx=6)
        self.input_grab = tk.Label(self.input_setup, text="✥ Строка ответа — тяни отсюда", bg=bar_bg, fg=c["fg"],
                                   font=self.ui_font, cursor="fleur")
        self.input_grab.pack(side="left", fill="both", expand=True)
        self.input_mover = DragMover(self.input_win, [self.input_setup, self.input_grab], grips, min_size=(360, 30),
                                     on_moved=self._detach_input, slack=5)

    def _detach_input(self) -> None:
        """Строку ответа потянули мышью — теперь у неё своё место, за окном переводов она не ездит."""
        if not self.input_own:
            self.input_own = window_rect(self.input_win)
            self._show_input_reset()

    def _reset_input_place(self) -> None:
        self.input_own = None
        self._show_input_reset()
        self._place_input()

    def _show_input_reset(self) -> None:
        if self.input_own:
            self.input_reset.pack(side="right", padx=4, before=self.input_grab)
        else:
            self.input_reset.pack_forget()
        self.redraw()  # место под строкой ответа в окне переводов освободилось или снова занято

    def _save_places(self) -> None:
        """Настройка закончена — запоминаем, где стоят окно переводов и строка ответа."""
        self.config["overlay_geometry"] = rect_to_geometry(window_rect(self.root))
        if self.input_own:
            self.input_own = window_rect(self.input_win)
        self.config["input_geometry"] = rect_to_geometry(self.input_own) if self.input_own else ""

    def _fit_setup_rows(self, _event=None) -> None:
        if not self._row3_need:
            self._row3_need = self.row3.winfo_reqwidth()  # все три галочки в одном ряду
        room = self.setup_bar.winfo_width() - 2 * int(self.setup_bar.cget("padx"))
        wrap = room < self._row3_need
        if wrap == self._row3_wrapped:
            return
        self._row3_wrapped = wrap
        if wrap:
            self.layout_check.pack_forget()
            self.row3_wrap.pack(fill="x", pady=(3, 0), after=self.row3)
        else:
            self.row3_wrap.pack_forget()
            self.layout_check.pack(side="left", padx=4)

    def _on_icon_toggled(self) -> None:
        self.status_icon.set_enabled(self.icon_var.get())

    def on_channel_prefix_changed(self) -> None:
        if hasattr(self, "prefix_var"):
            self.prefix_var.set(bool(self.config.get("reply_channel_prefix", True)))

    def _on_time_toggled(self) -> None:
        self.config["show_time"] = bool(self.time_var.get())
        self.redraw()

    def _on_fade_changed(self, _event=None) -> None:
        self.config["fade_seconds"] = FADE_CHOICES[self.fade_choice.current()][1]
        self.redraw()

    def toggle_setup(self, return_focus: bool = True) -> None:
        self.setup_mode = not self.setup_mode
        if self.setup_mode:
            self._set_visible(True)
            self.close_input(return_focus=False)
            self.canvas.configure(bg="#1b1c26")
            self.root.attributes("-alpha", 0.88)
            self.setup_bar.place(relx=0, rely=0, anchor="nw", relwidth=1)
            DragMover.place_grips(self.grips)
            set_click_through(self.hwnd(), False)
            self.begin_region_setup()
            self.status_icon.set_setup(True)
            self.layout_indicator.set_setup(True)
            self.root.lift()
            self._show_input_reset()
            self.input_setup.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.input_win.attributes("-alpha", 0.88)
            self._show_input_win()
        else:
            self.setup_bar.place_forget()
            DragMover.hide_grips(self.grips)
            self.canvas.configure(bg=KEY_COLOR)
            self.root.attributes("-alpha", 1.0)
            self._save_places()
            self._hide_input_win()
            self.input_setup.place_forget()
            self.input_win.attributes("-alpha", 1.0)
            set_click_through(self.hwnd(), True)
            self.status_icon.set_setup(False)
            self.layout_indicator.set_setup(False)
            self.end_region_setup()
            if return_focus:
                self.return_focus_after_setup()
        self.redraw()

    def _on_lang_changed(self, _event=None) -> None:
        index = self.lang_choice.current()
        self.config["reply_language"] = REPLY_LANGS[index - 1] if index > 0 else "auto"
        self.reply_override = None

    def close(self) -> None:
        if self.setup_mode:
            self._save_places()
            self.status_icon.set_setup(False)
            self.layout_indicator.set_setup(False)
        super().close()

    # --- сообщения ---------------------------------------------------------

    def add_message(self, text: str, color: str, ttl: float | None = None, small: bool = False) -> None:
        if ttl is None:
            ttl = float(self.config["fade_seconds"]) or 30.0  # «никогда» — для подсказок всё равно 30 с
        self.messages.append(OverlayMessage(text, color, time.time(), ttl, small))
        del self.messages[:-60]
        self.redraw()

    def _tick(self) -> None:
        now = time.time()
        before = len(self.messages)
        self.messages = [m for m in self.messages if now - m.created < m.ttl]
        # Чат пуст (пустая вкладка, чат погас): через пару секунд убираем и переводы.
        # Короткая пауза — чтобы не мигало от случайного пустого снимка.
        mirror_expired = (self._mirror_ids and not self.visible_ids and self._mirror_empty_since
                          and now - self._mirror_empty_since > MIRROR_EMPTY_GRACE)
        if mirror_expired:
            self._mirror_ids = []
        if len(self.messages) != before or mirror_expired:
            self.redraw()
        self.root.after(1000, self._tick)

    # --- зеркало чата: переводы того, что сейчас видно в чате, в его порядке ----

    def on_visible_changed(self) -> None:
        now = time.time()
        if self.visible_ids:
            self._mirror_ids = list(self.visible_ids)
            self._mirror_empty_since = 0.0
        elif not self._mirror_empty_since:
            self._mirror_empty_since = now  # уберём через MIRROR_EMPTY_GRACE (см. _tick)
        self.redraw()

    def _fade_for(self, entry_id: int, now: float) -> float:
        fade_seconds = float(self.config["fade_seconds"])
        if fade_seconds <= 0:
            return 1.0  # «никогда»
        age = now - self._view_since.get(entry_id, now)
        return max(0.0, min(1.0, (fade_seconds - age) / FADE_DURATION))

    def reveal_active(self, now: float) -> bool:
        """Показать прошлые переводы: горячая клавиша или мышь над чатом/окном переводов."""
        return now < self._reveal_until or (bool(self.config.get("reveal_on_hover", True)) and now < self._hover_until)

    def on_translation_changed(self) -> None:
        self.status_icon.set_paused(not self.translation_on)
        if not self.translation_on:
            self.messages.clear()  # включишь снова — старые подсказки не всплывут
        self._apply_visibility()
        self.redraw()

    def toggle_history(self) -> None:
        now = time.time()
        if now < self._reveal_until:
            self._reveal_until = 0.0
        else:
            self._reveal_until = now + REVEAL_SECONDS
        self.redraw()

    def _check_hover(self, now: float) -> None:
        if not self.game_visible or self.setup_mode or not self.config.get("reveal_on_hover", True):
            return
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return
        rects = [window_rect(self.root)]
        region = parse_geometry(self.config.get("chat_region", ""))
        if region:
            rects.append(region)
        if any(x <= point.x < x + w and y <= point.y < y + h for x, y, w, h in rects):
            self._hover_until = now + HOVER_LINGER

    def mirror_messages(self) -> list[OverlayMessage]:
        if not self.config.get("mirror_chat", True) or not self.translation_on:
            return []
        now = time.time()
        reveal = self.reveal_active(now)
        items, shown = [], set()
        for entry_id in self._mirror_ids:
            entry = self.engine.book.get(entry_id)
            if entry is None or entry.state != "done":
                continue
            if reveal:
                fade = 1.0  # показываем всё, что сейчас видно в чате, в том числе погасшее
            elif not entry.fresh:
                continue  # старое сообщение (история вкладки) — само не загорается
            else:
                # Угасание — с момента, когда перевод появился на экране. Если строку на пёстром
                # фоне ненадолго не прочитало, таймер не сбрасывается: погасшее не загорится снова.
                self._view_since.setdefault(entry_id, now)
                fade = self._fade_for(entry_id, now)
            if fade <= 0:
                continue  # погасло
            prefix = f"{entry.time_label()} " if self.config.get("show_time") else ""
            if entry.result is not None and entry.result.error:
                body, mark = f"не удалось перевести — {entry.result.error}", ""
                color, small = COLORS["error"], True
            elif entry.shown:
                body, mark = entry.result.translated, self._language_mark(entry.result, entry.own)
                color, small = (own_message_color if entry.own else channel_color)(entry.header), False
            else:
                continue
            signature = (core.header_key(entry.header), color, body)
            if signature in shown:
                continue  # такой же перевод от того же человека уже на экране
            shown.add(signature)
            items.append(self._signed_message(prefix, entry.header, mark, body, color, small, fade))
            if self.config["show_original"] and not small:
                items.append(OverlayMessage(f"    {entry.line.text}", COLORS["muted"], 0, 0, small=True, fade=fade))
        return items

    def _language_mark(self, result: core.Translation, own: bool = False) -> str:
        """Пометка после имени: « (EN)» — если включено «Показывать язык», « (ты)» — у своих сообщений."""
        lang = (result.source_lang or "?").upper() if self.config.get("show_language", False) else ""
        if own:
            return f" (ты, перевод с {lang})" if lang and result.provider != "sent" else " (ты)"
        return f" ({lang})" if lang else ""

    def _signed_message(self, prefix: str, header: str, mark: str, body: str, color: str, small: bool = False,
                        fade: float = 1.0, ttl: float = 0) -> OverlayMessage:
        """«[Pablo]: …» — скобки и текст цветом канала, имя цветом класса, как в самой игре."""
        before, name, after = speaker_parts(header)
        start = len(prefix) + len(before)
        text = f"{prefix}{before}{name}{after}{mark}: {body}"
        name_color = None if small else self.engine.name_colors.get(core.header_key(header))
        return OverlayMessage(text, color, time.time() if ttl else 0, ttl, small=small, fade=fade,
                              name_at=(start, start + len(name)) if name_color else None, name_color=name_color)

    def _animate(self) -> None:
        """Плавное угасание: перерисовываем, только если что-то на экране изменилось."""
        try:
            self._check_hover(time.time())
            signature = tuple((m.text, m.name_color, round(m.fade, 2)) for m in self.mirror_messages())
            if signature != self._mirror_signature:
                self._mirror_signature = signature
                self.redraw()
        except Exception:
            log_error(traceback.format_exc())
        self.root.after(150, self._animate)

    def redraw(self) -> None:
        canvas = self.canvas
        canvas.delete("msg")
        width = max(canvas.winfo_width(), 50)
        height = max(canvas.winfo_height(), 50)
        pad = 6
        top = pad + (self.setup_bar.winfo_reqheight() if self.setup_mode else 0)
        # строка ответа стоит внизу этого окна (если её не утащили) — поднимаем переводы над ней
        row_here = (self.input_open or self.setup_mode) and not self.input_own
        y = height - pad - (self.input_frame.winfo_reqheight() if row_here else 0)
        # Сверху — зеркало чата, под ним — служебные строки (подсказки, твои ответы).
        messages = self.mirror_messages() + self.messages
        if self.setup_mode and not messages:
            messages = [OverlayMessage("[Pablo]: здесь будут переводы чата", "#aaaaff", 0, 0,
                                       name_at=(1, 6), name_color="#3fc7eb")]
        wrap = width - 2 * pad - 4
        for msg in reversed(messages):
            y -= self._draw_message(msg, pad, y, wrap) + 3
            if y < top:
                break

    def _draw_message(self, msg: OverlayMessage, x: int, y: int, wrap: int) -> int:
        """Рисует сообщение снизу вверх от y и возвращает его высоту."""
        font = self.small_font if msg.small else self.font

        def faded(color: str) -> str:
            # Угасание: цвет темнеет, а под конец пропадает и обводка.
            return color if msg.fade >= 1 else blend_color(color, "#1a1a1a", 1 - msg.fade)

        first, rest = self._split_first_line(msg, font, wrap)
        height = 0
        if rest:
            _x1, y1, _x2, y2 = self._draw_text(x, y, rest, faded(msg.color), font, wrap, msg.fade)
            height = y2 - y1
        # Обводка всех кусков строки — раньше букв: иначе чёрный край имени ложился бы на скобки.
        pieces, left = [], x
        for text, color in first:
            pieces.append((left, text, color))
            left += font.measure(text)
        if msg.fade > 0.4:
            for piece_x, text, _color in pieces:
                self._draw_outline(piece_x, y - height, text, font, 0)
        for piece_x, text, color in pieces:
            self.canvas.create_text(piece_x, y - height, text=text, fill=faded(color), font=font, anchor="sw",
                                    tags=("msg",))
        return height + (font.metrics("linespace") if first else 0)

    @staticmethod
    def _split_first_line(msg: OverlayMessage, font: tkfont.Font, wrap: int) -> tuple[list[tuple[str, str]], str]:
        """(куски первой строки со своими цветами, остальной текст). Холст рисует текст одним цветом, поэтому
        строку с цветным именем делим сами; остальное переносит сам холст. Без цветного имени первой строки нет."""
        if not msg.name_at or not msg.name_color:
            return [], msg.text
        start, end = msg.name_at
        text = msg.text.replace("\n", " ")
        before, name, after = text[:start], text[start:end], text[end:]
        room = wrap - font.measure(before) - font.measure(name)
        if room < font.measure(after[:2]):
            return [], msg.text  # имя шире окна — пусть переносится как обычный текст
        cut = len(after)
        while font.measure(after[:cut]) > room:
            space = after.rfind(" ", 0, cut)
            if space <= 0:  # первое же слово длиннее строки — режем по буквам
                while cut > 1 and font.measure(after[:cut]) > room:
                    cut -= 1
                break
            cut = space
        pieces = [(before, msg.color), (name, msg.name_color), (after[:cut], msg.color)]
        return [piece for piece in pieces if piece[0]], after[cut:].lstrip()

    def _draw_outline(self, x: int, y: int, text: str, font: tkfont.Font, wrap: int) -> None:
        for dx, dy in OUTLINE_OFFSETS:
            self.canvas.create_text(x + dx, y + dy, text=text, fill="#000000", font=font, anchor="sw",
                                    width=wrap, tags=("msg", "outline"))

    def _draw_text(self, x: int, y: int, text: str, color: str, font: tkfont.Font, wrap: int,
                   fade: float) -> tuple[int, int, int, int]:
        if fade > 0.4:
            self._draw_outline(x, y, text, font, wrap)
        return self.canvas.bbox(self.canvas.create_text(x, y, text=text, fill=color, font=font, anchor="sw",
                                                        width=wrap, tags=("msg",)))

    # --- реакции на события ------------------------------------------------

    def show_incoming(self, line: core.ChatLine, result: core.Translation) -> None:
        if self.config.get("mirror_chat", True):
            return  # перевод уже показан в зеркале чата
        timestamp, header = core.split_timestamp(line.header)
        prefix = f"{timestamp[:5]} " if timestamp else time.strftime("~%H:%M ")
        ttl = float(self.config["fade_seconds"]) or 30.0
        self.messages.append(self._signed_message(prefix, header, self._language_mark(result), result.translated,
                                                  channel_color(header), ttl=ttl))
        del self.messages[:-60]
        self.redraw()
        if self.config["show_original"]:
            self.add_message(f"    {line.text}", COLORS["muted"], small=True)

    def show_incoming_error(self, line: core.ChatLine, result: core.Translation) -> None:
        if self.config.get("mirror_chat", True):
            return  # ошибка видна в зеркале чата на месте сообщения
        self.add_message(f"не удалось перевести «{line.text[:40]}»: {result.error}", COLORS["error"], small=True)

    def show_sent_seen(self) -> None:
        self.add_message("✓ ушло в чат", COLORS["muted"], ttl=6, small=True)

    def show_notice(self, text: str) -> None:
        self.add_message(text, COLORS["status_warn"], ttl=30, small=True)

    def show_reader_status(self, ok: bool, error: str | None) -> None:
        self.status_icon.set_color(COLORS["status_ok"] if ok else COLORS["error"])
        if ok:
            self.add_message(f"● читаю чат с экрана. {self.setup_key} — настройка и выход",
                             COLORS["status_ok"], ttl=10, small=True)
        else:
            self.add_message(error or "не получается читать чат", COLORS["error"], ttl=60, small=True)

    def show_hotkey_problem(self, kind: str, problem: str) -> None:
        what = {"reply": "ответа", "setup": "настройки", "history": "прошлых переводов",
                "toggle": "выключения перевода"}.get(kind, kind)
        self.add_message(f"Горячая клавиша {what} не работает: {problem}", COLORS["error"], ttl=60, small=True)

    def show_reply_pending(self, text: str, target: str) -> None:
        pass  # подсказка «Перевожу…» уже в поле ввода

    def show_reply(self, translated: str, target: str) -> None:
        # Окно, откуда пришли, не забываем: фокус туда вернёт BaseUI._reply_ready сразу после этого.
        self.close_input(return_focus=False, forget_prev=False)
        self.add_message(f"→ {core.lang_name(target)}: {translated}", COLORS["me"])
        hint = "скопировано — в игре: Enter → Ctrl+V → Enter"
        if len(translated) > WOW_MAX_MESSAGE:
            hint += f" (длиннее {WOW_MAX_MESSAGE} символов — WoW обрежет)"
        self.add_message(hint, COLORS["muted"], ttl=10, small=True)

    def show_reply_error(self, error: str) -> None:
        self.translating = False
        self.entry.configure(state="normal")
        self.input_hint.configure(text=f"Не удалось перевести: {error}. Enter — ещё раз, Esc — отмена")

    def dump_text(self) -> str:
        return "\n".join(m.text for m in self.mirror_messages() + self.messages)


# ---------------------------------------------------------------------------
# Режим window: обычное окно поверх игры
# ---------------------------------------------------------------------------


class WindowUI(BaseUI):
    def __init__(self, root: tk.Tk, config: dict, engine: Engine, events: queue.Queue):
        super().__init__(root, config, engine, events)
        self.setup_mode = False
        self._build()
        root.update_idletasks()
        self.apply_capture_visibility()
        self.root.after(1000, self._refresh_reply_label)
        if not config.get("chat_region"):
            self.toggle_setup()

    def _build(self) -> None:
        c = COLORS
        size = int(self.config["font_size"])
        font = ("Segoe UI", size)
        small = ("Segoe UI", max(size - 2, 8))
        root = self.root
        root.title("Forever Translator")
        root.configure(bg=c["bg"])
        root.geometry(self.config["geometry"])
        root.minsize(320, 220)
        root.attributes("-topmost", True)
        root.attributes("-alpha", float(self.config["opacity"]))
        root.protocol("WM_DELETE_WINDOW", self.close)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=c["panel"], background=c["panel"],
                        foreground=c["fg"], arrowcolor=c["fg"])

        top = tk.Frame(root, bg=c["bg"])
        top.pack(fill="x", padx=8, pady=(6, 2))
        self.status_label = tk.Label(top, text="…", bg=c["bg"], fg=c["muted"], font=small, anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.reply_choice = ttk.Combobox(top, state="readonly", width=12, font=small,
                                         values=["Авто"] + [core.lang_name(code) for code in REPLY_LANGS])
        saved = self.config.get("reply_language", "auto")
        self.reply_choice.current(REPLY_LANGS.index(saved) + 1 if saved in REPLY_LANGS else 0)
        self.reply_choice.bind("<<ComboboxSelected>>", self._on_lang_changed)
        self.reply_choice.pack(side="right")
        self.reply_label = tk.Label(top, text="", bg=c["bg"], fg=c["lang"], font=small)
        self.reply_label.pack(side="right", padx=(0, 6))

        body = tk.Frame(root, bg=c["panel"])
        body.pack(fill="both", expand=True, padx=8, pady=4)
        self.log = tk.Text(body, bg=c["panel"], fg=c["fg"], font=font, wrap="word", relief="flat",
                           padx=8, pady=6, state="disabled", cursor="arrow", highlightthickness=0)
        scroll = tk.Scrollbar(body, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        for tag, color, tag_font in [("header", c["header"], small), ("lang", c["lang"], small),
                                     ("text", c["fg"], font), ("orig", c["muted"], (small[0], small[1], "italic")),
                                     ("me", c["me"], font), ("error", c["error"], small),
                                     ("muted", c["muted"], small)]:
            self.log.tag_configure(tag, foreground=color, font=tag_font)

        bottom = tk.Frame(root, bg=c["bg"])
        bottom.pack(fill="x", padx=8, pady=(2, 2))
        self.entry = tk.Entry(bottom, bg=c["panel"], fg=c["fg"], insertbackground=c["fg"], font=font,
                              relief="flat", highlightthickness=1, highlightbackground="#30344a",
                              highlightcolor=c["header"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.entry.bind("<Return>", self._on_enter)
        self.entry.bind("<Escape>", lambda _e: self.return_focus() or "break")
        self.entry.bind("<Tab>", lambda _e: self.cycle_reply_language() or "break")
        self.bind_history_keys(self.entry)
        tk.Button(bottom, text="Перевести", command=self._on_enter, bg=c["panel"], fg=c["fg"],
                  activebackground="#363a50", activeforeground=c["fg"], relief="flat", font=small,
                  padx=10).pack(side="right", padx=(6, 0))
        self.hint = tk.Label(root, bg=c["bg"], fg=c["muted"], font=small, anchor="w", justify="left")
        self.hint.pack(fill="x", padx=8, pady=(0, 6))
        self.on_hotkeys_changed()
        self._write([("Пиши ответ по-русски внизу и жми Enter — перевод попадёт в буфер обмена.\n", "muted")])

    def on_hotkeys_changed(self) -> None:
        self.hint.configure(text=f"{self.reply_key} — перейти сюда из игры, {self.setup_key} — область чата.  "
                                 f"В игре: Enter → Ctrl+V → Enter")

    def _write(self, parts: list[tuple[str, str]]) -> None:
        self.log.configure(state="normal")
        for text, tag in parts:
            self.log.insert("end", text, tag)
        line_count = int(self.log.index("end-1c").split(".")[0])
        if line_count > 800:
            self.log.delete("1.0", f"{line_count - 800}.0")
        self.log.configure(state="disabled")
        self.log.see("end")

    def _refresh_reply_label(self) -> None:
        self.on_reply_language_changed()
        self.root.after(1000, self._refresh_reply_label)

    def on_reply_language_changed(self) -> None:
        text = f"ответ: {self.reply_language_label()}"
        upcoming = self.next_reply_label()
        if upcoming:
            text += f"  (Tab — {upcoming})"
        self.reply_label.configure(text=text)

    def is_typing(self) -> bool:
        return bool(self.entry.get().strip())

    def _on_lang_changed(self, _event=None) -> None:
        index = self.reply_choice.current()
        self.config["reply_language"] = REPLY_LANGS[index - 1] if index > 0 else "auto"
        self.reply_override = None
        self.on_reply_language_changed()
        self.entry.focus_set()

    def _on_enter(self, _event=None) -> str:
        text = self.entry.get().strip()
        if text:
            self.remember_input(text)
            self.entry.delete(0, "end")
            self.send_reply(text)
        return "break"

    def open_input(self) -> None:
        self.root.deiconify()
        self.root.lift()
        force_foreground(self.hwnd())
        self.entry.focus_force()

    def toggle_input(self) -> None:
        if self.root.focus_get() is not None and self.prev_hwnd:
            self.return_focus()  # окно уже в фокусе — второе нажатие возвращает в игру
        else:
            self.open_input()

    def toggle_setup(self, return_focus: bool = True) -> None:
        self.setup_mode = not self.setup_mode
        if self.setup_mode:
            self.begin_region_setup()
        else:
            self.end_region_setup()
            if return_focus:
                self.return_focus_after_setup()

    def close(self) -> None:
        self.config["geometry"] = self.root.geometry()
        super().close()

    def show_incoming(self, line, result) -> None:
        timestamp, header = core.split_timestamp(line.header)
        prefix = f"{timestamp[:5]} " if timestamp else time.strftime("~%H:%M ")
        before, name, after = speaker_parts(header)
        color = channel_color(header)
        lang = f"  {(result.source_lang or '?').upper()}" if self.config.get("show_language", False) else ""
        self._write([(prefix, "muted"), (before, self._color_tag(color)),
                     (name, self._color_tag(self.engine.name_colors.get(core.header_key(header)) or color)),
                     (after, self._color_tag(color)), (f"{lang}\n", "lang"),
                     (f"{result.translated}\n", "text"), (f"{line.text}\n", "orig")])

    def _color_tag(self, color: str) -> str:
        self.log.tag_configure(color, foreground=color, font=("Segoe UI", max(int(self.config["font_size"]) - 2, 8)))
        return color

    def show_incoming_error(self, line, result) -> None:
        self._write([(f"{line.header}: {line.text}\n", "header"),
                     (f"не удалось перевести: {result.error}\n", "error")])

    def show_sent_seen(self) -> None:
        self._write([("✓ твоё сообщение ушло в чат\n", "muted")])

    def show_notice(self, text: str) -> None:
        self._write([(f"{text}\n", "error")])

    def show_reader_status(self, ok: bool, error: str | None) -> None:
        if ok:
            self.status_label.configure(text="● читаю чат с экрана", fg=COLORS["status_ok"])
        else:
            self.status_label.configure(text=f"○ {error}", fg=COLORS["status_warn"])

    def show_hotkey_problem(self, kind: str, problem: str) -> None:
        self._write([(f"Горячая клавиша не работает: {problem}\n", "error")])

    def show_reply_pending(self, text: str, target: str) -> None:
        self._write([(f"→ {core.lang_name(target)}: {text} …\n", "muted")])

    def show_reply(self, translated: str, target: str) -> None:
        parts = [(f"{translated}\n", "me"), ("скопировано — в игре: Enter → Ctrl+V → Enter\n", "muted")]
        if len(translated) > WOW_MAX_MESSAGE:
            parts.append((f"длиннее {WOW_MAX_MESSAGE} символов — WoW обрежет, лучше разбей на части\n", "error"))
        self._write(parts)

    def show_reply_error(self, error: str) -> None:
        self._write([(f"не удалось перевести ответ: {error}\n", "error")])

    def dump_text(self) -> str:
        return self.log.get("1.0", "end-1c")


# ---------------------------------------------------------------------------


def strong_ocr_selftest() -> str:
    """Сильное распознавание на настоящем снимке чата (models/selftest_chat.npz)."""
    try:
        import numpy as np
        import strong_ocr
        started = time.perf_counter()
        engine = strong_ocr.StrongOCR()
        loaded = time.perf_counter() - started
        sample = np.load(os.path.join(strong_ocr.model_dir(), "selftest_chat.npz"))["bgr"]
        started = time.perf_counter()
        lines = [line.text for line in engine.read_lines(sample)]
        took = time.perf_counter() - started
        expected = ["Tienes que rodear esta habitación", "приглашается в вашу группу"]
        missing = [text for text in expected if not any(text in line for line in lines)]
        if missing:
            return f"сильное распознавание (PP-OCR): ОШИБКА — не прочитано {missing}; прочитано: {lines}"
        return (f"сильное распознавание (PP-OCR): ок (загрузка {loaded:.1f} с, снимок чата {took * 1000:.0f} мс, "
                f"строк {len(lines)})")
    except Exception as exc:
        return f"сильное распознавание (PP-OCR): ОШИБКА {exc!r}"


def name_color_selftest() -> str:
    """Цвет ника на нарисованной строке: ошибка здесь остановила бы чтение чата целиком."""
    try:
        import ocr
        width, height, mage = 120, 16, (235, 199, 63, 255)  # BGRA: цвет мага
        dark, edge = (20, 20, 20, 255), (0, 0, 0, 255)
        letters = [edge, mage, mage, edge, dark, dark] * (width // 6)
        rows = [letters if 3 <= y < 13 else [dark] * width for y in range(height)]
        frame = ocr.Frame(width, height, bytearray(value for row in rows for pixel in row for value in pixel))
        color = ocr.name_color(frame, core.OcrLine("[Pablo]: hi", 0, width, 0, height, name_box=(0, width)))
        return "цвет ника: ок" if color == "#3fc7eb" else f"цвет ника: ОШИБКА ({color})"
    except Exception as exc:
        return f"цвет ника: ОШИБКА {exc!r}"


def chat_pipeline_selftest() -> str:
    """Разбор строк чата без сети: ловит модули, которых нет в сборке (как unicodedata в 1.5.41)."""
    try:
        samples = ["[Рейд] [Mariéus Chosen]: can yall go help summ pls", "[Pe] [Nyla Ember]: ty mage",
                   "[Arvel] wenчet: Tienes que", "Вы шепчете [Pablo]: hi", "[Добыча] Вы получаете предмет",
                   "[Группа] [Pablo]: WTB FS HR pst", "Лидер группы Brann Oakley : Guys"]
        for text in samples:
            header = core._repair_header(text.split(":")[0])
            core.classify_header(header)
            core.is_system_channel(header)
            core.is_own_whisper(header)
            _fold_name(header)
            body = text.split(":", 1)[-1]
            hidden = wowslang.protect_incoming(body)
            core.expand_abbreviations(body)
            core.glossary_lookup(body)
            core.fix_game_russian("моя нагрудная пластина", body)
            gemini.build_prompt(body, "ru", "auto", gemini.ChatContext(header=header, history=[]), True)
        if _fold_name("Mariéus Chosen") != "marieus chosen":
            return "разбор чата: ОШИБКА (ники с ударениями)"
        return "разбор чата: ок"
    except Exception as exc:
        return f"разбор чата: ОШИБКА {exc!r}"


def run_selftest() -> None:
    """Проверка без окон: распознавание, снимок экрана и Google. Итог — в selftest.txt рядом с программой."""
    report = [f"Forever Translator selftest {time.strftime('%Y-%m-%d %H:%M:%S')}"]
    try:
        import ocr
        windows = ocr.ScreenOCR("windows")
        report.append(f"OCR Windows: ок (русский: {'да' if windows.cyrillic else 'НЕТ'}, "
                      f"латиница: {windows.latin_tag or 'НЕТ'})")
        frame = ocr.grab((0, 0, 300, 150))
        report.append(f"снимок экрана и распознавание: ок, строк: {len(windows.read(frame))}")
    except Exception as exc:
        report.append(f"OCR Windows: ОШИБКА {exc!r}")
    report.append(strong_ocr_selftest())
    report.append(chat_pipeline_selftest())
    report.append(name_color_selftest())
    config = load_config()
    chain = core.ProviderChain(deepl_key_fn=lambda: str(config.get("deepl_key", "")).strip())
    working = 0
    for name in core.DEFAULT_PROVIDER_ORDER:
        title = core.PROVIDERS[name][0]
        if name == "deepl" and not chain.deepl_key_fn():
            report.append(f"переводчик {title}: не настроен (нет ключа)")
            continue
        try:
            translated, lang = chain.translate_with(name, "hola amigos, vamos", "ru", "auto")
            report.append(f"переводчик {title}: ок ({lang} → «{translated}»)")
            working += 1
        except Exception as exc:
            report.append(f"переводчик {title}: не отвечает ({exc!r})")
    if not working:
        report.append("переводчики: ОШИБКА — ни один не ответил (нет интернета?)")
    gemini_key = str(config.get("gemini_key", "")).strip()
    if gemini_key:
        try:
            report.append(f"Gemini: ок (модель {gemini.GeminiClient(lambda: gemini_key).check(gemini_key)})")
        except Exception as exc:
            report.append(f"Gemini: не отвечает ({exc})")
    else:
        report.append("Gemini: не настроен (нет ключа)")
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-transparentcolor", KEY_COLOR)
        canvas = tk.Canvas(root, bg=KEY_COLOR)
        canvas.create_text(10, 10, text="Группа · Pablo (ES): perdón", font=tkfont.Font(family="Segoe UI", size=11))
        ttk.Combobox(root, values=["Авто", "Español"]).current(1)
        root.update()
        root.destroy()
        report.append("окна (Tk): ок")
    except Exception as exc:
        report.append(f"окна (Tk): ОШИБКА {exc!r}")
    try:
        hkl = user32.GetKeyboardLayout(0)
        report.append(f"раскладка клавиатуры: ок ({hkl_label(hkl)})" if hkl else
                      "раскладка клавиатуры: Windows не ответила")
    except Exception as exc:
        report.append(f"раскладка клавиатуры: ОШИБКА {exc!r}")
    report.append(f"значок для трея: {'ок' if os.path.exists(resource_path('icon.ico')) else 'НЕ НАЙДЕН'}")
    try:
        ok = hashlib.sha256(b"abc").hexdigest().startswith("ba7816bf")
        report.append(f"контрольные суммы для обновлений: {'ок' if ok else 'ОШИБКА'}")
    except Exception as exc:
        report.append(f"контрольные суммы для обновлений: ОШИБКА {exc!r}")
    report.append(f"версия: {APP_VERSION}")
    with open(os.path.join(APP_DIR, "selftest.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report) + "\n")


def window_exe(hwnd: int) -> str:
    """Путь exe процесса, которому принадлежит окно."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        return buf.value if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel.CloseHandle(handle)


def quit_running_copy(only_dir: str | None = None) -> None:
    hwnd = user32.FindWindowW(TRAY_CLASS, None)
    if hwnd and only_dir and not installkit.same_dir(os.path.dirname(window_exe(hwnd)), only_dir):
        return  # работает другая копия (не из этой папки) — её не трогаем
    if hwnd:
        user32.PostMessageW(hwnd, WM_APP_QUIT, 0, 0)
        for _ in range(20):  # ждём, пока копия закроется и отпустит «замок»
            time.sleep(0.25)
            if not already_running():
                release_instance_lock()
                break


def run_uninstall(quiet: bool = False) -> None:
    """«Удалить» в Параметрах Windows: закрыть программу, убрать ярлыки, автозапуск, запись в «Приложениях»
    и папку установки. Настройки (ключи, рамки) по желанию остаются в %APPDATA% на случай переустановки."""
    if not installkit.looks_like_install(APP_DIR):
        if not quiet:
            message_box("Эта копия Forever Translator не установлена через установщик.\n\n"
                        "Чтобы удалить её, закрой программу (значок FT у часов → «Выход») и удали папку:\n" + APP_DIR)
        return
    keep = {"value": True}
    if not quiet:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        root = tk.Tk()
        apply_theme(root)
        try:
            root.iconbitmap(default=resource_path("icon.ico"))
        except tk.TclError:
            pass
        root.title("Удаление Forever Translator")
        root.configure(bg=COLORS["bg"])
        root.resizable(False, False)
        answer = {"go": False}
        box = tk.Frame(root, bg=COLORS["bg"])
        box.pack(fill="both", expand=True, padx=28, pady=(24, 18))
        tk.Label(box, text="Удалить Forever Translator?", bg=COLORS["bg"], fg=COLORS["fg"],
                 font=("Segoe UI Semibold", 15)).pack(anchor="w")
        tk.Label(box, text="Программа закроется, пропадут ярлыки, автозапуск и папка программы.",
                 bg=COLORS["bg"], fg=COLORS["muted"], font=("Segoe UI", 10)).pack(anchor="w", pady=(6, 14))
        keep_var = tk.BooleanVar(value=True)
        tk.Checkbutton(box, text="Сохранить настройки и ключи на случай, если поставишь снова", variable=keep_var,
                       bg=COLORS["bg"], fg=COLORS["fg"], selectcolor=COLORS["panel"], activebackground=COLORS["bg"],
                       activeforeground=COLORS["fg"], font=("Segoe UI", 10)).pack(anchor="w")
        buttons = tk.Frame(box, bg=COLORS["bg"])
        buttons.pack(fill="x", pady=(18, 0))

        def go() -> None:
            answer["go"] = True
            keep["value"] = keep_var.get()
            root.destroy()

        ttk.Button(buttons, text="Удалить", command=go, style="Accent.TButton").pack(side="right")
        ttk.Button(buttons, text="Отмена", command=root.destroy).pack(side="right", padx=(0, 8))
        root.update_idletasks()
        root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_reqwidth()) // 2}"
                      f"+{(root.winfo_screenheight() - root.winfo_reqheight()) // 3}")
        root.mainloop()
        if not answer["go"]:
            return
    quit_running_copy(only_dir=APP_DIR)
    if keep["value"]:
        try:
            installkit.backup_config(APP_DIR)
        except OSError:
            pass
    installkit.remove_shortcuts()
    installkit.set_autostart(APP_DIR, False)
    installkit.unregister()
    folder = APP_DIR
    installkit.schedule_removal(folder)  # папку удалит cmd, когда этот exe закроется
    if not quiet:
        message_box("Forever Translator удалён." + (" Настройки сохранены — при новой установке они вернутся."
                                                   if keep["value"] else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description="Переводчик чата WoW Forever")
    parser.add_argument("--mode", choices=["overlay", "window"], help="вид окна (по умолчанию — из config.json)")
    parser.add_argument("--selftest", action="store_true", help="проверить распознавание и Google, итог в selftest.txt")
    parser.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"Forever Translator {APP_VERSION}")
    parser.add_argument("--quit", action="store_true", help="закрыть запущенную копию (вместе со значком у часов)")
    parser.add_argument("--uninstall", action="store_true", help="удалить программу (кнопка «Удалить» в Windows)")
    parser.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.selftest:
        run_selftest()
        return

    if args.quit:
        quit_running_copy()
        return

    if args.uninstall:
        run_uninstall(quiet=args.quiet)
        return

    running = already_running()
    if running and args.after_update:  # старая версия ещё закрывается — подождём её
        for _ in range(40):
            time.sleep(0.5)
            running = already_running()
            if not running:
                break
    if running:
        message_box("Forever Translator уже запущен.\n\nЧтобы закрыть его: значок FT справа внизу у часов "
                    "→ «Выход».")
        return
    remove_old_executables()
    refresh_autostart()
    if FROZEN:
        installkit.set_display_version(APP_DIR, APP_VERSION)  # обновилась сама — новая версия и в «Приложениях»

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass

    config = load_config()
    save_config(config)

    events: queue.Queue = queue.Queue()
    engine = Engine(config, events)
    root = tk.Tk()
    install_layout_shortcuts(root)
    apply_theme(root)
    try:
        root.iconbitmap(default=resource_path("icon.ico"))
    except tk.TclError:
        pass
    ui_class = OverlayUI if (args.mode or config["mode"]) == "overlay" else WindowUI
    ui = ui_class(root, config, engine, events)
    root.update_idletasks()
    ui.hotkeys = HotkeyThread(ui.hotkey_list(), events, activate_hwnd=ui.hwnd())
    ui.hotkeys.start()
    ui.start_hotkey_gate()
    ui.tray = TrayIcon(events, ui.setup_key)
    ui.tray.start()
    engine.start()
    ui.tray.auto_update = bool(config.get("auto_update", True))
    ui.tray.channel_prefix = bool(config.get("reply_channel_prefix", True))
    ui.tray.reveal_on_hover = bool(config.get("reveal_on_hover", True))
    ui.tray.own_messages = str(config.get("own_messages", "off"))
    ui.tray.profanity = bool(config.get("profanity", True))
    ui.tray.translate_addons = bool(config.get("translate_addon_messages", False))
    ui.tray.skip_yells = bool(config.get("skip_yells", True))
    ui.tray.primary_provider = (config.get("translators") or core.DEFAULT_PROVIDER_ORDER)[0]
    ui.tray.translator_mode = config.get("translator_mode", "smart")
    ui.tray.deepl_key = str(config.get("deepl_key", ""))
    ui.tray.gemini_on = bool(config.get("use_gemini", True))
    ui.tray.gemini_key_set = bool(str(config.get("gemini_key", "")).strip())
    if args.after_update:
        ui.show_notice(f"Обновлено до версии {APP_VERSION}")
    ui.schedule_update_checks()
    root.mainloop()


if __name__ == "__main__":
    main()
