"""Тесты перевода нейросетью Gemini (без интернета: ответы сервера подставные)."""

import json
import os
import queue
import time
import unittest

import core
import gemini

MODELS = {"models": [
    {"name": "models/gemini-3.1-flash-lite", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-2.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemma-4-31b-it", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemma-4-26b-a4b-it", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemma-3-27b-it", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemma-3-1b-it", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.1-pro", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
    {"name": "models/gemini-3.1-flash-image", "supportedGenerationMethods": ["generateContent"]},
]}


def answer(text: str, lang: str = "es") -> bytes:
    payload = json.dumps({"lang": lang, "translation": text}, ensure_ascii=False)
    return json.dumps({"candidates": [{"content": {"parts": [{"text": payload}]}, "finishReason": "STOP"}]},
                      ensure_ascii=False).encode("utf-8")


class FakeServer:
    """Подставной Gemini API: script — что отвечать на каждый следующий generateContent."""

    def __init__(self, script):
        self.script = list(script)
        self.posts = []  # (модель, тело запроса)
        self.gets = 0

    def get(self, url, timeout, headers=None):
        self.gets += 1
        assert headers and headers.get("x-goog-api-key")
        return json.dumps(MODELS).encode("utf-8")

    def post(self, url, body, headers, timeout):
        model = url.rsplit("/", 1)[-1].split(":")[0]
        self.posts.append((model, json.loads(body.decode("utf-8"))))
        item = self.script.pop(0)
        return item if isinstance(item, tuple) else (200, item)


def client(server):
    return gemini.GeminiClient(lambda: "AIzaTEST", post=server.post, get=server.get)


class GeminiModelsTest(unittest.TestCase):
    def test_rank(self):
        names = [m["name"].split("/")[1] for m in MODELS["models"] if "generateContent" in m["supportedGenerationMethods"]]
        self.assertEqual(gemini.rank_models(names),
                         ["gemini-3.1-flash-lite", "gemma-4-26b-a4b-it", "gemma-4-31b-it"])

    def test_preview_loses_to_stable(self):
        self.assertEqual(gemini.rank_models(["gemini-3.6-flash-lite-preview", "gemini-3.1-flash-lite"])[0],
                         "gemini-3.1-flash-lite")


class GeminiPromptTest(unittest.TestCase):
    def test_incoming_has_game_context(self):
        ctx = gemini.ChatContext(header="[Группа] Pablo", history=["[Группа] Ana: vamos al boss?"],
                                 situation="zone Deadmines; in a dungeon group")
        prompt = gemini.build_prompt("joder tío, otra vez wipe", "ru", "auto", ctx, profanity=True)
        self.assertIn("World of Warcraft", prompt)
        self.assertIn("[Группа] Ana: vamos al boss?", prompt)
        self.assertIn("zone Deadmines", prompt)
        self.assertIn("from [Группа] Pablo into Russian", prompt)
        self.assertIn("<<<joder tío, otra vez wipe>>>", prompt)
        self.assertIn("Do not censor", prompt)
        self.assertIn('"translation": "<the message translated into Russian>"', prompt)
        self.assertIn("мы разъебём этого босса", prompt)  # пример перевода идиомы по смыслу

    def test_reply_knows_what_it_answers(self):
        ctx = gemini.ChatContext(channel="группа", reply_to="[Группа] Pablo: alguien tiene agua?")
        prompt = gemini.build_prompt("бля, опять вайпнулись", "es", "ru", ctx, profanity=False)
        self.assertIn("I am replying to: [Группа] Pablo: alguien tiene agua?", prompt)
        self.assertIn("from Russian into Spanish", prompt)
        self.assertIn("in the группа chat", prompt)
        self.assertIn("Never use obscene words", prompt)
        self.assertIn('"translation": "<the message translated into Spanish>"', prompt)
        self.assertNotIn("разъебём", prompt)  # русские примеры — только для перевода на русский


class GeminiParseTest(unittest.TestCase):
    def test_json(self):
        self.assertEqual(gemini.parse_answer('{"lang": "es", "translation": "бля, чувак"}', "auto"),
                         ("бля, чувак", "es"))
        self.assertEqual(gemini.parse_answer('{"lang": "es", "text": "бля, чувак"}', "auto"), ("бля, чувак", "es"))

    def test_fenced_json(self):
        raw = '```json\n{"lang": "de", "text": "verdammt, wieder gewiped"}\n```'
        self.assertEqual(gemini.parse_answer(raw, "ru"), ("verdammt, wieder gewiped", "de"))

    def test_plain_text(self):
        self.assertEqual(gemini.parse_answer("«damn, we wiped again»", "ru"), ("damn, we wiped again", "ru"))

    def test_header_echo_removed(self):
        ctx = gemini.ChatContext(header="[Рейд] Hans")
        self.assertEqual(gemini.strip_echo("[Рейд] Hans: где хил? нужен рес", "wo ist der Heiler?", ctx),
                         "где хил? нужен рес")
        self.assertEqual(gemini.strip_echo("[Группа] Ana: го", "vamos", None), "го")
        self.assertEqual(gemini.strip_echo("[Ссылка] продам", "[Link] wts", None), "[Ссылка] продам")

    def test_not_text(self):
        self.assertEqual(gemini.parse_answer('{"lang": "und", "text": "xq3 lk"}', "auto")[1], "und")

    def test_blocked(self):
        with self.assertRaises(gemini.GeminiError) as caught:
            gemini.answer_text({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}})
        self.assertEqual(caught.exception.kind, "blocked")


