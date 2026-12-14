# Third-party components

Forever Translator bundles the following open-source components. No proprietary components are included.

| Component | Used for | License |
|---|---|---|
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) PP-OCRv6 / PP-OCRv5 models (`translator/models/*.onnx`) | offline text recognition of the game chat | Apache License 2.0 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) ONNX conversions of the PaddleOCR models | model format | Apache License 2.0 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | running the OCR models | MIT |
| [NumPy](https://numpy.org/) | image arrays | BSD 3-Clause |
| [PyWinRT](https://github.com/pywinrt/pywinrt) (`winrt-*` packages) | access to the built-in Windows OCR API | MIT |
| [Python](https://www.python.org/) runtime and standard library, Tcl/Tk | application runtime and UI | PSF License, Tcl/Tk License |
| [PyInstaller](https://pyinstaller.org/) bootloader | packaging the executable | GPL 2.0 with the bootloader exception |

Online services are used only for translation, and only when the program runs:
Yandex Translate, Google Translate, MyMemory, DeepL and Google Gemini (with the user's own key).
