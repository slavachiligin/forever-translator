"""Архив для ручной раздачи: папка ForeverTranslator (exe + _internal) и инструкция внутри неё.

    python tools/make_zip.py dist/ForeverTranslator docs/Инструкция.txt dist/ForeverTranslator.zip

Пути внутри архива — через «/», без служебных файлов (config.json, журналы, selftest.txt).
"""

import os
import sys
import zipfile

SKIP_TOP = {"config.json", "selftest.txt", "activity.log", "translator.log", "last_capture.png", "last_ocr.txt"}


def make_zip(folder: str, instruction: str, target: str) -> int:
    top = os.path.basename(os.path.normpath(folder))
    count = 0
    tmp = target + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for root, dirs, names in os.walk(folder):
            dirs.sort()
            for name in sorted(names):
                path = os.path.join(root, name)
                rel = os.path.relpath(path, folder).replace("\\", "/")
                if rel in SKIP_TOP or rel.startswith(".update/") or ".old-" in name:
                    continue
                archive.write(path, f"{top}/{rel}")
                count += 1
        archive.write(instruction, f"{top}/{os.path.basename(instruction)}")
    os.replace(tmp, target)
    return count + 1


if __name__ == "__main__":
    total = make_zip(*sys.argv[1:4])
    print(f"{sys.argv[3]}: {total} файлов, {os.path.getsize(sys.argv[3]) / 1048576:.1f} МБ")
