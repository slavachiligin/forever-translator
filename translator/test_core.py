"""Проверки ядра: python -m unittest test_core  (из папки translator).

Тест с живым Google запускается, только если задать FT_ONLINE=1.
"""

import os
import unittest

import core


class ParseLineTest(unittest.TestCase):
    def test_plain_party_line(self):
        line = core.parse_line("11/28 20:12:34.567  [Группа] [Pablo-Sanguino]: hola a todos\n")
        self.assertEqual(line.header, "[Группа] [Pablo-Sanguino]")
        self.assertEqual(line.text, "hola a todos")
        self.assertFalse(line.numbered_channel)

    def test_line_with_link_codes(self):
        raw = ("11/28 20:12:34.567  |Hchannel:PARTY|h[Группа]|h |Hplayer:Pablo-Sanguino:12:PARTY|h"
               "[Pablo-Sanguino]|h: mira |cffa335ee|Hitem:19019::::::::60:::::|h[Thunderfury]|h|r jaja")
        line = core.parse_line(raw)
        self.assertEqual(line.header, "[Группа] [Pablo-Sanguino]")
        self.assertEqual(line.text, "mira [Thunderfury] jaja")

    def test_text_with_colon_kept_whole(self):
        line = core.parse_line("11/28 20:12:34.567  [Группа] [Bob]: note: wait for me")
        self.assertEqual(line.text, "note: wait for me")

    def test_numbered_channel_flagged(self):
        line = core.parse_line("11/28 20:12:34.567  [2. Торговля] [Seller]: WTS boost")
        self.assertTrue(line.numbered_channel)

    def test_say_format(self):
        line = core.parse_line("11/28 20:12:34.567  Pablo говорит: hola")
        self.assertEqual(line.header, "Pablo говорит")
        self.assertEqual(line.text, "hola")

    def test_system_line_ignored(self):
        self.assertIsNone(core.parse_line("11/28 20:12:34.567  Pablo-Sanguino выходит из группы."))
        self.assertIsNone(core.parse_line(""))


class ClassifyHeaderTest(unittest.TestCase):
    def test_player_messages_pass(self):
        for header in ["[Группа] [Pablo]", "[Лидер группы] Brann Oakley", "[Arvel Stormhand] шепчет",
                       "Arvel Stormhand шепчет", "[2. Торговля] [Seller]", "[16:20] [Группа] [Pablo]",
                       "[Pablo] говорит"]:
            self.assertIsNone(core.classify_header(header), header)

    def test_skipped(self):
        self.assertEqual(core.classify_header("Муча Kycopa говорит"), "речь NPC")
        self.assertEqual(core.classify_header("Вы шепчете [otkat]"), "это твоё сообщение")
        self.assertEqual(core.classify_header("[Вы шепчете otkat]"), "это твоё сообщение")
        self.assertEqual(core.classify_header("[HealBot] 26.11.27 загружен. For options use"),
                         "не похоже на сообщение игрока")

    def test_exotic_language_is_garbage(self):
        self.assertNotIn("jam", core.PLAYER_LANGS)
        self.assertIn("es", core.PLAYER_LANGS)


class FilterTest(unittest.TestCase):
    def test_glossary(self):
        self.assertEqual(core.glossary_lookup("TY!"), ("en", "спасибо"))
        self.assertEqual(core.glossary_lookup("gg wp"), (None, "хорошая игра, хорошо сыграли"))
        self.assertIsNone(core.glossary_lookup("thank you very much for the run"))

    def test_cyrillic_is_my_language(self):
        self.assertTrue(core.looks_like_language("всем привет", "ru"))
        self.assertTrue(core.looks_like_language("го в [Мертвые копи]", "ru"))
        self.assertFalse(core.looks_like_language("hola a todos", "ru"))

    def test_nothing_to_translate(self):
        self.assertFalse(core.worth_translating("+"))
        self.assertFalse(core.worth_translating("1"))
        self.assertFalse(core.worth_translating(":)"))
        self.assertTrue(core.worth_translating("ok go"))


class TranslatorTest(unittest.TestCase):
    def test_cache_and_glossary(self):
        calls = []

        def fake(text, target, source):
            calls.append(text)
            return f"<{text}>", "es"

        tr = core.Translator(translate_fn=fake)
        self.assertEqual(tr.translate("hola", "ru").translated, "<hola>")
        self.assertEqual(tr.translate("hola", "ru").source_lang, "es")
        self.assertEqual(calls, ["hola"])  # второй раз — из кеша
        self.assertTrue(tr.translate("ty", "ru").from_glossary)
        self.assertEqual(calls, ["hola"])

    def test_abbreviations_expanded_before_google(self):
        seen = []
        tr = core.Translator(translate_fn=lambda text, target, source: (seen.append(text) or text, "fr"))
        result = tr.translate("dsl je dois partir, thx", "ru")
        self.assertEqual(seen, ["désolé je dois partir, thanks"])
        self.assertEqual(result.original, "dsl je dois partir, thx")  # показываем оригинал как есть
        self.assertEqual(core.expand_abbreviations("Dslpls"), "Dslpls")  # только целые слова

    def test_russian_slang(self):
        self.assertEqual(core.expand_russian_slang("подожди хила, через минуту пулим"),
                         "подожди healer, через минуту начинаем бой")
        self.assertEqual(core.expand_russian_slang("Не пуль пока"), "не начинай бой пока")
        self.assertEqual(core.expand_russian_slang("хилый танк"), "хилый танк")  # не часть слова

    def test_error_does_not_raise(self):
        def broken(text, target, source):
            raise OSError("нет сети")

        result = core.Translator(translate_fn=broken, retry_delays=(0,)).translate("hola", "ru")
        self.assertIn("нет сети", result.error)

    def test_retries_after_timeout(self):
        calls = []

        def flaky(text, target, source):
            calls.append(1)
            if len(calls) < 3:
                raise OSError("нет связи с Google Translate (код WinINet 12002)")
            return "привет", "en"

        result = core.Translator(translate_fn=flaky, attempts=3, retry_delays=(0,)).translate("hello there", "ru")
        self.assertEqual((result.translated, result.error, len(calls)), ("привет", None, 3))

    def test_friendly_timeout_text(self):
        def dead(text, target, source):
            raise OSError("нет связи с Google Translate (код WinINet 12002)")

        result = core.Translator(translate_fn=dead, retry_delays=(0,)).translate("hello there", "ru")
        self.assertIn("переводчик не ответил вовремя", result.error)


class TrackerTest(unittest.TestCase):
    def test_reply_language_is_last_message(self):
        t = core.LanguageTracker(window_sec=600)
        self.assertEqual(t.current(now=0), "en")
        t.add("es", now=1, who="Pablo")
        t.add("es", now=2, who="Pablo")
        t.add("de", now=3, who="Lukas")
        t.add("ru", now=4, who="Вася")  # свой язык не считается
        self.assertEqual(t.current(now=5), "de")  # последний, хоть испанских и больше
        self.assertEqual(t.recent(now=5), [("de", "Lukas"), ("es", "Pablo")])
        self.assertEqual(t.current(now=700), "en")  # всё устарело
        self.assertEqual(t.recent(now=700), [])


def W(text, x, y=0, w=None, h=14):
    return core.OcrWord(text, x, y, w if w is not None else len(text) * 7, h)


class MergeOcrTest(unittest.TestCase):
    def test_cyrillic_twins_in_english_message_become_latin(self):
        cyr = [W("[Рейд]", 0), W("[Mira]:", 60), W("all", 120), W("inc", 150), W("гоот", 180)]
        lat = [W("[Peйд]", 0), W("[Mira]:", 60), W("all", 120), W("inc", 150)]
        self.assertEqual(core.merge_line(cyr, lat), "[Рейд] [Mira]: all inc room")

    def test_picks_cyrillic_labels_and_latin_message(self):
        cyr = [W("[Группа]", 0), W("[РаЫо]:", 70), W("hola", 130), W("а", 165), W("todos", 180)]
        lat = [W("[rpynna]", 0), W("[Pablo]:", 70), W("hola", 130), W("a", 165), W("todos", 180)]
        self.assertEqual(core.merge_line(cyr, lat), "[Группа] [Pablo]: hola a todos")

    def test_russian_message_kept_cyrillic(self):
        cyr = [W("[Группа]", 0), W("[Вася]:", 70), W("всем", 130), W("привет,", 170), W("идём", 230)]
        lat = [W("[rpynna]", 0), W("[BacR]:", 70), W("BceM", 130), W("np'1BeT,", 170), W("11AéM", 230)]
        self.assertEqual(core.merge_line(cyr, lat), "[Группа] [Вася]: всем привет, идём")

    def test_lines_paired_by_position(self):
        cyr = [[W("[Группа]", 0, 0), W("[Lukas]:", 70, 0), W("Мапа", 130, 0)],
               [W("[Группа]", 0, 20), W("[Вася]:", 70, 20), W("дальше", 130, 20)]]
        lat = [[W("[rpynna]", 0, 20), W("[BacR]:", 70, 20), W("Aanswe", 130, 20)],
               [W("[rpynna]", 0, 0), W("[Lukas]:", 70, 0), W("Mana", 130, 0)]]
        lines = core.merge_ocr(cyr, lat)
        self.assertEqual([l.text for l in lines],
                         ["[Группа] [Lukas]: Mana", "[Группа] [Вася]: дальше"])


def L(text, right, top=0, color=None):
    return core.OcrLine(text, 0, right, top, top + 14, color)


