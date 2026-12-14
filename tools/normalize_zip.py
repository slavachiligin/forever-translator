"""Пересобирает zip с постоянными датами и порядком файлов: одинаковое содержимое → одинаковые байты.

PyInstaller при каждой сборке пишет в _internal/base_library.zip текущие даты, и файл
«меняется», хотя внутри то же самое. Без этого каждое обновление тянуло бы его заново.

    python tools/normalize_zip.py dist/ForeverTranslator/_internal/base_library.zip
"""

import sys
import zipfile

FIXED_DATE = (2020, 1, 1, 0, 0, 0)


def normalize(path: str) -> None:
    with zipfile.ZipFile(path) as source:
        entries = [(info, source.read(info.filename)) for info in source.infolist()]
    entries.sort(key=lambda item: item[0].filename)
    with zipfile.ZipFile(path, "w") as target:
        for info, data in entries:
            fixed = zipfile.ZipInfo(info.filename, date_time=FIXED_DATE)
            fixed.compress_type = info.compress_type
            fixed.external_attr = info.external_attr
            target.writestr(fixed, data)


if __name__ == "__main__":
    for zip_path in sys.argv[1:]:
        normalize(zip_path)
        print("normalized", zip_path)
