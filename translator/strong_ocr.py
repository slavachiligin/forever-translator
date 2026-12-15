"""Сильное распознавание текста: модели PP-OCR (PaddleOCR, лицензия Apache-2.0) через onnxruntime.

Работает целиком на твоём компьютере, без интернета: картинка никуда не отправляется.
Читает мелкий текст и светлый фон заметно лучше встроенного распознавания Windows.

Как устроено:
  1) детектор (PP-OCRv6 det) рисует карту «где текст»; строки чата горизонтальные, поэтому
     полосы текста находим проекцией карты по строкам — OpenCV не нужен;
  2) каждую строку читает кириллическая модель (русский + латиница без особых букв);
     если в тексте сообщения нет русских букв, её же читает латинская модель (PP-OCRv6 rec:
     испанский, немецкий, французский… с ударениями) — дальше их склеивает core.merge_ocr;
  3) уже прочитанные строки запоминаются: строки чата между снимками почти не меняются,
     поэтому распознаются только новые — так программа не нагружает компьютер во время игры.
"""

from __future__ import annotations

import os
import re
import sys

import numpy as np
import onnxruntime as ort

import core

MODEL_FILES = {
    "det": "PP-OCRv6_det_small.onnx",
    "cyrillic": "cyrillic_PP-OCRv5_rec_mobile.onnx",
    "latin": "PP-OCRv6_rec_small.onnx",
}
MIN_CONFIDENCE = 0.5  # ниже — шум фона, а не текст


def model_dir() -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "models")


def missing_models() -> list[str]:
    return [name for name in MODEL_FILES.values() if not os.path.isfile(os.path.join(model_dir(), name))]


def resize_bilinear(img: np.ndarray, new_h: int, new_w: int) -> np.ndarray:
    """img: H×W×C float32. Билинейное масштабирование (как cv2.INTER_LINEAR)."""
    h, w = img.shape[:2]
    if (h, w) == (new_h, new_w):
        return img
    ys = np.clip((np.arange(new_h) + 0.5) * (h / new_h) - 0.5, 0, h - 1)
    xs = np.clip((np.arange(new_w) + 0.5) * (w / new_w) - 0.5, 0, w - 1)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    wy = (ys - y0).astype(np.float32)[:, None, None]
    wx = (xs - x0).astype(np.float32)[None, :, None]
    top = img[y0][:, x0] * (1 - wx) + img[y0][:, x1] * wx
    bottom = img[y1][:, x0] * (1 - wx) + img[y1][:, x1] * wx
    return top * (1 - wy) + bottom * wy


def _session(path: str, threads: int) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads  # немного потоков — чтобы не отнимать процессор у игры
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.log_severity_level = 3
    return ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])


# Результат чтения строки: (символы, уверенность, x центра каждого символа в долях ширины строки)
Reading = tuple[list[str], float, list[float]]