class AssembleTest(unittest.TestCase):
    def test_wrapped_lines_and_noise(self):
        lines = [
            L("и до конца", 100),                        # обрывок сверху — выкинуть
            L("[Группа] [Pablo]: una frase muy larga que", 490),
            L("sigue en la siguiente linea", 200),       # перенос: предыдущая дошла до края
            L("Pablo получает добычу: [Плащ]", 250),     # системная строка — выкинуть
            L("[Группа] [Lukas]: ty", 150),
        ]
        self.assertEqual(core.assemble_messages(lines, 500), [
            "[Группа] [Pablo]: una frase muy larga que sigue en la siguiente linea",
            "[Группа] [Lukas]: ty",
        ])


    def test_cut_off_left_edge(self):
        # Реальный снимок: рамка срезала первые буквы строк.
        pink, yellow, blue, white = (255, 128, 255), (255, 255, 0), (170, 170, 255), (255, 255, 240)
        lines = [
            L("vel Stormhand] шепчет: T ienes que rodear esta habitación, no tienes que matarlos.", 543, color=pink),
            L("вернулись.", 80, color=yellow),
            L("[зделение добычи производится по системе Трупповая очередь", 435, color=yellow),
            L("idly Core npnrnalJaeTcfi a aalJY rpynny.", 253, color=yellow),
            L(")ynna] [Mira Holt]: T ienes que rodear esta habitación, no tienes que matarlos.", 504, color=blue),
            L("(ча Kvcopa говорит: Ринго? Очнись! Не волнуйся, я тебя не брошу!", 441, color=white),
        ]
        messages = core.assemble_messages(lines, 589)
        self.assertIn("[vel Stormhand] шепчет: T ienes que rodear esta habitación, no tienes que matarlos.",
                      messages)
        # срезанное «[Гру|ппа]» — подпись канала восстанавливается по образцу
        self.assertIn("[Группа] [Mira Holt]: T ienes que rodear esta habitación, no tienes que matarlos.",
                      messages)
        parsed = core.parse_line(next(m for m in messages if "Mira Holt" in m))
        self.assertEqual(parsed.text, "T ienes que rodear esta habitación, no tienes que matarlos.")

    def test_garbled_channel_label(self):
        # «Лидер групбј» с экрана друга: подпись канала — как в игре (по ней выбирается /p и цвет)
        repair = core._repair_header
        self.assertEqual(repair("[Лидер групбј] [Thistle Moon]: Ravil wahrscheinlich in axye"),
                         "[Лидер группы] [Thistle Moon]: Ravil wahrscheinlich in axye")
        self.assertEqual(repair("Лидер групбј [Thistle Moon]: hi"), "[Лидер группы] [Thistle Moon]: hi")
        self.assertEqual(repair("[[pyina] [Mira Holt]: hola"), "[Группа] [Mira Holt]: hola")
        self.assertEqual(repair("[{Лидep rpynnı] [Brann Oakley]: wer macht so etwas ?"),
                         "[Лидер группы] [Brann Oakley]: wer macht so etwas ?")  # с реального снимка
        self.assertEqual(repair("[Реид] [Bob]: pull"), "[Рейд] [Bob]: pull")
        self.assertEqual(repair("[Лидер подземепья] [Bob]: hey"), "[Лидер подземелья] [Bob]: hey")
        # глагол шёпота с латинскими «двойниками» букв
        self.assertEqual(repair("[Arvel] wenчet: Tienes que"), "[Arvel] шепчет: Tienes que")
        # имена и обычные строки не трогаем
        self.assertEqual(repair("[Mortimer Lightbone]: хуя"), "[Mortimer Lightbone]: хуя")
        self.assertEqual(repair("[Grupo] [Pablo]: hola"), "[Grupo] [Pablo]: hola")
        self.assertEqual(repair("[Thistle Moon] says: hello"), "[Thistle Moon] says: hello")

    def test_lost_brackets_restored(self):
        lines = [
            L("О б щий", 70),  # вкладка чата
            L("Группа] [Mira Holt]: T ienes que rodear esta habitación", 300, color=(170, 170, 217)),
            L("Лидер группы Brann Oakley : Guys, I need to drink mana", 400, color=(106, 178, 226)),
            L("2. Торговля Seller : WTS boost", 300, color=(255, 192, 192)),
            L("Arvel Stormhand шепчет : hola amigo", 300, color=(255, 128, 255)),
        ]
        messages = core.assemble_messages(lines, 659)
        self.assertEqual(messages, [
            "[Группа] [Mira Holt]: T ienes que rodear esta habitación",
            "[Лидер группы] Brann Oakley: Guys, I need to drink mana",
            "[2. Торговля Seller: WTS boost",
            "Arvel Stormhand шепчет: hola amigo",
        ])
        self.assertTrue(core.parse_line(messages[2]).numbered_channel)
        self.assertEqual(core.parse_line(messages[1]).text, "Guys, I need to drink mana")


class SpeakerTest(unittest.TestCase):
    """Подпись перевода: имя цветом класса, без канала, «говорит» и языка (как просили в отчёте)."""

    CLASS_BLUE = "#3fc7eb"  # маг

    def test_player_name(self):
        for header, name in (("[Pablo] говорит", "Pablo"), ("[Mira Holt] roopt", "Mira Holt"), ("[Mira Holt] rоBорuT", "Mira Holt"),
                             ("[Hans] шепчет вам", "Hans"), ("[Группа] [Pablo-Sanguino]", "Pablo-Sanguino"),
                             ("[Лидер группы] Brann Oakley", "Brann Oakley"), ("17:18:44 [Рейд] [Kessa]", "Kessa"),
                             ("[2. Торговля] [Seller]", "Seller"), ("Вы шепчете [Marie]", "Marie"),
                             ("[Группа] [Mira Holt", "Mira Holt"), ("LFG Forever", "LFG Forever")):
            self.assertEqual(core.player_name(header), name, header)

    def test_speaker_parts(self):
        import translator as t
        self.assertEqual("".join(t.speaker_parts("[Группа] [Pablo-Sanguino]")), "[Pablo]")
        self.assertEqual("".join(t.speaker_parts("[Mira Holt] roopt")), "[Mira Holt]")
        self.assertEqual("".join(t.speaker_parts("Вы шепчете [Marie]")), "→ [Marie]")
        self.assertEqual("".join(t.speaker_parts("LFG Forever")), "LFG Forever")

    def test_name_colors_vote(self):
        colors = core.NameColors(limit=2)
        self.assertIsNone(colors.get("pablo"))
        colors.add("pablo", "#c69b6d")  # один снимок ошибся
        for _ in range(3):
            colors.add("pablo", self.CLASS_BLUE)
        self.assertEqual(colors.get("pablo"), self.CLASS_BLUE)
        colors.add("hans", "")  # цвета классов в этом канале выключены
        self.assertIsNone(colors.get("hans"))
        colors.add("marie", "#ffffff")
        self.assertIsNone(colors.get("pablo"))  # старые забываются

    def test_colors_from_lines(self):
        colors = core.NameColors()
        line = L("[Mira Holt] roopt: can i get buffs", 300)
        line.name_color = self.CLASS_BLUE
        messages = core.assemble_messages([line], 500, colors)
        entry_key = core.MessageBook.keys_for(core.parse_line(messages[0]))[0]
        self.assertEqual(colors.get(entry_key), self.CLASS_BLUE)

    def test_name_box(self):
        words = [core.OcrWord("[Группа]", 0, 0, 80, 14), core.OcrWord("[Mira", 85, 0, 50, 14),
                 core.OcrWord("Holt]:", 140, 0, 60, 14), core.OcrWord("[Меч]", 205, 0, 50, 14)]
        self.assertEqual(core.name_box(words), (95, 180))
        self.assertIsNone(core.name_box(words[:1]))
        self.assertIsNone(core.name_box([core.OcrWord("получает", 0, 0, 80, 14), core.OcrWord("[Меч]", 85, 0, 50, 14)]))

    @staticmethod
    def _frame(ocr, background, stripes):
        """Строка из вертикальных «букв» шириной 2 точки с чёрной обводкой; stripes: [(x0, x1, цвет)]."""
        width, height = 200, 16
        rows = bytearray()
        for y in range(height):
            row = [background] * width
            for x0, x1, color in stripes if 3 <= y < 13 else ():
                for x in range(x0, x1 - 3, 6):
                    row[x:x + 4] = [(0, 0, 0), color, color, (0, 0, 0)]
            for r, g, b in row:
                rows += bytes((b, g, r, 255))
        return ocr.Frame(width, height, rows)

    def test_name_color_from_pixels(self):
        import ocr
        white, mage, sand = (255, 255, 255), (63, 199, 235), (198, 155, 109)
        line = core.OcrLine("[Mira Holt] говорит: hi", 0, 200, 0, 15, name_box=(10, 90))
        stripes = [(0, 10, white), (10, 90, mage), (90, 200, white)]
        self.assertEqual(ocr.name_color(self._frame(ocr, (20, 20, 20), stripes), line), "#3fc7eb")
        # песочный фон цвета воина и белый цвета жреца — не ник: такой цвет есть и там, где букв нет
        self.assertEqual(ocr.name_color(self._frame(ocr, white, stripes), line), "#3fc7eb")
        self.assertEqual(ocr.name_color(self._frame(ocr, sand, stripes), line), "#3fc7eb")
        self.assertIsNone(ocr.name_color(self._frame(ocr, sand, []), line))
        # ник цвета канала (группа) — цвета классов выключены
        party = (170, 170, 255)
        self.assertEqual(ocr.name_color(self._frame(ocr, (20, 20, 20), [(0, 200, party)]), line), "")
        self.assertIsNone(ocr.name_color(self._frame(ocr, (20, 20, 20), stripes), L("без имени", 200)))

    def test_line_color_ignores_white_name(self):
        """Белый ник жреца ярче оранжевого текста рейда: цвет строки — по тексту, иначе перенос не приклеится."""
        import ocr
        priest, raid = (255, 255, 255), (255, 127, 0)
        frame = self._frame(ocr, (20, 20, 20), [(0, 40, raid), (40, 150, priest), (150, 200, raid)])
        line = core.OcrLine("[Рейд] [Mira Holt]: hey guys, i need the", 0, 199, 0, 15, name_box=(40, 150))
        line.color = ocr.text_color(frame, line)
        self.assertLess(max(abs(a - b) for a, b in zip(line.color, raid)), 30, line.color)
        wrapped = core.OcrLine("shoulders. can we go?", 0, 120, 16, 31)
        wrapped.color = ocr.text_color(self._frame(ocr, (20, 20, 20), [(0, 200, raid)]),
                                       core.OcrLine("x", 0, 199, 0, 15))
        line.right = 190
        self.assertEqual(core.assemble_messages([line, wrapped], 200),
                         ["[Рейд] [Mira Holt]: hey guys, i need the shoulders. can we go?"])
        # по всей строке (так было до 1.5.62) — почти белый, и перенос не приклеивался
        whole = core.OcrLine("x", 0, 199, 0, 15)
        whole.color = ocr.text_color(frame, whole)
        self.assertGreater(whole.color[2], 150)
        self.assertFalse(core._same_color(whole, wrapped))

    def _overlay(self, **config):
        import queue
        import translator as t
        ui = t.OverlayUI.__new__(t.OverlayUI)  # без окна: проверяем только текст и цвета
        ui.config = dict(t.DEFAULT_CONFIG, **config)
        ui.engine = t.Engine(ui.config, queue.Queue())
        ui.translation_on = True
        ui._reveal_until = ui._hover_until = 0.0
        ui._view_since = {}
        return ui

    def _say(self, ui, header, translated, own=False):
        entry, _ = ui.engine.book.lookup(core.ChatLine(header, f"original {translated}", False))
        entry.state, entry.fresh, entry.own = "done", True, own
        entry.result = core.Translation(f"original {translated}", translated, "en", provider="yandex")
        ui._mirror_ids = [e.id for e in ui.engine.book.recent(50)]

    def test_overlay_shows_only_name(self):
        ui = self._overlay()
        self.assertFalse(ui.config["show_language"])
        ui.engine.name_colors.add("miraholt", self.CLASS_BLUE)
        self._say(ui, "[Mira Holt] roopt", "можно баффы?")
        self._say(ui, "[Группа] [Pablo]", "погнали на босса")
        self._say(ui, "[Группа] [Slava]", "иду к вам", own=True)
        first, second, own = ui.mirror_messages()
        self.assertEqual(first.text, "[Mira Holt]: можно баффы?")
        self.assertEqual((first.text[slice(*first.name_at)], first.name_color), ("Mira Holt", self.CLASS_BLUE))
        self.assertEqual((second.text, second.color, second.name_color), ("[Pablo]: погнали на босса", "#aaaaff", None))
        self.assertEqual(own.text, "[Slava] (ты): иду к вам")

    def test_overlay_with_language(self):
        ui = self._overlay(show_language=True)
        self._say(ui, "[Mira Holt] roopt", "можно баффы?")
        self._say(ui, "[Группа] [Slava]", "иду к вам", own=True)
        self.assertEqual([m.text for m in ui.mirror_messages()],
                         ["[Mira Holt] (EN): можно баффы?", "[Slava] (ты, перевод с EN): иду к вам"])

    def test_reply_row_place(self):
        import translator as t
        screen, overlay = (0, 0, 2560, 1440), (49, 853, 644, 246)
        self.assertEqual(t.DEFAULT_CONFIG["input_geometry"], "")  # у всех строка ответа остаётся, где была
        # не трогали: низ окна переводов, во всю его ширину; список языков раскрывается вверх
        self.assertEqual(t.input_row_rect(None, overlay, 70, screen), (49, 1029, 644, 70))
        self.assertEqual(t.input_row_rect(None, overlay, 130, screen), (49, 969, 644, 130))
        # своё место не зависит от окна переводов, низ стоит на месте
        own = (900, 1300, 500, 70)
        self.assertEqual(t.input_row_rect(own, overlay, 70, screen), own)
        self.assertEqual(t.input_row_rect(own, overlay, 130, screen), (900, 1240, 500, 130))
        # у верхнего края списку языков некуда расти вверх — раскрывается вниз
        self.assertEqual(t.input_row_rect((900, 10, 500, 70), overlay, 130, screen), (900, 0, 500, 130))
        # второй монитор отключили — строка возвращается на оставшийся
        self.assertEqual(t.input_row_rect((4000, 1500, 500, 70), overlay, 70, screen), (2060, 1370, 500, 70))
        self.assertEqual(t.input_row_rect((-900, -400, 500, 70), overlay, 70, screen), (0, 0, 500, 70))

    def test_reading_waits_while_reply_row_covers_chat(self):
        import queue, types
        import ocr
        import translator as t
        region, overlay = (0, 500, 600, 300), (0, 200, 600, 250)

        def read_with(row, **config):
            """Один проход чтения чата: закрашенные места или None, если чтение отложено."""
            engine = t.Engine(dict(t.DEFAULT_CONFIG, chat_region="600x300+0+500", ocr_interval=0,
                                   hide_when_not_in_game=False, save_debug_capture=False, **config), queue.Queue())
            engine.own_window_rect, engine.reply_row_rect = overlay, row
            painted, seen = [], []
            frame = types.SimpleNamespace(width=600, height=300, fill_rect=lambda *rect: painted.append(rect))

            class Stop(BaseException):
                pass

            class Reader:
                strong_error, engine_name = None, "проверка"

                def __init__(self, _engine): pass

                def read(self, _frame):
                    seen.append(list(painted))
                    return []

            grabs = []

            def grab(rect):
                grabs.append(rect)
                if len(grabs) > 1:
                    raise Stop
                return frame

            saved = ocr.ScreenOCR, ocr.grab, t.log_activity
            ocr.ScreenOCR, ocr.grab, t.log_activity = Reader, grab, lambda *_: None
            try:
                engine._ocr_loop()
            except Stop:
                pass
            finally:
                ocr.ScreenOCR, ocr.grab, t.log_activity = saved
            return (seen[0] if seen else None), engine._resume_grace

        self.assertEqual(read_with(None)[0], [])
        self.assertEqual(read_with((0, 850, 600, 64))[0], [])                    # под чатом — не мешает
        self.assertEqual(read_with((0, 780, 600, 64))[0], [(0, 280, 600, 20)])   # задевает край — закрашен только он
        self.assertEqual(read_with((0, 700, 600, 64)), (None, 3))                # закрыла сообщения — чтение ждёт
        self.assertEqual(read_with((0, 700, 600, 64), show_in_screenshots=False)[0], [])  # на снимках её нет

    def test_first_line_split(self):
        import translator as t

        class Mono:  # каждая буква — 10 точек
            @staticmethod
            def measure(text):
                return 10 * len(text)

        def split(text, wrap):
            return t.OverlayUI._split_first_line(
                t.OverlayMessage(text, "#ffffff", 0, 0, name_at=(1, 6), name_color="#3fc7eb"), Mono, wrap)

        pieces, rest = split("[Pablo]: раз два три", 150)
        self.assertEqual([p[0] for p in pieces], ["[", "Pablo", "]: раз"])
        self.assertEqual((pieces[1][1], rest), ("#3fc7eb", "два три"))
        self.assertEqual(split("[Pablo]: раз", 500)[1], "")
        self.assertEqual("".join(p[0] for p in split("[Pablo]: " + "я" * 40, 160)[0]), "[Pablo]:")
        self.assertEqual(split("[Pablo]: раз", 60), ([], "[Pablo]: раз"))  # имя не влезает — обычный перенос

    def test_channel_colors_without_label(self):
        import translator as t
        self.assertEqual(t.channel_color("[2. Торговля] [Seller]"), "#ffc0c0")
        self.assertEqual(t.channel_color("[Mira Holt] крт"), "#ff4040")
        self.assertEqual(t.channel_color("[Mira Holt] говорит"), "#ffffff")