class GeminiMildTest(unittest.TestCase):
    def test_russian_mild_filter(self):
        import slang
        cases = {"блять, опять все легли": "блин, опять все легли", "охуеть, вот это урон": "офигеть, вот это урон",
                 "сука, опять агр": "зараза, опять агр", "заебись сыграли": "зашибись сыграли",
                 "пиздец, вайп": "капец, вайп", "ебаный босс": "чёртов босс", "мне похуй": "мне пофиг"}
        for raw, mild in cases.items():
            self.assertEqual(slang.soften_output(raw, "ru"), mild)
        self.assertEqual(slang.soften_output("хорошо сыграли, ребята", "ru"), "хорошо сыграли, ребята")


class GeminiClientTest(unittest.TestCase):
    def test_translate_and_cache(self):
        server = FakeServer([answer("бля, опять вайп")])
        c = client(server)
        result = c.translate("joder, otra vez wipe", "ru")
        self.assertEqual(result, ("бля, опять вайп", "es", "gemini-3.1-flash-lite"))
        body = server.posts[0][1]
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(body["safetySettings"][0]["threshold"], "BLOCK_NONE")
        self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": "minimal"})
        self.assertEqual(c.translate("joder, otra vez wipe", "ru")[0], "бля, опять вайп")
        self.assertEqual(len(server.posts), 1)  # второй раз — из памяти

    def test_daily_limit_switches_model(self):
        limit = (429, b'{"error": {"status": "RESOURCE_EXHAUSTED", "message": "GenerateRequestsPerDay"}}')
        server = FakeServer([limit, answer("привет всем")])
        c = client(server)
        self.assertEqual(c.translate("hola a todos", "ru")[2], "gemma-4-26b-a4b-it")
        gemma_body = server.posts[-1][1]["generationConfig"]
        self.assertEqual(gemma_body["thinkingConfig"], {"thinkingLevel": "minimal"})  # Gemma 4 без «размышлений»
        self.assertNotIn("responseMimeType", gemma_body)
        self.assertGreater(c.model_rest["gemini-3.1-flash-lite"] - time.time(), 3600)
        server.script.append(answer("пошли"))
        c.translate("vamos", "ru")
        self.assertEqual(server.posts[-1][0], "gemma-4-26b-a4b-it")  # отдыхающую модель не трогаем

    def test_gemma_without_json_mode(self):
        bad = (400, b'{"error": {"status": "INVALID_ARGUMENT", "message": "JSON mode is not enabled"}}')
        server = FakeServer([(429, b"limit"), bad, answer("танк, подожди", "en")])
        c = client(server)
        self.assertEqual(c.translate("tank wait", "ru")[:2], ("танк, подожди", "en"))
        self.assertEqual(c.simplify["gemma-4-26b-a4b-it"], 1)

    def test_slow_model_does_not_stop_others(self):
        class Slow(FakeServer):
            def post(self, url, body, headers, timeout):
                if "flash-lite" in url:
                    self.posts.append(("timeout", None))
                    raise OSError("не удалось отправить (код WinINet 12002)")
                return super().post(url, body, headers, timeout)
        server = Slow([answer("опять вайп"), answer("пошли")])
        c = client(server)
        self.assertEqual(c.translate("otra vez wipe", "ru")[2], "gemma-4-26b-a4b-it")
        self.assertEqual(c.rest_until, 0.0)  # весь Gemini не выключился
        c.translate("vamos", "ru")
        self.assertEqual([m for m, _ in server.posts].count("timeout"), 1)  # медленную 5 минут не трогаем

    def test_truncated_answer_tries_next_model(self):
        cut = json.dumps({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}).encode()
        server = FakeServer([cut, answer("танк, жди", "en")])
        self.assertEqual(client(server).translate("tank wait", "ru")[0], "танк, жди")

    def test_nobody_answers_rests_gemini(self):
        class Offline(FakeServer):
            def post(self, url, body, headers, timeout):
                raise OSError("нет интернета")
        c = client(Offline([]))
        with self.assertRaises(gemini.GeminiError) as caught:
            c.translate("hola", "ru")
        self.assertEqual(caught.exception.kind, "network")
        self.assertGreater(c.rest_until, 0)

    def test_region_rests_everything(self):
        region = (400, b'{"error": {"status": "FAILED_PRECONDITION", "message": "User location is not supported '
                       b'for the API use."}}')
        server = FakeServer([region])
        c = client(server)
        with self.assertRaises(gemini.GeminiError) as caught:
            c.translate("hola", "ru")
        self.assertEqual(caught.exception.kind, "region")
        with self.assertRaises(gemini.GeminiError):
            c.translate("adios", "ru")
        self.assertEqual(len(server.posts), 1)  # повторно в Google не стучимся

    def test_untranslated_answer_tries_next_model(self):
        same = answer("Kann mir jemand helfen? Ich finde den Eingang nicht", "de")
        server = FakeServer([same, answer("Кто-нибудь поможет? Не могу найти вход", "de")])
        result = client(server).translate("Kann jemand mir helfen? Ich finde den Eingang nicht", "ru")
        self.assertEqual(result[:2], ("Кто-нибудь поможет? Не могу найти вход", "de"))
        self.assertEqual(result[2], "gemma-4-26b-a4b-it")

    def test_wrong_language_rules(self):
        self.assertTrue(gemini.wrong_language("Kann mir jemand helfen?", "Kann jemand mir helfen?", "ru", "de"))
        self.assertFalse(gemini.wrong_language("кто-нибудь поможет?", "Kann jemand mir helfen?", "ru", "de"))
        self.assertFalse(gemini.wrong_language("ну что, идем?", "ну что, идем?", "ru", "ru"))
        self.assertFalse(gemini.wrong_language("xD", "xD", "ru", "en"))
        self.assertTrue(gemini.wrong_language("where is the healer", "where is the healer?", "de", "en"))

    def test_bad_key(self):
        server = FakeServer([(400, b'{"error": {"message": "API key not valid. Please pass a valid API key.", '
                                   b'"details": [{"reason": "API_KEY_INVALID"}]}}')])
        with self.assertRaises(gemini.GeminiError) as caught:
            client(server).translate("hola", "ru")
        self.assertEqual(caught.exception.kind, "key")

    def test_no_key(self):
        c = gemini.GeminiClient(lambda: "")
        with self.assertRaises(gemini.GeminiError):
            c.translate("hola", "ru")


