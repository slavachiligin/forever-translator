"""Меню у часов в стиле программы: тёмное, с переключателями и раскрывающимися списками.

Заменяет стандартное меню Windows. Действия — те же, что у старого меню ("tray", действие),
поэтому вся логика осталась в translator.py; здесь только внешний вид и раскладка.
"""

from __future__ import annotations

import ctypes
import math
import time
import tkinter as tk
import _tkinter

C = {
    "bg": "#16171e", "hover": "#252836", "border": "#30344a", "card": "#1e2030",
    "text": "#eceef4", "muted": "#8b90a7", "faint": "#5d6178",
    "accent": "#7c5cff", "off": "#3a3e52", "knob": "#ffffff",
    "green": "#43d17a", "gold": "#ffc94a", "danger": "#ff6b6b",
}
WIDTH = 340  # при масштабе Windows 100%; шире — если содержимое не влезает или экран крупнее
# подменю, открытые изнутри другого подменю (ключи — из «Переводчика»), и подменю-формы, которые не
# закрываются, если мышь случайно прошла по главному меню (там вводят ключ или ждут сочетание клавиш)
PARENT = {"gemini_key": "translator", "deepl_key": "translator"}
STICKY = {"hotkeys", "gemini_key", "deepl_key"}


class TrayMenu:
    def __init__(self, ui, helpers: dict):
        """helpers: hotkey_label, autostart_enabled, own_modes, providers, provider_order, frame_hwnd,
        icon_path, version."""
        self.ui = ui
        self.h = helpers
        self.win: tk.Toplevel | None = None
        self.body: tk.Frame | None = None
        self.expanded: set[str] = set()
        self.anchor = (0, 0)
        self.main_body: tk.Frame | None = None
        self.fly: tk.Toplevel | None = None       # подменю сбоку
        self.fly_body: tk.Frame | None = None
        self.fly_page: str | None = None          # translator / settings
        self._anchor_rows: dict[str, tk.Frame] = {}
        self._hover_job = None  # отложенное открытие/закрытие подменю при наведении
        self._fg_at_open = None  # какое окно было активным, когда меню открылось (обычно панель задач)
        self.closed_at = 0.0
        self._icon = None
        self._capture_key: str | None = None    # какое действие ждёт новое сочетание клавиш
        self._capture_msg: tuple[str, str] | None = None
        self._typed: dict[str, str] = {}        # что введено в поле ключа (переживает перерисовку)
        self._key_status: tuple[str, str] | None = None
        self._checking = False
        self._entry: tk.Entry | None = None
        # проверка обновлений прямо в меню: idle → checking → latest / available / error; available → downloading
        self.upd: dict = {"state": "idle"}
        self._upd_widgets: dict = {}
        self._upd_job = None
        # раскрывающиеся группы («Свои сообщения») — плавно
        self._group_holders: dict = {}
        self._row_offsets: dict = {}  # где строки главного меню (от верха окна)
        self._main_geom = (0, 0, 0, 0)
        self._sliding = False
        root = ui.root
        self.font = ("Segoe UI", 10)
        self.font_bold = ("Segoe UI Semibold", 10)
        self.font_title = ("Segoe UI Semibold", 12)
        self.font_small = ("Segoe UI", 9)
        self.font_section = ("Segoe UI Semibold", 8)
        self.root = root
        # масштаб экрана (125%, 150%…): шрифты в пунктах растут, рисованные элементы — тоже растим
        try:
            self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except tk.TclError:
            self.scale = 1.0

    # --- открыть / закрыть -------------------------------------------------------

    def is_open(self) -> bool:
        return self.win is not None and bool(self.win.winfo_exists())

    def toggle(self, x: int, y: int) -> None:
        if self.is_open():
            self.close()
        elif time.time() - self.closed_at > 0.35:  # щелчок по значку, который только что закрыл меню
            self.open(x, y)

    def open(self, x: int, y: int) -> None:
        self.anchor = (x, y)
        self.expanded = set()
        if self.upd.get("state") in ("latest", "error"):
            self.upd = {"state": "idle"}  # «последняя версия» — пока меню открыто; потом снова «проверено в …»
        self.fly_page = None
        self._dying = []
        self.win, self.main_body = self._new_window("main")
        win = self.win
        self.body = self.main_body
        self.render()
        self._place()
        self._present(win, None, "appear")
        try:
            self.h["force_foreground"](self.h["frame_hwnd"](win))  # Windows неохотно отдаёт фокус окну из трея
        except Exception:  # noqa: BLE001
            pass
        win.focus_force()
        self._precise_timer(True)
        self.h.get("menu_state", lambda on: None)(True)
        self._fg_at_open = self.h["foreground"]()
        self.root.after(250, self._watch_foreground)  # не win.after: окно меню подменяется при перерисовке

    def close(self) -> None:
        self._flush_transitions()
        self._stop_upd_anim()
        self._precise_timer(False)
        self.h.get("menu_state", lambda on: None)(False)
        self._close_fly()
        if self.is_open():
            self.win.destroy()
        self.win = None
        self.closed_at = time.time()

    def _fly_open(self) -> bool:
        return self.fly is not None and bool(self.fly.winfo_exists())

    def _close_fly(self) -> None:
        self._remember_typed()
        if self._capture_key is not None:
            self._capture_key = None
            self.ui.hotkey_capturing = False
            self.ui.apply_hotkeys(announce=False)  # закрыли меню, не дождавшись сочетания — клавиши обратно
        self._flush_transitions()
        if self._fly_open():
            self.fly.destroy()
        self.fly, self.fly_body, self.fly_page = None, None, None
        self._entry = None

    def _open_fly(self, page: str) -> None:
        if not self.is_open():
            return  # меню уже закрыто (щелчок мимо) — подменю не к чему крепить
        self._flush_transitions()
        old = self.fly if self._fly_open() else None
        if old is not None:
            self._remember_typed()
            if self._capture_key is not None:
                self._capture_key = None
                self.ui.hotkey_capturing = False
                self.ui.apply_hotkeys(announce=False)
        self.fly_page = page
        self.expanded = set()
        self._refresh(main=True, fly=False)  # на главной подсвечивается открытый пункт
        self.fly, self.fly_body = self._new_window("fly")
        self._entry = None
        self.render_fly()
        self._place_fly()
        self._present(self.fly, old, "swap" if old is not None else "appear")

    # --- окна без мигания ----------------------------------------------------------
    # Tk рисует строки по одной прямо на экране, поэтому перестроенное на глазах меню «собиралось»
    # и прыгало. Теперь любое окно рисуется полностью прозрачным и показывается уже готовым:
    # плавно проявляется (открытие), мгновенно подменяет старое (переключатели) или проявляется
    # поверх него (раскрытие группы). Прозрачность считает видеокарта — это всегда плавно.

    FULL_ALPHA = 0.999  # ровно 1.0 снимает «прозрачность», и Windows перерисовывает окно — мигание

    def _new_window(self, kind: str):
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.attributes("-alpha", 0.0)
        window.configure(bg=C["border"])
        body = tk.Frame(window, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=1, pady=1)
        window.bind("<FocusOut>", lambda _e: self.root.after(60, self._maybe_close))
        if kind == "main":
            window.bind("<Escape>", lambda _e: self.close())
        else:
            window.bind("<Escape>", lambda _e: self._escape())
            window.bind("<KeyPress>", self._on_fly_key)
            window.bind("<Enter>", lambda _e: self._cancel_hover())  # мышь дошла до подменю — не закрывать
        return window, body

    def _set_alpha(self, window, value: float) -> None:
        try:
            window.attributes("-alpha", max(0.0, min(self.FULL_ALPHA, value)))
        except tk.TclError:
            pass

    def _paint_now(self, window) -> None:
        """Дорисовать окно, пока оно прозрачное: события окон и отложенная отрисовка Tk — но не таймеры
        (update() запускал и их: посреди перерисовки закрывалось подменю, меню закрывалось само)."""
        flags = _tkinter.WINDOW_EVENTS | _tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT
        try:
            window.update_idletasks()
            for _ in range(500):
                if not self.root.tk.dooneevent(flags):
                    break
        except tk.TclError:
            pass

    def _present(self, new, old=None, how: str = "swap") -> None:
        """how: appear — проявляется; swap — мгновенно подменяет old; grow — проявляется поверх old;
        shrink — old тает поверх нового."""
        new.deiconify()
        self._round_corners(new)
        if how == "shrink" and old is not None:
            self._set_alpha(new, self.FULL_ALPHA)
            old.lift()
        else:
            new.lift()
        self._paint_now(new)  # все строки нарисованы, пока окно прозрачное
        try:
            if not new.winfo_exists():
                return
        except tk.TclError:
            return
        if new is self.win:
            self._remember_rows()
        if old is not None:
            self._dying.append(old)
            self._move_focus(old, new)

        def finish() -> None:
            if old is not None:
                if old in self._dying:
                    self._dying.remove(old)
                try:
                    old.destroy()
                except tk.TclError:
                    pass

        key = "win-main" if new is self.win else "win-fly"
        if how == "swap":
            self._set_alpha(new, self.FULL_ALPHA)
            self.__dict__.setdefault("_anim_jobs", {})[key] = self.root.after(40, finish)  # кадр с обоими — и старое убираем
        elif how == "shrink" and old is not None:
            self._animate(0.15, lambda t: self._set_alpha(old, self.FULL_ALPHA * (1 - self._ease(t))), finish, key)
        else:
            self._animate(0.17 if how == "grow" else 0.12,
                          lambda t: self._set_alpha(new, self.FULL_ALPHA * self._ease(t)), finish, key)

    def _move_focus(self, old, new) -> None:
        """Старое окно было активным — активным становится новое (иначе Windows отдаст фокус игре
        и меню закроется)."""
        try:
            active = self.h["foreground"]() == self.h["frame_hwnd"](old)
            focused = self.root.focus_get()
            had_focus = focused is not None and focused.winfo_toplevel() is old
        except (tk.TclError, KeyError, Exception):  # noqa: BLE001
            active, had_focus = False, False
        if active or had_focus:
            try:
                self.h["force_foreground"](self.h["frame_hwnd"](new))
            except Exception:  # noqa: BLE001
                pass
            try:
                new.focus_force()
            except tk.TclError:
                pass

    def _flush_transitions(self) -> None:
        """Новая перерисовка, пока не закончилась прошлая: прошлую доводим до конца сразу."""
        jobs = self.__dict__.setdefault("_anim_jobs", {})
        if self._sliding and getattr(self, "_slide_end", None):  # щёлкнули во время гармошки
            if jobs.get("group") is not None:
                try:
                    self.root.after_cancel(jobs["group"])
                except tk.TclError:
                    pass
                jobs["group"] = None
            self._slide_end()
        for key in [k for k in jobs if k.startswith("win-")]:
            if jobs[key] is not None:
                try:
                    self.root.after_cancel(jobs[key])
                except tk.TclError:
                    pass
            jobs[key] = None
        for window in self.__dict__.get("_dying", []):
            try:
                window.destroy()
            except tk.TclError:
                pass
        self._dying = []
        for window in (self.win, self.fly):
            if window is not None and window.winfo_exists():
                self._set_alpha(window, self.FULL_ALPHA)

    def _refresh(self, main: bool = True, fly: bool = True, how: str = "swap", fold: str | None = None) -> None:
        """Перерисовать меню и/или подменю: новое окно рисуется за кадром и подменяет старое."""
        if not self.is_open():
            return
        self._flush_transitions()
        if main:
            old = self.win
            self.win, self.main_body = self._new_window("main")
            self.body = self.main_body
            self.render()
            self._place()
            self._present(self.win, old, "swap")
        if fly and self._fly_open():
            old = self.fly
            self.fly, self.fly_body = self._new_window("fly")
            self.render_fly()
            if fold is not None and fold in self._group_holders:
                holder, _inner = self._group_holders[fold]
                holder.pack_propagate(False)
                holder.configure(height=1)
            self._place_fly()
            self._present(self.fly, old, how)

    def _our_windows(self) -> set:
        hwnds = set()
        for window in (self.win, self.fly, *self.__dict__.get("_dying", [])):
            if window is not None and window.winfo_exists():
                try:
                    hwnds.add(self.h["frame_hwnd"](window))
                except Exception:  # noqa: BLE001
                    pass
        return hwnds

    def _watch_foreground(self) -> None:
        """Перешёл в игру или другое окно — меню закрывается, даже если фокуса у него так и не было."""
        if not self.is_open():
            return
        foreground = self.h["foreground"]()
        if foreground and foreground != self._fg_at_open and foreground not in self._our_windows():
            if self._pointer_inside():  # фокус на миг потерялся при смене окна, а человек в меню
                try:
                    self.h["force_foreground"](self.h["frame_hwnd"](self.fly if self._fly_open() else self.win))
                except Exception:  # noqa: BLE001
                    pass
            else:
                self.close()
                return
        self.root.after(200, self._watch_foreground)

    def _maybe_close(self) -> None:
        # фокус ушёл в другое окно (в игру) — закрываем; если он в подменю — меню остаётся
        if self.is_open() and self.win.focus_get() is None and not self._pointer_inside():
            self.close()

    def _fly_left(self) -> bool:
        """Подменю открывается к центру экрана: значок у часов справа — значит, влево."""
        return self.anchor[0] > self.root.winfo_screenwidth() / 2

    def _place_fly(self) -> None:
        if not (self._fly_open() and self.is_open()):
            return
        fly, win = self.fly, self.win
        fly.update_idletasks()
        wl, wt, wr, wb = self._work_area()
        sw = wr - wl
        reserve, group_width = 0, 0
        for holder, inner in self._group_holders.values():  # свёрнутые группы: окно потом раскроется вниз
            if holder.winfo_exists():
                group_width = max(group_width, inner.winfo_reqwidth() + 2)
                now = holder.winfo_reqheight() if holder.winfo_manager() else 0
                reserve += max(0, inner.winfo_reqheight() - now)
        width = min(max(int(WIDTH * self.scale * 0.92), fly.winfo_reqwidth(), group_width), sw - 16)
        height = fly.winfo_reqheight()
        mw, _mh, mx, my = self._main_geom  # окно меню может быть ещё не показано — берём заданное место
        left = mx - width - 4 if self._fly_left() else mx + mw + 4
        if left < wl + 8 or left + width > wr - 8:
            left = mx + mw + 4 if self._fly_left() else mx - width - 4
        page = PARENT.get(self.fly_page, self.fly_page)
        row = self._anchor_rows.get(page)
        if row is not None and row.winfo_exists() and row.winfo_ismapped() and win.winfo_ismapped():
            top = row.winfo_rooty() - 6
        else:
            top = my + self._row_offsets.get(page, 0) - 6
        top = max(wt + 8, min(top, wb - height - reserve - 8))
        fly.geometry(f"{width}x{height}+{left}+{top}")
        self._fly_geom = (width, height, left, top)

    def _work_area(self) -> tuple[int, int, int, int]:
        """Экран без панели задач: меню не должно уходить под неё."""
        class Rect(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long),
                        ("bottom", ctypes.c_long)]
        rect = Rect()
        try:
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0) and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom  # SPI_GETWORKAREA
        except Exception:  # noqa: BLE001
            pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _remember_rows(self) -> None:
        try:
            base = self.win.winfo_rooty()
            for page, row in self._anchor_rows.items():
                if row.winfo_exists() and row.winfo_ismapped():
                    self._row_offsets[page] = row.winfo_rooty() - base
        except tk.TclError:
            pass

    def _pointer_inside(self) -> bool:
        """Курсор над меню или подменю."""
        try:
            px, py = self.root.winfo_pointerxy()
        except tk.TclError:
            return False
        for window in (self.win, self.fly):
            try:
                if window is not None and window.winfo_exists() and window.winfo_ismapped():
                    x, y = window.winfo_rootx(), window.winfo_rooty()
                    if x <= px < x + window.winfo_width() and y <= py < y + window.winfo_height():
                        return True
            except tk.TclError:
                pass
        return False

    def _place(self) -> None:
        win = self.win
        win.update_idletasks()
        height = win.winfo_reqheight()
        wl, wt, wr, wb = self._work_area()
        x, y = self.anchor
        # ширина — по самой длинной строке (шрифты на разных компьютерах разной ширины), но не меньше обычной
        width = min(max(int(WIDTH * self.scale), win.winfo_reqwidth()), wr - wl - 16)
        left = min(max(wl + 8, x - width + 24), wr - width - 8)
        top = y - height - 12 if y > (wt + wb) / 2 else y + 12  # над панелью задач, если она снизу
        top = max(wt + 8, min(top, wb - height - 8))
        win.geometry(f"{width}x{height}+{left}+{top}")
        self._main_geom = (width, height, left, top)

    def _round_corners(self, window) -> None:
        """Windows 11 — скруглённые углы окна (на Windows 10 просто ничего не делает)."""
        try:
            hwnd = self.h["frame_hwnd"](window)
            preference = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(preference),
                                                       ctypes.sizeof(preference))
        except Exception:  # noqa: BLE001 — косметика, не мешаем меню открыться
            pass

    # --- действия ----------------------------------------------------------------

    def _do(self, action: str, close: bool = False) -> None:
        """Выполнить пункт. Переключатели оставляют меню открытым (можно щёлкнуть несколько)."""
        if close:
            self.close()
        self.ui._handle_event(("tray", action))
        if not close and self.is_open():
            self._refresh(main=True, fly=True)

    _timer_on = False

    def _precise_timer(self, on: bool) -> None:
        """Таймер Windows по умолчанию тикает раз в 15,6 мс — кадры анимации то 16, то 31 мс, движение рывками.
        Пока меню открыто, просим 1 мс (так делают браузеры и плееры), потом возвращаем."""
        if on == TrayMenu._timer_on:
            return
        try:
            (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
            TrayMenu._timer_on = on
        except Exception:  # noqa: BLE001
            pass

    def _animate(self, duration: float, frame, done=None, key: str = "group") -> None:
        """Анимация по времени, а не по кадрам: опоздавший кадр не замедляет движение. frame(t), t: 0 → 1."""
        jobs = self.__dict__.setdefault("_anim_jobs", {})
        if jobs.get(key) is not None:
            try:
                self.root.after_cancel(jobs[key])
            except tk.TclError:
                pass
        start = time.perf_counter()
        stamps: list[float] = []
        work: list[float] = []

        def tick() -> None:
            now = time.perf_counter()
            stamps.append(now)
            t = min(1.0, (now - start) / duration)
            try:
                frame(t)
            except tk.TclError:
                jobs[key] = None
                return
            work.append(time.perf_counter() - now)
            if t < 1.0:
                jobs[key] = self.root.after(8, tick)
            else:
                jobs[key] = None
                worst = max((b - a for a, b in zip(stamps, stamps[1:])), default=0.0) * 1000
                if worst > 40 or self.h.get("log_all_anims"):  # рывок — в журнал, чтобы было видно у игроков
                    self.h.get("log", lambda *_: None)(
                        f"анимация меню ({key}): {len(stamps)} кадров, худший интервал {worst:.0f} мс, "
                        f"работа кадра в среднем {sum(work) / max(1, len(work)) * 1000:.0f} мс, "
                        f"максимум {max(work, default=0) * 1000:.0f} мс")
                if done:
                    done()

        tick()

    @staticmethod
    def _ease(t: float) -> float:
        return 1 - (1 - t) ** 3  # быстро в начале, мягко в конце

    _sliding = False

    def _toggle_group(self, name: str) -> None:
        """«Свои сообщения ▾» — гармошкой. Оба вида подменю (свёрнутое и раскрытое) рисуются целиком
        заранее, одно над другим; за кадр только сдвигается окно с нижними строками и меняется обрезка
        другого. Ничего не перестраивается и не перерисовывается — плавно, даже когда игра грузит
        компьютер (раньше каждый кадр пересчитывал все строки: 20–30 мс, 6 кадров вместо 15)."""
        if self._sliding or not self._fly_open():
            return
        opening = name not in self.expanded
        self._flush_transitions()
        old, old_geom = self.fly, self._fly_geom
        holder = self._group_holders.get(name, (None, None))[0]
        group_top = None
        try:
            if not opening and holder is not None and holder.winfo_ismapped():
                group_top = holder.winfo_rooty() - old.winfo_rooty()
        except tk.TclError:
            pass
        self.expanded = {name} if opening else set()
        new, self.fly_body = self._new_window("fly")
        self.fly = new
        self.render_fly()
        self._place_fly()
        new.deiconify()
        self._round_corners(new)
        old.lift()  # новое пока прозрачное и под старым
        self._paint_now(new)
        try:
            if opening:
                holder = self._group_holders.get(name, (None, None))[0]
                if holder is not None and holder.winfo_ismapped():
                    group_top = holder.winfo_rooty() - new.winfo_rooty()
            usable = group_top is not None and old.winfo_exists() and new.winfo_exists() and old_geom
        except tk.TclError:
            usable = False
        if not usable:  # не вышло — просто подменяем
            self._set_alpha(new, self.FULL_ALPHA)
            new.lift()
            self._move_focus(old, new)
            try:
                old.destroy()
            except tk.TclError:
                pass
            return
        tall, short = (new, old) if opening else (old, new)  # раскрытое окно стоит, свёрнутое едет
        tall_h = (self._fly_geom if opening else old_geom)[1]
        width, short_h, left, top = old_geom if opening else self._fly_geom
        full = max(1, tall_h - short_h)
        self._dying.append(old)
        if opening:
            self._region(tall, 0, short_h)
            self._set_alpha(tall, self.FULL_ALPHA)  # под старым, такое же сверху — ничего не видно
            self._region(short, group_top, short_h)  # от старого остаются только строки ниже группы
        else:
            self._move(short, left, top + full)  # нижние строки нового — ровно на месте нижних строк старого
            self._region(short, group_top, short_h)
            short.lift()
            self._set_alpha(short, self.FULL_ALPHA)
        self._sliding = True

        def frame(t: float) -> None:
            k = self._ease(t)
            off = round(full * (k if opening else 1 - k))
            self._move(short, left, top + off)
            self._region(tall, 0, off + short_h)

        def finish() -> None:
            self._sliding = False
            self._slide_end = None
            keep, drop = (tall, short) if opening else (short, tall)
            self._region(keep, None, None)
            if not opening:
                self._move(short, left, top)
                try:
                    short.geometry(f"{width}x{short_h}+{left}+{top}")
                except tk.TclError:
                    pass
            self._move_focus(drop, keep)
            if drop in self._dying:
                self._dying.remove(drop)
            try:
                drop.destroy()
            except tk.TclError:
                pass

        self._slide_end = finish
        self._animate(0.2 if opening else 0.17, frame, finish, key="group")

    def _region(self, window, y0, y1) -> None:
        """Видна только полоса окна от y0 до y1 (None — всё окно). Без перерисовки: всё уже нарисовано."""
        try:
            user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
            gdi32.CreateRectRgn.restype = ctypes.c_void_p
            user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
            hwnd = ctypes.c_void_p(self.h["frame_hwnd"](window))
            if y0 is None:
                user32.SetWindowRgn(hwnd, None, False)
            else:
                user32.SetWindowRgn(hwnd, gdi32.CreateRectRgn(0, int(y0), 20000, int(y1)), False)
        except Exception:  # noqa: BLE001
            pass

    def _move(self, window, x: int, y: int) -> None:
        """Сдвинуть окно сразу (через Tk сдвиг случился бы только в простое — рассинхрон с обрезкой)."""
        try:
            user32 = ctypes.windll.user32
            user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.SetWindowPos(ctypes.c_void_p(self.h["frame_hwnd"](window)), None, int(x), int(y), 0, 0,
                                0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
        except Exception:  # noqa: BLE001
            pass

    def _group_box(self, name: str, shown: bool) -> tk.Frame:
        """Группа строится всегда: свёрнутая просто не показана — по ней видно, сколько места оставить."""
        holder = tk.Frame(self.body, bg=C["bg"])
        if shown:
            holder.pack(fill="x")
        inner = tk.Frame(holder, bg=C["bg"])
        inner.pack(fill="x", side="top")
        self._group_holders[name] = (holder, inner)
        return inner

    # --- раскладка ---------------------------------------------------------------

    def render(self) -> None:
        self.body = self.main_body
        for child in self.body.winfo_children():
            child.destroy()
        self._page_main()
        tk.Frame(self.body, bg=C["bg"], height=6).pack(fill="x")

    def render_fly(self) -> None:
        if not self._fly_open() or self.fly_page is None:
            return
        self.body = self.fly_body
        self._remember_typed()
        self._entry = None
        self._group_holders = {}
        try:
            for child in self.body.winfo_children():
                child.destroy()
            {"translator": self._page_translator, "settings": self._page_settings, "hotkeys": self._page_hotkeys,
             "gemini_key": self._page_gemini_key, "deepl_key": self._page_deepl_key}[self.fly_page]()
            tk.Frame(self.body, bg=C["bg"], height=6).pack(fill="x")
        finally:
            self.body = self.main_body

    def _go(self, page: str) -> None:
        """Пункт с подменю (щелчок): открыть его сбоку."""
        self._cancel_hover()
        if self.is_open() and not (self.fly_page == page and self._fly_open()):
            self._open_fly(page)

    def _cancel_hover(self) -> None:
        if self._hover_job is not None:
            try:
                self.root.after_cancel(self._hover_job)
            except tk.TclError:
                pass
            self._hover_job = None

    def _hover_open(self, page: str) -> None:
        """Навёл мышь на «Переводчик ›» / «Ещё настройки ›» — подменю раскрывается само."""
        self._cancel_hover()
        if PARENT.get(self.fly_page, self.fly_page) == page and self._fly_open():
            return  # уже открыто (или открыт ключ из этого подменю)
        self._hover_job = self.root.after(160, lambda: self._go(page))

    def _hover_away(self) -> None:
        """Навёл на обычный пункт — открытое подменю закрывается (с задержкой: можно проскочить мимо)."""
        self._cancel_hover()
        if self._fly_open() and self.fly_page not in STICKY:
            self._hover_job = self.root.after(300, self._close_fly_and_redraw)

    def _close_fly_and_redraw(self) -> None:
        self._hover_job = None
        if self._fly_open():
            self._close_fly()
            if self.is_open():
                self._refresh(main=True, fly=False)

    def _translator_title(self) -> str:
        cfg, providers = self.ui.config, self.h["providers"]
        smart = cfg.get("translator_mode") != "strict"
        primary = (cfg.get("translators") or ["yandex"])[0]
        current = "умный выбор" if smart else f"только {providers.get(primary, ('?',))[0]}"
        if str(cfg.get("gemini_key", "")).strip() and cfg.get("use_gemini", True):
            current = f"Gemini + {current}"
        return current

    # главная: только то, что нужно каждый день
    def _page_main(self) -> None:
        ui = self.ui
        self._header()
        self._translation_card()
        arrow = "‹" if self._fly_left() else "›"
        away = self._hover_away  # навёл на обычный пункт — подменю закрывается
        self._anchor_rows["translator"] = self._row(
            "Переводчик", value=self._translator_title(), chevron=arrow,
            selected=PARENT.get(self.fly_page, self.fly_page) == "translator",
            action=lambda: self._go("translator"), on_hover=lambda: self._hover_open("translator"))
        if getattr(ui, "setup_mode", False):
            self._row("Закрыть настройку окон", hint=ui.setup_key, star=True,
                      action=lambda: self._do("setup", close=True), on_hover=away)
        else:
            self._row("Настройка окон", hint=ui.setup_key, action=lambda: self._do("setup", close=True),
                      on_hover=away)
        self._anchor_rows["hotkeys"] = self._row(
            "Горячие клавиши", chevron=arrow, selected=self.fly_page == "hotkeys", action=lambda: self._go("hotkeys"),
            on_hover=lambda: self._hover_open("hotkeys"))
        self._anchor_rows["settings"] = self._row(
            "Ещё настройки", chevron=arrow, selected=self.fly_page == "settings", action=lambda: self._go("settings"),
            on_hover=lambda: self._hover_open("settings"))
        if self.h.get("store"):
            self._row("Обновления", hint=f"{self.h['version']} · Microsoft Store", on_hover=away,
                      action=lambda: self.h["open_url"](self.h["store_updates_url"]))
        else:
            self._update_row()
        self._row("Сообщить о проблеме…", action=lambda: self._do("feedback", close=True), on_hover=away)
        tk.Frame(self.body, bg=C["border"], height=1).pack(fill="x", pady=(6, 0))
        self._row("Выход", danger=True, action=lambda: self._do("exit", close=True), on_hover=away)

    def _back(self, title: str) -> None:
        """Заголовок подменю."""
        tk.Label(self.body, text=title, bg=C["bg"], fg=C["text"], font=self.font_bold, anchor="w").pack(
            fill="x", padx=14, pady=(10, 6))
        tk.Frame(self.body, bg=C["border"], height=1).pack(fill="x", pady=(0, 4))

    # переводчик: кто переводит + Gemini
    def _page_translator(self) -> None:
        cfg, h = self.ui.config, self.h
        self._back("Переводчик")
        smart = cfg.get("translator_mode") != "strict"
        primary = (cfg.get("translators") or ["yandex"])[0]
        self._row("Умный выбор", radio=smart, action=lambda: self._do("provider:smart"))
        for name in h["provider_order"]:
            needs_key = name == "deepl" and not str(cfg.get("deepl_key", "")).strip()
            title = f"Только {h['providers'][name][0]}" + (" (нужен ключ…)" if needs_key else "")
            self._row(title, radio=not smart and primary == name,
                      action=(lambda: self._page("deepl_key")) if needs_key
                      else (lambda n=name: self._do(f"provider:{n}")))
        if str(cfg.get("deepl_key", "")).strip():
            self._row("Ключ DeepL", chevron="›", muted=True, action=lambda: self._page("deepl_key"))
        self._section("Нейросеть")
        gemini_key = bool(str(cfg.get("gemini_key", "")).strip())
        self._row("Gemini (нейросеть)", switch=gemini_key and cfg.get("use_gemini", True),
                  hint=None if gemini_key else "нужен ключ",
                  action=(lambda: self._do("gemini_toggle")) if gemini_key else (lambda: self._page("gemini_key")))
        self._row("Ключ Gemini", chevron="›", muted=True, action=lambda: self._page("gemini_key"))

    # всё остальное — редкие настройки
    def _page_settings(self) -> None:
        cfg, h = self.ui.config, self.h
        self._back("Ещё настройки")
        self._section("Что переводить")
        self._row("Мат — переводить матом", switch=cfg.get("profanity", True),
                  action=lambda: self._do("toggle_profanity"))
        self._row("Пояснять игровые сокращения", switch=cfg.get("explain_slang", True),
                  action=lambda: self._do("toggle_slang_notes"))
        self._row("Не переводить крики", switch=cfg.get("skip_yells", True), action=lambda: self._do("toggle_yells"))
        self._row("Сообщения аддонов", switch=cfg.get("translate_addon_messages", False),
                  action=lambda: self._do("toggle_addons"))
        own = cfg.get("own_messages", "off")
        own_titles = dict(h["own_modes"])
        self._row("Свои сообщения", value=own_titles.get(own, "").split(" — ")[0].lower(), chevron="own",
                  action=lambda: self._toggle_group("own"))
        box, saved = self._group_box("own", "own" in self.expanded), self.body
        self.body = box
        try:
            for mode, title in h["own_modes"]:
                self._row(title, radio=mode == own, indent=22, action=lambda m=mode: self._do(f"own:{m}"))
        finally:
            self.body = saved
        self._section("Ответ и окно")
        self._row("Ответ сразу в канал", switch=cfg.get("reply_channel_prefix", True),
                  action=lambda: self._do("toggle_channel_prefix"))
        self._row("История при наведении мыши", switch=cfg.get("reveal_on_hover", True),
                  action=lambda: self._do("toggle_reveal_hover"))
        self._row("Показывать язык сообщения", switch=cfg.get("show_language", False), hint="(EN)",
                  action=lambda: self._do("toggle_language"))
        self._section("Программа")
        if not h.get("store"):
            self._row("Обновлять автоматически", switch=cfg.get("auto_update", True),
                      action=lambda: self._do("toggle_auto_update"))
        self._row("Запускать вместе с Windows", switch=h["autostart_enabled"](),
                  action=lambda: self._do("toggle_autostart"))
        self._row("Анонимная статистика", switch=cfg.get("anonymous_stats", True), hint="без ников и чата",
                  action=lambda: self._do("toggle_stats"))
        if h.get("store"):
            self._row("Отозвать согласие на отправку текста…", action=lambda: self._do("revoke_consent", close=True))

    # --- подменю-формы: горячие клавиши, ключи ------------------------------------

    def _page(self, page: str) -> None:
        """Сменить содержимое открытого подменю (ключ Gemini/DeepL — из «Переводчика»)."""
        if not self._fly_open():
            return
        self._key_status = None
        self.fly_page = page
        self._refresh(main=True, fly=True)
        if page in ("gemini_key", "deepl_key"):
            self._focus_fly(self._entry)

    def _focus_fly(self, widget=None) -> None:
        """Подменю получает клавиатуру (Windows отдаёт её только активному окну)."""
        if not self._fly_open():
            return
        try:
            self.h["force_foreground"](self.h["frame_hwnd"](self.fly))
        except Exception:  # noqa: BLE001
            pass
        (widget or self.fly).focus_force()

    def _escape(self) -> None:
        if self._capture_key is not None:
            self._end_capture(("Нажми на действие, потом нужное сочетание.", C["muted"]))
        elif self.fly_page in PARENT and self._fly_open():
            self._page(PARENT[self.fly_page])
        else:
            self.close()

    def _remember_typed(self) -> None:
        if self._entry is not None:
            try:
                self._typed[self.fly_page or ""] = self._entry.get()
            except tk.TclError:
                pass

    def _back_link(self, parent: str, title: str) -> None:
        row = tk.Frame(self.body, bg=C["bg"], cursor="hand2")
        row.pack(fill="x")
        back = tk.Label(row, text="‹", bg=C["bg"], fg=C["muted"], font=self.font_title)
        back.pack(side="left", padx=(12, 6), pady=(6, 4))
        label = tk.Label(row, text=title, bg=C["bg"], fg=C["text"], font=self.font_bold, anchor="w")
        label.pack(side="left", fill="x", pady=(8, 4))
        self._bind([row, back, label], C["bg"], C["hover"], lambda: self._page(parent))
        tk.Frame(self.body, bg=C["border"], height=1).pack(fill="x", pady=(2, 4))

    def _text(self, value: str, color: str | None = None, top: int = 0, small: bool = True) -> tk.Label:
        label = tk.Label(self.body, text=value, bg=C["bg"], fg=color or C["muted"], justify="left", anchor="w",
                         font=self.font_small if small else self.font, wraplength=int(292 * self.scale))
        label.pack(fill="x", padx=14, pady=(top, 0))
        return label

    def _link(self, value: str, url: str, top: int = 6) -> None:
        label = tk.Label(self.body, text=value, bg=C["bg"], fg="#a99bff", cursor="hand2", justify="left",
                         anchor="w", font=(self.font_small[0], self.font_small[1], "underline"),
                         wraplength=int(292 * self.scale))
        label.pack(fill="x", padx=14, pady=(top, 0))
        label.bind("<Button-1>", lambda _e: self.h["open_url"](url))

    def _button(self, parent, text: str, action, primary: bool = True, danger: bool = False) -> tk.Label:
        base = "#4a2633" if danger else C["accent"] if primary else "#2a2d3d"
        hover = "#5e3040" if danger else "#8f73ff" if primary else "#363a50"
        button = tk.Label(parent, text=text, bg=base, fg="#ffffff", font=self.font_bold, cursor="hand2",
                          padx=12, pady=5)
        self._bind([button], base, hover, action)
        return button

    def _key_entry(self, page: str, saved: str) -> tk.Entry:
        entry = tk.Entry(self.body, font=self.font, bg=C["card"], fg=C["text"], insertbackground=C["text"],
                         relief="flat", highlightthickness=1, highlightbackground=C["border"],
                         highlightcolor=C["accent"])
        entry.insert(0, self._typed.get(page, saved))
        entry.pack(fill="x", padx=14, pady=(8, 4), ipady=4)
        entry.bind("<Button-1>", lambda _e: self._focus_fly(entry), add="+")
        self._entry = entry
        return entry

    def _status_line(self) -> tk.Label:
        text, color = self._key_status or ("", C["muted"])
        label = self._text(text, color)
        self._status_label = label
        return label

    def _set_status(self, text: str, color: str) -> None:
        self._key_status = (text, color)
        label = getattr(self, "_status_label", None)
        if label is not None:
            try:
                label.configure(text=text, fg=color)
            except tk.TclError:
                pass
        self._place_fly()

    def _page_hotkeys(self) -> None:
        cfg, h = self.ui.config, self.h
        self._back("Горячие клавиши")
        for key, title in h["hotkey_fields"]:
            if key == "history_hotkey" and not cfg.get(key) and not self._capture_key == key:
                continue  # у новых этой клавиши нет (прошлые переводы — мышью над чатом)
            waiting = self._capture_key == key
            value = "нажми сочетание…" if waiting else (h["hotkey_label"](cfg.get(key, "")) or "нет")
            self._row(title, value=value, value_color=C["gold"] if waiting else C["accent"],
                      selected=waiting, action=lambda k=key: self._start_capture(k))
        text, color = self._capture_msg or ("Нажми на действие, потом нужное сочетание. Клавиши работают, "
                                            "только пока открыт WoW.", C["faint"])
        self._text(text, color, top=6)
        tk.Frame(self.body, bg=C["border"], height=1).pack(fill="x", pady=(8, 0))
        self._row("Стандартные: Shift+Enter, Ctrl+Enter, F11", muted=True, action=self._reset_hotkeys)

    def _start_capture(self, key: str) -> None:
        self._capture_key = key
        self._capture_msg = ("Жми сочетание: например Shift+Enter или F9. Esc — отмена.", C["gold"])
        self.ui.hotkey_capturing = True
        self.ui.suspend_hotkeys()  # иначе нажатое сочетание перехватит сама программа
        self._refresh(main=False, fly=True)
        self._focus_fly()

    def _on_fly_key(self, event) -> str | None:
        if self.fly_page != "hotkeys" or self._capture_key is None:
            return None
        spec, problem = self.h["spec_from_key_event"](event.state, event.keysym, getattr(event, "keycode", None))
        if problem:
            self._capture_msg = (problem, C["danger"])
        elif spec:
            cfg = self.ui.config
            taken = [title for key, title in self.h["hotkey_fields"]
                     if key != self._capture_key and str(cfg.get(key, "")).lower() == spec]
            if taken:
                self._capture_msg = (f"{self.h['hotkey_label'](spec)} уже у действия «{taken[0]}» — выбери другое.",
                                     C["danger"])
            else:
                cfg[self._capture_key] = spec
                self.h["save_config"](cfg)
                self._end_capture((f"Сохранено: {self.h['hotkey_label'](spec)}", C["green"]))
                return "break"
        else:
            return "break"  # пока зажат только Ctrl/Shift — ждём основную клавишу
        self._refresh(main=False, fly=True)
        return "break"

    def _end_capture(self, message: tuple[str, str] | None) -> None:
        self._capture_key = None
        self._capture_msg = message
        self.ui.hotkey_capturing = False
        self.ui.apply_hotkeys(announce=False)
        if self.is_open():
            self._refresh(main=True, fly=True)

    def _reset_hotkeys(self) -> None:
        cfg = self.ui.config
        cfg.update(self.h["default_hotkeys"])
        self.h["save_config"](cfg)
        self._end_capture(("Вернул клавиши по умолчанию.", C["green"]))

    def _page_gemini_key(self) -> None:
        cfg = self.ui.config
        self._back_link("translator", "Ключ Gemini")
        self._text("Gemini — нейросеть Google: понимает игру, сленг и весь разговор в чате. Нужен свой "
                   "бесплатный ключ, банковская карта не нужна.", C["text"], top=2)
        self._text("В России Gemini недоступен — там оставь «Умный выбор».", C["danger"], top=4)
        self._link("1. Получить ключ в Google AI Studio → «Create API key»", self.h["gemini_key_url"])
        self._text("2. Вставь ключ сюда:", C["text"], top=6)
        self._key_entry("gemini_key", str(cfg.get("gemini_key", "")))
        self._status_line()
        buttons = tk.Frame(self.body, bg=C["bg"])
        buttons.pack(fill="x", padx=14, pady=(6, 2))
        self._check_button = self._button(buttons, "Проверить и включить", self._check_gemini)
        self._check_button.pack(side="right")
        if str(cfg.get("gemini_key", "")).strip() and cfg.get("use_gemini", True):
            self._button(buttons, "Выключить", self._gemini_off, danger=True).pack(side="left")
        self._text("На бесплатном тарифе Google может использовать тексты запросов для улучшения моделей.",
                   C["faint"], top=6)

    def _gemini_off(self) -> None:
        self.ui.set_gemini(False)
        self._page("translator")

    def _check_gemini(self) -> None:
        if self._checking or self._entry is None:
            return
        key = self._entry.get().strip()
        if not key:
            self._set_status("Вставь ключ — без него Gemini не переведёт.", C["danger"])
            return
        self._checking = True
        self._set_status("Проверяю ключ…", C["muted"])
        box: dict = {}
        import threading
        threading.Thread(target=lambda: box.update(result=self.h["check_gemini"](key)), daemon=True).start()

        def wait() -> None:
            if "result" not in box:
                self.root.after(200, wait)
                return
            self._checking = False
            ok, detail, kind = box["result"]
            if ok or kind in ("limit", "busy"):  # ключ рабочий (лимит на сейчас кончился — вернётся сам)
                self.ui.config["gemini_key"] = key
                self._typed.pop("gemini_key", None)
                self.ui.set_gemini(True, detail if ok else "")
                if self.is_open():
                    self._page("translator")
                return
            self._set_status(self.h["gemini_problems"].get(kind) or f"Не получилось: {detail}", C["danger"])

        self.root.after(200, wait)

    def _page_deepl_key(self) -> None:
        cfg = self.ui.config
        self._back_link("translator", "Ключ DeepL")
        self._text("DeepL переводит только со своим ключом. Бесплатный тариф — 500 000 символов в месяц.",
                   C["text"], top=2)
        self._text("В России DeepL заблокирован — там оставь «Умный выбор».", C["danger"], top=4)
        self._link("1. Подключить бесплатный тариф «DeepL API Free»", self.h["deepl_signup_url"])
        self._link("2. Открыть «Ключи API» и скопировать ключ", self.h["deepl_keys_url"], top=4)
        self._text("3. Вставь ключ (заканчивается на «:fx»):", C["text"], top=6)
        self._key_entry("deepl_key", str(cfg.get("deepl_key", "")))
        self._status_line()
        buttons = tk.Frame(self.body, bg=C["bg"])
        buttons.pack(fill="x", padx=14, pady=(6, 2))
        self._button(buttons, "Сохранить и включить DeepL", self._save_deepl).pack(side="right")

    def _save_deepl(self) -> None:
        key = self._entry.get().strip() if self._entry is not None else ""
        if not key:
            self._set_status("Вставь ключ — без него DeepL не переведёт.", C["danger"])
            return
        self.ui.config["deepl_key"] = key
        self._typed.pop("deepl_key", None)
        self.ui._set_translator("deepl")
        if self.is_open():
            self._page("translator")

    def _header(self) -> None:
        head = tk.Frame(self.body, bg=C["bg"])
        head.pack(fill="x", padx=14, pady=(12, 8))
        if self._icon is None:
            try:
                self._icon = tk.PhotoImage(file=self.h["icon_path"]).subsample(2)  # 64 → 32 px
            except tk.TclError:
                self._icon = False
        if self._icon:
            tk.Label(head, image=self._icon, bg=C["bg"]).pack(side="left", padx=(0, 10))
        text = tk.Frame(head, bg=C["bg"])
        text.pack(side="left", fill="x", expand=True)
        tk.Label(text, text="Forever Translator", bg=C["bg"], fg=C["text"], font=self.font_title,
                 anchor="w").pack(fill="x")
        tk.Label(text, text=f"переводчик чата WoW · версия {self.h['version']}", bg=C["bg"], fg=C["muted"],
                 font=self.font_small, anchor="w").pack(fill="x")

    def _translation_card(self) -> None:
        on = self.ui.translation_on
        card = tk.Frame(self.body, bg=C["card"], cursor="hand2")
        card.pack(fill="x", padx=10, pady=(0, 6))
        inner = tk.Frame(card, bg=C["card"])
        inner.pack(fill="x", padx=12, pady=10)
        switch = self._switch(inner, on, C["card"], big=True)
        switch.pack(side="right", padx=(10, 0))  # сначала переключатель — длинный текст его не вытеснит
        left = tk.Frame(inner, bg=C["card"])
        left.pack(side="left", fill="x", expand=True)
        title = tk.Label(left, text="Перевод чата", bg=C["card"], fg=C["text"], font=self.font_bold, anchor="w")
        title.pack(fill="x")
        key = self.h["hotkey_label"](self.ui.config.get("toggle_hotkey", "ctrl+shift+p"))
        status = f"● включён · {key}" if on else f"○ выключен · {key}"
        sub = tk.Label(left, text=status, bg=C["card"], fg=C["green"] if on else C["muted"], font=self.font_small,
                       anchor="w")
        sub.pack(fill="x")
        widgets = [card, inner, left, title, sub, switch]
        self._bind(widgets, C["card"], "#272a3d", lambda: self._do("toggle_translation"))

    def _section(self, title: str) -> None:
        tk.Label(self.body, text=title.upper(), bg=C["bg"], fg=C["faint"], font=self.font_section,
                 anchor="w").pack(fill="x", padx=14, pady=(8, 2))

    def _switch(self, parent, on: bool, bg: str, big: bool = False) -> tk.Canvas:
        w, h = (40, 22) if big else (34, 18)
        w, h = round(w * self.scale), round(h * self.scale)
        canvas = tk.Canvas(parent, width=w, height=h, bg=bg, highlightthickness=0, bd=0)
        color = C["accent"] if on else C["off"]
        r = h / 2
        canvas.create_oval(0, 0, h, h, fill=color, outline=color)
        canvas.create_oval(w - h, 0, w, h, fill=color, outline=color)
        canvas.create_rectangle(r, 0, w - r, h, fill=color, outline=color)
        k = h - 6
        kx = w - h + 3 if on else 3
        canvas.create_oval(kx, 3, kx + k, 3 + k, fill=C["knob"], outline=C["knob"])
        return canvas

    def _row(self, title: str, *, value: str | None = None, hint: str | None = None, switch: bool | None = None,
             radio: bool | None = None, chevron: str | None = None, indent: int = 0, danger: bool = False,
             star: bool = False, muted: bool = False, bold: bool = False, selected: bool = False,
             value_color: str | None = None, action=None, on_hover=None) -> tk.Frame:
        base = C["hover"] if selected else C["bg"]
        row = tk.Frame(self.body, bg=base, cursor="hand2" if action else "")
        row.pack(fill="x")
        inner = tk.Frame(row, bg=C["bg"])
        inner.pack(fill="x", padx=(14 + indent, 14), pady=6)
        widgets = [row, inner]
        if radio is not None:
            k = self.scale
            dot = tk.Canvas(inner, width=round(16 * k), height=round(16 * k), bg=C["bg"], highlightthickness=0, bd=0)
            dot.create_oval(2 * k, 2 * k, 14 * k, 14 * k, outline=C["accent"] if radio else C["faint"], width=2 * k)
            if radio:
                dot.create_oval(5 * k, 5 * k, 11 * k, 11 * k, fill=C["accent"], outline="")
            dot.pack(side="left", padx=(0, 8))
            widgets.append(dot)
        color = C["gold"] if star else C["muted"] if muted else C["text"]
        label = tk.Label(inner, text=title, bg=C["bg"], fg=color, font=self.font_bold if star or bold else self.font,
                         anchor="w")
        label.pack(side="left")
        widgets.append(label)
        if switch is not None:
            sw = self._switch(inner, bool(switch), C["bg"])
            sw.pack(side="right")
            widgets.append(sw)
        if chevron is not None:
            arrow = tk.Label(inner, text="▾" if chevron in self.expanded else chevron if chevron in "‹›" else "›",
                             bg=C["bg"], fg=C["muted"],
                             font=self.font_bold)
            arrow.pack(side="right", padx=(6, 0))
            widgets.append(arrow)
        if value:
            val = tk.Label(inner, text=value, bg=C["bg"],
                           fg=value_color or (C["accent"] if chevron else C["muted"]),
                           font=self.font_bold if value_color else self.font_small)
            val.pack(side="right")
            widgets.append(val)
        if hint:
            hint_label = tk.Label(inner, text=hint, bg=C["bg"], fg=C["faint"], font=self.font_small)
            hint_label.pack(side="right", padx=(6, 8 if switch is not None else 0))
            widgets.append(hint_label)
        if selected:
            for w in widgets:
                try:
                    w.configure(bg=base)
                except tk.TclError:
                    pass
        if action:
            hover = "#3a2026" if danger else C["hover"]
            self._bind(widgets, base, hover, action, danger_label=label if danger else None)
        if on_hover is not None:
            for w in widgets:
                w.bind("<Enter>", lambda _e: on_hover(), add="+")
        return row

    # --- обновления прямо в меню: без отдельных окон, с анимацией ---------------------

    UPD_TINT = {"latest": "#123222", "available": "#241f3d", "error": "#33181e"}

    def _stop_upd_anim(self) -> None:
        if self._upd_job is not None:
            try:
                self.root.after_cancel(self._upd_job)
            except tk.TclError:
                pass
            self._upd_job = None

    def _upd_after(self, ms: int, fn) -> None:
        self._stop_upd_anim()
        self._upd_job = self.root.after(ms, fn)

    def _checked_text(self) -> str:
        checked = self.h.get("last_update_check", lambda: 0.0)()
        return time.strftime("проверено в %H:%M", time.localtime(checked)) if checked else "ещё не проверялось"

    def _update_row(self) -> None:
        self._upd_box = tk.Frame(self.body, bg=C["bg"])
        self._upd_box.pack(fill="x")
        self._fill_upd()

    def _fill_upd(self) -> None:
        self._stop_upd_anim()
        for child in self._upd_box.winfo_children():
            child.destroy()
        st = self.upd
        if st["state"] == "idle" and self.ui.tray is not None and getattr(self.ui.tray, "update_label", None):
            version = self.h.get("update_available", lambda: None)()
            if version:  # автопроверка уже нашла новую версию
                st = self.upd = {"state": "available", "version": version, "size": ""}
        state = st["state"]
        tint = self.UPD_TINT.get(state)
        bg = tint if tint and not st.get("fresh") else C["bg"]
        clickable = state in ("idle", "latest", "error", "available")
        row = tk.Frame(self._upd_box, bg=bg, cursor="hand2" if clickable else "")
        row.pack(fill="x")
        inner = tk.Frame(row, bg=bg)
        inner.pack(fill="x", padx=14, pady=6)
        size = round(18 * self.scale)
        icon = tk.Canvas(inner, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        icon.pack(side="left", padx=(0, 8))
        titles = {"idle": "Проверить обновления", "checking": "Проверяю обновления…",
                  "latest": f"Последняя версия · {self.h['version']}",
                  "available": f"Доступна версия {st.get('version', '')}",
                  "downloading": "Скачиваю обновление…", "error": "Не удалось проверить"}
        colors = {"latest": C["green"], "available": C["gold"], "error": C["danger"], "checking": C["muted"],
                  "downloading": C["muted"]}
        title = tk.Label(inner, text=titles[state], bg=bg, fg=colors.get(state, C["text"]), anchor="w",
                         font=self.font_bold if state in ("latest", "available") else self.font)
        title.pack(side="left")
        widgets = [row, inner, icon, title]
        hint, pill = None, None
        if state == "available":
            pill = tk.Label(inner, text="Обновить", bg=C["accent"], fg="#ffffff", font=self.font_bold,
                            padx=10, pady=1, cursor="hand2")
            pill.pack(side="right")
            pill.bind("<Button-1>", lambda _e: self._install_inline())
        else:
            text = {"idle": self._checked_text(), "error": "повторить",
                    "downloading": st.get("size", "")}.get(state, "")
            if text:
                hint = tk.Label(inner, text=text, bg=bg, fg=C["muted"] if state == "error" else C["faint"],
                                font=self.font_small)
                hint.pack(side="right")
                widgets.append(hint)
        self._upd_widgets = {"row": row, "inner": inner, "icon": icon, "title": title, "hint": hint,
                             "pill": pill, "state": state}
        if clickable:
            action = self._install_inline if state == "available" else self._start_update_check
            self._bind(widgets, tint or C["bg"], C["hover"], action)
        for w in widgets + ([pill] if pill else []):
            w.bind("<Enter>", lambda _e: self._hover_away(), add="+")
        if state in ("checking", "downloading"):
            self._spin()
        elif st.get("fresh"):
            st["fresh"] = False
            self._reveal(state, tint)
        else:
            self._draw_upd_icon(state, 1.0)
            if pill is not None:
                self._pulse()

    def _paint_upd_bg(self, color: str) -> None:
        for key in ("row", "inner", "icon", "title", "hint"):
            w = self._upd_widgets.get(key)
            if w is not None and w.winfo_exists():
                w.configure(bg=color)

    @staticmethod
    def _blend(a: str, b: str, t: float) -> str:
        ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
        cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))

    def _draw_upd_icon(self, state: str, t: float = 1.0, angle: float = 90) -> None:
        c = self._upd_widgets.get("icon")
        if c is None or not c.winfo_exists():
            return
        c.delete("all")
        s, k = int(c["width"]), self.scale
        cx = cy = s / 2
        p = 2 * k
        if state in ("checking", "downloading"):
            c.create_oval(p, p, s - p, s - p, outline=C["off"], width=2 * k)
            c.create_arc(p, p, s - p, s - p, start=angle, extent=110, style="arc", outline=C["accent"], width=2 * k)
        elif state in ("latest", "available", "error"):
            fill = {"latest": C["green"], "available": C["accent"], "error": C["danger"]}[state]
            r = (s / 2 - 1) * (0.55 + 0.45 * min(1.0, t * 1.6))  # круг «вырастает», потом рисуется знак
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill, outline="")
            mark = max(0.0, min(1.0, (t - 0.35) / 0.65))
            if mark <= 0:
                return
            if state == "latest":  # галочка штрихом: короткий отрезок, потом длинный
                pts = [(0.28 * s, 0.52 * s), (0.44 * s, 0.68 * s), (0.74 * s, 0.35 * s)]
                l1, l2 = math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2])
                done = (l1 + l2) * mark
                line = [pts[0]]
                if done <= l1:
                    f = done / l1
                    line.append((pts[0][0] + (pts[1][0] - pts[0][0]) * f, pts[0][1] + (pts[1][1] - pts[0][1]) * f))
                else:
                    f = (done - l1) / l2
                    line += [pts[1], (pts[1][0] + (pts[2][0] - pts[1][0]) * f, pts[1][1] + (pts[2][1] - pts[1][1]) * f)]
                c.create_line(*[v for pt in line for v in pt], fill="#ffffff", width=2.2 * k, capstyle="round",
                              joinstyle="round")
            elif state == "available":  # стрелка вниз
                top, bottom = 0.27 * s, 0.27 * s + 0.44 * s * mark
                c.create_line(cx, top, cx, bottom, fill="#ffffff", width=2 * k, capstyle="round")
                if mark >= 1:
                    c.create_line(0.33 * s, 0.52 * s, cx, 0.71 * s, 0.67 * s, 0.52 * s, fill="#ffffff", width=2 * k,
                                  capstyle="round", joinstyle="round")
            else:  # «!»
                c.create_line(cx, 0.26 * s, cx, 0.26 * s + 0.32 * s * mark, fill="#ffffff", width=2.2 * k,
                              capstyle="round")
                if mark >= 1:
                    c.create_oval(cx - 1.4 * k, 0.72 * s - 1.4 * k, cx + 1.4 * k, 0.72 * s + 1.4 * k, fill="#ffffff",
                                  outline="")
        else:  # idle — круговая стрелка «обновить»
            c.create_arc(p, p, s - p, s - p, start=70, extent=290, style="arc", outline=C["muted"], width=1.8 * k)
            a = math.radians(70)
            r = s / 2 - p
            x, y = cx + r * math.cos(a), cy - r * math.sin(a)
            c.create_polygon(x - 3.2 * k, y - 3.2 * k, x + 2.6 * k, y - 0.2 * k, x - 2.4 * k, y + 3.4 * k,
                             fill=C["muted"], outline="")

    def _spin(self, start: float | None = None) -> None:
        """Крутилка: угол — от времени (оборот за 0,9 с), поэтому вращение ровное, даже если кадр опоздал."""
        if self._upd_widgets.get("state") not in ("checking", "downloading"):
            return
        start = time.perf_counter() if start is None else start
        angle = (90 - (time.perf_counter() - start) * 400) % 360
        self._draw_upd_icon(self._upd_widgets["state"], angle=angle)
        self._upd_after(12, lambda: self._spin(start))

    def _reveal(self, state: str, tint: str | None, duration: float = 0.42) -> None:
        start = time.perf_counter()

        def step() -> None:
            t = min(1.0, (time.perf_counter() - start) / duration)
            self._draw_upd_icon(state, self._ease(t))
            if tint:  # подсветка строки плавно разгорается
                self._paint_upd_bg(self._blend(C["bg"], tint, self._ease(min(1.0, t * 1.6))))
            if t < 1.0:
                self._upd_after(8, step)
            elif self._upd_widgets.get("pill") is not None:
                self._pulse()

        step()

    def _pulse(self, start: float | None = None) -> None:
        """Кнопка «Обновить» мягко «дышит»: период 1,6 с."""
        pill = self._upd_widgets.get("pill")
        if pill is None or not pill.winfo_exists():
            return
        start = time.perf_counter() if start is None else start
        t = (math.sin((time.perf_counter() - start) * math.tau / 1.6 - math.pi / 2) + 1) / 2
        pill.configure(bg=self._blend(C["accent"], "#a08bff", t * 0.7))
        self._upd_after(16, lambda: self._pulse(start))

    def _start_update_check(self) -> None:
        self.upd = {"state": "checking", "started": time.time()}
        self._rerender_main()
        try:
            self.h["check_updates_inline"](self._on_update_result)
        except Exception:  # noqa: BLE001
            self._on_update_result("error", "проверка не запустилась")

    def _install_inline(self) -> None:
        size = self.upd.get("size", "")
        self.upd = {"state": "downloading", "size": size, "started": time.time()}
        self._rerender_main()
        try:
            self.h["install_update_inline"](self._on_update_result)
        except Exception:  # noqa: BLE001
            self._on_update_result("error", "обновление не запустилось")

    def _on_update_result(self, kind: str, *info) -> None:
        """Итог проверки (из основной программы). Крутилка видна хотя бы полсекунды — не мелькает."""
        started = self.upd.get("started", 0.0)
        wait = max(0, int((0.6 - (time.time() - started)) * 1000))
        if kind == "latest":
            new = {"state": "latest", "fresh": True}
        elif kind == "available":
            new = {"state": "available", "version": info[0] if info else "", "size": info[1] if len(info) > 1 else "",
                   "fresh": True}
        else:
            new = {"state": "error", "text": info[0] if info else "", "fresh": True}

        def apply() -> None:
            self.upd = new
            if self.is_open():
                self._rerender_main()

        self.root.after(wait, apply)

    def _rerender_main(self) -> None:
        """Сменилось состояние проверки — перерисовываем только строку обновлений, а не всё меню
        (от этого оно мигало). Размер окна трогаем, только если строка не влезла."""
        if not self.is_open():
            return
        box = getattr(self, "_upd_box", None)
        if box is None or not box.winfo_exists():
            self._refresh(main=True, fly=False)
            return
        self._fill_upd()  # строка той же высоты — окно не трогаем

    def _bind(self, widgets, normal: str, hover: str, action, danger_label=None) -> None:
        def paint(color, fg=None):
            for w in widgets:
                try:
                    w.configure(bg=color)
                except tk.TclError:
                    pass
            if danger_label is not None:
                danger_label.configure(fg=fg or C["text"])

        for w in widgets:
            w.bind("<Enter>", lambda _e: paint(hover, C["danger"]))
            w.bind("<Leave>", lambda _e: paint(normal))
            w.bind("<Button-1>", lambda _e: action())