class MessageBookTest(unittest.TestCase):
    def test_split_timestamp(self):
        self.assertEqual(core.split_timestamp("17:18:44 [Группа] [Pablo]"), ("17:18:44", "[Группа] [Pablo]"))
        self.assertEqual(core.split_timestamp("[17:18] [Группа] [Pablo]"), ("17:18", "[Группа] [Pablo]"))
        self.assertEqual(core.split_timestamp("[Группа] [Pablo]"), (None, "[Группа] [Pablo]"))

    def test_same_message_found_despite_ocr_jitter(self):
        book = core.MessageBook()
        a, created_a = book.lookup(core.parse_line("[Группа] [Lukas]: kannst du bitte warten"), now=1)
        b, created_b = book.lookup(core.parse_line("[Группа] [Lukas]: kannst du bitte wartcn"), now=2)
        self.assertTrue(created_a)
        self.assertFalse(created_b)
        self.assertEqual(a.id, b.id)

    def test_timestamp_separates_repeated_messages(self):
        book = core.MessageBook()
        a, _ = book.lookup(core.parse_line("17:18:44 [Группа] [Brann]: Hallo Grach, wie geht es dir?"), now=1)
        b, created = book.lookup(core.parse_line("17:59:26 [Группа] [Brann]: Hallo Grach, wie geht es dir?"), now=2)
        self.assertTrue(created)
        self.assertNotEqual(a.id, b.id)
        self.assertEqual((a.time_label(), a.header), ("17:18", "[Группа] [Brann]"))

    def test_short_messages_of_same_sender_are_different(self):
        book = core.MessageBook()
        a, _ = book.lookup(core.parse_line("[Группа] [Pablo-Sanguino]: hola"), now=1)
        b, created = book.lookup(core.parse_line("[Группа] [Pablo-Sanguino]: vamos"), now=2)
        self.assertTrue(created)
        self.assertNotEqual(a.id, b.id)

    def test_time_label_without_chat_timestamps(self):
        book = core.MessageBook()
        entry, _ = book.lookup(core.parse_line("[Группа] [Pablo]: hola"), now=0)
        self.assertTrue(entry.time_label().startswith("~"))


class ChatDiffTest(unittest.TestCase):
    def test_history_ignored_and_new_needs_two_frames(self):
        d = core.ChatDiff(keep_on_start=0)
        self.assertEqual(d.update(["[Группа] [A]: old"], now=0), [])
        self.assertEqual(d.update(["[Группа] [A]: old", "[Группа] [B]: hola amigos"], now=1), [])
        self.assertEqual(d.update(["[Группа] [A]: old", "[Группа] [B]: hola amigos"], now=2),
                         ["[Группа] [B]: hola amigos"])
        self.assertEqual(d.update(["[Группа] [A]: old", "[Группа] [B]: hola amigos"], now=3), [])

    def test_ocr_jitter_is_same_message(self):
        d = core.ChatDiff(keep_on_start=0)
        d.update([], now=0)
        d.update(["[Группа] [Lukas]: kannst du bitte warten"], now=1)
        self.assertEqual(d.update(["[Группа] [Lukas]: kannst du bitte wartcn"], now=2),
                         ["[Группа] [Lukas]: kannst du bitte wartcn"])
        self.assertEqual(d.update(["[Группа] [Lukas]: kannst du bitte warten"], now=3), [])

    def test_repeated_message_counts_twice(self):
        d = core.ChatDiff(keep_on_start=0)
        d.update(["[Группа] [A]: inc"], now=0)
        d.update(["[Группа] [A]: inc", "[Группа] [A]: inc"], now=1)
        self.assertEqual(d.update(["[Группа] [A]: inc", "[Группа] [A]: inc"], now=2), ["[Группа] [A]: inc"])

    def test_last_messages_on_start_are_translated(self):
        d = core.ChatDiff(keep_on_start=2)
        start = ["[Группа] [A]: one", "[Группа] [B]: two", "[Группа] [C]: three"]
        self.assertEqual(d.update(start, now=0), [])
        self.assertEqual(d.update(start, now=1), ["[Группа] [B]: two", "[Группа] [C]: three"])
        self.assertEqual(d.update(start, now=2), [])

    def test_new_short_message_of_same_sender_is_fresh(self):
        d = core.ChatDiff(keep_on_start=0)
        d.update(["[Группа] [Pablo-Sanguino]: hola"], now=0)
        frame = ["[Группа] [Pablo-Sanguino]: hola", "[Группа] [Pablo-Sanguino]: vamos"]
        d.update(frame, now=1)
        self.assertEqual(d.update(frame, now=2), ["[Группа] [Pablo-Sanguino]: vamos"])

    def test_scrolled_up_history_is_not_fresh(self):
        # Прокрутил чат вверх: сверху появились старые сообщения (даже давно забытые) — не новые.
        d = core.ChatDiff(keep_on_start=0, forget_after=60)
        recent = ["[Группа] [C]: three", "[Группа] [D]: four"]
        for moment in (0, 40, 80, 100):  # C и D всё время на экране; A и B — давняя история
            d.update(recent, now=moment)
        scrolled = ["[Группа] [A]: one", "[Группа] [B]: two", "[Группа] [C]: three"]
        self.assertEqual(d.update(scrolled, now=101), [])
        self.assertEqual(d.update(scrolled, now=102), [])
        # а новое снизу — по-прежнему новое
        back = ["[Группа] [C]: three", "[Группа] [D]: four", "[Группа] [E]: vamos amigos"]
        d.update(back, now=103)
        self.assertEqual(d.update(back, now=104), ["[Группа] [E]: vamos amigos"])

    def test_one_off_misread_is_not_emitted(self):
        d = core.ChatDiff(keep_on_start=0)
        d.update([], now=0)
        self.assertEqual(d.update(["[Группа] [A]: zzqx garbage"], now=1), [])
        self.assertEqual(d.update([], now=2), [])
        self.assertEqual(d.update([], now=3), [])


