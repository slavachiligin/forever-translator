"""Перевод нейросетью Google (Gemini API) с контекстом игры.

Ключ бесплатный: каждый игрок берёт свой в Google AI Studio (лимиты считаются на аккаунт).
В отличие от обычных переводчиков нейросеть получает не одну фразу, а обстановку:
что это чат WoW, кто и в каком канале пишет, последние сообщения, на что ты отвечаешь
и где ты сейчас (зона/подземелье). Поэтому сленг, мат и сокращения переводятся по смыслу.

Если Gemini недоступен (нет ключа, лимит, Россия, сбой), вызывающий код переводит
обычными переводчиками — здесь только GeminiError с понятным текстом.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

import core
import wowslang

API = "https://generativelanguage.googleapis.com/v1beta"
KEY_URL = "https://aistudio.google.com/apikey"
# Если список моделей получить не удалось: быстрая и качественная → с большим дневным лимитом.
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemma-4-26b-a4b-it", "gemma-4-31b-it"]
MODELS_TTL = 6 * 3600
REQUEST_TIMEOUT = 4.0  # Flash-Lite отвечает за ~0,5 с, Gemma 4 (без «размышлений») — за ~1,3 с
TOTAL_BUDGET = 6.0  # сек на перевод со всеми запасными моделями — дольше ждать в чате нельзя
MODEL_SLOW_REST = 300  # модель не ответила вовремя — 5 минут её не трогаем
HARM_CATEGORIES = ["HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                   "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT"]

LANG_NAMES = {
    "ru": "Russian", "en": "English", "es": "Spanish", "de": "German", "fr": "French", "pt": "Portuguese",
    "it": "Italian", "pl": "Polish", "tr": "Turkish", "uk": "Ukrainian", "nl": "Dutch", "sv": "Swedish",
    "cs": "Czech", "ro": "Romanian", "el": "Greek", "zh-CN": "Chinese (Simplified)",
    "zh-TW": "Chinese (Traditional)", "ja": "Japanese", "ko": "Korean", "hu": "Hungarian", "fi": "Finnish",
    "da": "Danish", "no": "Norwegian", "bg": "Bulgarian", "sr": "Serbian", "hr": "Croatian", "be": "Belarusian",
}


@dataclass
class ChatContext:
    """Обстановка для перевода. Все строки — как в чате, на языке оригинала."""
    header: str = ""          # кто и где написал переводимое: «[Группа] Pablo»
    channel: str = ""         # куда уйдёт ответ: «группа», «ответ на шёпот»…
    reply_to: str = ""        # на что ты отвечаешь: «[Группа] Pablo: vamos al boss?»
    history: list[str] = field(default_factory=list)  # последние сообщения, от старых к новым
    situation: str = ""       # где ты: «zone: Оргриммар; in a dungeon group»
    my_name: str = ""         # твой ник (если программа его знает)
    keep_slang: bool = False  # пояснения выключены: сокращения и суммы (20g) оставить как написаны


class GeminiError(Exception):
    """kind: key — ключ не подошёл; region — Gemini недоступен в стране; limit — кончились бесплатные
    запросы; blocked — нейросеть отказалась (фильтр); network — нет связи; busy — модель перегружена;
    garbage — непонятный ответ."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Выбор модели
# ---------------------------------------------------------------------------

_SKIP_WORDS = ("embedding", "aqa", "image", "tts", "audio", "live", "vision", "robotics", "computer-use",
               "veo", "imagen", "lyria", "learnlm", "nano", "thinking", "-pro", "ultra", "research", "customtools")


def _version(name: str) -> float:
    match = re.search(r"(?:gemini|gemma)-(\d+(?:\.\d+)?)", name)
    return float(match.group(1)) if match else 0.0


def _size(name: str) -> int:
    match = re.search(r"-(\d+)b(?:-|$)", name)
    return int(match.group(1)) if match else 0


def _stable(name: str) -> bool:
    return "preview" not in name and "exp" not in name