class EngineGeminiTest(unittest.TestCase):
    def setUp(self):
        import translator as t
        self.t = t
        t.log_activity = lambda *a, **k: None
        config = dict(t.DEFAULT_CONFIG, gemini_key="AIzaTEST")
        self.events = queue.Queue()
        self.engine = t.Engine(config, self.events)
        self.calls = []
        self.engine.chain = lambda *a, **k: ("через Яндекс", "es", "yandex")
        self.engine.translator = core.Translator(translate_fn=self.engine.chain)

    def fake_gemini(self, outcome):
        def translate(text, target, source="auto", context=None, profanity=True, key=None):
            self.calls.append((text, target, source, context, profanity))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        self.engine.gemini.translate = translate

    def read(self, lines, n=2, now=None):
        now = time.time() if now is None else now
        for i in range(n):
            self.engine.process_frame(lines, now + i)
        entries = []
        while not self.engine.incoming.empty():
            entries.append(self.engine.incoming.get())
        return entries

    def test_incoming_with_history_and_place(self):
        self.fake_gemini(("бля, чувак, опять вайп", "es", "gemma-4-31b-it"))
        entries = self.read(["[1. Общий: Мертвые копи] [Bob]: wts ore",
                             "[Подземелье] [Ana]: vamos al boss?",
                             "[Подземелье] [Pablo]: joder tío, otra vez wipe"])
        pablo = entries[-1]
        self.engine._classify_and_translate(pablo)
        self.assertEqual(pablo.result.translated, "бля, чувак, опять вайп")
        self.assertEqual(self.t.provider_title(pablo.result), "Gemini gemma-4-31b-it")
        _text, target, source, ctx, _p = self.calls[-1]
        self.assertEqual((target, source, ctx.header), ("ru", "auto", "[Подземелье] Pablo"))
        self.assertEqual(ctx.history, ["[Подземелье] Ana: vamos al boss?"])
        self.assertIn("zone Мертвые копи", ctx.situation)
        self.assertIn("dungeon", ctx.situation)

    def test_falls_back_when_gemini_fails(self):
        self.fake_gemini(gemini.GeminiError("limit", "кончились бесплатные запросы Gemini"))
        entry = self.read(["[Группа] [Pablo]: hola amigos que tal"])[-1]
        self.engine._classify_and_translate(entry)
        self.assertEqual(entry.result.translated, "через Яндекс")

    def test_region_problem_reported_once(self):
        self.fake_gemini(gemini.GeminiError("region", "Gemini недоступен в твоей стране"))
        for text in ("hola amigos que tal", "vamos al boss ahora"):
            entry = self.read([f"[Группа] [Pablo]: {text}"])[-1]
            self.engine._classify_and_translate(entry)
        notices = [e for e in list(self.events.queue) if e[0] == "gemini_status"]
        self.assertEqual(len(notices), 1)

    def test_glossary_does_not_spend_requests(self):
        self.fake_gemini(("не должно вызываться", "en", "m"))
        entry = self.read(["[Группа] [Pablo]: gg"])[-1]
        self.engine._classify_and_translate(entry)
        self.assertEqual(self.calls, [])

    def test_reply_knows_target_message(self):
        self.fake_gemini(("joder, otra vez wipe", "ru", "gemini-3.1-flash-lite"))
        entry = self.read(["[Группа] [Pablo]: alguien tiene agua?"])[-1]
        self.engine.translate_reply_async("бля, опять вайпнулись", "es", entry.id, "группа")
        event = self.events.get(timeout=5)
        while event[0] != "reply":
            event = self.events.get(timeout=5)
        _kind, result, target = event
        self.assertEqual((result.translated, result.original, target),
                         ("joder, otra vez wipe", "бля, опять вайпнулись", "es"))
        ctx = self.calls[-1][3]
        self.assertEqual(ctx.reply_to, "[Группа] Pablo: alguien tiene agua?")
        self.assertEqual(ctx.channel, "группа")

    def test_disabled_without_key(self):
        self.engine.config["gemini_key"] = ""
        self.fake_gemini(("x", "es", "m"))
        entry = self.read(["[Группа] [Pablo]: hola amigos que tal"])[-1]
        self.engine._classify_and_translate(entry)
        self.assertEqual(self.calls, [])

    def test_zone_from_general_channel(self):
        now = time.time()
        self.engine._update_location(["[1. Общий: Западный Край] [Bob]: кто идет в копи"], now)
        self.assertIn("Западный Край", self.engine._situation())
        self.engine._update_location(["[2. Торговля: Город] [Bob]: wts ore"], now)
        self.assertIn("Западный Край", self.engine._situation())  # «Город» — не зона
        self.engine._update_location(["Вы покинули канал: [1. Общий: Западный Край]"], now)
        self.assertEqual(self.engine.location, None)
        self.engine._update_location(["Changed Channel: [1. General - Elwynn Forest]"], now)
        self.assertEqual(self.engine.location[0], "Elwynn Forest")

    def test_redact_keys(self):
        raw = b'{"deepl_key": "abc:fx", "gemini_key": "AIzaSecret", "other": "x", "gemini_key2": ""}'
        out = self.t.redact_keys(raw)
        self.assertNotIn(b"AIzaSecret", out)
        self.assertNotIn(b"abc:fx", out)
        self.assertIn(b'"other": "x"', out)


@unittest.skipUnless(os.environ.get("FT_GEMINI_KEY"), "живой Gemini — только с FT_GEMINI_KEY")
class GeminiOnlineTest(unittest.TestCase):
    def test_slang_with_context(self):
        c = gemini.GeminiClient(lambda: os.environ["FT_GEMINI_KEY"])
        ctx = gemini.ChatContext(header="[Подземелье] Pablo", history=["[Подземелье] Ana: pull?"],
                                 situation="in a dungeon group")
        translated, lang, model = c.translate("joder tío, otra vez wipe", "ru", "auto", ctx)
        print(model, "→", translated)
        self.assertEqual(lang, "es")
        self.assertTrue(any("а" <= ch <= "я" for ch in translated.lower()), translated)


if __name__ == "__main__":
    unittest.main()