class SlangTest(unittest.TestCase):
    """Мат и сленг — по смыслу, перевод — в стиле чата (переводчик поддельный)."""

    @staticmethod
    def out(text, target="en", profanity=True):
        import slang
        sent = []

        def fake(part, lang):
            sent.append(part)
            return core.Translation(part, f"[{part}]", "ru")

        return slang.translate_outgoing(text, target, fake, profanity).translated, sent

    @staticmethod
    def inc(text, profanity=True):
        import slang
        sent = []

        def fake(part):
            sent.append(part)
            return core.Translation(part, f"[{part}].", "en")

        return slang.translate_incoming(text, fake, profanity).translated, sent

    def test_whole_exclamations_from_dictionary(self):
        self.assertEqual(self.out("охуеть"), ("holy shit", []))           # Яндекс давал «fuck you»
        self.assertEqual(self.out("заебись", "es"), ("de puta madre", []))  # Google давал «fuck yourself»
        self.assertEqual(self.out("охуеть", profanity=False), ("wow", []))
        self.assertEqual(self.out("иди нахуй", "de")[0], "verpiss dich")
        self.assertEqual(self.out("охуенно сыграли")[0], "fucking well played")
        self.assertEqual(self.out("го дальше", "es")[0], "vamos")

    def test_exclamation_split_from_rest(self):
        text, sent = self.out("бля, опять вайп")
        self.assertEqual(sent, ["опять мы все погибли"])  # переводчику — без мата, со сленгом раскрытым
        self.assertEqual(text, "fuck, [опять мы все погибли]")
        self.assertEqual(self.out("опять вайп, пиздец")[0], "[опять мы все погибли], this is fucked")
        self.assertEqual(self.out("сука где хил")[1], ["где healer"])  # междометие и без запятой

    def test_inner_swearing_and_chat_slang(self):
        self.assertEqual(self.out("нихуя не понял")[1], ["вообще ничего не понял"])  # а не «нихуя себе»
        self.assertEqual(self.out("пж подожди")[1], ["пожалуйста подожди"])
        self.assertEqual(self.out("привет)))")[0], "[привет] :)")

    def test_game_verbs_all_forms(self):
        import slang
        self.assertEqual(self.out("мы опять вайпнулись")[1], ["мы опять все погибли"])  # было «wieder вайпнулись»
        self.assertEqual(self.out("кто сагрил")[1], ["кто привлёк врагов"])
        self.assertEqual(self.out("реснул тебя")[1], ["воскресил тебя"])
        self.assertEqual(slang.leftover_russian("wir sind wieder вайпнулись", "de"), ["вайпнулись"])
        self.assertEqual(slang.leftover_russian("мы снова", "uk"), [])

    def test_expletive_chains_and_mild_mode(self):
        import slang
        # со скриншота: «сука ебаная» в конце без запятой — ругательство, а не «you fucking bitch»
        text, sent = self.out("блять опять вайпнулись сука ебаная")
        self.assertEqual(sent, ["опять все погибли"])
        self.assertEqual(text, "fuck, [опять все погибли], fucking hell")
        self.assertEqual(self.out("блять опять вайпнулись сука ебаная", profanity=False)[0],
                         "damn, [опять все погибли], damn it")
        self.assertEqual(self.out("опять танк умер сука", profanity=False)[0], "[опять танк умер], damn")
        # мягкий режим: мат, который вставил сам переводчик, заменяется
        self.assertEqual(slang.soften_output("damn, vape again, you fucking bitch", "en"),
                         "damn, vape again, you darn jerk")
        self.assertEqual(slang.soften_output("joder, otra vez", "es"), "vaya, otra vez")

    def test_incoming(self):
        self.assertEqual(self.inc("holy shit"), ("охуеть", []))
        self.assertEqual(self.inc("me cago en todo"), ("ёб твою мать", []))
        self.assertEqual(self.inc("kurwa", profanity=False), ("чёрт", []))
        text, sent = self.inc("fuck, we wiped again")
        self.assertEqual(sent, ["we all died again"])  # «wipe» — игровое слово, не «вытереть»
        self.assertEqual(text, "бля, [we all died again]")  # без точки: в оригинале её не было
        self.assertEqual(self.inc("joder tío")[1], ["joder tío"])  # без запятой — целиком переводчику

    def test_casual_style(self):
        import slang
        self.assertEqual(slang.casual("ну ок пошли", "Well, OK, let's go."), "well, OK, let's go")
        self.assertEqual(slang.casual("я готов", "I'm ready."), "I'm ready")  # «I» не трогаем
        self.assertEqual(slang.casual("Готов.", "Ready."), "Ready.")


class EngineFreshTest(unittest.TestCase):
    """Что горит само (новое), а что — история (только при наведении мыши)."""

    def setUp(self):
        import queue
        import translator as t
        t.log_activity = lambda *a, **k: None
        self.events = queue.Queue()
        self.engine = t.Engine(dict(t.DEFAULT_CONFIG), self.events)
        self.now = 1000.0

    def frames(self, msgs, n=3):
        switched = False
        for _ in range(n):
            self.now += 0.8
            self.engine.process_frame(msgs, self.now)
            while not self.events.empty():
                switched = switched or self.events.get()[0] == "tab_switch"
        return switched

    def fresh(self, msgs):
        return [bool((e := self.engine.book.find(core.parse_line(m))) and e.fresh) for m in msgs]

    def test_new_vs_history(self):
        chat = ["[Группа] [Pablo]: hola a todos", "[Группа] [Hans]: guten Abend zusammen",
                "[Группа] [Pierre]: salut tout le monde", "[Группа] [Lucia]: quién es el tanque",
                "[Группа] [Otto]: ich mache den Heiler"]
        self.assertFalse(self.frames(chat))
        self.assertEqual(self.fresh(chat), [False, False, True, True, True])  # при запуске — последние 3
        away = chat + ["[Группа] [Hans]: wir sind bereit", "[Группа] [Pierre]: on y va les gars",
                       "[Группа] [Lucia]: vamos ya"]
        self.engine._resume_grace = 3  # вернулся в игру: пришедшее, пока тебя не было, — новое
        self.assertFalse(self.frames(away))
        self.assertEqual(self.fresh(away[-3:]), [True, True, True])
        guild = ["[Гильдия] [Anna]: quelqu'un pour la forge", "[Гильдия] [Otto]: ich bin gleich zurück",
                 "[Гильдия] [Mia]: buenas noches chicos", "[Гильдия] [Lee]: thanks for the help guys"]
        self.assertTrue(self.frames(guild))  # смена вкладки: прежние пропали, история не горит
        self.assertEqual(self.fresh(guild), [False] * 4)
        self.frames(away)
        burst = away + ["[Группа] [Hans]: noch einmal bitte", "[Группа] [Pierre]: encore une fois",
                        "[Группа] [Lucia]: otra vez por favor"]
        self.assertFalse(self.frames(burst))  # при тебе разом пришло 3 — прежние на месте
        self.assertEqual(self.fresh(burst[-3:]), [True, True, True])


class GoogleFallbackTest(unittest.TestCase):
    def setUp(self):
        self.real_get, self.real_gap = core.http_get, core.MIN_REQUEST_GAP
        core.MIN_REQUEST_GAP = 0
        core._preferred_endpoint = 0

    def tearDown(self):
        core.http_get, core.MIN_REQUEST_GAP = self.real_get, self.real_gap
        core._preferred_endpoint = 0

    def test_falls_back_when_main_returns_html(self):
        calls = []

        def fake_get(url, timeout=8.0):
            calls.append(url.split("/")[2])
            if "googleapis" in url:
                return b"<html>unusual traffic</html>"
            if "translate.google.com" in url:
                raise core.HttpStatusError(429, b"Too Many Requests")
            return '[["Привет","en"]]'.encode()

        core.http_get = fake_get
        self.assertEqual(core.google_translate("hello", "ru"), ("Привет", "en"))
        self.assertEqual(calls, ["translate.googleapis.com", "translate.google.com", "clients5.google.com"])
        calls.clear()
        core.google_translate("hello again", "ru")  # теперь начинает с рабочего адреса
        self.assertEqual(calls, ["clients5.google.com"])

    def test_friendly_errors_by_kind(self):
        def limited(url, timeout=8.0):
            raise core.HttpStatusError(429, b"Too Many Requests")

        core.http_get = limited
        result = core.Translator(translate_fn=core.google_translate, retry_delays=(0,)).translate("hello there", "ru")
        self.assertIn("ограничили запросы", result.error)
        self.assertIn("429", result.detail)

        core.http_get = lambda url, timeout=8.0: b"<html>captcha</html>"
        result = core.Translator(translate_fn=core.google_translate, retry_delays=(0,)).translate("hello there", "ru")
        self.assertIn("не перевод, а страницу", result.error)
        self.assertIn("captcha", result.detail)


class ProviderChainTest(unittest.TestCase):
    def setUp(self):
        self.gap = core.MIN_REQUEST_GAP
        core.MIN_REQUEST_GAP = 0

    def tearDown(self):
        core.MIN_REQUEST_GAP = self.gap

    def make(self, behaviour, order=("yandex", "google", "mymemory", "deepl"), key=""):
        calls = []

        def provider(name):
            def fn(text, target, source="auto", key=None):
                calls.append(name)
                action = behaviour.get(name, "ok")
                if action == "limit":
                    raise core.HttpStatusError(429, b"too many")
                if action == "garbage":
                    raise ValueError("html instead of json")
                if action == "down":
                    raise OSError("нет связи (код WinINet 12029)")
                return f"{name}:{text}", "de"
            return fn

        providers = {name: (name.title(), provider(name)) for name in ("yandex", "google", "mymemory", "deepl")}
        chain = core.ProviderChain(order_fn=lambda: list(order), deepl_key_fn=lambda: key, providers=providers)
        return chain, calls

    def test_spanish_goes_to_google_first(self):
        chain, calls = self.make({})
        chain("ок, пошли на босса", "es")  # ответ на испанский
        chain("tienes que rodear esta habitación", "ru")  # входящее по-испански
        chain("¿dónde?", "ru")
        chain("ok let's go", "en")
        self.assertEqual(calls, ["google", "google", "google", "yandex"])
        chain, calls = self.make({"google": "limit"})  # Google не отвечает — подстрахует Яндекс
        self.assertEqual(chain("vamos al jefe", "ru")[2], "yandex")
        chain, calls = self.make({}, order=("yandex",))  # строгий выбор «только Яндекс» — не трогаем
        chain("vamos amigos", "es")
        self.assertEqual(calls, ["yandex"])

    def test_yandex_first_by_default(self):
        chain, calls = self.make({})
        self.assertEqual(chain("hallo", "ru"), ("yandex:hallo", "de", "yandex"))
        self.assertEqual(calls, ["yandex"])

    def test_failover_and_rest(self):
        chain, calls = self.make({"yandex": "limit", "google": "garbage"})
        self.assertEqual(chain("hallo", "ru")[2], "mymemory")
        self.assertEqual(calls, ["yandex", "google", "mymemory"])
        calls.clear()
        chain("noch mal", "ru")  # Яндекс и Google отдыхают — сразу MyMemory
        self.assertEqual(calls, ["mymemory"])

    def test_deepl_only_with_key(self):
        chain, calls = self.make({"yandex": "down", "google": "down", "mymemory": "down"})
        with self.assertRaises(core.TranslateError) as ctx:
            chain("hallo", "ru")
        self.assertEqual(ctx.exception.kind, "network")
        self.assertNotIn("deepl", calls)
        chain, calls = self.make({"yandex": "down", "google": "down", "mymemory": "down"}, key="abc:fx")
        self.assertEqual(chain("hallo", "ru")[2], "deepl")

    def test_all_resting_still_tries_one(self):
        chain, calls = self.make({"yandex": "limit", "google": "limit", "mymemory": "limit"})
        with self.assertRaises(core.TranslateError):
            chain("a b", "ru")
        calls.clear()
        with self.assertRaises(core.TranslateError):
            chain("c d", "ru")
        self.assertEqual(len(calls), 1)

    def test_translator_records_provider(self):
        chain, _ = self.make({"yandex": "limit"})
        result = core.Translator(translate_fn=chain).translate("hallo freunde", "ru")
        self.assertEqual(result.provider, "google")


class IncomingWhisperTest(unittest.TestCase):
    """Входящий шёпот узнаётся и с искажённым «шепчет»: розовый цвет и ответ через /r."""

    def test_garbled_whispers(self):
        import translator as t
        for header in ("[Kessa Brightfur] wenyet Bam", "[Kessa Brightfur] wепчет Bam", "[Кessa Вrightfur] шепчет вам",
                       "[Pablo] шепчет", "[Marie] whispers"):
            self.assertTrue(core.is_whisper_header(header), header)
            self.assertEqual(t.channel_color(header), "#ff80ff", header)
            self.assertEqual(t.channel_command(header), "/r ", header)
        for header in ("[Группа] [Pablo]", "Вы шепчете [Pablo]", "[Pablo] кричит", "Bı шenчeтe [Torvald Brisk]"):
            self.assertFalse(core.is_whisper_header(header), header)

    def test_verb_repaired_with_vam(self):
        self.assertEqual(core._repair_verb("[Kessa Brightfur] wenyet Bam: Ye no"), "[Kessa Brightfur] шепчет Bam: Ye no")
        self.assertEqual(core._repair_verb("[Arvel] wenчet: hi"), "[Arvel] шепчет: hi")