def _moe(name: str) -> bool:
    """«26b-a4b» — из 26 млрд параметров работают 4: отвечает в разы быстрее «31b»."""
    return bool(re.search(r"-a\d+b", name))


def rank_models(names: list[str]) -> list[str]:
    """Модели для перевода чата по порядку: новейшая Flash-Lite (ответ ~0,5 с, сотни бесплатных запросов
    в день), две новейшие большие Gemma — сначала быстрая MoE (ответ ~1,3 с, тысячи запросов в день).
    Flash (не Lite) не берём: бесплатно ~20 запросов в день, а отвечает 8+ с. Замеры 28.11.2026: Gemma 4 31B часто «перегружена» (503),
    старые Flash-Lite (3.1) отвечали 5–48 с, 2.5 новым ключам уже недоступна."""
    names = [n for n in names if not any(word in n for word in _SKIP_WORDS)]

    def best(items: list[str]) -> list[str]:
        return sorted(items, key=lambda n: (_stable(n), _version(n), "latest" not in n, _size(n)), reverse=True)

    lite = best([n for n in names if n.startswith("gemini-") and "flash-lite" in n])
    gemma = sorted([n for n in names if n.startswith("gemma-") and n.endswith("-it") and _size(n) >= 12],
                   key=lambda n: (_stable(n), _version(n), _moe(n), _size(n)), reverse=True)
    # второе имя той же Flash-Lite: когда основная отвечает «перегружена» (503), запрос по «-latest» часто проходит
    alias = [n for n in names if n == "gemini-flash-lite-latest" and n not in lite[:1]]
    return lite[:1] + alias + gemma[:2]


# ---------------------------------------------------------------------------
# Запрос к нейросети
# ---------------------------------------------------------------------------

RULES = """You are the chat translator built into a World of Warcraft game client (server "WoW Forever").
You translate short in-game chat messages between players. Rules:
- It is a game chat: players type fast and casually, with typos, slang and WoW abbreviations (lf, lfm, lfg, tank, heal, dps, dd, wipe, pull, add, aggro, taunt (= провокация/таунт, never «насмешка»), rotation (= ротация способностей, never «вращение»), kite, cc, aoe, buff, ress, oom, cd, inc, rdy, brb, afk, gg, ty, np, wtb, wts, boe, bop, hc, gs, ilvl). Understand them as WoW players do.
- Keep player names, item, spell, boss, dungeon and zone names, numbers and [links] unchanged.
- Write natural, informal chat language, the way players really talk to each other, never robotic or formal. Keep the full meaning (do not drop parts), the tone, emotion, jokes and emoticons. No explanations, no quotes around it.
- Never add words or meaning that are not in the message (no guessed endings like "died" after a number).
- Spell every word correctly: do not invent words and do not misspell on purpose. Only common chat abbreviations of the target language are fine (in Russian e.g. плз, щас, го, хил, рес, бафф).
- {profanity}
- The text was read from the screen and may have small recognition errors: read it as the most likely intended words.
- Use the context only to understand the situation (who talks to whom, what is going on). Translate only the requested text.
- Return only the translated text itself: never prefix it with the sender's name or the channel.
- {keep}
{examples}Answer with JSON only: {{"lang": "<ISO 639-1 code of the language the message is written in, or \\"und\\" if it is not real text>", "translation": "<the message translated into {target}>"}}"""

# Примеры перевода по смыслу (слабая модель иначе переводит идиомы дословно: «fuck this boss up» → «шлюха»)
EXAMPLES_RU = """Examples of good translations into Russian (meaning, not word for word):
"we'll fuck this boss up" → "{boss}"
"gotta go, ty for the run" → "мне пора, спасибо за забег"
"lf1m heal then go" → "ищем ещё хила и идём"
"""

PROFANITY_ON = ("Translate swearing and insults with equally strong, natural swearing of the target language, "
                "the way real players say it. Do not censor or soften.")
