"""Первый запуск версии из Microsoft Store (у неё нет установщика с вопросами).

Шаг 1 — что программа делает, что и куда отправляет; без согласия она не запускается.
Шаг 2 — живой пример: иностранный чат с переводом и ответ, который попадает в буфер обмена.
"""

from __future__ import annotations

import threading
import tkinter as tk

PRIVACY_URL = "https://translator.chilldevs.com/privacy.html"

# выдуманные реплики: (канал, имя, текст, цвет канала в игре)
EXAMPLE = [
    ("Группа", "Pablo", "¿Alguien sabe dónde está el jefe?", "#aaaaff"),
    ("Гильдия", "Lena", "Brauchen wir noch einen Heiler?", "#40ff40"),
    ("Шёпот", "Marc", "Merci pour le groupe, à demain !", "#ff80ff"),
]
REPLY_EXAMPLE = "Привет! Возьмёте меня в группу?"


class Welcome:
    """helpers: colors, translate(text, target) → (перевод, ошибка), open_url, hotkeys (ответ, окна, выключатель)."""

    def __init__(self, root: tk.Tk, helpers: dict):
        self.root, self.h, self.c = root, helpers, helpers["colors"]
        self.accepted = False
        self.scale = root.winfo_fpixels("1i") / 96  # масштаб экрана Windows: 125 %, 150 %…
        self.stats = tk.BooleanVar(root, value=False)  # статистика — только если человек сам включил
        root.title("Forever Translator")
        root.configure(bg=self.c["bg"])
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.page: tk.Frame | None = None
        self.show_consent()

    # --- детали --------------------------------------------------------------

    def _new_page(self, title: str, subtitle: str) -> tk.Frame:
        if self.page is not None:
            self.page.destroy()
        self.page = tk.Frame(self.root, bg=self.c["bg"])
        self.page.pack(fill="both", expand=True, padx=28, pady=(22, 18))
        self._label(title, font=("Segoe UI Semibold", 16))
        self._label(subtitle, color="muted", pady=(4, 14))
        return self.page

    def _label(self, text: str, color: str = "fg", font=("Segoe UI", 10), pady=0, parent=None) -> tk.Label:
        parent = parent or self.page
        label = tk.Label(parent, text=text, bg=parent.cget("bg"), fg=self.c[color], font=font, anchor="w",
                         justify="left", wraplength=round(500 * self.scale))
        label.pack(fill="x", pady=pady)
        return label

    def _button(self, parent: tk.Misc, text: str, command, accent: bool = False) -> tk.Button:
        button = tk.Button(parent, text=text, command=command, relief="flat", fg="#ffffff" if accent else self.c["fg"],
                           bg=self.c["accent"] if accent else "#2a2d3d", activebackground="#363a50",
                           activeforeground="#ffffff", font=("Segoe UI", 10), padx=14, pady=3, cursor="hand2")
        button.pack(side="right", padx=(8, 0))
        return button

    def _card(self) -> tk.Frame:
        card = tk.Frame(self.page, bg=self.c["panel"], padx=14, pady=10)
        card.pack(fill="x", pady=(0, 12))
        return card

    def _center(self) -> None:
        self.root.update_idletasks()
        width, height = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        self.root.geometry(f"+{(self.root.winfo_screenwidth() - width) // 2}"
                           f"+{max(0, (self.root.winfo_screenheight() - height) // 3)}")

    # --- шаг 1: согласие -------------------------------------------------------

    def show_consent(self) -> None:
        self._new_page("Переводчик чата World of Warcraft",
                       "Показывает перевод иностранных сообщений поверх чата игры и переводит твои ответы. "
                       "Для работы нужна игра; пример можно посмотреть и без неё.")
        card = self._card()
        self._label("Что уходит в интернет", font=("Segoe UI Semibold", 10), parent=card)
        for line in ("•  Текст иностранных сообщений из чата вместе с именами, которые в нём встретились, и твои "
                     "ответы — сервису перевода: Яндекс, Google или MyMemory. DeepL и Gemini — только если "
                     "добавишь свой ключ.",
                     "•  Снимки экрана остаются на компьютере: текст распознаётся на нём же.",
                     "•  Перевод можно выключить, а согласие отозвать в любой момент: меню у часов → "
                     "«Ещё настройки»."):
            self._label(line, color="muted", pady=(5, 0), parent=card)
        tk.Checkbutton(self.page, variable=self.stats, bg=self.c["bg"], fg=self.c["fg"], selectcolor=self.c["panel"],
                       activebackground=self.c["bg"], activeforeground=self.c["fg"], font=("Segoe UI", 10),
                       anchor="w", text="Отправлять анонимную статистику — без ников и текста чата",
                       cursor="hand2").pack(fill="x")
        link = self._label("Политика конфиденциальности", color="link", pady=(8, 16))
        link.configure(cursor="hand2")
        link.bind("<Button-1>", lambda _e: self.h["open_url"](PRIVACY_URL))
        row = tk.Frame(self.page, bg=self.c["bg"])
        row.pack(fill="x")
        self._button(row, "Согласен, дальше", self.accept, accent=True)
        self._button(row, "Выйти", self.close)
        self._center()

    def accept(self) -> None:
        self.accepted = True
        self.show_example()

    # --- шаг 2: живой пример ------------------------------------------------------

    def show_example(self) -> None:
        self._new_page("Вот как это выглядит", "Иностранный чат — и перевод под каждым сообщением.")
        card = self._card()
        for channel, name, text, color in EXAMPLE:
            line = self._label(f"[{channel}] [{name}]: {text}", parent=card, pady=(4, 0))
            line.configure(fg=color)
            self._translate(text, "ru", self._label("перевожу…", color="muted", parent=card))
        self._label("Теперь ответ: напиши по-русски, получишь по-английски.", pady=(2, 6))
        row = tk.Frame(self.page, bg=self.c["bg"])
        row.pack(fill="x")
        self.entry = tk.Entry(row, font=("Segoe UI", 11), bg=self.c["panel"], fg=self.c["fg"],
                              insertbackground=self.c["fg"], relief="flat")
        self.entry.insert(0, REPLY_EXAMPLE)
        self._button(row, "Перевести", self.reply)
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.entry.bind("<Return>", lambda _e: self.reply())
        self.answer = self._label("", color="muted", pady=(6, 10))
        reply, setup, toggle = self.h["hotkeys"]
        self._label(f"В игре:  {setup} — указать, где чат ·  {reply} — ответить ·  {toggle} — выключить перевод.\n"
                    "Меню программы — значок у часов.", color="muted", pady=(0, 14))
        row = tk.Frame(self.page, bg=self.c["bg"])
        row.pack(fill="x")
        self._button(row, "Готово", self.close, accent=True)
        self._center()
        self.entry.focus_set()

    def reply(self) -> None:
        text = self.entry.get().strip()
        if text:
            self.answer.configure(text="перевожу…", fg=self.c["muted"])
            self._translate(text, "en", self.answer, copy=True)

    def _translate(self, text: str, target: str, label: tk.Label, copy: bool = False) -> None:
        box: dict = {}
        threading.Thread(target=lambda: box.update(result=self.h["translate"](text, target)), daemon=True).start()

        def poll() -> None:
            if not label.winfo_exists():
                return
            if "result" not in box:
                label.after(80, poll)
                return
            translated, error = box["result"]
            if error:
                label.configure(text=f"Не получилось перевести: {error}", fg=self.c["error"])
                return
            if copy:
                self.root.clipboard_clear()
                self.root.clipboard_append(translated)
                translated += "\nСкопировано — в игре остаётся вставить в чат: Ctrl+V."
            label.configure(text=translated, fg=self.c["fg"])

        label.after(80, poll)

    def close(self) -> None:
        self.root.destroy()


def ask(root: tk.Tk, helpers: dict) -> tuple[bool, bool]:
    """Показывает окно и ждёт. → (согласие, анонимная статистика)."""
    window = Welcome(root, helpers)
    stats = {"on": False}
    window.stats.trace_add("write", lambda *_a: stats.update(on=bool(window.stats.get())))
    root.mainloop()
    return window.accepted, stats["on"]
