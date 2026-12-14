"""Установщик Forever Translator: окно установки в стиле программы.

Внутри exe — архив программы (payload.zip, папка ForeverTranslator/…). Ставит для текущего
пользователя без прав администратора: файлы, ярлыки, запись в «Приложения» (там же «Удалить»),
по желанию — автозапуск. Поверх старой установки — обновляет, настройки и ключи сохраняет.

    ForeverTranslatorSetup.exe                       — окно установки
    ForeverTranslatorSetup.exe --silent [--dir D] [--no-desktop] [--no-launch]   — без окна (проверки)
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import zipfile
from tkinter import filedialog

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "translator"))
import installkit as kit  # noqa: E402

PAYLOAD = os.path.join(HERE, "payload.zip")
PRIVACY = os.path.join(HERE, "privacy_ru.txt")
CHOICES_FILE = "install_choices.json"  # выбор в установщике; программа применит его при запуске


def current_stats_choice(install_dir: str | None) -> bool:
    """Галочка «Анонимная статистика» — как сейчас в настройках (при обновлении или после удаления
    с сохранёнными настройками), для новой установки — включена."""
    import json
    for path in ([os.path.join(install_dir, "config.json")] if install_dir else []) + \
            [os.path.join(kit.backup_dir(), "config.backup.json")]:
        try:
            with open(path, encoding="utf-8") as fh:
                return bool(json.load(fh).get("anonymous_stats", True))
        except (OSError, ValueError):
            continue
    return True
VERSION_FILE = os.path.join(HERE, "payload_version.txt")

C = {"bg": "#16171e", "card": "#1e2030", "border": "#30344a", "text": "#eceef4", "muted": "#8b90a7",
     "faint": "#5d6178", "accent": "#7c5cff", "accent_hover": "#8f73ff", "green": "#43d17a", "danger": "#ff6b6b",
     "button": "#2a2d3d", "button_hover": "#363a50", "track": "#262a3a"}


def payload_version() -> str:
    try:
        with open(VERSION_FILE, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


# --- установка (без окна — чтобы проверять и вызывать из окна) ------------------------

def stop_running(install_dir: str) -> None:
    exe = os.path.join(install_dir, kit.EXE_NAME)
    if os.path.exists(exe):
        try:
            subprocess.run([exe, "--quit"], timeout=15, creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            pass


class Cancelled(Exception):
    pass


def ensure_dir(install_dir: str) -> None:
    """Program Files без прав администратора не записать: один раз спрашиваем Windows (UAC), создаём
    папку и даём тебе право менять её — дальше обновления и настройки работают без запросов."""
    if kit.can_write(install_dir) and (not os.path.isdir(install_dir) or kit.can_write(
            os.path.join(install_dir, "x"))):
        os.makedirs(install_dir, exist_ok=True)
        return
    me = sys.executable if getattr(sys, "frozen", False) else sys.executable
    script = "" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}" '
    code = kit.run_elevated(me, f'{script}--prepare-dir "{install_dir}" --grant {kit.current_user_sid()}')
    if code == 1223:
        raise Cancelled("Windows не дал разрешения администратора. Для папки в Program Files оно нужно один раз — "
                        "или выбери другую папку, например на диске D.")
    if code != 0 or not kit.can_write(os.path.join(install_dir, "x")):
        raise OSError(f"не удалось подготовить папку {install_dir} (код {code})")


def check_target(install_dir: str) -> None:
    """Ставим только в пустую папку или поверх своей же установки: так удаление программы
    никогда не заденет чужие файлы, а системные папки и корень диска не годятся вовсе."""
    folder = os.path.abspath(install_dir)
    drive, rest = os.path.splitdrive(folder)
    if not drive or rest.strip("\\/") == "":
        raise RuntimeError("Нельзя ставить в корень диска — выбери папку.")
    system = [os.environ.get(name, "") for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)",
                                                     "ProgramW6432", "USERPROFILE", "APPDATA", "LOCALAPPDATA")]
    if any(kit.same_dir(folder, path) for path in system if path):
        raise RuntimeError("Это системная папка — выбери отдельную папку для программы.")
    if os.path.isdir(folder) and os.listdir(folder) and not os.path.isfile(os.path.join(folder, kit.EXE_NAME)):
        raise RuntimeError(f"В папке «{folder}» уже лежат другие файлы. Выбери пустую папку — "
                           "так при удалении программы ничего лишнего не сотрётся.")


def install(install_dir: str, desktop: bool, autostart: bool, progress=lambda done, total: None,
            stats: bool | None = None) -> None:
    check_target(install_dir)
    ensure_dir(install_dir)
    stop_running(install_dir)
    with zipfile.ZipFile(PAYLOAD) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        for number, member in enumerate(members, 1):
            parts = member.filename.replace("\\", "/").split("/", 1)
            relative = parts[1] if len(parts) == 2 and parts[0] == "ForeverTranslator" else member.filename
            target = os.path.join(install_dir, *relative.split("/"))
            if relative in kit.KEEP_FILES and os.path.exists(target):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            for attempt in range(20):  # старая копия могла ещё не отпустить файл
                try:
                    with archive.open(member) as src, open(target, "wb") as dst:
                        while chunk := src.read(1 << 20):
                            dst.write(chunk)
                    break
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.5)
            progress(number, len(members))
    kit.restore_config(install_dir)
    if stats is not None:
        import json
        with open(os.path.join(install_dir, CHOICES_FILE), "w", encoding="utf-8") as fh:
            json.dump({"anonymous_stats": bool(stats)}, fh)
    exe = os.path.join(install_dir, kit.EXE_NAME)
    paths = kit.shortcut_paths()
    kit.make_shortcut(paths["start"], exe, install_dir, "Переводчик чата World of Warcraft")
    if desktop:
        kit.make_shortcut(paths["desktop"], exe, install_dir, "Переводчик чата World of Warcraft")
    else:
        try:
            os.remove(paths["desktop"])
        except OSError:
            pass
    kit.set_autostart(install_dir, autostart)
    kit.register(install_dir, payload_version() or "?")


def launch(install_dir: str) -> None:
    subprocess.Popen([os.path.join(install_dir, kit.EXE_NAME)], cwd=install_dir,
                     creationflags=0x00000008, close_fds=True)


# --- окно -------------------------------------------------------------------------

def dark_title(window: tk.Tk) -> None:
    try:
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:  # noqa: BLE001 — старая Windows: обычный заголовок
        pass


class Wizard:
    W, H = 640, 524

    def __init__(self) -> None:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
        self.root = tk.Tk()
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.root.title("Установка Forever Translator")
        self.root.configure(bg=C["bg"])
        self.root.resizable(False, False)
        w, h = int(self.W * self.scale), int(self.H * self.scale)
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 3
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        try:
            self.root.iconbitmap(os.path.join(HERE, "icon.ico"))
        except tk.TclError:
            pass
        self.root.update_idletasks()
        dark_title(self.root)
        self.f = {"title": ("Segoe UI Semibold", 20), "h": ("Segoe UI Semibold", 12), "text": ("Segoe UI", 10),
                  "small": ("Segoe UI", 9), "button": ("Segoe UI Semibold", 10)}
        self.current = kit.installed_location()
        if self.current and not os.path.isfile(os.path.join(self.current, kit.EXE_NAME)):
            self.current = None  # запись в «Приложениях» осталась, а самой программы уже нет
        self.current_version = kit.installed_version() if self.current else None
        self.dir = tk.StringVar(value=self.current or kit.default_dir())
        # при обновлении галочки — как сейчас у человека, а не по умолчанию
        self.desktop = tk.BooleanVar(value=os.path.exists(kit.shortcut_paths()["desktop"]) if self.current else True)
        self.autostart = tk.BooleanVar(value=kit.autostart_enabled() if self.current else False)
        self.run_after = tk.BooleanVar(value=True)
        self.stats = tk.BooleanVar(value=current_stats_choice(self.current))
        self.version = payload_version()
        self._logo = None
        try:
            self._logo = tk.PhotoImage(file=os.path.join(HERE, "icon_64.png"))
        except tk.TclError:
            pass
        self.body = tk.Frame(self.root, bg=C["bg"])
        self.body.pack(fill="both", expand=True)
        self.welcome()

    # мелкие детали
    def _clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def _header(self, subtitle: str) -> None:
        top = tk.Frame(self.body, bg=C["bg"])
        top.pack(fill="x", padx=32, pady=(28, 0))
        if self._logo is not None:
            tk.Label(top, image=self._logo, bg=C["bg"]).pack(side="left", padx=(0, 16))
        words = tk.Frame(top, bg=C["bg"])
        words.pack(side="left", fill="x")
        tk.Label(words, text="Forever Translator", bg=C["bg"], fg=C["text"], font=self.f["title"]).pack(anchor="w")
        tk.Label(words, text=subtitle, bg=C["bg"], fg=C["muted"], font=self.f["text"]).pack(anchor="w")

    def _button(self, parent, text: str, action, primary: bool = False) -> tk.Label:
        base, hover = (C["accent"], C["accent_hover"]) if primary else (C["button"], C["button_hover"])
        button = tk.Label(parent, text=text, bg=base, fg="#ffffff", font=self.f["button"], cursor="hand2",
                          padx=22, pady=8)
        button.bind("<Enter>", lambda _e: button.configure(bg=hover))
        button.bind("<Leave>", lambda _e: button.configure(bg=base))
        button.bind("<Button-1>", lambda _e: action())
        return button

    def _check(self, parent, text: str, var: tk.BooleanVar) -> None:
        row = tk.Frame(parent, bg=C["bg"], cursor="hand2")
        row.pack(fill="x", pady=3)
        box = tk.Canvas(row, width=int(18 * self.scale), height=int(18 * self.scale), bg=C["bg"],
                        highlightthickness=0)
        box.pack(side="left", padx=(0, 10))
        label = tk.Label(row, text=text, bg=C["bg"], fg=C["text"], font=self.f["text"])
        label.pack(side="left")

        def draw() -> None:
            s = self.scale
            box.delete("all")
            on = var.get()
            box.create_rectangle(1, 1, 17 * s, 17 * s, outline=C["accent"] if on else C["border"],
                                 fill=C["accent"] if on else C["card"], width=1.5)
            if on:
                box.create_line(4.5 * s, 9 * s, 7.5 * s, 12.5 * s, 13.5 * s, 5.5 * s, fill="#ffffff", width=2 * s)

        def flip(_e=None) -> None:
            var.set(not var.get())
            draw()

        for widget in (row, box, label):
            widget.bind("<Button-1>", flip)
        draw()

    def _footer(self) -> tk.Frame:
        bar = tk.Frame(self.body, bg=C["card"])
        bar.pack(side="bottom", fill="x")
        tk.Frame(self.body, bg=C["border"], height=1).pack(side="bottom", fill="x")  # линия над кнопками
        return bar

    # страницы
    def _installed_note(self) -> tuple[str, str]:
        """Подзаголовок и надпись на главной кнопке, когда программа уже стоит."""
        def as_tuple(text):
            return tuple(int(x) for x in re.findall(r"\d+", text or "")[:4])
        old, new = self.current_version or "", self.version or ""
        if old and new and as_tuple(new) > as_tuple(old):
            return f"Уже установлена версия {old} · можно обновить до {new}", "Обновить"
        if old and new and as_tuple(new) < as_tuple(old):
            return f"Уже установлена более новая версия {old}", "Переустановить"
        return f"Уже установлена версия {old or new}", "Переустановить"

    def uninstall_existing(self) -> None:
        """«Удалить» прямо из установщика: запускает штатное удаление установленной копии."""
        exe = os.path.join(self.current, kit.EXE_NAME)
        try:
            subprocess.Popen([exe, "--uninstall"], cwd=self.current, close_fds=True)
        except OSError as exc:
            self.failed(exc)
            return
        self.root.destroy()

    def welcome(self) -> None:
        self._clear()
        update = bool(self.current)
        version = f"версия {self.version}" if self.version else ""
        subtitle, action = self._installed_note() if update else ("Установка · " + version if version else "Установка",
                                                                   "Установить")
        self._header(subtitle)
        main = tk.Frame(self.body, bg=C["bg"])
        main.pack(fill="both", expand=True, padx=32, pady=(18, 0))
        points = ["Переводит чат WoW прямо в игре — переводы над окном чата",
                  "Ответ по-русски переводится и копируется в нужный канал",
                  "Читает экран, как обычный скриншот: игру не трогает, клавиши не нажимает"]
        for point in points:
            row = tk.Frame(main, bg=C["bg"])
            row.pack(fill="x", pady=2)
            tk.Label(row, text="✓", bg=C["bg"], fg=C["green"], font=self.f["h"]).pack(side="left", padx=(0, 10))
            tk.Label(row, text=point, bg=C["bg"], fg=C["text"], font=self.f["text"], anchor="w").pack(side="left")
        tk.Label(main, text="Папка установки", bg=C["bg"], fg=C["muted"], font=self.f["small"]).pack(
            anchor="w", pady=(18, 4))
        folder = tk.Frame(main, bg=C["card"], highlightthickness=1, highlightbackground=C["border"])
        folder.pack(fill="x")
        tk.Label(folder, textvariable=self.dir, bg=C["card"], fg=C["text"], font=self.f["text"], anchor="w",
                 padx=10, pady=7).pack(side="left", fill="x", expand=True)
        if not update:  # обновление ставится туда же, где программа уже стоит
            change = tk.Label(folder, text="Изменить…", bg=C["card"], fg="#a99bff", font=self.f["text"],
                              cursor="hand2", padx=10)
            change.pack(side="right")
            change.bind("<Button-1>", lambda _e: self.choose_dir())
        self.admin_hint = tk.Label(main, text="", bg=C["bg"], fg=C["faint"], font=self.f["small"], anchor="w")
        self.admin_hint.pack(fill="x", pady=(4, 0))
        self.dir.trace_add("write", lambda *_a: self._update_hint())
        self._update_hint()
        options = tk.Frame(main, bg=C["bg"])
        options.pack(fill="x", pady=(14, 0))
        self._check(options, "Ярлык на рабочем столе", self.desktop)
        self._check(options, "Запускать вместе с Windows", self.autostart)
        self._check(options, "Анонимная статистика — без ников и текста чата", self.stats)
        note = tk.Frame(main, bg=C["bg"])
        note.pack(fill="x", pady=(6, 0))
        tk.Label(note, text="Чат переводят онлайн-переводчики. Что и куда отправляется —", bg=C["bg"], fg=C["faint"],
                 font=self.f["small"]).pack(side="left")
        link = tk.Label(note, text="политика конфиденциальности", bg=C["bg"], fg="#a99bff", font=self.f["small"],
                        cursor="hand2")
        link.pack(side="left", padx=(4, 0))
        link.bind("<Button-1>", lambda _e: self.show_privacy())
        bar = self._footer()
        self._button(bar, action, self.start, primary=True).pack(side="right", padx=(8, 24), pady=14)
        self._button(bar, "Отмена", self.root.destroy).pack(side="right", pady=14)
        if update:
            self._button(bar, "Удалить", self.uninstall_existing).pack(side="left", padx=24, pady=14)
        else:
            tk.Label(bar, text="Бесплатно · без рекламы", bg=C["card"], fg=C["faint"], font=self.f["small"]).pack(
                side="left", padx=24)

    def show_privacy(self) -> None:
        """Политика конфиденциальности прямо в установщике (так требуют правила бесплатной подписи кода)."""
        try:
            with open(PRIVACY, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            text = "Политика конфиденциальности: https://translator.chilldevs.com/privacy.html"
        win = tk.Toplevel(self.root)
        win.title("Политика конфиденциальности")
        win.configure(bg=C["bg"])
        w, h = int(560 * self.scale), int(520 * self.scale)
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + 20
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.transient(self.root)
        try:
            win.iconbitmap(os.path.join(HERE, "icon.ico"))
        except tk.TclError:
            pass
        win.update_idletasks()
        dark_title(win)
        bar = tk.Frame(win, bg=C["card"])
        bar.pack(side="bottom", fill="x")
        close = self._button(bar, "Понятно", win.destroy, primary=True)
        close.pack(side="right", padx=16, pady=10)
        frame = tk.Frame(win, bg=C["bg"])
        frame.pack(fill="both", expand=True, padx=(20, 6), pady=(14, 8))
        scroll = tk.Scrollbar(frame, orient="vertical")
        scroll.pack(side="right", fill="y")
        box = tk.Text(frame, wrap="word", bg=C["bg"], fg=C["text"], font=self.f["text"], relief="flat",
                      highlightthickness=0, padx=4, pady=4, yscrollcommand=scroll.set, cursor="arrow",
                      spacing1=2, spacing3=2)
        box.pack(side="left", fill="both", expand=True)
        scroll.configure(command=box.yview)
        box.insert("1.0", text)
        box.tag_add("title", "1.0", "1.end")
        box.tag_configure("title", font=self.f["h"])
        box.tag_configure("section", font=self.f["button"], spacing1=8)
        for number, line in enumerate(text.splitlines(), 1):
            if line[:2].rstrip(".").isdigit() and line[1:3] == ". ":
                box.tag_add("section", f"{number}.0", f"{number}.end")
        box.configure(state="disabled")
        win.bind("<Escape>", lambda _e: win.destroy())
        win.focus_force()

    def _update_hint(self) -> None:
        try:
            needs = not kit.can_write(self.dir.get())
            self.admin_hint.configure(text="Windows один раз спросит разрешение администратора — для папки в Program Files"
                                      if needs else "")
        except tk.TclError:
            pass

    def choose_dir(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, initialdir=os.path.dirname(self.dir.get()),
                                         title="Куда поставить Forever Translator")
        if chosen:
            chosen = os.path.normpath(chosen)
            if os.path.basename(chosen).lower() != kit.APP_NAME.lower():
                chosen = os.path.join(chosen, kit.APP_NAME)  # не сыпем файлы прямо в выбранную папку
            self.dir.set(chosen)

    def start(self) -> None:
        self._clear()
        self._header("Устанавливаю…")
        main = tk.Frame(self.body, bg=C["bg"])
        main.pack(fill="both", expand=True, padx=32, pady=(40, 0))
        self.status = tk.Label(main, text="Готовлю файлы…", bg=C["bg"], fg=C["muted"], font=self.f["text"], anchor="w")
        self.status.pack(fill="x")
        self.track = tk.Canvas(main, height=int(8 * self.scale), bg=C["track"], highlightthickness=0)
        self.track.pack(fill="x", pady=(10, 0))
        self.fill = self.track.create_rectangle(0, 0, 0, int(8 * self.scale), fill=C["accent"], width=0)
        self.state = {"done": 0, "total": 1, "error": None, "finished": False}
        folder = self.dir.get()

        def work() -> None:
            try:
                install(folder, self.desktop.get(), self.autostart.get(),
                        lambda done, total: self.state.update(done=done, total=total), stats=self.stats.get())
            except Exception as exc:  # noqa: BLE001 — покажем понятной строкой
                self.state["error"] = exc
            self.state["finished"] = True

        threading.Thread(target=work, daemon=True).start()
        self.root.after(80, self.tick)

    def tick(self) -> None:
        done, total = self.state["done"], max(1, self.state["total"])
        width = self.track.winfo_width()
        self.track.coords(self.fill, 0, 0, width * done / total, int(8 * self.scale))
        self.status.configure(text=f"Копирую файлы программы… {done * 100 // total}%")
        if not self.state["finished"]:
            self.root.after(80, self.tick)
        elif self.state["error"]:
            self.failed(self.state["error"])
        else:
            self.finished()

    def failed(self, error: Exception) -> None:
        self._clear()
        self._header("Не получилось установить")
        main = tk.Frame(self.body, bg=C["bg"])
        main.pack(fill="both", expand=True, padx=32, pady=(24, 0))
        hint = (str(error) if isinstance(error, Cancelled) else
                "Похоже, папка занята или нет прав на запись. Закрой Forever Translator (значок у часов → Выход) "
                "и попробуй ещё раз, или выбери другую папку.")
        tk.Label(main, text=hint, bg=C["bg"], fg=C["text"], font=self.f["text"], justify="left",
                 wraplength=int(540 * self.scale)).pack(anchor="w")
        if not isinstance(error, Cancelled):
            tk.Label(main, text=str(error), bg=C["bg"], fg=C["danger"], font=self.f["small"], justify="left",
                     wraplength=int(540 * self.scale)).pack(anchor="w", pady=(12, 0))
        bar = self._footer()
        self._button(bar, "Попробовать снова", self.welcome, primary=True).pack(side="right", padx=(8, 24), pady=14)
        self._button(bar, "Закрыть", self.root.destroy).pack(side="right", pady=14)

    def finished(self) -> None:
        self._clear()
        self._header("Готово — программа установлена")
        main = tk.Frame(self.body, bg=C["bg"])
        main.pack(fill="both", expand=True, padx=32, pady=(22, 0))
        steps = [("1", "Открой World of Warcraft — переводы появятся над чатом."),
                 ("2", "Значок FT у часов — меню: переводчик, горячие клавиши, настройки."),
                 ("3", "Shift+Enter — написать ответ по-русски, Ctrl+V в чат игры.")]
        for number, text in steps:
            row = tk.Frame(main, bg=C["bg"])
            row.pack(fill="x", pady=3)
            tk.Label(row, text=number, bg=C["accent"], fg="#ffffff", font=self.f["button"], width=2).pack(
                side="left", padx=(0, 12))
            tk.Label(row, text=text, bg=C["bg"], fg=C["text"], font=self.f["text"], anchor="w").pack(side="left")
        tk.Label(main, text="Удалить программу можно в «Параметры → Приложения» или «Программы и компоненты».",
                 bg=C["bg"], fg=C["faint"], font=self.f["small"]).pack(anchor="w", pady=(16, 0))
        options = tk.Frame(main, bg=C["bg"])
        options.pack(fill="x", pady=(12, 0))
        self._check(options, "Запустить Forever Translator", self.run_after)
        bar = self._footer()
        self._button(bar, "Готово", self.close_done, primary=True).pack(side="right", padx=24, pady=14)

    def close_done(self) -> None:
        if self.run_after.get():
            launch(self.dir.get())
        self.root.destroy()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--dir", default="")
    parser.add_argument("--no-desktop", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    parser.add_argument("--no-stats", action="store_true")
    parser.add_argument("--prepare-dir", default="")
    parser.add_argument("--grant", default="")
    args = parser.parse_args()
    if args.prepare_dir:  # запущено с правами администратора из ensure_dir
        try:
            kit.prepare_dir(args.prepare_dir, args.grant)
        except OSError:
            sys.exit(2)
        return
    if args.silent:
        folder = args.dir or kit.installed_location() or kit.default_dir()
        try:
            install(folder, not args.no_desktop, False, stats=False if args.no_stats else None)
        except Exception as exc:  # noqa: BLE001 — без окна: понятная строка и код ошибки
            sys.stderr.write(f"Установка не выполнена: {exc}\n")
            sys.exit(1)
        if not args.no_launch:
            launch(folder)
        return
    Wizard().root.mainloop()


if __name__ == "__main__":
    main()