PROFANITY_OFF = ("MILD MODE: the translation must contain no obscene or swear words at all, even if the original "
                 "has them — replace them with mild words (like damn, dang, heck; in Russian: блин, чёрт, капец, "
                 "фигня). Never use obscene words.")


def lang_title(code: str) -> str:
    return LANG_NAMES.get(code) or LANG_NAMES.get(code.split("-")[0]) or code


def build_prompt(text: str, target: str, source: str, context: ChatContext | None, profanity: bool) -> str:
    context = context or ChatContext()
    examples = ""
    if source == "auto" and target.split("-")[0] == "ru":
        examples = EXAMPLES_RU.format(boss="мы разъебём этого босса" if profanity else "мы разнесём этого босса")
    if source == "auto" and context.keep_slang:  # пояснения выключены — все сокращения на своих местах
        keep = ("Keep every WoW abbreviation, slang shorthand and money amount exactly as written in Latin letters "
                "(for example LFM, WTS, pst, HR, BRD, 20g). Do not translate, expand or explain them.")
    elif source == "auto":  # входящее: сокращения оставляем — программа сама поясняет их в скобках
        keep = (f"Keep WoW abbreviations exactly as written in Latin letters, do not expand or translate them "
                f"(the app explains them itself): {wowslang.KEEP_KINDS}.")
    else:  # твой ответ: латинские сокращения и имена — как есть, без пояснений
        keep = ("Keep every word written in Latin letters in my message (abbreviations like FS, HR, LFM, BRD, "
                "names, items) exactly as written. Do not add explanations.")
    parts = [RULES.format(profanity=PROFANITY_ON if profanity else PROFANITY_OFF, examples=examples,
                          target=lang_title(target), keep=keep), ""]
    if context.situation:
        parts.append(f"Where the player is now: {context.situation}")
    if context.history:
        parts.append("Recent chat, oldest first (context only, do not translate):")
        parts.extend(context.history)
    parts.append("")
    if source == "auto":  # входящее сообщение → твой язык
        who = f" from {context.header}" if context.header else ""
        parts.append(f"Translate this chat message{who} into {lang_title(target)}. "
                     f"If it is already in {lang_title(target)}, return it unchanged."
                     + ("" if profanity else " Mild words only, no swearing."))
        parts.append(f"Message:\n<<<{text}>>>")
    else:  # твой ответ → язык собеседника
        me = f' named "{context.my_name}"' if context.my_name else ""
        where = f" in the {context.channel} chat" if context.channel else ""
        parts.append(f"I am a {lang_title(source)}-speaking player{me}, writing{where}.")
        if context.reply_to:
            parts.append(f"I am replying to: {context.reply_to}")
        parts.append(f"Translate my message from {lang_title(source)} into {lang_title(target)} as I would type it "
                     "in the game chat. Gamer slang must be translated by meaning too (for example Russian "
                     "«вайпнулись» = we wiped, «пульни» = pull, «хил» = healer, «рес» = res, «агр» = aggro, "
                     "«кд» = cooldown, «инст» = dungeon). No Russian words may stay untranslated."
                     + ("" if profanity else " Mild words only, no swearing."))
        parts.append(f"My message:\n<<<{text}>>>")
    return "\n".join(parts)


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_answer(raw: str, source: str) -> tuple[str, str]:
    """Ответ модели → (перевод, код языка оригинала). Модели иногда оборачивают JSON в ```json …```."""
    body = _FENCE_RE.sub("", raw.strip()).strip()
    data = None
    for candidate in (body, (_OBJECT_RE.search(body) or [None])[0]):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            break
        except ValueError:
            continue
    fallback_lang = "" if source == "auto" else source
    if isinstance(data, dict) and not isinstance(data.get("translation"), str) and isinstance(data.get("text"), str):
        data["translation"] = data["text"]  # старый формат ответа
    if isinstance(data, dict) and isinstance(data.get("translation"), str):
        lang = str(data.get("lang") or "").strip()
        lang = "und" if lang.lower() in ("und", "unknown", "none", "") else core._short_lang(lang, fallback_lang)
        return _clean(data["translation"]), lang or fallback_lang
    if body.startswith("{"):
        raise GeminiError("garbage", f"Gemini ответил не по формату: {body[:80]}")
    return _clean(body), fallback_lang