class TruncatedLabelTest(unittest.TestCase):
    def test_cut_raid_label(self):
        import translator as t
        fixed = core._repair_header("[Pe] [Nyla Ember]: ty mage")
        self.assertTrue(fixed.startswith("[Рейд] [Nyla Ember]"), fixed)
        self.assertEqual(t.channel_color(core.parse_line(fixed).header), "#ff7f00")
        self.assertEqual(t.channel_command(core.parse_line(fixed).header), "/ra ")
        for raw, label in (("[ep pea] [Orrin Vale]: hunter", "[Лидер рейда]"),
                           ("[Pea] [Nyla Ember]: can I need", "[Рейд]"),
                           ("[Pena] [Jeremo Bylett]: need", "[Рейд]"),
                           ("[ep pynnı] [Grimo Saul]: go", "[Лидер группы]")):
            self.assertTrue(core._repair_header(raw).startswith(label), (raw, core._repair_header(raw)))
        # обрубок, подходящий к нескольким подписям («Ли» — лидер группы/рейда/подземелья), не трогаем
        self.assertTrue(core._repair_header("[Ли] [Pablo]: hola").startswith("[Ли]"))


class OwnWhisperTest(unittest.TestCase):
    """Твои исходящие шёпоты не переводятся, даже когда распознавание коверкает «Вы шепчете»."""

    def test_own_whispers(self):
        for header in ("Вы шеnчетe [Lucien Marche]", "Bı шenчeтe [Torvald Brisk]", "Bi шenчетe [Ivy Sorrel]",
                       "Bbi шenчete [Grimfang Saul]", "Bbi wenuete [Vorn Mordek]", "Вы шепчете [Pablo]",
                       "To [Pablo]", "17:18:44 Вы шепчете [Pablo]", "[Вы шепчете [Pablo]"):
            self.assertEqual(core.classify_header(header), core.OWN_MESSAGE, header)

    def test_incoming_whispers_and_others_stay(self):
        for header in ("[Lucien Marche] шепчет вам", "[y Tallow] шenчет Bam", "[Tova Quill] шепчет вам",
                       "[Viacheslav Chiligin] шепчет", "[Гильдия] [Valera Shakal]", "[Группа] [Pablo]",
                       "[Pablo] кричит", "[Лидер группы] [Brann Oakley]"):
            self.assertNotEqual(core.classify_header(header), core.OWN_MESSAGE, header)


class TranslationToggleTest(unittest.TestCase):
    """Выключение перевода без закрытия программы: чат не читается, по включении старое — не «новое»."""

    def test_engine_pause_and_resume(self):
        import queue
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG), queue.Queue())
        self.assertFalse(engine.user_paused)
        engine.set_translation(False)
        self.assertTrue(engine.user_paused)
        engine.diff.update(["[Группа] [Pablo]: hola"])
        engine.set_translation(True)
        self.assertFalse(engine.user_paused)
        self.assertEqual(engine.diff.update(["[Группа] [Pablo]: hola"]), [])  # после паузы — история

    def test_toggle_hotkey_registered_without_stealing_focus(self):
        import translator as t
        self.assertIn(("toggle_hotkey", "Выключить / включить перевод"), t.HOTKEY_FIELDS)
        self.assertEqual(t.DEFAULT_CONFIG["toggle_hotkey"], "f11")
        self.assertIn("toggle", t.NO_FOCUS_HOTKEYS)


class WowSlangTest(unittest.TestCase):
    """Игровой сленг: пояснения в скобках у входящих, в ответах — сокращения как есть."""

    def test_annotate_keeps_abbreviations_with_notes(self):
        import wowslang
        out = wowslang.annotate("куплю FS HR, кто в BRD?", "WTB FS HR, who BRD?")
        self.assertIn("FS (Felstriker — кинжал)", out)
        self.assertIn("HR (жёсткий резерв", out)
        self.assertIn("BRD (Глубины Чёрной горы)", out)
        self.assertNotIn("((", out)

    def test_translated_words_are_not_annotated(self):
        import wowslang
        self.assertEqual(wowslang.annotate("если идёшь, спасибо", "if u go, ty"), "если идёшь, спасибо")
        once = wowslang.annotate("FS HR", "FS HR")
        self.assertEqual(wowslang.annotate(once, "FS HR"), once)  # второй раз скобки не добавляются

    def test_notes_limit(self):
        import wowslang
        out = wowslang.annotate("LFM BRD UBRS MC BWL ZG", "LFM BRD UBRS MC BWL ZG")
        self.assertEqual(out.count("("), min(6, wowslang.MAX_NOTES))

    def test_protect_restore_outgoing(self):
        import wowslang
        text, kept = wowslang.protect("кто идёт в BRD? FS HR, нужен MT")
        self.assertEqual(kept, ["BRD", "FS", "HR", "MT"])
        self.assertNotIn("HR", text)
        self.assertEqual(wowslang.restore("who is going to {0}? { 1 } {2}, need {3}", kept),
                         "who is going to BRD? FS HR, need MT")
        self.assertEqual(wowslang.protect("lfm brd"), ("lfm brd", []))  # нет русских букв — не трогаем

    def test_keep_all_when_notes_off(self):
        import wowslang
        text, kept = wowslang.protect_incoming("lfm brd, 20g buy in, pst me", keep_all=True)
        self.assertEqual(kept, ["20g", "lfm", "brd", "pst"])
        self.assertNotIn("20g", text)
        # с пояснениями обычные строчные «lfm» и суммы переводятся (раскрываются), а «brd» прячется всегда
        text_on, kept_on = wowslang.protect_incoming("lfm brd, 20g buy in, pst me")
        self.assertEqual(kept_on, ["brd", "pst"])

    def test_engine_without_notes_keeps_abbreviations_in_place(self):
        import queue
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG, explain_slang=False, gemini_key=""), queue.Queue())
        engine.translator = core.Translator(translate_fn=lambda text, target, source="auto":
                                            (text.replace("need tank", "нужен танк"), "en", "yandex"))
        for i in range(2):
            engine.process_frame(["[Группа] [Tom]: LFM BRD need tank, HR FS, 20g"], 1000.0 + i)
        entry = engine.incoming.get()
        engine._classify_and_translate(entry)
        self.assertEqual(entry.result.translated, "LFM BRD нужен танк, HR FS, 20g")

    def test_summon_request_and_tier_sets(self):
        import queue
        import translator as t
        import wowslang
        self.assertIn("T0.5 (тировый сет 0.5", wowslang.annotate("T0.5 не так уж хорош", "T0.5 isnt that great"))
        self.assertEqual(wowslang.annotate("цена 1.5g", "price 1.5g"), "цена 1.5g")  # «1.5» — не сет
        engine = t.Engine(dict(t.DEFAULT_CONFIG, gemini_key=""), queue.Queue())
        for i in range(2):
            engine.process_frame(["[Рейд] [Tom]: 123"], 1000.0 + i)
        entry = engine.incoming.get()
        engine._classify_and_translate(entry)
        self.assertEqual(entry.result.translated, "123 (прошу призыв)")

    def test_slow_gemini_does_not_hold_translation(self):
        import queue
        import time as clock
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG, gemini_key="AIzaTEST"), queue.Queue())
        engine.GEMINI_WAIT = 0.3
        engine.gemini.translate = lambda *a, **k: (clock.sleep(2), ("поздно", "en", "m"))[1]
        engine.translator = core.Translator(translate_fn=lambda text, target, source="auto":
                                            ("привет всем", "en", "yandex"))
        for i in range(2):
            engine.process_frame(["[Группа] [Tom]: hello everyone"], 1000.0 + i)
        entry = engine.incoming.get()
        started = clock.time()
        engine._classify_and_translate(entry)
        self.assertLess(clock.time() - started, 1.5)
        self.assertEqual(entry.result.translated, "привет всем")

    def test_gemini_pause_after_miss(self):
        import queue
        import time as clock
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG, gemini_key="AIzaTEST"), queue.Queue())
        engine.GEMINI_WAIT = 0.2
        calls = []
        engine.gemini.translate = lambda *a, **k: (calls.append(1), clock.sleep(1), ("поздно", "en", "m"))[2]
        ctx = t.gemini.ChatContext()
        self.assertIsNone(engine._gemini_with_deadline("hi", "ru", "auto", ctx, 0.2))
        started = clock.time()
        self.assertIsNone(engine._gemini_with_deadline("hi again", "ru", "auto", ctx, 0.2))
        self.assertLess(clock.time() - started, 0.1)  # второй раз не ждём
        self.assertEqual(len(calls), 1)

    def test_lost_channel_label_restored(self):
        import queue
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG), queue.Queue())
        engine.translator = core.Translator(translate_fn=lambda text, target, source="auto": ("x", "en", "yandex"))
        for i in range(2):
            engine.process_frame(["[Рейд] [Mariéus Chosen]: can yall go help summ pls"], 1000.0 + i)
        for i in range(2):
            engine.process_frame(["[Рейд] [Mariéus Chosen]: can yall go help summ pls",
                                  "[Maпieиs Chocen]: loot pls"], 1010.0 + i)
        entries = [engine.incoming.get(), engine.incoming.get()]
        self.assertEqual(entries[1].header, "[Рейд] [Maпieиs Chocen]")
        self.assertEqual(t.channel_command(entries[1].header), "/ra ")
        self.assertEqual(core.expand_abbreviations("decurse pl;s"), "decurse please")

    def test_repeat_and_player_name(self):
        import dataclasses
        import queue
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG), queue.Queue())
        calls = []
        engine.translator = core.Translator(translate_fn=lambda text, target, source="auto":
                                            (calls.append(text), ("привет всем", "en", "yandex"))[1])
        for i in range(2):
            engine.process_frame(["[Группа] [Brann Oakley]: hello everyone", "[Группа] [Tom]: Brann Oakley"],
                                 1000.0 + i)
        hello = engine.incoming.get()
        engine._classify_and_translate(hello)
        name = engine.incoming.get()
        engine._classify_and_translate(name)
        self.assertEqual(name.skip_reason, "это ник игрока")
        again = dataclasses.replace(hello, id=99, state="pending", result=None, skip_reason=None)
        engine._classify_and_translate(again)  # то же сообщение после смены вкладки — из памяти
        self.assertEqual(again.result.translated, "привет всем")
        self.assertEqual(len(calls), 1)

    def test_engine_reply_keeps_abbreviations(self):
        import queue
        import translator as t
        engine = t.Engine(dict(t.DEFAULT_CONFIG), queue.Queue())
        seen = []

        def fake(text, target, source="auto"):
            seen.append(text)
            return text.replace("кто идёт в", "who is going to").replace("отдел кадров", "x"), "ru", "yandex"
        engine.translator = core.Translator(translate_fn=fake)
        result = engine._translate_reply_part("кто идёт в BRD? FS HR", "en")
        self.assertEqual(result.translated, "who is going to BRD? FS HR")
        self.assertNotIn("HR", seen[0])  # переводчик сокращений не видел


