Модели распознавания текста для Forever Translator (работают офлайн, на этом компьютере).

PP-OCRv6_det_small.onnx            — поиск строк текста (PaddleOCR PP-OCRv6, детектор)
cyrillic_PP-OCRv5_rec_mobile.onnx  — чтение строк: кириллица + латиница (PaddleOCR PP-OCRv5)
PP-OCRv6_rec_small.onnx            — чтение строк: латиница с ударениями (PaddleOCR PP-OCRv6)
selftest_chat.npz                  — снимок чата WoW для самопроверки (--selftest)

Модели — PaddleOCR (https://github.com/PaddlePaddle/PaddleOCR), лицензия Apache License 2.0;
в формат ONNX переведены проектом RapidOCR (https://github.com/RapidAI/RapidOCR), Apache 2.0.
Запускаются через ONNX Runtime (Microsoft, лицензия MIT).
