"""Картинка и файлы из буфера обмена Windows — для окна «Сообщить о проблеме» (Ctrl+V).

Скриншот (Win+Shift+S, Print Screen, «Копировать изображение» в браузере) лежит в буфере как
картинка: формат «PNG» (браузеры, «Ножницы») и/или CF_DIB (почти все программы). Скопированные
в Проводнике файлы — CF_HDROP. PIL в сборку не входит, поэтому DIB → PNG кодируется здесь.
"""

from __future__ import annotations

import struct
import sys
import time
import zlib

CF_DIB, CF_HDROP, CF_DIBV5 = 8, 15, 17
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)


def encode_png_rgb(rows: bytes, width: int, height: int) -> bytes:
    """rows — height строк по width*3 байт (RGB), сверху вниз."""
    try:
        import numpy as np
        pixels = np.frombuffer(rows, dtype=np.uint8, count=width * height * 3).reshape(height, width * 3)
        filtered = pixels.copy()
        filtered[:, 3:] = pixels[:, 3:] - pixels[:, :-3]  # фильтр Sub: скриншоты сжимаются заметно лучше
        raw = np.concatenate([np.ones((height, 1), dtype=np.uint8), filtered], axis=1).tobytes()
    except ImportError:
        stride = width * 3
        raw = b"".join(b"\x00" + rows[y * stride:(y + 1) * stride] for y in range(height))
    return (PNG_SIGNATURE + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(raw, 6)) + _png_chunk(b"IEND", b""))


def png_size(png: bytes) -> tuple[int, int] | None:
    if not png.startswith(PNG_SIGNATURE) or png[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", png[16:24])


def _dib_rgb(dib: bytes) -> tuple[bytes, int, int]:
    """Пиксели DIB (24 или 32 бита на точку, без сжатия) → RGB сверху вниз."""
    header_size = struct.unpack_from("<I", dib, 0)[0]
    width, height, _planes, bits, compression = struct.unpack_from("<iiHHI", dib, 4)
    if bits not in (24, 32) or compression not in (0, 3) or width <= 0 or height == 0:
        raise ValueError(f"формат картинки не поддерживается ({bits} бит, сжатие {compression})")
    colors_used = struct.unpack_from("<I", dib, 32)[0] if header_size >= 36 else 0
    offset = header_size + colors_used * 4
    if compression == 3 and header_size == 40:
        offset += 12  # маски цветов идут сразу после короткого заголовка
    rows, bpp = abs(height), bits // 8
    stride = (width * bits + 31) // 32 * 4
    data = dib[offset:offset + stride * rows]
    if len(data) < stride * rows:
        raise ValueError("картинка в буфере обрезана")
    try:
        import numpy as np
        pixels = np.frombuffer(data, dtype=np.uint8).reshape(rows, stride)[:, :width * bpp].reshape(rows, width, bpp)
        rgb = pixels[:, :, 2::-1]  # BGR(A) → RGB
        if height > 0:
            rgb = rgb[::-1]  # обычный DIB хранится снизу вверх
        return np.ascontiguousarray(rgb).tobytes(), width, rows
    except ImportError:
        out = bytearray()
        order = range(rows - 1, -1, -1) if height > 0 else range(rows)
        for y in order:
            line = data[y * stride:y * stride + width * bpp]
            for x in range(0, len(line), bpp):
                out += bytes((line[x + 2], line[x + 1], line[x]))
        return bytes(out), width, rows


def _halve(rgb: bytes, width: int, height: int) -> tuple[bytes, int, int]:
    import numpy as np
    pixels = np.frombuffer(rgb, dtype=np.uint8).reshape(height, width, 3)
    h2, w2 = height // 2, width // 2
    small = pixels[:h2 * 2, :w2 * 2].reshape(h2, 2, w2, 2, 3).mean(axis=(1, 3)).astype(np.uint8)
    return small.tobytes(), w2, h2


def dib_to_png(dib: bytes, max_bytes: int | None = None) -> bytes:
    """DIB → PNG. Если PNG больше max_bytes, картинка уменьшается вдвое, пока не влезет."""
    rgb, width, height = _dib_rgb(dib)
    png = encode_png_rgb(rgb, width, height)
    while max_bytes and len(png) > max_bytes and width > 400:
        try:
            rgb, width, height = _halve(rgb, width, height)
        except ImportError:
            break
        png = encode_png_rgb(rgb, width, height)
    return png


# ---------------------------------------------------------------------------
# Буфер обмена (только Windows)
# ---------------------------------------------------------------------------

def _api():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    return ctypes, user32, kernel32, shell32


def _global_bytes(ctypes, kernel32, handle) -> bytes:
    if not handle:
        return b""
    size = kernel32.GlobalSize(handle)
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        return b""
    try:
        return ctypes.string_at(pointer, size)
    finally:
        kernel32.GlobalUnlock(handle)


def read_clipboard(max_image_bytes: int | None = None) -> tuple[str, object] | tuple[None, None]:
    """("files", [пути]) — скопированные файлы; ("image", png) — картинка; (None, None) — ни того ни другого
    (в буфере текст — его вставит само поле ввода)."""
    if sys.platform != "win32":
        return None, None
    ctypes, user32, kernel32, shell32 = _api()
    for _attempt in range(10):  # буфер может на миг держать другая программа
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return None, None
    try:
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            drop = user32.GetClipboardData(CF_HDROP)
            if drop:
                count = shell32.DragQueryFileW(drop, 0xFFFFFFFF, None, 0)
                paths = []
                for index in range(count):
                    length = shell32.DragQueryFileW(drop, index, None, 0)
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    shell32.DragQueryFileW(drop, index, buffer, length + 1)
                    paths.append(buffer.value)
                if paths:
                    return "files", paths
        png_format = user32.RegisterClipboardFormatW("PNG")
        if png_format and user32.IsClipboardFormatAvailable(png_format):
            png = _global_bytes(ctypes, kernel32, user32.GetClipboardData(png_format))
            if png.startswith(PNG_SIGNATURE) and (not max_image_bytes or len(png) <= max_image_bytes):
                return "image", png
        for fmt in (CF_DIBV5, CF_DIB):
            if user32.IsClipboardFormatAvailable(fmt):
                dib = _global_bytes(ctypes, kernel32, user32.GetClipboardData(fmt))
                if dib:
                    return "image", dib_to_png(dib, max_image_bytes)
        return None, None
    finally:
        user32.CloseClipboard()