class YellsTest(unittest.TestCase):
    """«Не переводить крики»: красные /крик («[Имя] кричит: …»)."""

    def test_yell_header(self):
        for header in ("[Colonizer Hyld] кричит", "[Disenchanto Tris] крИчит", "[Kush Bane] кpичит",
                       "17:18:44 [Pablo] кричит", "[Jaydos Lad] yells", "Генерал Вилл кричит",
                       "[Duu Da] крт", "[Sindrit South] RpuT", "[Kush Bane] кpичuт"):
            self.assertTrue(core.is_yell_header(header), header)
        for header in ("[Группа] [Кричит]", "[Arvel] шепчет", "[Pablo] говорит", "[Гильдия] [Brann]",
                       "LFG Forever", "[Pablo] грит", "[Pablo] гoвpт", "[Pablo] кот", "[Arvel] шепчет вам"):
            self.assertFalse(core.is_yell_header(header), header)

    def test_engine_skips_yells_only_when_enabled(self):
        import queue
        import translator as t
        t.log_activity = lambda *a, **k: None
        lines = ["[Colonizer Hyld] кричит: WTB TB PORT", "[Группа] [Pablo]: hola amigos, vamos",
                 "[Sindrit South] RpuT: [Enchanting]LFW - CRUSADER / FIERY WEP / YOUR MATS"]
        for skip, expected in ((False, 3), (True, 1)):
            engine = t.Engine(dict(t.DEFAULT_CONFIG, skip_yells=skip), queue.Queue())
            for i in range(2):
                engine.process_frame(lines, 1000.0 + i)
            queued = [engine.incoming.get().line.text for _ in range(engine.incoming.qsize())]
            self.assertEqual(len(queued), expected, queued)
            if skip:
                self.assertEqual(queued, ["hola amigos, vamos"])


    def test_garbled_yell_verb_is_repaired(self):
        self.assertEqual(core._repair_verb("[Sindrit South] RpuT: [Enchanting]LFW"),
                         "[Sindrit South] кричит: [Enchanting]LFW")
        self.assertEqual(core._repair_verb("[Duu Da] крт: [Enchanting] Duu Da's Enchanting"),
                         "[Duu Da] кричит: [Enchanting] Duu Da's Enchanting")
        self.assertEqual(core._repair_verb("[Pablo] говорит: hola"), "[Pablo] говорит: hola")


class GameWordsTest(unittest.TestCase):
    """Игровые слова для обычных переводчиков: раскрытие до перевода и правка русского после."""

    def test_expand(self):
        cases = {
            "sorry dc": "sorry disconnected",
            "20 lvl": "20 level",
            "lf1m tank": "looking for 1 more tank",
            "lfm heal for deadmines": "looking for more healer for deadmines",
            "gz on 60!": "congratulations on reaching level 60!",
            "grats on lvl 40": "congratulations on reaching level 40",
            "ding 60": "I reached level 60!",
            "cd on my heal": "cooldown on my heal",
            "my cds are up": "my cooldowns are ready",
            "pull after buff": "start the fight after buff",
            "dont pull yet": "dont start the fight yet",
            "who pulled?": "who started the fight?",
            "pull the boss": "start the fight with the boss",
            "pull mobs to me": "pull mobs to me",
            "wts boe sword": "selling unbound (BoE) sword",
        }
        for raw, expanded in cases.items():
            self.assertEqual(core.expand_abbreviations(raw), expanded)

    def test_new_hotkeys_only_for_new_installs(self):
        import json
        import os
        import tempfile
        import translator as t
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "config.json")
        old = t.CONFIG_PATH
        t.CONFIG_PATH = path
        try:
            fresh = t.load_config()  # первый запуск — config.json ещё нет
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"hotkey": "ctrl+shift+t", "toggle_hotkey": "f9"}, fh)
            existing = t.load_config()
        finally:
            t.CONFIG_PATH = old
        self.assertEqual((fresh["hotkey"], fresh["setup_hotkey"], fresh["toggle_hotkey"], fresh["history_hotkey"]),
                         ("shift+enter", "ctrl+enter", "f11", ""))
        # у тех, кто уже пользуется, — всё как было (и то, чего нет в config.json, — прежнее стандартное)
        self.assertEqual((existing["hotkey"], existing["setup_hotkey"], existing["toggle_hotkey"],
                          existing["history_hotkey"]), ("ctrl+shift+t", "ctrl+shift+y", "f9", "ctrl+shift+h"))
        self.assertEqual(t.parse_hotkey("shift+enter")[1], 0x0D)
        self.assertEqual(t.parse_hotkey("f11")[1], 0x7A)

    def test_rare_slow_warning(self):
        import queue
        import translator as t
        t.log_activity = lambda *a, **k: None
        events = queue.Queue()
        engine = t.Engine(dict(t.DEFAULT_CONFIG), events)
        for seconds in (0.4, 5.0, 6.0, 0.5, 7.0):
            engine._note_latency(seconds, False)
        first = events.get_nowait()
        self.assertEqual(first[0], "gemini_status")
        self.assertIn("медленно", first[1])
        for seconds in (5.0, 6.0, 7.0, 8.0, 9.0):  # снова медленно, но полчаса не прошло — молчим
            engine._note_latency(seconds, False)
        self.assertTrue(events.empty())
        for _ in range(3):
            engine._note_gemini_miss()
        self.assertIn("Gemini", events.get_nowait()[1])

    def test_stats_ping_is_anonymous(self):
        import queue
        import urllib.parse
        import translator as t
        sent = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"{}"

        old = t.core.http_get
        t.core.http_get = lambda url, timeout=0, headers=None: (sent.append(url), b"{}")[1]
        try:
            config = dict(t.DEFAULT_CONFIG, install_id="ab" * 16)
            engine = t.Engine(config, queue.Queue())
            engine.translated_count = 7
            engine._send_stats()
            config["anonymous_stats"] = False
            engine._send_stats()
        finally:
            t.core.http_get = old
        self.assertEqual(len(sent), 1)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(sent[0]).query)
        self.assertEqual(sorted(query), ["id", "n", "v"])
        self.assertEqual(query["n"], ["7"])
        self.assertTrue(sent[0].startswith("https://translator.chilldevs.com/ping?"))
        self.assertEqual(engine.translated_count, 0)

    def test_raid_glossary_and_fragments(self):
        import translator as t
        self.assertEqual(core.glossary_lookup('"need roll*"')[1], "ролл «Нужно»")
        self.assertEqual(core.glossary_lookup("cool")[1], "круто")
        self.assertEqual(core.glossary_lookup("buff up")[1], "баффаемся")
        self.assertTrue(t._NO_SENDER_RE.match("[ ] [ ]"))
        self.assertTrue(t._is_fragment("r d loot"))
        self.assertFalse(t._is_fragment("u ok?"))
        self.assertFalse(t._is_fragment("i am in"))

    def test_chest_is_armor_in_loot_talk(self):
        import core
        self.assertIn("chest piece", core.expand_abbreviations("if the mage chest drops at the last boss im willing to give 10G"))
        self.assertIn("chest piece", core.expand_abbreviations("my bis chest costs 200 g XD"))
        self.assertEqual(core.expand_abbreviations("open the chest in the room"), "open the chest in the room")
        self.assertEqual(core.fix_game_russian("моя нагрудная пластина стоит 200 золотых", "x"), "мой нагрудник стоит 200 золотых")
        self.assertEqual(core.fix_game_russian("хорошо, ха - ха", "ok haha"), "хорошо, хаха")

    def test_raid_phrases_2(self):
        self.assertTrue(core.is_own_whisper("Bı enere [Mariéus Chosen]"))
        self.assertFalse(core.is_own_whisper("[Mariéus Chosen] шепчет Bam"))
        self.assertFalse(core.looks_like_language("is [[60R] Три властелина огня] here?", "ru"))
        self.assertTrue(core.looks_like_language("[Добыча]: [Пояс героя]", "ru"))
        self.assertTrue(core.same_message(("mariéus chosen шепчет bam", "hnm"), ("marieus cnosen шепчет ba", "nnm")))
        self.assertTrue(core.same_message(("daniéus chosen шепчет bam", "thanks"),
                                          ("marieus cnosenj шепчет вам", "tnanкs")))
        self.assertFalse(core.same_message(("tom", "ty"), ("tom", "gg")))
        self.assertEqual(core.expand_abbreviations("never drops"), "never drops as loot")
        self.assertEqual(core.expand_abbreviations("Ty for run everyone"), "thank you for the dungeon run everyone")

    def test_raid_phrases(self):
        self.assertEqual(core.expand_abbreviations("1oot pis"), "please pick up the loot")
        self.assertEqual(core.expand_abbreviations("so can skin"), "so can skin the corpses")
        self.assertEqual(core.expand_abbreviations("can you skin it"), "can you skin it")
        self.assertEqual(core.glossary_lookup("thnx"), ("en", "спасибо"))
        self.assertEqual(core.glossary_lookup("loot pls"), ("en", "залутайте, пожалуйста"))

    def test_chat_shorthands(self):
        self.assertEqual(core.expand_abbreviations("ye all g"), "yeah all good")
        self.assertEqual(core.expand_abbreviations("im g ty"), "im good thank you")
        self.assertEqual(core.expand_abbreviations("ty mage"), "thank you mage")
        self.assertEqual(core.expand_abbreviations("a ty co?"), "a ty co?")  # польское «а ты что?»
        self.assertEqual(core.expand_abbreviations("we wiped again"), "we all died again")
        self.assertEqual(core.fix_game_russian("мне пора , ребята .", "gtg guys"), "мне пора, ребята.")

    def test_other_languages_untouched(self):
        for text in ("Das Ding ist cool", "cd vienes?", "im Dungeon sind wir", "hola amigos"):
            self.assertEqual(core.expand_abbreviations(text), text)

    def test_fix_russian(self):
        self.assertEqual(core.fix_game_russian("Поздравляю с 60-летием!", "gz on 60!"), "Поздравляю с 60 уровнем!")
        self.assertEqual(core.fix_game_russian("С 30-летием!", "happy 30th birthday"), "С 30-летием!")
        self.assertEqual(core.fix_game_russian("бак отсоединен, подождите", "tank dc, wait"), "танк отсоединен, подождите")
        self.assertEqual(core.fix_game_russian("резервуар отсоединен", "tank is disconnected"), "танк отсоединен")
        self.assertEqual(core.fix_game_russian("20 латов", "20 lvl"), "20 лвл")
        self.assertEqual(core.fix_game_russian("извините, округ Колумбия", "sorry DC"), "извините, дисконнект")
        self.assertEqual(core.fix_game_russian("собака лает", "dog barks"), "собака лает")

    def test_chain_applies_both(self):
        seen = []

        def fake(text, target, source="auto"):
            seen.append(text)
            return "бак отключен, подождите", "en"
        chain = core.ProviderChain(order_fn=lambda: ["fake"], providers={"fake": ("Fake", fake)})
        self.assertEqual(chain.translate_with("fake", "tank dc, wait", "ru", "auto")[0], "танк отключен, подождите")
        self.assertEqual(seen, ["tank disconnected, wait"])


@unittest.skipUnless(os.environ.get("FT_ONLINE"), "живой Google — только с FT_ONLINE=1")
class GoogleOnlineTest(unittest.TestCase):
    def test_spanish_to_russian(self):
        translated, lang = core.google_translate("hola a todos, vamos al jefe", "ru")
        self.assertEqual(lang, "es")
        self.assertTrue(any("а" <= ch <= "я" for ch in translated.lower()), translated)

    def test_russian_to_german(self):
        translated, lang = core.google_translate("подожди, у меня нет маны", "de")
        self.assertEqual(lang, "ru")
        self.assertIn("mana", translated.lower())


class SystemChannelTest(unittest.TestCase):
    def test_loot_lines_are_not_translated(self):
        for header in ["[Добыча]", "[Дoбычa]", "[Loot]", "22:05:15 [Добыча]", "[Система]", "[Деньги]"]:
            self.assertIsNotNone(core.classify_header(header), header)
        for header in ["[Рейд] [Rex Beastclaw]", "[Группа] [Ulric Frostborn]", "[Kessa Brightfur] шепчет"]:
            self.assertIsNone(core.classify_header(header), header)