_CYRILLIC_RE = re.compile(r"[А-Яа-яЁёІіЇїЄєЎў]")
CYRILLIC_TARGETS = {"ru", "uk", "be", "bg", "sr", "mk", "kk"}


def wrong_language(translated: str, original: str, target: str, lang: str) -> bool:
    """Модель вернула не перевод: например, «исправила» немецкую фразу вместо перевода на русский."""
    if lang in ("und", target.split("-")[0]):
        return False  # не текст или уже на нужном языке — это решает вызывающий код
    if target.split("-")[0] in CYRILLIC_TARGETS and not _CYRILLIC_RE.search(translated):
        return bool(re.search(r"[^\W\d_]{3,}", original))  # в оригинале есть слова, а в «переводе» нет русских букв
    return core.similar(core.normalize(translated), core.normalize(original), 0.85)


_ECHO_RE = re.compile(r"^\[[^\]]{1,40}\]\s*[^\s:]{1,30}:\s+")


def strip_echo(translated: str, original: str, context: ChatContext | None) -> str:
    """Модель иногда повторяет заголовок: «[Рейд] Hans: где хил?» → «где хил?»."""
    if context and context.header and translated.startswith(context.header):
        rest = translated[len(context.header):].lstrip(" :")
        if rest:
            return rest
    if not original.lstrip().startswith("[") and _ECHO_RE.match(translated):
        return _ECHO_RE.sub("", translated, count=1) or translated
    return translated


def _clean(text: str) -> str:
    text = text.strip()
    if text.startswith("<<<") and text.endswith(">>>"):
        text = text[3:-3].strip()
    pairs = {'"': '"', "'": "'", "«": "»", "“": "”"}
    if len(text) >= 2 and pairs.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


