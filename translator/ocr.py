"""Снимок области экрана и распознавание текста.

Снимок делается напрямую через Windows (GDI), без Pillow.
Распознавание:
  * основное — strong_ocr (модели PP-OCR, офлайн): читает мелкий текст и светлый фон;
  * запасное — встроенное в Windows: русский и латинский движки (португальский, иначе
    английский). Включается, если модели не загрузились, или "ocr_engine": "windows".
Результаты двух прочтений (русского и латинского) склеивает core.merge_ocr.
"""

from __future__ import annotations

import asyncio
import ctypes
import struct
import zlib
from ctypes import wintypes
from dataclasses import dataclass

from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

import core

LATIN_LANGS = ["pt-PT", "pt-BR", "es-ES", "fr-FR", "de-DE", "en-US", "en-GB"]


# ---------------------------------------------------------------------------
# Снимок экрана
# ---------------------------------------------------------------------------


@dataclass
class Frame:
    """Картинка в памяти: пиксели BGRA построчно сверху вниз."""
    width: int
    height: int
    bgra: bytearray

    def fill_rect(self, x: int, y: int, w: int, h: int, value: int = 0) -> None:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes([value, value, value, 255]) * (x1 - x0)
        for yy in range(y0, y1):
            start = (yy * self.width + x0) * 4
            self.bgra[start:start + len(row)] = row


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


_user32 = ctypes.WinDLL("user32")
_gdi32 = ctypes.WinDLL("gdi32")
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = ctypes.c_void_p
_user32.ReleaseDC.argtypes = [wintypes.HWND, ctypes.c_void_p]
_gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
_gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
_gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
_gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
_gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_gdi32.SelectObject.restype = ctypes.c_void_p
_gdi32.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
_gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.UINT]
_gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
_gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000


def grab(region: tuple[int, int, int, int]) -> Frame:
    x, y, w, h = region
    screen = _user32.GetDC(None)
    memory = _gdi32.CreateCompatibleDC(screen)
    bitmap = _gdi32.CreateCompatibleBitmap(screen, w, h)
    old = _gdi32.SelectObject(memory, bitmap)
    try:
        _gdi32.BitBlt(memory, 0, 0, w, h, screen, x, y, SRCCOPY | CAPTUREBLT)
        header = _BitmapInfoHeader(biSize=ctypes.sizeof(_BitmapInfoHeader), biWidth=w, biHeight=-h,
                                   biPlanes=1, biBitCount=32, biCompression=0)
        buffer = ctypes.create_string_buffer(w * h * 4)
        _gdi32.GetDIBits(memory, bitmap, 0, h, buffer, ctypes.byref(header), 0)
    finally:
        _gdi32.SelectObject(memory, old)
        _gdi32.DeleteObject(bitmap)
        _gdi32.DeleteDC(memory)
        _user32.ReleaseDC(None, screen)
    data = bytearray(buffer.raw)
    data[3::4] = b"\xff" * (w * h)  # непрозрачные пиксели
    return Frame(w, h, data)