class Recognizer:
    """Распознавание одной строки (PP-OCR rec, CTC)."""

    HEIGHT = 48

    def __init__(self, path: str, threads: int):
        self.session = _session(path, threads)
        meta = self.session.get_modelmeta().custom_metadata_map
        self.chars = ["<blank>"] + meta["character"].splitlines() + [" "]
        self.input = self.session.get_inputs()[0].name

    def __call__(self, crop: np.ndarray) -> Reading:
        """crop: BGR float32 H×W×3."""
        h, w = crop.shape[:2]
        width = max(1, int(np.ceil(self.HEIGHT * w / max(1, h))))
        padded = max(width, 320)  # как в PaddleOCR: короткие строки дополняются до 320
        batch = np.zeros((1, 3, self.HEIGHT, padded), dtype=np.float32)
        resized = resize_bilinear(crop, self.HEIGHT, width)
        batch[0, :, :, :width] = ((resized / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)
        probs = self.session.run(None, {self.input: batch})[0][0]  # T×C
        steps = probs.shape[0]
        best = probs.argmax(axis=1)
        conf = probs.max(axis=1)
        chars, scores, positions, prev = [], [], [], 0
        for t in range(steps):
            k = int(best[t])
            if k != 0 and k != prev and k < len(self.chars):
                chars.append(self.chars[k])
                scores.append(float(conf[t]))
                positions.append(min(1.0, (t + 0.5) * padded / steps / width))
            prev = k
        return chars, (float(np.mean(scores)) if scores else 0.0), positions


class Detector:
    """Где на картинке строки текста: [(x0, y0, x1, y1)] сверху вниз."""

    def __init__(self, path: str, threads: int, scale: float = 2.0):
        self.session = _session(path, threads)
        self.input = self.session.get_inputs()[0].name
        self.scale = scale

    def __call__(self, img: np.ndarray) -> list[tuple[int, int, int, int]]:
        h, w = img.shape[:2]
        scale = min(self.scale, (1_400_000 / max(1, h * w)) ** 0.5)  # большой кусок экрана — мельче
        dh = max(32, int(round(h * scale / 32)) * 32)
        dw = max(32, int(round(w * scale / 32)) * 32)
        x = ((resize_bilinear(img, dh, dw) / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
        prob = self.session.run(None, {self.input: x})[0][0, 0]
        mask = prob > 0.3
        bands = self._bands(mask)
        sy, sx = h / dh, w / dw
        boxes = []
        for y0, y1 in bands:
            cols = np.flatnonzero(mask[y0:y1].any(axis=0))
            if cols.size == 0 or float(prob[y0:y1, cols[0]:cols[-1] + 1].max()) < 0.5:
                continue
            pad = 0.8 * (y1 - y0)  # карта детектора «сжата» к середине букв (unclip ≈ 1.6)
            box = (max(0, int((cols[0] - pad) * sx)), max(0, int((y0 - pad) * sy)),
                   min(w, int(np.ceil((cols[-1] + 1 + pad) * sx))), min(h, int(np.ceil((y1 + pad) * sy))))
            if box[2] - box[0] >= 6 and box[3] - box[1] >= 6:
                boxes.append(box)
        return boxes

    @staticmethod
    def _bands(mask: np.ndarray) -> list[tuple[int, int]]:
        """Полосы строк по проекции; слипшиеся соседние строки разрезаем по самому тонкому месту."""
        rows = mask.sum(axis=1)
        bands, start = [], None
        for y, count in enumerate(list(rows) + [0]):
            if count >= 2 and start is None:
                start = y
            elif count < 2 and start is not None:
                if y - start >= 2:
                    bands.append((start, y))
                start = None
        if len(bands) >= 2:
            median = float(np.median([b - a for a, b in bands]))
            result = []
            stack = list(reversed(bands))
            while stack:
                a, b = stack.pop()
                if b - a > 1.7 * median and median >= 3:
                    lo, hi = a + int(0.3 * (b - a)), b - int(0.3 * (b - a))
                    cut = lo + int(np.argmin(rows[lo:hi])) if hi > lo else (a + b) // 2
                    stack += [(cut + 1, b), (a, cut)]
                else:
                    result.append((a, b))
            bands = result
        return bands


def _text_mask(crop: np.ndarray) -> np.ndarray:
    """Самые яркие пиксели строки — середина букв (у WoW буквы ярче фона и обводки).
    Порог высокий, чтобы мир, движущийся за полупрозрачным чатом, в маску не попадал."""
    bright = crop.max(axis=2)
    return bright > max(190.0, float(np.percentile(bright, 50)) + 80.0)


def _cacheable(mask: np.ndarray, count: int) -> bool:
    """На очень светлом фоне маска почти пустая — по ней строки не различить, читаем заново."""
    return count >= max(30, 0.02 * mask.size)


def _mask_difference(a: np.ndarray, b: np.ndarray) -> int:
    """Сколько пикселей букв различается (со сдвигом до 1 пикселя: рамка строки может «дрогнуть»)."""
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    best = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            ay, by_ = max(0, dy), max(0, -dy)
            ax, bx = max(0, dx), max(0, -dx)
            hh, ww = h - abs(dy), w - abs(dx)
            if hh <= 0 or ww <= 0:
                continue
            diff = int(np.count_nonzero(a[ay:ay + hh, ax:ax + ww] ^ b[by_:by_ + hh, bx:bx + ww]))
            best = diff if best is None else min(best, diff)
    return best if best is not None else 1 << 30


class LineCache:
    """Уже прочитанные строки: та же картинка букв → тот же текст, без нового распознавания."""

    def __init__(self, size: int = 120):
        self.size = size
        self.items: list[tuple[np.ndarray, int, object]] = []  # (маска, пикселей букв, результат)

    def get(self, mask: np.ndarray):
        count = int(np.count_nonzero(mask))
        if not _cacheable(mask, count):
            return None
        h, w = mask.shape
        for index, (other, other_count, value) in enumerate(self.items):
            if abs(other.shape[0] - h) > 2 or abs(other.shape[1] - w) > 3:
                continue
            if abs(other_count - count) > max(6, 0.05 * count):
                continue
            # одна другая буква — это 10+ пикселей; шум фона — 0–2
            if _mask_difference(mask, other) <= max(3, int(0.003 * count)):
                self.items.insert(0, self.items.pop(index))
                return value
        return None

    def put(self, mask: np.ndarray, value) -> None:
        count = int(np.count_nonzero(mask))
        if not _cacheable(mask, count):
            return
        self.items.insert(0, (mask, count, value))
        del self.items[self.size:]


_CYR_RE = re.compile(r"[А-Яа-яЁё]")
_LAT_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")


def needs_latin(text: str) -> bool:
    """Текст сообщения — латиница? Тогда его лучше прочитает латинская модель (é, ñ, ü…)."""
    body = text.split(": ", 1)[1] if ": " in text else text
    cyr, lat = len(_CYR_RE.findall(body)), len(_LAT_RE.findall(body))
    return lat > 0 and cyr <= 0.3 * (cyr + lat)


def latin_is_better(cyr: Reading, lat: Reading) -> bool:
    """Стоит ли брать латинское прочтение строки. На узком шрифте WoW латинская модель иногда
    теряет буквы («heilige Scheiße» → «hlig Scheß») — тогда она и менее уверена, и короче;
    на светлом фоне, наоборот, латинская заметно увереннее и точнее кириллической."""
    cyr_letters = sum(1 for ch in cyr[0] if ch.strip())
    lat_letters = sum(1 for ch in lat[0] if ch.strip())
    if cyr[1] >= lat[1] + 0.05:
        return False
    if lat_letters < 0.85 * cyr_letters and cyr[1] >= lat[1] - 0.03:
        return False
    return True


def reading_to_words(reading: Reading, box: tuple[int, int, int, int]) -> list[core.OcrWord]:
    chars, confidence, positions = reading
    if confidence < MIN_CONFIDENCE or not chars:
        return []
    x0, y0, x1, y1 = box
    width = x1 - x0
    steps = [b - a for a, b in zip(positions, positions[1:]) if b > a]
    char_w = (float(np.median(steps)) * width) if steps else (y1 - y0) * 0.5
    words, current = [], []
    for ch, pos in list(zip(chars, positions)) + [(" ", 1.0)]:
        if ch == " ":
            if current:
                left = x0 + current[0][1] * width - char_w / 2
                right = x0 + current[-1][1] * width + char_w / 2
                words.append(core.OcrWord("".join(c for c, _ in current), left, y0, right - left, y1 - y0))
            current = []
        else:
            current.append((ch, pos))
    return words


class StrongOCR:
    """Не потокобезопасен: создавать и вызывать из одного потока."""

    name = "PP-OCR"

    def __init__(self, threads: int | None = None):
        missing = missing_models()
        if missing:
            raise FileNotFoundError(f"нет файлов моделей: {', '.join(missing)}")
        threads = threads or (2 if (os.cpu_count() or 2) >= 4 else 1)
        folder = model_dir()
        self.detector = Detector(os.path.join(folder, MODEL_FILES["det"]), threads)
        self.cyrillic = Recognizer(os.path.join(folder, MODEL_FILES["cyrillic"]), threads)
        self.latin = Recognizer(os.path.join(folder, MODEL_FILES["latin"]), threads)
        self.cache = LineCache()
        self.stats = {"lines": 0, "recognized": 0}

    def _read_line(self, crop: np.ndarray) -> tuple[Reading, Reading | None]:
        mask = _text_mask(crop)
        cached = self.cache.get(mask)
        if cached is not None:
            return cached
        self.stats["recognized"] += 1
        cyr = self.cyrillic(crop)
        lat = self.latin(crop) if needs_latin("".join(cyr[0])) else None
        self.cache.put(mask, (cyr, lat))
        return cyr, lat

    def read_lines(self, bgr: np.ndarray) -> list[core.OcrLine]:
        """bgr: H×W×3 uint8 → строки текста сверху вниз. Русское и латинское прочтения склеиваются
        по каждой строке отдельно: какие слова к какой строке относятся, детектор уже знает
        (перегруппировка по высоте, как для распознавания Windows, иногда сливала соседние строки)."""
        img = bgr.astype(np.float32)
        result = []
        for box in self.detector(img):
            x0, y0, x1, y1 = box
            self.stats["lines"] += 1
            cyr, lat = self._read_line(img[y0:y1, x0:x1])
            cyr_words = reading_to_words(cyr, box)
            lat_words = reading_to_words(lat, box) if lat is not None else []
            if cyr_words and lat_words and not latin_is_better(cyr, lat):
                lat_words = []  # латинская модель потеряла буквы — берём кириллическое прочтение
            if not cyr_words and not lat_words:
                continue
            text = core.fix_mixed_scripts(core.merge_line(cyr_words, lat_words))
            if text:
                result.append(core.OcrLine(text, x0, x1, y0, y1,
                                           name_box=core.name_box(cyr_words) or core.name_box(lat_words)))
        return result

    def read_words(self, bgr: np.ndarray) -> tuple[list[list[core.OcrWord]], list[list[core.OcrWord]]]:
        """bgr: H×W×3 uint8 → (слова кириллической модели по строкам, слова латинской)."""
        img = bgr.astype(np.float32)
        cyr_lines, lat_lines = [], []
        for box in self.detector(img):
            x0, y0, x1, y1 = box
            self.stats["lines"] += 1
            cyr, lat = self._read_line(img[y0:y1, x0:x1])
            words = reading_to_words(cyr, box)
            if words:
                cyr_lines.append(words)
            if lat is not None:
                words = reading_to_words(lat, box)
                if words:
                    lat_lines.append(words)
        return cyr_lines, lat_lines