def answer_text(data: dict) -> str:
    """Текст из ответа generateContent; блокировка фильтром → GeminiError("blocked")."""
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "пустой ответ"
        raise GeminiError("blocked", f"Gemini не стал переводить ({reason})")
    first = candidates[0]
    parts = (first.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        reason = first.get("finishReason") or "пусто"
        if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
            raise GeminiError("blocked", f"Gemini не стал переводить ({reason})")
        raise GeminiError("garbage", f"Gemini вернул пустой ответ ({reason})")
    return text


# ---------------------------------------------------------------------------
# Клиент
# ---------------------------------------------------------------------------


class GeminiClient:
    def __init__(self, key_fn, post=None, get=None):
        self.key_fn = key_fn
        self._post = post or core.http_post
        self._get = get or core.http_get
        self._lock = threading.Lock()
        self._models: list[str] = []
        self._models_key = ""
        self._models_at = 0.0
        self.model_rest: dict[str, float] = {}   # модель → до какого времени не трогать
        self.rest_kind: dict[str, str] = {}      # модель → почему отдыхает: limit / busy / network
        self.simplify: dict[str, int] = {}       # модель → сколько необязательных настроек убрать из запроса
        self.dead: set[str] = set()              # модели, которых нет у этого ключа
        self.rest_until = 0.0                    # весь Gemini отдыхает (нет связи, страна, ключ)
        self.rest_reason: GeminiError | None = None
        self.last_model = ""
        self._cache: OrderedDict = OrderedDict()

    # --- модели ---------------------------------------------------------------

    def _list_models(self, key: str) -> list[str]:
        try:
            raw = self._get(f"{API}/models?pageSize=1000", REQUEST_TIMEOUT, headers={"x-goog-api-key": key})
        except core.HttpStatusError as exc:
            raise self._status_error(exc.status, exc.body) from None
        except OSError as exc:
            raise GeminiError("network", f"нет связи с Gemini: {exc}") from None
        data = json.loads(raw.decode("utf-8"))
        return [m["name"].split("/", 1)[-1] for m in data.get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])]

    def models(self, key: str) -> list[str]:
        with self._lock:
            fresh = self._models and self._models_key == key and time.time() - self._models_at < MODELS_TTL
            if fresh:
                return list(self._models)
        try:
            ranked = rank_models(self._list_models(key)) or list(FALLBACK_MODELS)
        except GeminiError as exc:
            if exc.kind in ("key", "region"):
                raise
            ranked = list(FALLBACK_MODELS)  # список не получили (сбой) — пробуем известные модели
        with self._lock:
            if self._models_key != key or not fresh:
                self.dead.clear()
                self.simplify.clear()
                self.model_rest.clear()
            self._models, self._models_key, self._models_at = ranked, key, time.time()
            return list(ranked)

    # --- ошибки ---------------------------------------------------------------

    @staticmethod
    def _status_error(status: int, body: bytes) -> GeminiError:
        text = body[:600].decode("utf-8", "replace")
        if "location is not supported" in text.lower() or "user location" in text.lower():
            return GeminiError("region", "Gemini недоступен в твоей стране (например, в России)")
        if status in (401, 403) or "API_KEY_INVALID" in text or "API key not valid" in text:
            return GeminiError("key", "ключ Gemini не подошёл — проверь его (значок у часов → Переводчик → Ключ Gemini)")
        if status == 429:
            return GeminiError("limit", "кончились бесплатные запросы Gemini")
        return GeminiError("garbage", f"Gemini ответил кодом {status}: {text[:120]}")

    def _rest_all(self, error: GeminiError, seconds: float) -> None:
        with self._lock:
            self.rest_until = time.time() + seconds
            self.rest_reason = error

    # --- запрос ---------------------------------------------------------------

    def _request_body(self, model: str, prompt: str) -> dict:
        level = self.simplify.get(model, 0)
        # temperature 0: один и тот же ответ без случайных «творческих» искажений слов («плом», «плоиз»)
        config: dict = {"temperature": 0, "maxOutputTokens": 600}
        is_gemini = model.startswith("gemini-")
        thinks = is_gemini or (model.startswith("gemma-") and _version(model) >= 4)
        if thinks and level < 1:  # «размышления» для перевода не нужны: без них ответ за секунду, а не за 30
            config["thinkingConfig"] = ({"thinkingLevel": "minimal"} if _version(model) >= 3
                                        else {"thinkingBudget": 0})
        if is_gemini and level < 2:
            config["responseMimeType"] = "application/json"
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": config}
        if level < 3:  # мат в игровом чате — норма, фильтр не должен срезать перевод
            body["safetySettings"] = [{"category": c, "threshold": "BLOCK_NONE"} for c in HARM_CATEGORIES]
        return body

    def _generate(self, key: str, model: str, prompt: str, timeout: float) -> str:
        for _attempt in range(4):
            body = json.dumps(self._request_body(model, prompt), ensure_ascii=False).encode("utf-8")
            try:
                status, raw = self._post(f"{API}/models/{model}:generateContent", body,
                                         {"Content-Type": "application/json; charset=utf-8",
                                          "x-goog-api-key": key}, timeout)
            except OSError as exc:
                with self._lock:
                    self.model_rest[model] = time.time() + MODEL_SLOW_REST
                    self.rest_kind[model] = "network"
                raise GeminiError("network", f"{model} не ответил: {exc}") from None
            if status == 200:
                return answer_text(json.loads(raw.decode("utf-8")))
            error = self._status_error(status, raw)
            text = raw[:600].decode("utf-8", "replace")
            if status == 400 and error.kind == "garbage" and self.simplify.get(model, 0) < 3:
                # модель не понимает какую-то настройку (у Gemma, например, нет JSON-режима) — проще
                with self._lock:
                    self.simplify[model] = self.simplify.get(model, 0) + 1
                continue
            if status == 404 or (status == 400 and error.kind == "garbage"):
                with self._lock:
                    self.dead.add(model)
                raise GeminiError("garbage", f"модель {model} недоступна: {text[:100]}")
            if error.kind == "limit":
                daily = "perday" in text.lower().replace(" ", "").replace("_", "") or "per day" in text.lower()
                with self._lock:
                    self.model_rest[model] = time.time() + (3 * 3600 if daily else 65)
                    self.rest_kind[model] = "limit"
            elif status >= 500:
                with self._lock:
                    self.model_rest[model] = time.time() + 30
                    self.rest_kind[model] = "busy"
                error = GeminiError("busy", f"{model} перегружена (код {status})")
            raise error
        raise GeminiError("garbage", f"модель {model} не принимает запрос")

    def translate(self, text: str, target: str, source: str = "auto", context: ChatContext | None = None,
                  profanity: bool = True, key: str | None = None) -> tuple[str, str, str]:
        """→ (перевод, язык оригинала, модель). Ошибка — GeminiError."""
        key = (key if key is not None else self.key_fn() or "").strip()
        if not key:
            raise GeminiError("key", "нет ключа Gemini")
        now = time.time()
        if now < self.rest_until and self.rest_reason is not None:
            raise self.rest_reason
        cache_key = (text, target, source, profanity, context.reply_to if context else "",
                     bool(context and context.keep_slang))
        with self._lock:
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                return self._cache[cache_key]
        try:
            models = self.models(key)
        except GeminiError as exc:
            self._rest_all(exc, 3600 if exc.kind == "region" else 600 if exc.kind == "key" else 30)
            raise
        prompt = build_prompt(text, target, source, context, profanity)
        deadline = time.time() + TOTAL_BUDGET
        errors: list[GeminiError] = []
        for model in models:
            if model in self.dead or self.model_rest.get(model, 0) > time.time():
                continue
            left = deadline - time.time()
            if left < 2:
                break
            try:
                answer = self._generate(key, model, prompt, min(REQUEST_TIMEOUT, left))
                translated, lang = parse_answer(answer, source)
                translated = strip_echo(translated, text, context)
                if not translated:
                    raise GeminiError("garbage", "пустой перевод")
                if source == "auto" and wrong_language(translated, text, target, lang):
                    raise GeminiError("garbage", f"{model} вернул не перевод: {translated[:60]}")
            except GeminiError as exc:
                errors.append(exc)
                if exc.kind in ("key", "region"):
                    self._rest_all(exc, 3600 if exc.kind == "region" else 600)
                    raise
                if exc.kind == "blocked":
                    raise  # другая модель Gemini откажет так же — пусть переведут обычные переводчики
                continue
            result = (translated, lang, model)
            with self._lock:
                self.last_model = model
                self._cache[cache_key] = result
                while len(self._cache) > 500:
                    self._cache.popitem(last=False)
            return result
        if errors:
            if len(errors) >= 2 and all(e.kind == "network" for e in errors):
                self._rest_all(errors[-1], 20)  # не ответила ни одна модель — похоже, нет связи
            limit = [e for e in errors if e.kind == "limit"]
            raise limit[0] if limit else errors[-1]
        if all(model in self.dead for model in models):
            error = GeminiError("garbage", "модели Gemini не принимают запросы — проверю позже")
            self._rest_all(error, 600)
            with self._lock:
                self._models_at = 0.0  # через 10 минут — заново список моделей
            raise error
        if any(self.rest_kind.get(model) == "limit" for model in models if model not in self.dead):
            raise GeminiError("limit", "бесплатные запросы Gemini на сейчас закончились")
        raise GeminiError("busy", "модели Gemini сейчас перегружены или не отвечают")

    def check(self, key: str) -> str:
        """Проверка ключа настоящим переводом. → какая модель ответила. Ошибка — GeminiError."""
        with self._lock:
            self.rest_until, self.rest_reason = 0.0, None
            self._models_at = 0.0  # список моделей — заново, под этот ключ
            self._cache.clear()  # проверяем настоящим запросом, а не старым ответом
        _text, _lang, model = self.translate("hola amigos, vamos al boss?", "ru", key=key)
        return model