def save_png(frame: Frame, path: str) -> None:
    w, h = frame.width, frame.height
    rgba = bytearray(len(frame.bgra))
    rgba[0::4] = frame.bgra[2::4]
    rgba[1::4] = frame.bgra[1::4]
    rgba[2::4] = frame.bgra[0::4]
    rgba[3::4] = frame.bgra[3::4]
    stride = w * 4
    raw = b"".join(b"\x00" + bytes(rgba[i * stride:(i + 1) * stride]) for i in range(h))

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                 + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def text_color(frame: Frame, line: core.OcrLine) -> tuple[int, int, int] | None:
    """Средний цвет самых ярких пикселей строки — это буквы (обводка и фон темнее).

    Ник не в счёт: он цвета класса, и белый ник жреца ярче оранжевого текста рейда — строка
    считалась «белой», и её переносы (они цвета канала) не приклеивались к сообщению."""
    x0, y0 = max(0, int(line.left)), max(0, int(line.top))
    x1, y1 = min(frame.width, int(line.right) + 1), min(frame.height, int(line.bottom) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    spans = [(x0, x1)]
    if line.name_box is not None:
        name0, name1 = int(line.name_box[0]), int(line.name_box[1]) + 1
        rest = [(a, b) for a, b in ((x0, min(x1, name0)), (max(x0, name1), x1)) if b - a >= 4]
        if rest:
            spans = rest
    pixels = []
    data, width = frame.bgra, frame.width
    for yy in range(y0, y1):
        for a, b in spans:
            start, end = (yy * width + a) * 4, (yy * width + b) * 4
            for i in range(start, end, 8):  # каждый второй пиксель — хватает и быстрее
                b_, g, r = data[i], data[i + 1], data[i + 2]
                pixels.append((r + g + b_, r, g, b_))
    if not pixels:
        return None
    pixels.sort(reverse=True)
    top = pixels[:max(1, len(pixels) // 8)]
    return (sum(p[1] for p in top) // len(top), sum(p[2] for p in top) // len(top),
            sum(p[3] for p in top) // len(top))


# Цвета классов WoW — ими игра красит ники в чате.
CLASS_COLORS = ("#c69b6d", "#f48cba", "#aad372", "#fff468", "#ffffff", "#0070dd", "#3fc7eb", "#8788ee", "#ff7c0a")
# Цвета каналов. Если ник такого цвета, значит, цвета классов в этом канале выключены.
# Рейда нет: он неотличим от друида, да и раскрасится ник тем же цветом.
PLAIN_NAME_COLORS = ("#aaaaff", "#76c8ff", "#ff80ff", "#40ff40", "#ff4040", "#ff4709")
NAME_COLOR_TOLERANCE = 40  # насколько точка может отличаться от цвета класса (сглаживание букв)
NAME_COLOR_MIN_SHARE = 0.02  # меньше такой доли точек — это не буквы, а случайный фон
NAME_BACKGROUND_SHARE = 0.1  # такая доля точек вне букв — это уже цвет фона
NAME_EDGE_CONTRAST = 45  # рядом с точкой буквы (до 3 точек вбок) есть обводка — темнее хотя бы на столько


def name_color(frame: Frame, line: core.OcrLine) -> str | None:
    """Цвет ника в строке чата: к какому цвету класса ближе всего точки его букв.
    «» — ник цвета канала, None — не понять (или нет numpy)."""
    if line.name_box is None:
        return None
    try:
        import numpy as np
    except ImportError:
        return None
    x0, x1 = max(0, int(line.name_box[0])), min(frame.width, int(line.name_box[1]) + 1)
    y0, y1 = max(0, int(line.top)), min(frame.height, int(line.bottom) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    pixels = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4)[y0:y1, x0:x1, 2::-1]
    pixels = pixels.astype(np.int32)
    # Точки букв: у тонкой линии рядом всегда тёмная обводка. Ровный фон её не имеет.
    light = pixels.sum(axis=2) // 3
    darkest = light.copy()
    for shift in (1, 2, 3):
        darkest[:, shift:] = np.minimum(darkest[:, shift:], light[:, :-shift])
        darkest[:, :-shift] = np.minimum(darkest[:, :-shift], light[:, shift:])
    letters = (light - darkest >= NAME_EDGE_CONTRAST).ravel()
    palette = CLASS_COLORS + PLAIN_NAME_COLORS
    colors = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in palette], dtype=np.int32)
    distance = ((pixels.reshape(-1, 1, 3) - colors[None, :, :]) ** 2).sum(axis=2)
    nearest = distance.argmin(axis=1)
    close = distance.min(axis=1) <= NAME_COLOR_TOLERANCE ** 2
    votes = np.bincount(nearest[letters & close], minlength=len(palette))
    # Песок похож на цвет воина, снег — на жреца, и в просветах между буквами они тоже голосуют.
    # Цвет, который есть и там, где букв нет, берём, только если другого не нашлось.
    flat = ~letters
    around = np.bincount(nearest[flat & close], minlength=len(palette)) / max(1, int(flat.sum()))
    enough = max(8, NAME_COLOR_MIN_SHARE * light.size)
    clean = np.where(around < NAME_BACKGROUND_SHARE, votes, 0)
    best = int((clean if clean.max() >= enough else votes).argmax())
    if votes[best] < enough:
        return None
    return palette[best] if best < len(CLASS_COLORS) else ""


# ---------------------------------------------------------------------------
# Распознавание
# ---------------------------------------------------------------------------


def _to_bitmap(frame: Frame) -> SoftwareBitmap:
    writer = DataWriter()
    writer.write_bytes(bytes(frame.bgra))
    return SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, frame.width, frame.height, BitmapAlphaMode.PREMULTIPLIED)


def _engine(tag: str):
    language = Language(tag)
    if not OcrEngine.is_language_supported(language):
        return None
    return OcrEngine.try_create_from_language(language)


class ScreenOCR:
    """Не потокобезопасен: создавать и вызывать из одного потока.

    engine: "auto" — сильное распознавание (PP-OCR), а если не запустилось — Windows;
            "windows" — только встроенное в Windows."""

    def __init__(self, engine: str = "auto"):
        self.strong = None
        self.strong_error: str | None = None
        self.cyrillic = self.latin = None
        self.latin_tag = None
        self._loop = None
        if engine != "windows":
            try:
                import strong_ocr
                self.strong = strong_ocr.StrongOCR()
            except Exception as exc:  # нет моделей, не загрузился onnxruntime… — работаем по-старому
                self.strong_error = f"{type(exc).__name__}: {exc}"
        if self.strong is None:
            self._init_windows()

    @property
    def engine_name(self) -> str:
        return "PP-OCR" if self.strong else "Windows"

    def _init_windows(self) -> None:
        self._loop = asyncio.new_event_loop()
        self.cyrillic = _engine("ru")
        self.latin = None
        self.latin_tag = None
        for tag in LATIN_LANGS:
            self.latin = _engine(tag)
            if self.latin:
                self.latin_tag = tag
                break
        if not self.cyrillic and not self.latin:
            raise RuntimeError("в Windows не установлено ни одного языка распознавания текста")

    def _recognize(self, engine, bitmap) -> list[list[core.OcrWord]]:
        if engine is None:
            return []
        result = self._loop.run_until_complete(engine.recognize_async(bitmap))
        lines = []
        for line in result.lines:
            words = []
            for word in line.words:
                rect = word.bounding_rect
                words.append(core.OcrWord(word.text, rect.x, rect.y, rect.width, rect.height))
            if words:
                lines.append(words)
        return lines

    def _read_strong(self, frame: Frame) -> list[core.OcrLine]:
        import numpy as np
        bgr = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4)[..., :3]
        return self.strong.read_lines(bgr)

    def read(self, frame: Frame) -> list[core.OcrLine]:
        if self.strong is not None:
            try:
                lines = self._read_strong(frame)
            except Exception as exc:
                # сломалось посреди работы — дальше читаем распознаванием Windows
                self.strong_error = f"{type(exc).__name__}: {exc}"
                self.strong = None
                self._init_windows()
                raise
        else:
            bitmap = _to_bitmap(frame)
            lines = core.merge_ocr(self._recognize(self.cyrillic, bitmap), self._recognize(self.latin, bitmap))
        for line in lines:
            line.color = text_color(frame, line)
            try:
                line.name_color = name_color(frame, line)
            except Exception:
                line.name_color = None  # ник будет цвета канала — это не повод не прочитать чат
        return lines