class SignedUpdateTest(unittest.TestCase):
    """Обновление ставится, только если список файлов подписан ключом автора."""

    def setUp(self):
        global t, json
        import json
        import translator as t
        import updsign
        self.updsign = updsign
        self.secret = bytes(range(32))
        self.saved_pub = updsign.PUBLIC_KEY_HEX
        updsign.PUBLIC_KEY_HEX = updsign.public_key(self.secret).hex()
        self.saved_get = t.core.http_get
        self.saved_log = t.log_activity
        t.log_activity = lambda *a, **k: None

    def tearDown(self):
        self.updsign.PUBLIC_KEY_HEX = self.saved_pub
        t.core.http_get = self.saved_get
        t.log_activity = self.saved_log

    def _engine_with(self, body: bytes, signature: str):
        responses = {"modules.json": body, "modules.json.sig": signature.encode("ascii")}
        t.core.http_get = lambda url, timeout=10: responses[url.rsplit("/", 1)[1]]
        updater = t.Updater.__new__(t.Updater)
        updater.config = {"modules_url": "https://example.test/modules.json"}
        return updater

    def _manifest(self, rel="_internal/x.dll"):
        return json.dumps({"version": "99.0.0", "files_url": "https://example.test/files/",
                           "files": {rel: {"sha256": "a" * 64, "size": 1}}}).encode("utf-8")

    def test_good_signature_is_accepted(self):
        body = self._manifest()
        updater = self._engine_with(body, self.updsign.sign(self.secret, body).hex())
        self.assertEqual(updater._check_modules()["version"], "99.0.0")

    def test_tampered_or_unsigned_update_is_rejected(self):
        body = self._manifest()
        good = self.updsign.sign(self.secret, body).hex()
        forged = body.replace(b"x.dll", b"y.dll")
        for data, sig in [(forged, good), (body, ""), (body, "00" * 64),
                          (body, self.updsign.sign(bytes(32), body).hex())]:
            with self.assertRaises(RuntimeError):
                self._engine_with(data, sig)._check_modules()

    def test_path_outside_app_folder_is_rejected(self):
        body = self._manifest("../../Windows/evil.exe")
        updater = self._engine_with(body, self.updsign.sign(self.secret, body).hex())
        with self.assertRaises(RuntimeError):
            updater._check_modules()


class GameTermsTest(unittest.TestCase):
    def test_taunt_and_rotation_are_game_terms(self):
        import wowslang
        for text, word in [("pls taunt the adds", "taunt"), ("what is your rotation?", "rotation"),
                           ("tank taunted too late", "taunted")]:
            protected, kept = wowslang.protect_incoming(text)
            self.assertIn(word, kept, text)
            self.assertIn("(", wowslang.annotate(text, text))


if __name__ == "__main__":
    unittest.main()


class BuildExcludesTest(unittest.TestCase):
    """Модули, выкинутые из сборки (excludes в .spec), нельзя импортировать в коде программы — даже внутри функций."""

    def test_runtime_code_does_not_import_excluded_modules(self):
        import ast
        import re as _re
        here = os.path.dirname(os.path.abspath(__file__))
        spec = open(os.path.join(here, "ForeverTranslator-dir.spec"), encoding="utf-8").read()
        excludes = set(ast.literal_eval(_re.search(r"excludes=(\[[^\]]*\])", spec).group(1)))
        excludes -= {"_hashlib", "_ssl"}  # hashlib работает и без них (встроенный sha256)
        runtime = ["translator.py", "core.py", "gemini.py", "slang.py", "wowslang.py", "ocr.py",
                   "strong_ocr.py", "traymenu.py", "installkit.py", "updsign.py"]
        bad = []
        for name in runtime:
            tree = ast.parse(open(os.path.join(here, name), encoding="utf-8").read())
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    mods = [node.module]
                for mod in mods:
                    if mod in excludes or mod.split(".")[0] in excludes:
                        bad.append(f"{name}:{node.lineno} import {mod}")
        self.assertEqual(bad, [])

    def test_fold_name_without_unicodedata(self):
        import translator as t
        self.assertEqual(t._fold_name("Mariéus Chosen"), "marieus chosen")
        self.assertEqual(t._fold_name("Maпieиs Chocen"), "manieus chocen")
        self.assertEqual(t._fold_name("Çağrı Øystein"), "cagri oystein")

    def test_chat_pipeline_selftest(self):
        import translator as t
        self.assertEqual(t.chat_pipeline_selftest(), "разбор чата: ок")


class OwnMessagesAndInviteTest(unittest.TestCase):
    def test_own_original_shows_text_as_written(self):
        import translator as t
        import queue
        engine = t.Engine(dict(t.DEFAULT_CONFIG, own_messages="original"), queue.Queue())
        line = core.ChatLine(header="Bı шenчетe [Kip Tallow]", text="Hi! I am a enh shaman, 60. Inv please to UBRS",
                             numbered_channel=False)
        entry = core.ChatEntry(id=1, key=("k", "t"), line=line, header=line.header, timestamp=None, first_seen=0.0)
        engine._classify_and_translate_raw(entry)
        self.assertTrue(entry.own)
        self.assertEqual(entry.result.provider, "sent")
        self.assertEqual(entry.result.translated, line.text)

    def test_own_whisper_is_pink_not_green(self):
        import translator as t
        self.assertEqual(t.own_message_color("Bı шenчетe [Kip Tallow]"), "#ff80ff")
        self.assertEqual(t.own_message_color("[Группа] [Me]"), "#aaaaff")

    def test_invite_and_level_and_dungeon_names(self):
        self.assertEqual(core.expand_abbreviations("Inv please to Upper Blackrock Spire"),
                         "please invite me to UBRS")
        self.assertIn("please invite me", core.expand_abbreviations("pls inv"))
        self.assertEqual(core.fix_game_russian("Я шаман, 60 лет.", "I am a shaman, 60."), "Я шаман, 60 лвл.")
        self.assertEqual(core.fix_game_russian("Мне 30 лет", "I am 30 years old"), "Мне 30 лет")


class RaidChatTest(unittest.TestCase):
    def test_bye_toilet_dungeon(self):
        self.assertEqual(core.expand_abbreviations("ok bb guys"), "ok bye guys")
        self.assertEqual(core.expand_abbreviations("2 min brb wc"), "2 min be right back toilet")
        self.assertEqual(core.expand_abbreviations("lf2m wc"), "looking for 2 more wc")
        self.assertEqual(core.expand_abbreviations("go dunge"), "go dungeon")

    def test_city_abbreviations_hidden(self):
        import wowslang
        hidden, kept = wowslang.protect_incoming("i bought portal to uc from org")
        self.assertEqual(kept, ["uc", "org"])


class OwnTextCleanupTest(unittest.TestCase):
    def test_garbled_copy_of_repeated_message_shows_clean_text(self):
        import queue
        import translator as tr
        e = tr.Engine(dict(tr.DEFAULT_CONFIG), queue.Queue())
        clean = "Hi! I am a enh shaman, 60. Inv please to Upper Blackrock Spire"
        for _ in range(3):
            self.assertEqual(e._clean_own_text(clean), clean)
        self.assertEqual(e._clean_own_text("Hi! I am a enn snaman, bu. inv piease to upper Biackrock Spire"), clean)
        self.assertEqual(e._clean_own_text(clean + " ыеетая Биеm s e UpBa Sie"), clean)
        self.assertEqual(e._clean_own_text("странно"), "странно")


class OwnRussianMessageTest(unittest.TestCase):
    def test_own_russian_typed_in_game_is_not_shown(self):
        import queue, time
        import translator as tr
        e = tr.Engine(dict(tr.DEFAULT_CONFIG, own_messages="original", my_language="ru"), queue.Queue())
        for text, shown in [("уроды", False), ("странно, сервера переполнены", False),
                            ("Hi! I am a enh shaman, 60", True)]:
            line = core.ChatLine(header="Вы шепчете [Mira Holt]", text=text, numbered_channel=None)
            entry = core.ChatEntry(id=1, key=text, line=line, header=line.header, timestamp=None,
                                   first_seen=time.time())
            e._classify_and_translate_raw(entry)
            self.assertEqual(entry.result is not None, shown, text)


class RaidChat2Test(unittest.TestCase):
    def test_macro_without_space_after_colon(self):
        line = core.parse_line("[Mira Holt]:Иду к цели: Arvel Stormhand")
        self.assertEqual(line.header, "[Mira Holt]")
        self.assertEqual(line.text, "Иду к цели: Arvel Stormhand")
        line = core.parse_line("[Рейд] [Mira Holt]: link [Item]:x")
        self.assertEqual(line.header, "[Рейд] [Mira Holt]")

    def test_stone_and_buff(self):
        self.assertEqual(core.expand_abbreviations("stone guys"), "summoning stone, guys")
        self.assertEqual(core.expand_abbreviations("come to stone pls"), "come to the summoning stone please")
        self.assertEqual(core.expand_abbreviations("meeting stone"), "summoning stone")
        self.assertEqual(core.expand_abbreviations("buff stamina"), "need stamina buff")
        self.assertEqual(core.expand_abbreviations("this stone is heavy"), "this stone is heavy")


class MixedCapsTest(unittest.TestCase):
    def test_cancel_with_cyrillic_twins(self):
        self.assertEqual(core.fix_mixed_scripts("СANСЁL PETS"), "CANCEL PETS")
        self.assertEqual(core.fix_mixed_scripts("ёлка"), "ёлка")
        self.assertEqual(core.fix_mixed_scripts("TOTEмS"), "TOTEMS")
        self.assertEqual(core.fix_mixed_scripts("Tall inc"), "Tall inc")


class StrayAccentTest(unittest.TestCase):
    def test_ready_with_ocr_accent(self):
        self.assertEqual(core.glossary_lookup("RÉady"), ("en", "готов"))
        self.assertIsNone(core.glossary_lookup("café"))


class RaidMarksTest(unittest.TestCase):
    def test_marks_and_cc(self):
        self.assertEqual(core.glossary_lookup("moon sap"), ("en", "сап (оглушение разбойника) на «луну»"))
        self.assertEqual(core.glossary_lookup("Sheep star"), ("en", "овцу (превращение) на «звезду»"))
        self.assertEqual(core.glossary_lookup("kill skull"), ("en", "убить «череп»"))
        self.assertIsNone(core.glossary_lookup("kill x"))

    def test_kill_marks_in_sentence(self):
        self.assertEqual(core.expand_abbreviations("need fast kill skull and cross"),
                         "need fast kill skull marked target and cross marked target")
        self.assertIn("pack of mobs", core.expand_abbreviations("guys next pack very hard"))
        self.assertNotIn("of mobs of", core.expand_abbreviations("next pack of mobs"))

    def test_loose_ocr_letters(self):
        self.assertEqual(core.fix_mixed_scripts("риll баck"), "pull back")
        self.assertEqual(core.fix_mixed_scripts("тоve"), "move")
        self.assertEqual(core.fix_mixed_scripts("привет"), "привет")


class GargulTest(unittest.TestCase):
    def test_roll_countdown(self):
        self.assertEqual(core.expand_abbreviations("Gargul: 5 seconds to rol!"), "Gargul: 5 seconds left to roll!")
        self.assertEqual(core.expand_abbreviations("Gl: Stop your rols!"), "Gargul: the roll has ended!")
        self.assertEqual(core.expand_abbreviations("Grl: You have 15 ss t rl n [Ремень] - x"),
                         "Gargul: roll for [Ремень], 15 seconds left - x")
        self.assertEqual(core.expand_abbreviations("gl all"), "good luck all")

    def test_slash_commands_kept(self):
        import wowslang
        hidden, kept = wowslang.protect_incoming("/roll 99 for OS")
        self.assertIn("/roll 99", kept)


class InstallChoicesTest(unittest.TestCase):
    def test_stats_choice_applied_once(self):
        import json, tempfile
        import translator as t
        folder = tempfile.mkdtemp()
        saved = (t.APP_DIR, t.CONFIG_PATH)
        try:
            t.APP_DIR, t.CONFIG_PATH = folder, os.path.join(folder, "config.json")
            with open(t.CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump({"hotkey": "ctrl+shift+t", "anonymous_stats": True}, fh)
            with open(os.path.join(folder, "install_choices.json"), "w", encoding="utf-8") as fh:
                json.dump({"anonymous_stats": False}, fh)
            config = t.load_config()
            self.assertFalse(config["anonymous_stats"])
            self.assertEqual(config["hotkey"], "ctrl+shift+t")  # остальные настройки не тронуты
            self.assertFalse(os.path.exists(os.path.join(folder, "install_choices.json")))
            self.assertFalse(json.load(open(t.CONFIG_PATH, encoding="utf-8"))["anonymous_stats"])
        finally:
            t.APP_DIR, t.CONFIG_PATH = saved


class ClipImageTest(unittest.TestCase):
    """Ctrl+V скриншота в «Сообщить о проблеме»: DIB из буфера обмена → PNG без PIL."""

    @staticmethod
    def _decode_png(png: bytes):
        import struct, zlib
        pos, idat, width, height = 8, b"", 0, 0
        while pos < len(png):
            length = struct.unpack(">I", png[pos:pos + 4])[0]
            kind, data = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + length]
            if kind == b"IHDR":
                width, height = struct.unpack(">II", data[:8])
            elif kind == b"IDAT":
                idat += data
            pos += 12 + length
        raw, stride, rows, prev = zlib.decompress(idat), width * 3, [], None
        for y in range(height):
            kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
            if kind == 1:
                for x in range(3, stride):
                    line[x] = (line[x] + line[x - 3]) & 0xFF
            rows.append(bytes(line))
        return width, height, rows

    def _dib(self, bits: int, top_down: bool, bitfields: bool) -> bytes:
        import struct
        pixels = [[(255, 0, 0), (0, 255, 0)], [(0, 0, 255), (10, 20, 30)]]  # RGB, сверху вниз
        bpp = bits // 8
        stride = (2 * bits + 31) // 32 * 4
        order = pixels if top_down else pixels[::-1]
        data = b""
        for row in order:
            line = b"".join(bytes((b, g, r) + ((b"\xff"[0],) if bpp == 4 else ())) for r, g, b in row)
            data += line + b"\x00" * (stride - len(line))
        header = struct.pack("<IiiHHIIiiII", 40, 2, -2 if top_down else 2, 1, bits, 3 if bitfields else 0,
                             len(data), 0, 0, 0, 0)
        masks = struct.pack("<III", 0xFF0000, 0xFF00, 0xFF) if bitfields else b""
        return header + masks + data

    def test_dib_to_png(self):
        import clipimage
        expected = [bytes((255, 0, 0, 0, 255, 0)), bytes((0, 0, 255, 10, 20, 30))]
        for bits, top_down, bitfields in ((24, False, False), (32, False, False), (32, True, True)):
            png = clipimage.dib_to_png(self._dib(bits, top_down, bitfields))
            self.assertEqual(clipimage.png_size(png), (2, 2))
            width, height, rows = self._decode_png(png)
            self.assertEqual(rows, expected, (bits, top_down, bitfields))

    def test_big_picture_is_halved_to_fit(self):
        import random, struct
        import clipimage
        random.seed(7)
        width, height = 900, 600
        data = bytes(random.getrandbits(8) for _ in range(width * height * 3))
        dib = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 24, 0, len(data), 0, 0, 0, 0) + data
        png = clipimage.dib_to_png(dib, max_bytes=600_000)
        self.assertLessEqual(len(png), 600_000)
        self.assertLess(clipimage.png_size(png)[0], width)

    def test_feedback_payload_and_limits(self):
        import base64
        import translator as t
        payload = t.build_feedback(dict(t.DEFAULT_CONFIG), "текст", "", False, files=[("скриншот-1.png", b"abc")])
        self.assertEqual(payload["files"], [{"name": "скриншот-1.png", "data": base64.b64encode(b"abc").decode()}])
        dialog = t.FeedbackDialog.__new__(t.FeedbackDialog)  # без окна: проверяем только правила
        said = []
        dialog.files, dialog._say = [], lambda text, error=False: said.append((text, error))
        dialog._thumbnail, dialog._render_files = (lambda name, data: None), (lambda: None)
        dialog.add_file("скриншот-1.png", b"1")
        dialog.add_file("скриншот-1.png", b"2")
        self.assertEqual([f["name"] for f in dialog.files], ["скриншот-1.png", "скриншот-1 (2).png"])
        dialog.add_file("big.png", b"x" * (t.FEEDBACK_MAX_FILE + 1))
        self.assertTrue(said[-1][1])
        for i in range(10):
            dialog.add_file(f"{i}.txt", b"t")
        self.assertEqual(len(dialog.files), t.FEEDBACK_MAX_FILES)


class LayoutIndicatorTest(unittest.TestCase):
    """Индикатор раскладки «РУС»/«ENG»: только читает раскладку у Windows, по умолчанию выключен."""

    def test_off_by_default(self):
        import translator as t
        self.assertFalse(t.DEFAULT_CONFIG["show_layout_indicator"])
        self.assertEqual(t.DEFAULT_CONFIG["layout_indicator_geometry"], "")

    def test_labels(self):
        import translator as t
        self.assertEqual(t.layout_label(0x0419), "РУС")
        self.assertEqual(t.layout_label(0x0409), "ENG")
        self.assertEqual(t.layout_label(0x0809), "ENG")  # английская (Великобритания)
        self.assertEqual(t.layout_label(0x0422), "УКР")
        self.assertEqual(t.layout_label(0x0407, "deu"), "DEU")
        self.assertEqual(t.layout_label(0x0415, "pol"), "POL")
        self.assertEqual(t.layout_label(0x0415), "?")

    def test_labels_from_windows(self):
        import translator as t
        self.assertEqual(t.hkl_label(0x04190419), "РУС")
        self.assertEqual(t.hkl_label(0x04090409), "ENG")
        self.assertEqual(t.hkl_label(0x04070407), "DEU")  # код языка спрашиваем у Windows
        self.assertIsInstance(t.current_layout_label(), str)

    def test_font_fits_box(self):
        import translator as t
        measure = lambda px: px * 2  # надпись из трёх букв — примерно вдвое шире своей высоты
        self.assertEqual(t.fit_font_px(44, 24, measure), 14)
        self.assertEqual(t.fit_font_px(30, 24, measure), 11)  # узкий — шрифт меньше
        self.assertEqual(t.fit_font_px(200, 100, measure), 60)  # растянули — крупнее
        self.assertEqual(t.fit_font_px(10, 8, measure), 6)

    def test_saved_place_allows_small_box(self):
        import types
        import translator as t
        stub = types.SimpleNamespace(config={"layout_indicator_geometry": "30x16+-1900+1400"},
                                     MIN_SIZE=t.LayoutIndicator.MIN_SIZE)
        self.assertEqual(t.LayoutIndicator._saved_rect(stub), (-1900, 1400, 30, 16))
        stub.config["layout_indicator_geometry"] = "5x5+10+10"
        self.assertIsNone(t.LayoutIndicator._saved_rect(stub))
        stub.config["layout_indicator_geometry"] = ""
        self.assertIsNone(t.LayoutIndicator._saved_rect(stub))


class StatusIconOffTest(unittest.TestCase):
    """С 1.5.61 значок «● FT» по умолчанию выключен и один раз выключается у тех, кто поставил программу раньше."""

    def _load(self, saved):
        import json, tempfile
        import translator as t
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "config.json")
        if saved is not None:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(saved, fh)
        old = t.CONFIG_PATH
        t.CONFIG_PATH = path
        try:
            config = t.load_config()
            stored = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    stored = json.load(fh)
        finally:
            t.CONFIG_PATH = old
        return config, stored

    def test_new_install(self):
        import translator as t
        self.assertFalse(t.DEFAULT_CONFIG["show_status_icon"])
        config, _ = self._load(None)
        self.assertFalse(config["show_status_icon"])

    def test_turned_off_once_for_old_installs(self):
        config, stored = self._load({"show_status_icon": True, "install_id": "x"})
        self.assertFalse(config["show_status_icon"])
        self.assertTrue(config["status_icon_off_once"])
        self.assertFalse(stored["show_status_icon"])  # сразу записано: не включится обратно при следующем запуске
        self.assertEqual(stored["install_id"], "x")

    def test_turned_on_again_stays_on(self):
        config, stored = self._load({"show_status_icon": True, "status_icon_off_once": True, "install_id": "x"})
        self.assertTrue(config["show_status_icon"])


class ChatAbbreviationsTest(unittest.TestCase):
    """Сокращения из обычной переписки переводятся и при выключенных пояснениях; игровые — остаются."""

    def test_np_means_no_problem(self):
        self.assertEqual(core.expand_abbreviations("np for me"), "no problem for me")
        self.assertEqual(core.expand_abbreviations("np"), "no problem")
        self.assertEqual(core.expand_abbreviations("ok np"), "ok no problem")
        self.assertEqual(core.expand_abbreviations("np jakis item"), "np jakis item")  # польское «например»
        self.assertEqual(core.expand_abbreviations("np. ten miecz"), "np. ten miecz")
        self.assertEqual(core.expand_abbreviations("wp all"), "well played all")

    def test_chat_words_are_translated_when_notes_are_off(self):
        import wowslang
        for text in ("np for me", "thx all", "brb 2 min", "idk", "gz", "omw", "wp"):
            self.assertEqual(wowslang.protect_incoming(text, keep_all=True)[1], [], text)
        self.assertEqual(wowslang.protect_incoming("lfm tank wts", keep_all=True)[1], ["lfm", "wts"])
        self.assertEqual(wowslang.protect_incoming("afk 5 min, gg", keep_all=True)[1], ["afk", "gg"])


class ClippedNameTest(unittest.TestCase):
    """Ник, у которого распознавание потеряло букву («[ira Holt]»), не должен попасть в перевод."""

    def test_best_reading_takes_full_name(self):
        clipped = core.ChatLine("[Рейд] [ira Holt]", "ye perfect", False)
        full = core.ChatLine("[Рейд] [Mira Holt]", "ye perfect", False)
        self.assertEqual(core.best_reading([clipped, full]).header, "[Рейд] [Mira Holt]")
        self.assertEqual(core.best_reading([full, clipped]).header, "[Рейд] [Mira Holt]")
        three = [core.ChatLine("[Рейд] [ira Holt]", "need healer or dps?", False),
                 core.ChatLine("[Рейд] [Mira Holt]", "need heaier or dps", False),
                 core.ChatLine("[Рейд] [ira Holt]", "need healer or dps?", False)]
        best = core.best_reading(three)
        self.assertEqual((best.header, best.text), ("[Рейд] [Mira Holt]", "need healer or dps?"))

    def test_restore_from_recent_authors(self):
        known = ["Mira Holt", "Pablo", "Hans"]
        self.assertEqual(core.restore_clipped_name("[Рейд] [ira Holt]", known), "[Рейд] [Mira Holt]")
        self.assertEqual(core.restore_clipped_name("[Рейд] [Mira Hol]", known), "[Рейд] [Mira Holt]")
        self.assertEqual(core.restore_clipped_name("[Рейд] [Mira Holt]", known), "[Рейд] [Mira Holt]")
        self.assertEqual(core.restore_clipped_name("[Рейд] [Mira Holt]", ["ira Holt"]), "[Рейд] [Mira Holt]")
        self.assertEqual(core.restore_clipped_name("[Группа] [ans]", known), "[Группа] [ans]")  # короткий
        self.assertEqual(core.restore_clipped_name("[Рейд] [ira Holt]", ["Mira Holt", "Kira Holt"]),
                         "[Рейд] [ira Holt]")  # двое похожих — не угадываем
        self.assertEqual(core.restore_clipped_name("[Рейд] [Brann]", known), "[Рейд] [Brann]")
