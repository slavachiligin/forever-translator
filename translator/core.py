"""Ядро переводчика: разбор строк чата, склейка распознанного текста, поиск новых
сообщений, определение языка, перевод через Google.

Без интерфейса, чтобы всё это можно было проверить тестами. Из WinAPI — только
запрос по HTTPS через встроенный в Windows WinINet (без OpenSSL: .exe меньше).
"""

from __future__ import annotations

import difflib
import html
import json
import re
import sys
import threading
import time
import urllib.parse
import uuid
from collections import deque
from dataclasses import dataclass

LANG_NAMES = {
    "ru": "Русский",
    "en": "English",
    "es": "Español",
    "de": "Deutsch",
    "fr": "Français",
    "pt": "Português",
    "it": "Italiano",
    "pl": "Polski",
    "tr": "Türkçe",
    "uk": "Українська",
    "nl": "Nederlands",
    "sv": "Svenska",
    "da": "Dansk",
    "no": "Norsk",
    "fi": "Suomi",
    "cs": "Čeština",
    "ro": "Română",
    "hu": "Magyar",
    "el": "Ελληνικά",
    "ko": "한국어",
    "zh-CN": "中文",
    "zh-TW": "中文 (繁體)",
}


def lang_name(code: str | None) -> str:
    if not code:
        return "?"
    return LANG_NAMES.get(code, code)


# ---------------------------------------------------------------------------
# Разбор строк чат-лога
# ---------------------------------------------------------------------------

# "11/28 20:12:34.567  " (иногда с годом: "11/28/2026 ...")
_TIMESTAMP_RE = re.compile(r"^\s*\d{1,2}/\d{1,2}(?:/\d{2,4})?\s+\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+")

# Служебные коды WoW: цвета, ссылки на игроков/предметы, иконки.
_ESCAPES = [
    (re.compile(r"\|c[0-9a-fA-F]{8}"), ""),
    (re.compile(r"\|cn[A-Za-z0-9_]+:"), ""),
    (re.compile(r"\|r"), ""),
    (re.compile(r"\|H[^|]*\|h"), ""),
    (re.compile(r"\|h"), ""),
    (re.compile(r"\|T[^|]*\|t"), ""),
    (re.compile(r"\|A[^|]*\|a"), ""),
    (re.compile(r"\|K[^|]*\|k"), "<BNet>"),
]

# Заголовок (канал + имя) и текст разделены первым ": ".
_LINE_RE = re.compile(r"^(?P<header>.+?): (?P<text>.+)$")
# Пронумерованные каналы: "[1. Общий]", "[2. Торговля - Город]".
_NUMBERED_RE = re.compile(r"^\[\d+\.")


def strip_codes(text: str) -> str:
    for pattern, repl in _ESCAPES:
        text = pattern.sub(repl, text)
    return text.replace("||", "|")


@dataclass
class ChatLine:
    header: str  # "[Группа] [Pablo-Sanguino]" или "Pablo говорит"
    text: str
    numbered_channel: bool  # общий/торговля и т.п.


_LEADING_TIME_RE = re.compile(r"^\[?\d{1,2}:\d{2}(?::\d{2})?\]?\s*")
_CHANNEL_NUMBER_RE = re.compile(r"^\[\d{1,2}\.")
_SAY_VERB_RE = re.compile(r"\b(говорит|кричит|says|yells)\b", re.IGNORECASE)
# Твои исходящие шёпоты: «Вы шепчете [Имя]» / «To [Name]». На шумном фоне распознавание
# пишет «Зы Шепчете», «[Вы шеп e otkat]» — поэтому ищем и искажённые варианты
# («шепчете» — только у исходящих, входящие — «шепчет»).
_OWN_OUTGOING_RE = re.compile(r"^\[?\s*(вы\s+шеп|to\s)|шепчете", re.IGNORECASE)

# Языки, на которых реально пишут игроки. Если Google «узнал» что-то экзотическое
# (ямайский, хауса…), значит, распознавание выдало мусор вместо русского текста.
PLAYER_LANGS = {
    "en", "es", "de", "fr", "pt", "it", "pl", "nl", "sv", "da", "no", "fi", "cs", "sk", "ro", "hu",
    "el", "tr", "uk", "ru", "be", "bg", "sr", "hr", "sl", "lt", "lv", "et", "ko", "ja", "zh-CN", "zh-TW",
    "ca", "gl", "pt-PT",
}


_TIME_VALUE_RE = re.compile(r"^\[?(\d{1,2}:\d{2}(?::\d{2})?)\]?\s*")


def split_timestamp(header: str) -> tuple[str | None, str]:
    """«17:18:44 [Группа] [Pablo]» → («17:18:44», «[Группа] [Pablo]»). Метки времени в чате
    включаются в настройках WoW; без них — (None, заголовок)."""
    match = _TIME_VALUE_RE.match(header.strip())
    if not match:
        return None, header.strip()
    return match.group(1), header.strip()[match.end():]


OWN_MESSAGE = "это твоё сообщение"


_OWN_WHISPER_VERBS = ("шепчете", "шепчет")


def is_own_whisper(header: str) -> bool:
    """Твой исходящий шёпот: «Вы шепчете [Имя]» / «To [Имя]». Глагол стоит ПЕРЕД [именем], а у входящего
    («[Имя] шепчет вам») — после. Распознавание коверкает слова («Bı шenчeтe», «Bbi wenuete»,
    «Вы шеnчетe»), поэтому глагол сравнивается нестрого, с поправкой на похожие латинские буквы."""
    h = _LEADING_TIME_RE.sub("", header.strip())
    bracket = h.rfind("[")
    if bracket <= 0:
        return False  # перед [именем] ничего нет — это входящее «[Имя] шепчет вам»
    prefix = h[:bracket].strip(" :[").lower()
    if prefix == "to":
        return True
    words = re.findall(r"[^\W\d_]+", prefix)
    if (1 <= len(words) <= 2 and h.rstrip(" :").endswith("]") and not h.startswith("[")
            and re.fullmatch(r"(?:в|b|8|bb|в)(?:ы|ı|i|l|ь|bi|bl)", words[0])):
        return True  # «Вы <глагол> [Имя]»: глагол прочитан неузнаваемо, но порядок слов — исходящий шёпот
    return any(_fuzzy_equal(word, verb, 2 if len(verb) >= 6 else 1) for word in words for verb in _OWN_WHISPER_VERBS)


# Служебные каналы игры и чат-аддонов: добыча, деньги, опыт, системные сообщения. Пишет их сама
# игра на языке клиента — переводить нечего, а названия предметов переводчики только портят.
_SYSTEM_CHANNELS = {"добыча", "loot", "система", "system", "деньги", "money", "опыт", "experience", "xp",
                    "репутация", "reputation", "навык", "skill", "достижение", "achievement", "валюта", "currency"}


def is_system_channel(header: str) -> bool:
    """«[Добыча]», «[Дoбычa]» (латинские буквы от распознавания), «[Loot]» — системный канал."""
    h = _LEADING_TIME_RE.sub("", header.strip())
    match = re.match(r"^\[([^\]]{2,20})\]", h)
    if not match:
        return False
    word = match.group(1).strip(" .:").lower()
    return word in _SYSTEM_CHANNELS or word.translate(_LOOKALIKES) in _SYSTEM_CHANNELS


def classify_header(header: str) -> str | None:
    """None — обычное сообщение игрока; иначе причина пропуска."""
    h = _LEADING_TIME_RE.sub("", header.strip())
    if is_system_channel(h):
        return "системное сообщение игры (добыча и т. п.)"
    if is_own_whisper(h) or (_OWN_OUTGOING_RE.search(h) and (h.lower().lstrip("[ ").startswith(("вы", "зы", "to "))
                                                             or "шепчете" in h.lower())):
        return OWN_MESSAGE
    if _SAY_VERB_RE.search(h) and "[" not in h and "]" not in h:
        return "речь NPC"  # у NPC имя без скобок, и говорят они на языке клиента
    if re.search(r"\d", _CHANNEL_NUMBER_RE.sub("", h)) or len(h.split()) > 6:
        return "не похоже на сообщение игрока"  # «[HealBot] 26.11.27 загружен. For options use»
    return None


def parse_line(raw: str) -> ChatLine | None:
    """Разбирает строку WoWChatLog.txt. Возвращает None для системных строк без автора."""
    line = raw.rstrip("\r\n").lstrip("﻿")
    line = _TIMESTAMP_RE.sub("", line, count=1)
    line = strip_codes(line).strip()
    # «[Саня]:Иду к цели: John» — макрос без пробела после двоеточия: текст начинается сразу за «]:»
    glued, first = re.search(r"\]:(?=\S)", line), line.find(": ")
    if glued and (first < 0 or glued.start() < first):
        line = line[:glued.end()] + " " + line[glued.end():]
    match = _LINE_RE.match(line)
    if not match:
        return None
    header = match.group("header").strip()
    text = match.group("text").strip()
    if not text or not header or len(header) > 80:
        return None
    return ChatLine(header=header, text=text, numbered_channel=bool(_NUMBERED_RE.match(header)))


# ---------------------------------------------------------------------------
# Сленг, который Google переводит плохо. Ключ — сообщение целиком в нижнем регистре.
# Значение: (язык или None, если сленг общий для всех, перевод).
# ---------------------------------------------------------------------------

GLOSSARY: dict[str, tuple[str | None, str]] = {
    # общее
    "gg": (None, "хорошая игра"),
    "ggwp": (None, "хорошая игра, хорошо сыграли"),
    "gg wp": (None, "хорошая игра, хорошо сыграли"),
    "xd": (None, "ха-ха"),
    "ok": (None, "ок"),
    "k": (None, "ок"),
    "kk": (None, "ок"),
    "lol": (None, "лол (смешно)"),
    "afk": (None, "отошёл от компьютера"),
    "brb": ("en", "сейчас вернусь"),
    # английский
    "ty": ("en", "спасибо"),
    "tyty": ("en", "спасибо-спасибо"),
    "ty all": ("en", "всем спасибо"),
    "ty guys": ("en", "спасибо, ребята"),
    "tyvm": ("en", "большое спасибо"),
    "thx": ("en", "спасибо"),
    "thx all": ("en", "всем спасибо"),
    "thnx": ("en", "спасибо"),
    "thanx": ("en", "спасибо"),
    "tnx": ("en", "спасибо"),
    "thanks": ("en", "спасибо"),
    "ty bb": ("en", "спасибо, пока"),
    "tnx bb": ("en", "спасибо, пока"),
    "thx bb": ("en", "спасибо, пока"),
    "ty for run": ("en", "спасибо за прохождение"),
    "loot pls": ("en", "залутайте, пожалуйста"),
    "cool": ("en", "круто"), "coo": ("en", "круто"), "coool": ("en", "круто"), "very cool": ("en", "очень круто"),
    "buff up": ("en", "баффаемся"), "buffs up": ("en", "баффаемся"), "buff pls": ("en", "бафните, пожалуйста"),
    "rebuff": ("en", "перебаффаемся"), "buff": ("en", "баффаемся"),
    "need roll": ("en", "ролл «Нужно»"), "need rolls": ("en", "роллы «Нужно»"), "greed roll": ("en", "ролл «Не откажусь»"),
    "roll need": ("en", "ролл «Нужно»"), "roll greed": ("en", "ролл «Не откажусь»"), "roll pls": ("en", "роллим, пожалуйста"),
    # «ready roll» → Яндекс «готовый рулет»: roll — бросок /roll за добычу
    "roll": ("en", "роллим (бросок /roll за добычу)"), "ready roll": ("en", "готово, роллим"),
    "rdy roll": ("en", "готово, роллим"), "roll now": ("en", "роллим сейчас"), "pls roll": ("en", "роллим, пожалуйста"),
    "roll plz": ("en", "роллим, пожалуйста"), "plz roll": ("en", "роллим, пожалуйста"), "go roll": ("en", "роллим"),
    "roll it": ("en", "роллим"), "all roll": ("en", "все роллят"), "everyone roll": ("en", "все роллят"),
    "roll guys": ("en", "роллим, ребята"), "ok roll": ("en", "хорошо, роллим"),
    "ready": ("en", "готов"), "ready?": ("en", "готовы?"), "rdy?": ("en", "готовы?"), "we in": ("en", "мы готовы"),
    "loot plz": ("en", "залутайте, пожалуйста"),
    "full": ("en", "группа собрана"),
    "np": ("en", "не за что"),
    "wp": ("en", "хорошо сыграно"),
    "gj": ("en", "хорошая работа"),
    "gl": ("en", "удачи"),
    "gl hf": ("en", "удачи, приятной игры"),
    "glhf": ("en", "удачи, приятной игры"),
    "inc": ("en", "идут! (мобы на подходе)"),
    "oom": ("en", "кончилась мана"),
    "r": ("en", "готов"),
    "rdy": ("en", "готов"),
    "sry": ("en", "извини"),
    "omw": ("en", "иду"),
    "w8": ("en", "подожди"),
    "nvm": ("en", "неважно, забей"),
    "idk": ("en", "не знаю"),
    "pls": ("en", "пожалуйста"),
    "plz": ("en", "пожалуйста"),
    "ofc": ("en", "конечно"),
    "cya": ("en", "увидимся"),
    "bb": ("en", "пока"),
    "lmao": ("en", "ржу"),
    "rez pls": ("en", "воскресите, пожалуйста"),
    "res pls": ("en", "воскресите, пожалуйста"),
    "mana pls": ("en", "подождите, восстановлю ману"),
    "lf tank": ("en", "ищем танка"),
    "lf heal": ("en", "ищем лекаря"),
    "lf healer": ("en", "ищем лекаря"),
    # испанский
    "grax": ("es", "спасибо"),
    "graciass": ("es", "спасибо"),
    "jaja": ("es", "ха-ха"),
    "jajaja": ("es", "ха-ха-ха"),
    "q": ("es", "что?"),
    "vamos": ("es", "погнали"),
    "dale": ("es", "давай, ок"),
    "listo": ("es", "готов"),
    "toy": ("es", "я тут / готов"),
    "sip": ("es", "ага"),
    # немецкий
    "moin": ("de", "привет"),
    "dnke": ("de", "спасибо"),
    "bin weg": ("de", "я ушёл"),
    "gleich da": ("de", "сейчас буду"),
    # французский
    "slt": ("fr", "привет"),
    "bjr": ("fr", "добрый день"),
    "dsl": ("fr", "извини"),
    "mrc": ("fr", "спасибо"),
    "jsp": ("fr", "не знаю"),
    "mdr": ("fr", "ржу"),
    # португальский
    "vlw": ("pt", "спасибо"),
    "valeu": ("pt", "спасибо"),
    "blz": ("pt", "ок, договорились"),
    "kkk": ("pt", "ха-ха-ха"),
    "kkkk": ("pt", "ха-ха-ха"),
}

# Сокращения внутри фразы: перед отправкой в Google раскрываются в полные слова.
# Только такие, что не совпадают с обычными словами других языков.
ABBREVIATIONS = {
    "thx": "thanks", "tyvm": "thank you very much", "pls": "please", "plz": "please",
    "sry": "sorry", "idk": "I don't know", "brb": "be right back", "omw": "on my way",
    "thnx": "thanks", "thanx": "thanks", "tnx": "thanks",
    "ppl": "people", "rn": "right now", "brt": "be right there", "otw": "on the way", "cuz": "because",
    "gtg": "got to go", "g2g": "got to go", "yw": "you're welcome", "bbl": "be back later",
    "lmk": "let me know", "wdym": "what do you mean",
    "tho": "though", "summ": "summon",
    # «ok bb guys» → Яндекс: «ребята из Би-би-си»; «go dunge» → нейросеть: «го в дцж»
    "bb": "bye", "cya": "see you", "gn": "good night", "gl": "good luck", "hf": "have fun", "dunge": "dungeon",
    "oom": "out of mana", "rdy": "ready", "nvm": "never mind", "atm": "at the moment",
    "wp": "well played", "irl": "in real life", "imo": "in my opinion",
    "dsl": "désolé", "slt": "salut", "bjr": "bonjour", "jsp": "je sais pas", "stp": "s'il te plaît",
    "grax": "gracias", "xq": "porque", "tmb": "también", "tmbn": "también",
    "vlw": "valeu", "blz": "beleza", "vc": "você", "mds": "meu deus",
}
# Игровые сокращения WoW: без раскрытия Яндекс и Google пишут «округ Колумбия» и «постоянный ток» (dc),
# «20 латов» (lvl), «бак» (lf1m tank), «компакт-диск» (cd), «исцеление от мертвых мин» (lfm heal),
# «Поздравляю с 60-летием» (gz on 60), «тяга за баффом» (pull after buff).
# Только те, что не совпадают с частыми словами других языков (cd у испанцев — «cuando»: только в
# игровом окружении; ding у немцев — «вещь»: только «ding»/«ding 60» целиком; im у немцев — «в»: не трогаем).
ABBREVIATIONS.update({
    "dc": "disconnected", "dced": "disconnected", "lvl": "level", "lvls": "levels", "ilvl": "item level",
    "lfm": "looking for more", "lfg": "looking for group", "lf": "looking for",
    "wts": "selling", "wtb": "buying", "wtt": "trading", "boe": "unbound (BoE)",
    "gz": "congratulations", "grats": "congratulations", "gratz": "congratulations", "dmg": "damage",
    "rez": "resurrect", "ress": "resurrect", "inc": "incoming", "bio": "bathroom break",
    "hc": "heroic", "bg": "battleground", "mats": "materials", "adds": "extra mobs",
})
_ABBREVIATION_RE = re.compile(r"\b(" + "|".join(map(re.escape, ABBREVIATIONS)) + r")\b", re.IGNORECASE)
_PULL_OBJECT = r"(?:the|that|this|those|these|it|them|him|her|mobs?|boss|pack|trash|room|adds|more)"
_MARKS = "skull|cross|moon|square|triangle|diamond|circle|star"
_GAME_RULES = [
    # аддон добычи Gargul в рейде: «Gargul: 5 seconds to roll!» → Яндекс «5 секунд на раскатывание»
    (re.compile(r"^(?:gargul|gargu|gargl|garg|grl|gl)\s*:\s*(?=.*\b(?:rl|seconds?)\b|.*\byou\s+have\s+\d|.*\brol)", re.IGNORECASE), "Gargul: "),
    (re.compile(r"\bstop\s+(?:your\s+)?rol+s?\b", re.IGNORECASE), "the roll has ended"),
    # «You have 15 seconds to roll on [Ремень]» → «бросок на [Ремень], осталось 15 секунд»
    (re.compile(r"\b(?:you\s+have\s+)?(\d+)\s*(?:seconds?|secs?|se\s*s)\s+to\s+rol+\s+on\s+(\[[^\]]*\]?)", re.IGNORECASE),
     r"roll for \2, \1 seconds left"),
    # то же, но распознавание съело буквы: «Grl: You have 15 ss t rl n [Ремень…]» — формат у Gargul всегда один
    (re.compile(r"^(Gargul: )you\s+have\s+(\d+)\s+\S{1,8}\s+\S{1,3}\s+\S{1,5}\s+\S{1,3}\s+(\[[^\]]*\]?)", re.IGNORECASE),
     r"\1roll for \3, \2 seconds left"),
    (re.compile(r"\b(\d+)\s*(?:seconds?|secs?|se\s*s)\s+to\s+rol+\b", re.IGNORECASE), r"\1 seconds left to roll"),
    # «next pack very hard» → Яндекс «в следующий раз упаковываются»: pack — группа мобов
    (re.compile(r"\b(next|this|that|the|big|first|last|second|third|1st|2nd|3rd)\s+pack\b(?!\s+of\b)", re.IGNORECASE),
     r"\1 pack of mobs"),
    # метки целей: «kill skull and cross» → «убить череп и крест» (без «метки» — непонятно)
    (re.compile(r"\b(kill|focus|nuke)\s+(?:the\s+)?(" + _MARKS + r")\b(?:\s*(?:and|&|then|,)\s*(?:the\s+)?(" + _MARKS
                + r")\b)?", re.IGNORECASE),
     lambda m: f"kill {m.group(2)} marked target" + (f" and {m.group(3)} marked target" if m.group(3) else "")
     + (" first" if m.group(1).lower() == "focus" else "")),
    # камень призыва: «stone guys» → Яндекс «каменные парни», «meeting stone» → «встреча со стоуном»
    (re.compile(r"\b(?:meeting|summon|summoning)\s+stone\b", re.IGNORECASE), "summoning stone"),
    (re.compile(r"\b(to|at)\s+(?:the\s+)?stone\b", re.IGNORECASE), r"\1 the summoning stone"),
    (re.compile(r"^stone(?:\s+(guys|ppl|people|all))?\b", re.IGNORECASE),
     lambda m: "summoning stone" + (f", {m.group(1)}" if m.group(1) else "")),
    # «buff stamina» → «повышающая выносливость»: это просьба о баффе
    (re.compile(r"^(?:pls\s+|plz\s+|please\s+)?buff\s+(?:stamina|stam|fort|fortitude)\b", re.IGNORECASE),
     "need stamina buff"),
    (re.compile(r"\b(?:gz|grats|gratz|congrats|congratulations)\s+(?:on\s+)?(?:lvl\s*|level\s*)?(\d+)\b",
                re.IGNORECASE), r"congratulations on reaching level \1"),
    # ошибки распознавания в коротких просьбах: «1oot pis» = «loot pls»
    (re.compile(r"\b1oot\b", re.IGNORECASE), "loot"),
    # «Inv please» → переводчики пишут «Приглашаю вас»: это просьба пригласить в группу
    (re.compile(r"\b(?:pls|plz|please)\s+inv(?:ite)?(?:\s+me)?\b", re.IGNORECASE), "please invite me"),
    (re.compile(r"\binv(?:ite)?(?:\s+me)?\s+(?:pls|plz|please)\b", re.IGNORECASE), "please invite me"),
    # полные названия подземелий → сокращения: их словарь игрового сленга знает и пояснит по-русски
    *[(re.compile(r"\b(?:the\s+)?" + name + r"\b", re.IGNORECASE), short) for name, short in (
        (r"upper\s+blackrock\s+spire", "UBRS"), (r"lower\s+blackrock\s+spire", "LBRS"),
        (r"blackrock\s+depths", "BRD"), (r"blackwing\s+lair", "BWL"), (r"molten\s+core", "MC"),
        (r"zul'?\s?gurub", "ZG"), (r"onyxia'?s\s+lair", "Ony"), (r"stratholme", "Strat"),
        (r"scholomance", "Scholo"), (r"naxxramas", "Naxx"), (r"ragefire\s+chasm", "RFC"),
        (r"shadowfang\s+keep", "SFK"), (r"blackfathom\s+deeps", "BFD"), (r"razorfen\s+kraul", "RFK"),
        (r"razorfen\s+downs", "RFD"), (r"zul'?\s?farrak", "ZF"), (r"maraudon", "Mara"))],
    (re.compile(r"\bpl[;:,.']s\b", re.IGNORECASE), "pls"),
    (re.compile(r"\b(loot|inv|summ|sum|rez|res|buff|heal|wait|help|ty|go)\s+pis\b", re.IGNORECASE), r"\1 pls"),
    # «loot pls» — подобрать добычу с трупов (Яндекс писал «награбьте»), «so can skin» — снять шкуру
    (re.compile(r"\bloot\s+(?:pls|plz|please)\b", re.IGNORECASE), "please pick up the loot"),
    (re.compile(r"\b(can|to|will|ill|i'll|pls|plz|let me|lemme)\s+skin\b(?!\s+(?:the|it|them|him|her))",
                re.IGNORECASE), r"\1 skin the corpses"),
    # «ty for run» — прохождение подземелья (Яндекс: «спасибо, что прогнали»), «never drops» — о добыче
    (re.compile(r"\bfor (?:the |this |that )?run\b", re.IGNORECASE), "for the dungeon run"),
    (re.compile(r"\b(one more|another|next|last|first|good|nice|great|fast|quick) run\b", re.IGNORECASE),
     r"\1 dungeon run"),
    (re.compile(r"\b(never|always|didn't|didnt|doesn't|doesnt|won't|wont|finally|it|that|this) (drops?|dropped)\b"
                r"(?! as loot)", re.IGNORECASE), r"\1 \2 as loot"),
    (re.compile(r"\blf(\d)m\b", re.IGNORECASE), r"looking for \1 more"),
    # «we wiped» — вся группа погибла (Яндекс писал «мы вытерли»)
    (re.compile(r"\b(we|they|you|u|i|guys)\s+wiped\b", re.IGNORECASE), r"\1 all died"),
    (re.compile(r"\bwiped\b", re.IGNORECASE), "all died"),
    (re.compile(r"\bwipe\b", re.IGNORECASE), "group death"),
    # чатовое «ye all g» = «yeah, all good» (Яндекс писал «вы все г»)
    (re.compile(r"^\s*ye\b|\bye(?=\s*[,!.])", re.IGNORECASE), "yeah"),
    (re.compile(r"\b(all|im|i'm|u|you|we|we're|its|it's|yeah|ya|yea|ye|r u|are you)\s+g\b(?!\s*\d)",
                re.IGNORECASE), r"\1 good"),
    (re.compile(r"\b(\d+)\s?g\b", re.IGNORECASE), r"\1 gold"),
    (re.compile(r"\bbuy[- ]?in\b", re.IGNORECASE), "entry fee"),  # взнос, а не «куплю»  # «20g» → «20 gold», а не «20 грамм»
    (re.compile(r"^\s*ding\s*!*\s*(\d+)?\s*!*\s*$", re.IGNORECASE),
     lambda m: f"I reached level {m.group(1)}!" if m.group(1) else "I reached a new level!"),
    (re.compile(r"\b(on|my|his|her|your|ur|no|in|off)\s+cd(s?)\b", re.IGNORECASE), r"\1 cooldown\2"),
    (re.compile(r"\bcd(s?)\s+(on|is|are|up|down|ready|for)\b", re.IGNORECASE), r"cooldown\1 \2"),
    # «cds are up» — кулдауны готовы (переводчики пишут «истекли»)
    (re.compile(r"\bcooldown(s?)\s+(?:(is|are)\s+)?up\b", re.IGNORECASE),
     lambda m: f"cooldown{m.group(1)} {m.group(2) + ' ' if m.group(2) else ''}ready"),
    # «pull» в WoW — начать бой; переводчики пишут «тянуть», «тяга»
    (re.compile(r"\b(who|he|she|you|u|tank|i|someone|somebody)\s+pulled\b", re.IGNORECASE), r"\1 started the fight"),
    (re.compile(r"\bpull\s+(the|that|this)\s+(boss|pack|trash|room|next)\b", re.IGNORECASE),
     r"start the fight with \1 \2"),
    (re.compile(r"(^|[.!?,]\s*|\b(?:don'?t|dont|do not|no|pls|plz|please|go|wait|will|can|i'?ll|lets|let's|then|now|"
                r"before|after|and|to|i|u|you|we|tank)\s+)pull\b(?!\s+" + _PULL_OBJECT + r"\b)", re.IGNORECASE),
     r"\1start the fight"),
]
# «heal» как существительное («lf heal», «need heal») — это лекарь, а не «исцеление»
_HEAL_NOUN_RE = re.compile(r"\b(looking for|\d more|more|need|no|our|ur|your|the|a)\s+heals?\b", re.IGNORECASE)


_TY_RE = re.compile(r"\bty\b", re.IGNORECASE)
_POLISH_RE = re.compile(r"[ąćęłńśźżĄĆĘŁŃŚŹŻ]")
_ENGLISH_HINT_RE = re.compile(r"\b(guys|all|mate|man|bro|so|much|again|im|i'm|u|you|ok|np|gg|lol|for|the|and|"
                              r"mage|tank|heal|healer|priest|lock|rogue|hunter|pally|shaman|druid|warr|team)\b",
                              re.IGNORECASE)


def _thank_you(text: str) -> str:
    """«ty» — «спасибо» в английском чате (у поляков и чехов «ty» — «ты», их не трогаем)."""
    if not _TY_RE.search(text) or _POLISH_RE.search(text) or not text.isascii():
        return text
    words = re.findall(r"[a-z']+", text.lower())
    edge = bool(words) and (words[0] == "ty" or words[-1] == "ty")  # «ty mage», «im g ty», но не «a ty co?»
    if _ENGLISH_HINT_RE.search(text) or (len(words) <= 3 and edge):
        return _TY_RE.sub("thank you", text)
    return text


_CHEST_RE = re.compile(r"\bchest(s)?\b(?!\s*(?:piece|armor|armour|key|of)\b)", re.IGNORECASE)
_CHEST_LOOT_RE = re.compile(r"\b(?:drops?|dropped|bis|roll|rolls|need|greed|ms|os|sr|hr|res|loot|tier|t\d|wtb|wts|pay|paying|"
                            r"costs?|gold|\d+\s*g|mage|priest|warlock|lock|rogue|druid|hunter|shaman|paladin|pala|warrior|"
                            r"cloth|leather|mail|plate|equip|wear|upgrade|ilvl|gs)\b", re.IGNORECASE)
_CHEST_BOX_RE = re.compile(r"\b(?:open|opened|opening|treasure|lockbox|lockpick|pick|box|room|behind|near|next to|in the)\b",
                           re.IGNORECASE)


def _chest_piece(text: str) -> str:
    """«chest» в разговоре о луте — нагрудник, а не сундук («mage chest drops» → «выпал нагрудник мага»)."""
    if not _CHEST_RE.search(text) or not _CHEST_LOOT_RE.search(text) or _CHEST_BOX_RE.search(text):
        return text
    return _CHEST_RE.sub(lambda m: "chest pieces" if m.group(1) else "chest piece", text)


_ROLL_RE = re.compile(r"\b(need|greed)\s+roll(s)?\b", re.IGNORECASE)


_AWAY_RE = re.compile(r"\b(?:brb|afk|bio|min|mins|sec|secs)\b", re.IGNORECASE)
_WC_RE = re.compile(r"\bwc\b", re.IGNORECASE)


def _toilet(text: str) -> str:
    """«2 min brb wc» — это туалет, а не Пещеры Стенаний (WC). Подземелье — когда отходить не собираются."""
    return _WC_RE.sub("toilet", text) if _AWAY_RE.search(text) else text


_NP_RE = re.compile(r"\bnp\b(?!\.)", re.IGNORECASE)


def _no_problem(text: str) -> str:
    """«np» — «no problem» в английском чате («np for me» → «для меня без проблем»). У поляков «np» —
    «например» (чаще «np.»), их не трогаем: только рядом с английскими словами или в коротком ответе."""
    if not _NP_RE.search(text) or _POLISH_RE.search(text) or not text.isascii():
        return text
    rest = _NP_RE.sub(" ", text)
    if _ENGLISH_HINT_RE.search(rest) or len(re.findall(r"[a-z']+", text.lower())) <= 2:
        return _NP_RE.sub("no problem", text)
    return text


def expand_abbreviations(text: str) -> str:
    text = _toilet(text)
    text = _thank_you(text)
    text = _no_problem(text)
    text = _chest_piece(text)
    for pattern, repl in _GAME_RULES:
        text = pattern.sub(repl, text)
    text = _ABBREVIATION_RE.sub(lambda m: ABBREVIATIONS[m.group(1).lower()], text)
    return _HEAL_NOUN_RE.sub(lambda m: f"{m.group(1)} healer", text)


# Что переводчики всё равно путают в русском переводе игрового чата — поправляем после перевода.
_RU_GAME_FIXES = [
    (re.compile(r"\b(?:бак|резервуар)(а|у|ом|е|и|ов|ам|ами|ах)?\b", re.IGNORECASE), r"танк\1"),
    (re.compile(r"(\d+)\s*(?:латов|лата|лат)\b"), r"\1 лвл"),  # «20 lvl» → «20 латов» (латвийская валюта)
    (re.compile(r"\bокруг(?:а|е|ом)? Колумбия\b", re.IGNORECASE), "дисконнект"),
    (re.compile(r"\b(ха)(?:\s*-\s*ха)+\b", re.IGNORECASE), r"\1ха"),  # «haha» → «ха - ха» → «хаха»
    (re.compile(r"\b(м|тв)оя нагрудная пластина\b", re.IGNORECASE), r"\1ой нагрудник"),
    (re.compile(r"\bпрокатит(?:ь|ься|есь)\b", re.IGNORECASE), "ролл"),  # «need roll» → «нужно прокатиться»
    (re.compile(r"/\s*бросо?к\w*", re.IGNORECASE), "/roll"),  # команда игры, а не «/ бросок»
    (re.compile(r"\bраскатывани\w*", re.IGNORECASE), "ролл"),
    (re.compile(r"\bвзбодрит(?:есь|ься)\b", re.IGNORECASE), "баффаемся"),  # «buff up»
    (re.compile(r"\bнагрудная пластина\b", re.IGNORECASE), "нагрудник"),
]
_AGE_RE = re.compile(r"(\d+)[\s-]*(?:-?лети(?:ем|я|е|ю))", re.IGNORECASE)
_YEARS_WORDS_RE = re.compile(r"\b(?:years?|birthday|b-?day|bday|años|cumple\w*|jahre?|geburtstag|ans|anniversaire|"
                             r"anni|compleanno|anos|aniversário|lat|urodzin\w*)\b", re.IGNORECASE)


def fix_game_russian(translated: str, original: str) -> str:
    """Русский перевод игровой фразы: «бак» → «танк», «20 латов» → «20 лвл», «с 60-летием» → «с 60 уровнем»."""
    for pattern, repl in _RU_GAME_FIXES:
        translated = pattern.sub(repl, translated)
    translated = re.sub(r"\s+([,.!?;]|:(?![DPdpOo()3]))", r"\1", translated)  # смайлы «:D» не трогаем  # «мне пора , ребята .» → «мне пора, ребята.»
    if not _YEARS_WORDS_RE.search(original):
        translated = _AGE_RE.sub(r"\1 уровнем", translated)
        # «I am a shaman, 60» → «…, 60 лет»: в игре это уровень, не возраст
        translated = re.sub(r"\b(\d{1,2})\s+(?:лет|года|год)\b", r"\1 лвл", translated)
    return translated


# Русский игровой сленг в твоих ответах: Google его не понимает, заменяем обычными словами.
RU_SLANG = {
    "не пулите": "не начинайте бой", "не пуль": "не начинай бой",
    "пулим": "начинаем бой", "пулю": "начинаю бой", "пульни": "начни бой", "пульну": "начну бой",
    "кд": "кулдаун", "вайп": "мы все погибли", "трай": "попытка", "лут": "добыча",
    "реснуть": "воскресить", "ресни": "воскреси", "рес": "воскрешение",
    "хилу": "healer", "хила": "healer", "хил": "healer", "хилер": "healer", "хилера": "healer",
    "хилеру": "healer", "танку": "tank", "танка": "tank",
    "дпс": "DPS", "аое": "AoE", "афк": "AFK",
}
_RU_SLANG_RE = re.compile(
    r"(?<!\w)(" + "|".join(map(re.escape, sorted(RU_SLANG, key=len, reverse=True))) + r")(?!\w)",
    re.IGNORECASE,
)


def expand_russian_slang(text: str) -> str:
    return _RU_SLANG_RE.sub(lambda m: RU_SLANG[m.group(1).lower()], text)


_NORMALIZE_RE = re.compile(r"[\s!?.,:;)(]+")


def normalize(text: str) -> str:
    return _NORMALIZE_RE.sub(" ", text.lower()).strip()


_STRAY_ACCENTS = str.maketrans("ÉÈÊËÁÀÂÄÍÌÎÏÓÒÔÖÚÙÛÜéèêëáàâäíìîïóòôöúùûü",
                                "EEEEAAAAIIIIOOOOUUUUeeeeaaaaiiiioooouuuu")


def glossary_lookup(text: str) -> tuple[str | None, str] | None:
    """«gg», «"need roll*"» (кавычки и звёздочка поправки не мешают). «RÉady» — распознавание
    приделало букве ударение (и Яндекс решил, что это французский): ищем и без ударений."""
    found = GLOSSARY.get(normalize(text)) or GLOSSARY.get(normalize(text.strip(" \"'*«»`")))
    if found is None and len(text) <= 24:
        plain = text.translate(_STRAY_ACCENTS)
        if plain != text:
            found = GLOSSARY.get(normalize(plain)) or GLOSSARY.get(normalize(plain.strip(" \"'*«»`")))
    return found or _MARK_ORDERS.get(normalize(text))


# «moon sap», «sheep star», «kill skull» — команда целиком: контроль или атака по метке рейда
_MARK_RU = {"skull": "«череп»", "cross": "«крест»", "x": "«крест»", "moon": "«луну»", "square": "«квадрат»",
            "triangle": "«треугольник»", "diamond": "«ромб»", "circle": "«круг»", "star": "«звезду»"}
_CC_RU = {"sap": "сап (оглушение разбойника) на", "sheep": "овцу (превращение) на", "poly": "овцу (превращение) на",
          "polymorph": "овцу (превращение) на", "trap": "ловушку на", "shackle": "сковывание нежити на",
          "banish": "изгнание на", "kill": "убить", "focus": "сначала бить"}
_MARK_ORDERS: dict[str, tuple[str | None, str]] = {}
for _mark, _mark_ru in _MARK_RU.items():
    for _cc, _cc_ru in _CC_RU.items():
        if _mark == "x" and _cc in ("kill", "focus"):
            continue  # «kill x» — может быть игрок по имени X
        for _key in (f"{_cc} {_mark}", f"{_mark} {_cc}"):
            _MARK_ORDERS[_key] = ("en", f"{_cc_ru} {_mark_ru}")


_LETTER_RE = re.compile(r"[^\W\d_]")
_CYRILLIC_RE = re.compile(r"[Ѐ-ӿ]")


def looks_like_language(text: str, my_language: str) -> bool:
    """True, если текст, похоже, уже на моём языке (сейчас умеет только кириллицу)."""
    if my_language not in ("ru", "uk", "be", "bg"):
        return False
    outside = text
    for _ in range(3):  # «[[60R] Три властелина огня]» — ссылки бывают вложенными
        outside = _LINK_RE.sub(" ", outside)
    if len(_LETTER_RE.findall(outside)) >= 2:
        text = outside  # «is [[60R] Три властелина огня] here?» — по-английски, ссылка просто русская
    letters = _LETTER_RE.findall(text)
    if not letters:
        return False
    return len(_CYRILLIC_RE.findall(text)) / len(letters) > 0.5


_LINK_RE = re.compile(r"\[[^\[\]]*\]")


def worth_translating(text: str) -> bool:
    """Отсекает «+», «1», «?», смайлы и прочее, где нечего переводить."""
    return len(_LETTER_RE.findall(text)) >= 2


# ---------------------------------------------------------------------------
# Перевод через Google
# ---------------------------------------------------------------------------

GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
USER_AGENT = "Mozilla/5.0"


def _wininet_get(url: str, timeout: float, headers: dict[str, str] | None = None) -> bytes:
    """GET по HTTPS средствами Windows (WinINet) — не нужен OpenSSL."""
    import ctypes
    from ctypes import wintypes

    wininet = ctypes.WinDLL("wininet", use_last_error=True)
    wininet.InternetOpenW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD]
    wininet.InternetOpenW.restype = ctypes.c_void_p
    wininet.InternetOpenUrlW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                         wintypes.DWORD, ctypes.c_void_p]
    wininet.InternetOpenUrlW.restype = ctypes.c_void_p
    wininet.InternetReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD)]
    wininet.InternetReadFile.restype = wintypes.BOOL
    wininet.InternetSetOptionW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    wininet.InternetCloseHandle.argtypes = [ctypes.c_void_p]

    session = wininet.InternetOpenW(USER_AGENT, 0, None, None, 0)  # 0 = настройки прокси из Windows
    if not session:
        raise OSError(f"WinINet: не открылась сессия (код {ctypes.get_last_error()})")
    try:
        ms = wintypes.DWORD(int(timeout * 1000))
        for option in (2, 5, 6):  # таймауты соединения, отправки, получения
            wininet.InternetSetOptionW(session, option, ctypes.byref(ms), ctypes.sizeof(ms))
        flags = 0x80000000 | 0x04000000 | 0x00000100  # без кеша, всегда свежий ответ
        header_text = "".join(f"{key}: {value}\r\n" for key, value in (headers or {}).items()) or None
        handle = wininet.InternetOpenUrlW(session, url, header_text, len(header_text or ""), flags, None)
        if not handle:
            raise OSError(f"нет связи с Google Translate (код WinINet {ctypes.get_last_error()})")
        try:
            wininet.HttpQueryInfoW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                               ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
            wininet.HttpQueryInfoW.restype = wintypes.BOOL
            status, size = wintypes.DWORD(), wintypes.DWORD(ctypes.sizeof(wintypes.DWORD))
            has_status = wininet.HttpQueryInfoW(handle, 19 | 0x20000000, ctypes.byref(status), ctypes.byref(size),
                                                None)  # HTTP_QUERY_STATUS_CODE | FLAG_NUMBER
            chunks = []
            buffer = ctypes.create_string_buffer(65536)
            read = wintypes.DWORD()
            while wininet.InternetReadFile(handle, buffer, len(buffer), ctypes.byref(read)) and read.value:
                chunks.append(buffer.raw[:read.value])
            body = b"".join(chunks)
            if has_status and status.value != 200:
                raise HttpStatusError(status.value, body)
            return body
        finally:
            wininet.InternetCloseHandle(handle)
    finally:
        wininet.InternetCloseHandle(session)


def http_get(url: str, timeout: float = 8.0, headers: dict[str, str] | None = None) -> bytes:
    if sys.platform == "win32":
        return _wininet_get(url, timeout, headers)
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _wininet_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """POST по HTTPS через WinINet. Возвращает (код ответа, тело)."""
    import ctypes
    from ctypes import wintypes

    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https"
    port = parts.port or (443 if secure else 80)
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    wininet = ctypes.WinDLL("wininet", use_last_error=True)
    wininet.InternetOpenW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD]
    wininet.InternetOpenW.restype = ctypes.c_void_p
    wininet.InternetConnectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.WORD, wintypes.LPCWSTR,
                                         wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    wininet.InternetConnectW.restype = ctypes.c_void_p
    wininet.HttpOpenRequestW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                         wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    wininet.HttpOpenRequestW.restype = ctypes.c_void_p
    wininet.HttpSendRequestW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p,
                                         wintypes.DWORD]
    wininet.HttpSendRequestW.restype = wintypes.BOOL
    wininet.HttpQueryInfoW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                       ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
    wininet.HttpQueryInfoW.restype = wintypes.BOOL
    wininet.InternetReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD)]
    wininet.InternetReadFile.restype = wintypes.BOOL
    wininet.InternetSetOptionW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    wininet.InternetCloseHandle.argtypes = [ctypes.c_void_p]

    handles = []
    try:
        session = wininet.InternetOpenW(USER_AGENT, 0, None, None, 0)
        if not session:
            raise OSError(f"WinINet: не открылась сессия (код {ctypes.get_last_error()})")
        handles.append(session)
        ms = wintypes.DWORD(int(timeout * 1000))
        for option in (2, 5, 6):
            wininet.InternetSetOptionW(session, option, ctypes.byref(ms), ctypes.sizeof(ms))
        connection = wininet.InternetConnectW(session, parts.hostname, port, None, None, 3, 0, None)
        if not connection:
            raise OSError(f"нет связи с сервером (код WinINet {ctypes.get_last_error()})")
        handles.append(connection)
        flags = 0x80000000 | 0x04000000 | (0x00800000 if secure else 0)  # без кеша, HTTPS
        request = wininet.HttpOpenRequestW(connection, "POST", path, None, None, None, flags, None)
        if not request:
            raise OSError(f"запрос не создан (код WinINet {ctypes.get_last_error()})")
        handles.append(request)
        header_text = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
        buffer = ctypes.create_string_buffer(body, len(body))
        if not wininet.HttpSendRequestW(request, header_text, len(header_text), buffer, len(body)):
            raise OSError(f"не удалось отправить (код WinINet {ctypes.get_last_error()})")
        status, size = wintypes.DWORD(), wintypes.DWORD(ctypes.sizeof(wintypes.DWORD))
        wininet.HttpQueryInfoW(request, 19 | 0x20000000, ctypes.byref(status), ctypes.byref(size), None)
        chunks, chunk, read = [], ctypes.create_string_buffer(65536), wintypes.DWORD()
        while wininet.InternetReadFile(request, chunk, len(chunk), ctypes.byref(read)) and read.value:
            chunks.append(chunk.raw[:read.value])
        return status.value, b"".join(chunks)
    finally:
        for handle in reversed(handles):
            wininet.InternetCloseHandle(handle)


def http_post(url: str, body: bytes, headers: dict[str, str], timeout: float = 30.0) -> tuple[int, bytes]:
    if sys.platform == "win32":
        return _wininet_post(url, body, headers, timeout)
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, data=body, method="POST", headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class HttpStatusError(OSError):
    def __init__(self, status: int, body: bytes):
        super().__init__(f"сервер ответил кодом {status}")
        self.status = status
        self.body = body


class TranslateError(Exception):
    """Ни один адрес Google не дал нормальный перевод. detail — что именно ответил каждый."""

    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind  # "limit" | "garbage" | "network"


def _parse_gtx(data, source: str) -> tuple[str, str]:
    segments = data[0] or []
    translated = "".join(seg[0] for seg in segments if seg and seg[0])
    detected = data[2] if len(data) > 2 and isinstance(data[2], str) else source
    return translated, detected


def _parse_dict(data, source: str) -> tuple[str, str]:
    first = data[0]
    if isinstance(first, list):  # [["перевод", "de"]]
        return first[0], (first[1] if len(first) > 1 and isinstance(first[1], str) else source)
    return str(first), source


# Несколько адресов Google: если основной ответил ерундой (страница «необычный трафик»,
# подмена антивирусом/прокси) или ограничил запросы — пробуем следующий.
GOOGLE_ENDPOINTS = [
    ("https://translate.googleapis.com/translate_a/single", {"client": "gtx", "dt": "t"}, _parse_gtx),
    ("https://translate.google.com/translate_a/single", {"client": "gtx", "dt": "t"}, _parse_gtx),
    ("https://clients5.google.com/translate_a/t", {"client": "dict-chrome-ex"}, _parse_dict),
]
_endpoint_lock = threading.Lock()
_preferred_endpoint = 0
_last_request = 0.0
MIN_REQUEST_GAP = 0.15  # сек между запросами: не слать пачку разом (например, при смене вкладки)


def _pace() -> None:
    global _last_request
    with _endpoint_lock:
        wait = _last_request + MIN_REQUEST_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()


def google_translate(text: str, target: str, source: str = "auto", timeout: float = 8.0) -> tuple[str, str]:
    """Возвращает (перевод, определённый язык исходного текста)."""
    global _preferred_endpoint
    order = list(range(len(GOOGLE_ENDPOINTS)))
    order = order[_preferred_endpoint:] + order[:_preferred_endpoint]  # начинаем с того, что работал
    problems, kinds = [], set()
    for index in order:
        url, extra, parse = GOOGLE_ENDPOINTS[index]
        host = urllib.parse.urlsplit(url).hostname
        params = urllib.parse.urlencode({**extra, "sl": source, "tl": target, "q": text})
        raw = b""
        try:
            _pace()
            raw = http_get(f"{url}?{params}", timeout)
            result = parse(json.loads(raw.decode("utf-8")), source)
            _preferred_endpoint = index
            return result
        except HttpStatusError as exc:
            kinds.add("limit" if exc.status in (429, 503) else "garbage")
            problems.append(f"{host}: код {exc.status} «{exc.body[:80].decode('utf-8', 'replace')}»")
        except (ValueError, IndexError, TypeError):
            kinds.add("garbage")
            problems.append(f"{host}: не перевод, а «{raw[:80].decode('utf-8', 'replace')}»")
        except OSError as exc:
            kinds.add("network")
            problems.append(f"{host}: {exc}")
    kind = "limit" if "limit" in kinds else "garbage" if "garbage" in kinds else "network"
    raise TranslateError(kind, "; ".join(problems))


# ---------------------------------------------------------------------------
# Другие бесплатные переводчики и цепочка с автозаменой
# ---------------------------------------------------------------------------


def _short_lang(code: str | None, fallback: str) -> str:
    """«de-DE» → «de», «DE» → «de»; китайский оставляем с регионом, как у Google."""
    if not code:
        return fallback
    code = code.strip()
    if code.lower().startswith("zh"):
        return "zh-TW" if code.lower() in ("zh-tw", "zh-hant") else "zh-CN"
    return code.split("-")[0].lower()


def yandex_translate(text: str, target: str, source: str = "auto", timeout: float = 8.0) -> tuple[str, str]:
    """Яндекс — тот же бесплатный адрес, что у Яндекс.Браузера (без ключа)."""
    params = {"translateMode": "context", "context_title": "", "id": f"{uuid.uuid4().hex}-0-0",
              "srv": "yabrowser", "lang": target if source == "auto" else f"{source}-{target}",
              "format": "html", "text": html.escape(text)}
    raw = http_get("https://browser.translate.yandex.net/api/v1/tr.json/translate?" + urllib.parse.urlencode(params),
                   timeout)
    data = json.loads(raw.decode("utf-8"))
    if data.get("code") != 200:
        raise HttpStatusError(int(data.get("code") or 0), raw)
    translated = html.unescape("".join(data["text"]))
    return translated, _short_lang(str(data.get("lang", "")).split("-")[0], source)


def mymemory_translate(text: str, target: str, source: str = "auto", timeout: float = 8.0) -> tuple[str, str]:
    """MyMemory — бесплатно, около 5000 символов в день с одного адреса."""
    pair = f"{'autodetect' if source == 'auto' else source}|{target}"
    raw = http_get("https://api.mymemory.translated.net/get?" + urllib.parse.urlencode({"q": text, "langpair": pair}),
                   timeout)
    data = json.loads(raw.decode("utf-8"))
    status = int(data.get("responseStatus") or 0)
    if data.get("quotaFinished") or status == 429:
        raise HttpStatusError(429, raw)
    if status != 200:
        raise HttpStatusError(status, raw)
    response = data["responseData"]
    return html.unescape(response["translatedText"]), _short_lang(response.get("detectedLanguage"), source)


DEEPL_TARGETS = {"en": "EN-US", "pt": "PT-PT", "zh-CN": "ZH", "zh-TW": "ZH"}


def deepl_translate(text: str, target: str, source: str = "auto", timeout: float = 8.0,
                    key: str = "") -> tuple[str, str]:
    """DeepL API (Free — ключ заканчивается на «:fx», 500 000 символов в месяц бесплатно)."""
    if not key:
        raise HttpStatusError(403, b"no DeepL key")
    host = "api-free.deepl.com" if key.strip().endswith(":fx") else "api.deepl.com"
    form = {"text": text, "target_lang": DEEPL_TARGETS.get(target, target.upper())}
    if source != "auto":
        form["source_lang"] = source.upper()
    status, raw = http_post(f"https://{host}/v2/translate", urllib.parse.urlencode(form).encode("utf-8"),
                            {"Authorization": f"DeepL-Auth-Key {key.strip()}",
                             "Content-Type": "application/x-www-form-urlencoded"}, timeout)
    if status != 200:
        raise HttpStatusError(status, raw)
    item = json.loads(raw.decode("utf-8"))["translations"][0]
    return item["text"], _short_lang(item.get("detected_source_language"), source)


PROVIDERS = {  # имя → (название для людей, функция)
    "yandex": ("Яндекс", yandex_translate),
    "google": ("Google", google_translate),
    "mymemory": ("MyMemory", mymemory_translate),
    "deepl": ("DeepL", deepl_translate),
}
DEFAULT_PROVIDER_ORDER = ["yandex", "google", "mymemory", "deepl"]


# Для каких языков в умном выборе первым идёт другой переводчик: у Яндекса слабый испанский
# («ок, пошли на босса» → «ok, fuimos al jefe de», «me cago en todo» → «я облажался во всем»).
LANGUAGE_PREFERENCE = {"es": "google"}

_ES_MARKS_RE = re.compile(r"[¿¡ñÑ]")
_ES_WORDS = {
    "que", "qué", "por", "para", "con", "los", "las", "una", "está", "estoy", "estás", "tienes", "tengo",
    "vamos", "hola", "gracias", "pero", "muy", "también", "nada", "bien", "ahora", "aquí", "jefe", "porque",
    "cuando", "donde", "dónde", "cómo", "soy", "eres", "somos", "hay", "esto", "eso", "esta", "este", "ya",
    "necesito", "ayuda", "favor", "chicos", "tío", "amigo", "joder", "vale", "bueno", "listo", "espera",
    "mierda", "habitación", "rodear", "matarlos", "vosotros", "nosotros", "usted", "puedo", "puedes",
    "amigos", "amigas", "amiga", "holla", "ola", "holaa", "porfa", "jaja", "jajaja", "jeje", "pues", "oye",
    "mira", "venga", "claro", "perdón", "perdon", "lo", "siento", "adiós", "adios", "chao", "buenas",
    "noches", "días", "dias", "tardes", "qué", "tal", "vale", "guapo", "hermano", "compa", "wey", "güey",
}
_WORD_RE = re.compile(r"[a-záéíóúñü]+")


def looks_spanish(text: str) -> bool:
    """Грубо: испанский ли текст (чтобы до перевода выбрать переводчик получше)."""
    if _ES_MARKS_RE.search(text):
        return True
    words = _WORD_RE.findall(text.lower())
    hits = sum(1 for w in words if w in _ES_WORDS)
    return hits >= 2 or (hits == 1 and len(words) <= 3)


class ProviderChain:
    """Переводит первым доступным переводчиком по порядку. Сломавшийся (лимит, ерунда вместо
    ответа, нет связи) «отдыхает»: 60 с, при повторных сбоях — дольше (до 10 мин).
    В умном выборе для некоторых языков первым идёт свой переводчик (LANGUAGE_PREFERENCE)."""

    def __init__(self, order_fn=lambda: DEFAULT_PROVIDER_ORDER, deepl_key_fn=lambda: "",
                 providers: dict | None = None, preference: dict[str, str] | None = None):
        self.order_fn = order_fn
        self.preference = LANGUAGE_PREFERENCE if preference is None else preference
        self.deepl_key_fn = deepl_key_fn
        self.providers = providers or PROVIDERS
        self.rest_until: dict[str, float] = {}
        self.failures: dict[str, int] = {}
        self.last_used: str | None = None
        self._lock = threading.Lock()

    def available(self) -> list[str]:
        names = [n for n in self.order_fn() if n in self.providers]
        return [n for n in names if n != "deepl" or self.deepl_key_fn()]

    def _rest(self, name: str, kind: str) -> None:
        with self._lock:
            self.failures[name] = self.failures.get(name, 0) + 1
            base = 20 if kind == "network" else 60
            self.rest_until[name] = time.time() + min(600, base * 2 ** (self.failures[name] - 1))

    def translate_with(self, name: str, text: str, target: str, source: str) -> tuple[str, str]:
        """Один переводчик. Игровые сокращения раскрываются до перевода («dc» → «disconnected»),
        а русский перевод подчищается после («бак» → «танк»)."""
        _title, fn = self.providers[name]
        query = expand_abbreviations(text)
        _pace()
        if name == "deepl":
            translated, lang = fn(query, target, source, key=self.deepl_key_fn())
        else:
            translated, lang = fn(query, target, source)
        if target == "ru":
            translated = fix_game_russian(translated, text)
        return translated, lang

    def _preferred(self, text: str, target: str, source: str) -> str | None:
        """Чей перевод лучше для этой пары языков: язык ответа или (для входящих) язык сообщения."""
        for lang in (target, source):
            if lang in self.preference:
                return self.preference[lang]
        if source == "auto" and "es" in self.preference and looks_spanish(text):
            return self.preference["es"]
        return None

    def __call__(self, text: str, target: str, source: str = "auto") -> tuple[str, str]:
        names = self.available()
        if len(names) > 1:  # умный выбор (в строгом — один переводчик, порядок не трогаем)
            preferred = self._preferred(text, target.split("-")[0], source)
            if preferred in names:
                names = [preferred] + [n for n in names if n != preferred]
        now = time.time()
        ready = [n for n in names if self.rest_until.get(n, 0) <= now]
        if not ready and names:  # все отдыхают — всё равно пробуем того, кто освободится раньше
            ready = [min(names, key=lambda n: self.rest_until.get(n, 0))]
        problems, kinds = [], set()
        for name in ready:
            title = self.providers[name][0]
            try:
                result = self.translate_with(name, text, target, source)
                if not result[0].strip():
                    raise ValueError("пустой перевод")
                with self._lock:
                    self.failures[name] = 0
                    self.rest_until.pop(name, None)
                    self.last_used = name
                return result[0], result[1], name
            except (HttpStatusError, TranslateError) as exc:
                status = getattr(exc, "status", 0)
                kind = getattr(exc, "kind", None) or ("limit" if status in (429, 503) else "garbage")
                kinds.add(kind)
                problems.append(f"{title}: {exc}")
                self._rest(name, kind)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                kinds.add("garbage")
                problems.append(f"{title}: непонятный ответ ({exc})")
                self._rest(name, "garbage")
            except OSError as exc:
                kinds.add("network")
                problems.append(f"{title}: {exc}")
                self._rest(name, "network")
        kind = "network" if kinds == {"network"} else "limit" if "limit" in kinds else "garbage"
        raise TranslateError(kind, "; ".join(problems) or "нет доступных переводчиков")


_WININET_ERRORS = {
    12002: "переводчик не ответил вовремя",
    12007: "не найден адрес переводчика (нет интернета или DNS)",
    12029: "не удалось подключиться к переводчику",
    12030: "соединение с переводчиком оборвалось",
    12031: "соединение с переводчиком сброшено",
}


def friendly_error(exc: Exception | None) -> str:
    """Понятный текст ошибки перевода вместо «OSError: … код WinINet 12002»."""
    text = str(exc) if exc else "неизвестная ошибка"
    if isinstance(exc, TranslateError):
        if exc.kind == "limit":
            return "переводчики временно ограничили запросы с твоего адреса — перевод вернётся сам через пару минут"
        if exc.kind == "garbage":
            return ("переводчики вернули не перевод, а страницу (проверка «необычный трафик» или подмена "
                    "антивирусом/прокси) — попробую ещё раз позже")
    match = re.search(r"WinINet (\d+)", text)
    if match and int(match.group(1)) in _WININET_ERRORS:
        return f"{_WININET_ERRORS[int(match.group(1))]} — проверь интернет (код {match.group(1)})"
    if isinstance(exc, ValueError):
        return "переводчик ответил что-то непонятное (возможно, временный лимит) — попробую позже"
    return text


@dataclass
class Translation:
    original: str
    translated: str
    source_lang: str | None
    from_glossary: bool = False
    error: str | None = None   # понятный текст для окна
    detail: str | None = None  # что именно ответили переводчики — для журнала и отчётов
    provider: str | None = None  # кто перевёл: yandex, google, mymemory, deepl


class Translator:
    """Перевод с кешем; тот же текст второй раз в Google не отправляется."""

    def __init__(self, translate_fn=None, cache_size: int = 2000, attempts: int = 2,
                 retry_delays: tuple[float, ...] = (1.0,)):
        self._translate_fn = translate_fn or ProviderChain()
        self.attempts = attempts
        self.retry_delays = retry_delays
        self._cache: dict[tuple[str, str], Translation] = {}
        self._cache_order: deque = deque()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def translate(self, text: str, target: str, source: str = "auto", use_glossary: bool = True) -> Translation:
        if use_glossary and target == "ru":
            hit = glossary_lookup(text)
            if hit:
                lang, meaning = hit
                return Translation(text, meaning, lang, from_glossary=True)

        query = expand_abbreviations(text)
        key = (query, f"{source}>{target}")
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        last_error = None
        for attempt in range(self.attempts):  # сеть иногда «задумывается» — переспрашиваем
            try:
                answer = self._translate_fn(query, target, source)
                translated, detected = answer[0], answer[1]
                provider = answer[2] if len(answer) > 2 else None
                break
            except Exception as exc:  # сеть, лимиты Google, кривой ответ
                last_error = exc
                if attempt + 1 < self.attempts:
                    time.sleep(self.retry_delays[min(attempt, len(self.retry_delays) - 1)])
        else:
            return Translation(text, "", None, error=friendly_error(last_error), detail=str(last_error))
        result = Translation(text, translated, detected, provider=provider)
        with self._lock:
            self._cache[key] = result
            self._cache_order.append(key)
            while len(self._cache_order) > self._cache_size:
                self._cache.pop(self._cache_order.popleft(), None)
        return result


# ---------------------------------------------------------------------------
# На каком языке говорит группа
# ---------------------------------------------------------------------------


class LanguageTracker:
    """Помнит, на каких языках и кто писал за последние 15 минут.

    Для ответа по умолчанию берётся язык последнего сообщения; остальные недавние
    языки доступны списком (в поле ответа переключаются клавишей Tab).
    """

    def __init__(self, my_language: str = "ru", window_sec: float = 900, default: str = "en"):
        self.my_language = my_language
        self.window_sec = window_sec
        self.default = default
        self._events: deque = deque()  # (время, язык, кто написал)

    def add(self, lang: str | None, now: float | None = None, who: str | None = None) -> None:
        if not lang or lang == self.my_language or lang == "auto":
            return
        self._events.append((now if now is not None else time.time(), lang, who))

    def _prune(self, now: float | None) -> None:
        now = now if now is not None else time.time()
        while self._events and now - self._events[0][0] > self.window_sec:
            self._events.popleft()

    def current(self, now: float | None = None) -> str:
        """Язык последнего иностранного сообщения."""
        self._prune(now)
        return self._events[-1][1] if self._events else self.default

    def recent(self, now: float | None = None, limit: int = 4) -> list[tuple[str, str | None]]:
        """Разные языки, от самого свежего: [(язык, кто последним на нём писал), …]."""
        self._prune(now)
        result: list[tuple[str, str | None]] = []
        for _, lang, who in reversed(self._events):
            if all(lang != seen for seen, _ in result):
                result.append((lang, who))
                if len(result) >= limit:
                    break
        return result


# ---------------------------------------------------------------------------
# Склейка результатов двух распознаваний (русского и латинского)
# ---------------------------------------------------------------------------
# Русское распознавание хорошо читает кириллицу, но латиницу превращает в похожие
# русские буквы («mana» → «тапа»). Латинское (португальское) читает латиницу
# с ударениями, но кириллицу превращает в мусор («Группа» → «rpynna»).
# Поэтому строки и слова обоих вариантов сопоставляются по положению на картинке,
# а потом для каждой части выбирается правдоподобный вариант.


@dataclass
class OcrWord:
    text: str
    x: float
    y: float
    w: float
    h: float


@dataclass
class OcrLine:
    text: str
    left: float
    right: float
    top: float
    bottom: float
    color: tuple[int, int, int] | None = None  # цвет букв: у перенесённой строки он тот же
    # цвет ника (в WoW — цвет класса), «» — ник того же цвета, что и канал, None — не понять
    name_color: str | None = None
    name_box: tuple[float, float] | None = None  # где на снимке имя автора: (слева, справа)


# Буквы, которые латинское распознавание не может принять за похожую латинскую.
STRONG_CYRILLIC = set("бдёжзйлфцчшщъэюяБДЁЖЗЙЛФЦЧШЩЪЭЮЯ")
# Подписи каналов и глаголы чата русского клиента: в них почти нет «сильных» букв.
KNOWN_RU_WORDS = {
    "группа", "группы", "лидер", "подземелье", "подземелья", "рейд", "рейда", "рейду",
    "объявление", "гильдия", "офицер", "шепчет", "говорит", "кричит", "общий", "торговля",
    "поиск", "спутников", "оборона", "город", "мир", "новичков", "вы", "шепчете",
}
_LETTER_RUN_RE = re.compile(r"[^\W\d_]+")
_GARBLED_RE = re.compile(r"[^\W\d_]\d|\d[^\W\d_]|[a-zà-ÿ][A-ZÀ-Þ]|'\d")


def _letters(text: str) -> str:
    return "".join(_LETTER_RUN_RE.findall(text))


def _is_cyrillic_word(text: str) -> bool:
    letters = _letters(text)
    return letters.lower() in KNOWN_RU_WORDS or any(ch in STRONG_CYRILLIC for ch in letters)


def _has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text))


def _looks_garbled(text: str) -> bool:
    """Латиница, которая на самом деле — неправильно прочитанная кириллица («BceM», «np'1BeT»)."""
    return bool(_GARBLED_RE.search(text))


def _vertical_overlap(a: list[OcrWord], b: list[OcrWord]) -> float:
    a0, a1 = min(w.y for w in a), max(w.y + w.h for w in a)
    b0, b1 = min(w.y for w in b), max(w.y + w.h for w in b)
    overlap = min(a1, b1) - max(a0, b0)
    return overlap / max(1.0, min(a1 - a0, b1 - b0))


def _pair_lines(cyr_lines: list[list[OcrWord]], lat_lines: list[list[OcrWord]]):
    """Собирает строки экрана: куски одной строки чата от обоих распознаваний (а распознавание
    ещё и само дробит строку на куски по пробелам) — в одну строку по высоте.
    Возвращает [(русские слова, латинские слова), …] сверху вниз."""
    items = [(words, 0) for words in cyr_lines] + [(words, 1) for words in lat_lines]
    items.sort(key=lambda item: min(w.y for w in item[0]) + max(w.y + w.h for w in item[0]))
    rows: list[list] = []  # [верх, низ, русские слова, латинские слова]
    for words, engine in items:
        top, bottom = min(w.y for w in words), max(w.y + w.h for w in words)
        for row in rows:
            overlap = min(bottom, row[1]) - max(top, row[0])
            if overlap / max(1.0, min(bottom - top, row[1] - row[0])) >= 0.5:
                row[0], row[1] = min(row[0], top), max(row[1], bottom)
                row[2 + engine].extend(words)
                break
        else:
            rows.append([top, bottom, list(words) if engine == 0 else [], list(words) if engine == 1 else []])
    rows.sort(key=lambda row: row[0])
    return [(row[2], row[3]) for row in rows]


def _slots(cyr: list[OcrWord], lat: list[OcrWord]) -> list[tuple[str, str]]:
    """Группирует слова обоих вариантов, перекрывающиеся по горизонтали: (рус, лат)."""
    items = sorted([(w, 0) for w in cyr] + [(w, 1) for w in lat], key=lambda item: item[0].x)
    slots: list[list] = []  # [правый край, [рус слова], [лат слова]]
    for word, engine in items:
        if slots and word.x < slots[-1][0] - 1:
            slot = slots[-1]
            slot[0] = max(slot[0], word.x + word.w)
        else:
            slot = [word.x + word.w, [], []]
            slots.append(slot)
        slot[1 + engine].append(word.text)
    return [(" ".join(slot[1]), " ".join(slot[2])) for slot in slots]


def merge_line(cyr: list[OcrWord], lat: list[OcrWord]) -> str:
    slots = _slots(cyr, lat)
    # Заголовок «[Канал] [Имя]:» — до первого слова, оканчивающегося двоеточием.
    header_end = 0
    for index, (c, l) in enumerate(slots):
        if (c or l).rstrip().endswith(":") or l.rstrip().endswith(":"):
            header_end = index + 1
            break
    parts = []
    for c, l in slots[:header_end]:
        if not c or not l:
            parts.append(c or l)
        elif _letters(c).lower() in KNOWN_RU_WORDS:
            parts.append(c)
        elif "[" in l or "]" in l:
            parts.append(l if not _looks_garbled(l) else c)  # имя игрока: обычно латиница
        else:
            parts.append(c if _is_cyrillic_word(c) else l)
    body = slots[header_end:]
    votes = sum(1 for c, l in body if c and l and (_is_cyrillic_word(c) or (_has_cyrillic(c) and _looks_garbled(l))))
    votes += sum(1 for c, l in body if c and not l and _has_cyrillic(c))
    use_cyrillic = bool(body) and votes / len(body) >= 0.4
    for c, l in body:
        if use_cyrillic:
            parts.append(c or l)
        elif l:
            parts.append(l)
        else:  # латинская модель слово пропустила — русская прочла его «двойниками»: «гоот» = «room»
            parts.append(_latin_twins(c) if c else c)
    return " ".join(p for p in parts if p)


# Как русская модель читает латинские буквы в английском тексте: «room» → «гоот», «mana» → «тапа».
_TWIN_TO_LATIN = str.maketrans("аеикмнопрстухгшАВЕКМНОРСТХ", "aeukmhonpcmyxrwABEKMHOPCTX")
_TWIN_ONLY_RE = re.compile(r"^[\W\d_]*[аеикмнопрстухгшАВЕКМНОРСТХ]+[\W\d_]*$")


def _latin_twins(word: str) -> str:
    return word.translate(_TWIN_TO_LATIN) if _TWIN_ONLY_RE.match(word) else word


def merge_ocr(cyr_lines: list[list[OcrWord]], lat_lines: list[list[OcrWord]]) -> list[OcrLine]:
    result = []
    for cyr, lat in _pair_lines(cyr_lines, lat_lines):
        words = cyr + lat
        text = merge_line(cyr, lat)
        if text:
            result.append(OcrLine(text, min(w.x for w in words), max(w.x + w.w for w in words),
                                  min(w.y for w in words), max(w.y + w.h for w in words),
                                  name_box=name_box(lat) or name_box(cyr)))
    return result


# ---------------------------------------------------------------------------
# Строки экрана → сообщения чата → только новые сообщения
# ---------------------------------------------------------------------------

_MESSAGE_START_RE = re.compile(r"^[\W_]{0,3}\[")
# Если рамка чуть обрезала начало строки и «[» не видно: «…Mira Holt]: текст», «…vel] шепчет: текст».
_HEADER_INSIDE_RE = re.compile(r"^.{0,45}?\](?:\s+[^\s:\[\]]{3,12})?:\s")


_LOST_BRACKET_RE = re.compile(r"^[^\[\]:]{1,25}\]")
# Распознавание может потерять обе скобки: «Лидер группы Brann Oakley : Guys…».
# Тогда начало сообщения узнаём по названию канала или по глаголу чата.
CHANNEL_LABELS = sorted([
    "лидер подземелья", "лидер группы", "лидер рейда", "объявление рейду", "подземелье", "группа",
    "рейд", "гильдия", "офицер", "party leader", "instance leader", "raid leader", "raid warning",
    "party", "instance", "raid", "guild", "officer",
], key=len, reverse=True)
_CHAT_VERB_RE = re.compile(r"^.{1,45}?\s(?:шепчет|говорит|кричит|whispers|says|yells)\s?:\s", re.IGNORECASE)
_NUMBERED_START_RE = re.compile(r"^[\W_]{0,3}\d{1,2}\.\s*[^\W\d_]")
_HEADER_COLON_RE = re.compile(r"^.{1,70}?\s?:\s")
_JUNK_PREFIX = "[(|)'\"` {}<>«»*_~.,;:"  # мусор распознавания перед «[Канал]»: «[{Лидep…»


# Латинские буквы и цифры, которыми распознавание подменяет похожие русские: «[pyппa]»,
# «wenчet» (шепчет). Только для сравнения с известными словами — текст не меняем.
_LOOKALIKES = str.maketrans("abcekmnoprtuxyhw36", "абсекмпоргтихуншзб")
# Как подпись канала выглядит в чате (CHANNEL_LABELS — в нижнем регистре).
_LABEL_DISPLAY = {label: label[:1].upper() + label[1:] for label in CHANNEL_LABELS}
_LABEL_DISPLAY.update({label: label.title() for label in CHANNEL_LABELS if label.isascii()})


def _distance(seen: str, known: str) -> int:
    if not known.isascii():
        seen = seen.replace("bı", "ы").replace("bi", "ы").translate(_LOOKALIKES)  # «rpynnbı» = «группы»
    return _edit_distance(seen, known)


# Русские буквы, у которых есть латинский «двойник»: русская модель иногда пишет ими латинские имена
# («Мortimer» с русской М) — тогда одно и то же имя выглядело бы по-разному.
_CYR_TO_LAT = str.maketrans("АВЕЁКМНОРСТХаеёорсухіј", "ABEEKMHOPCTXaeeopcyxij")  # «СANСЁL» = «CANCEL»
_NAME_GROUP_RE = re.compile(r"\[([^\]]+)\]")


_LAT_TO_CYR = str.maketrans("AaBCcEeHKkMOoPpTXxy", "АаВСсЕеНКкМОоРрТХху")
_MIXED_WORD_RE = re.compile(r"[^\W\d_]+")
_LATIN_LETTER_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿß]")
_CYR_LETTER_RE = re.compile(r"[А-Яа-яЁё]")
_CYR_TWINS = set("АВЕЁКМНОРСТХаеёорсухіј")
_SMALLCAPS_TO_LAT = str.maketrans("мтнвк", "MTHBK")
_OCR_LOOSE_TO_LAT = str.maketrans("ибптгь", "ubnmrb")
_LAT_TWINS = set("AaBCcEeHKkMOoPpTXxy")


def fix_mixed_scripts(text: str) -> str:
    """Слово из смеси алфавитов («вaйпнулись» с латинской a, «hеilige» с русской е) — к одному
    алфавиту, если «чужие» буквы в нём только двойники. Иначе такие слова не узнают ни словари,
    ни переводчики. «β» среди латиницы — это «ß» (немецкое).»"""

    def fix(match: re.Match) -> str:
        word = match.group(0)
        lat, cyr = len(_LATIN_LETTER_RE.findall(word)), len(_CYR_LETTER_RE.findall(word))
        if "β" in word and lat:
            word = word.replace("β", "ß")
        if not lat or not cyr:
            return word
        if lat >= cyr and all(ch.isupper() for ch in word if _LATIN_LETTER_RE.match(ch)):
            # слово капсом («TOTEмS»): строчные м, т, н, в, к русской модели — это капители M, T, H, B, K
            caps = word.translate(_SMALLCAPS_TO_LAT).translate(_CYR_TO_LAT)
            if not _CYR_LETTER_RE.search(caps):
                return caps.upper()
        if lat >= cyr and all(ch in _CYR_TWINS for ch in word if _CYR_LETTER_RE.match(ch)):
            return word.translate(_CYR_TO_LAT)
        if lat >= cyr and not word[:1].isupper():
            # «риll баck», «тоve»: распознавание читает u как и, b как б, m как т — латиница перевешивает
            loose = word.translate(_OCR_LOOSE_TO_LAT).translate(_CYR_TO_LAT)
            if not _CYR_LETTER_RE.search(loose):
                return loose
        if cyr > lat and all(ch in _LAT_TWINS for ch in word if _LATIN_LETTER_RE.match(ch)):
            return word.translate(_LAT_TO_CYR)
        return word

    text = _MIXED_WORD_RE.sub(fix, text)
    return re.sub(r"ß\s([a-zäöü])(?=\W|$)", r"ß\1", text)  # «Scheiß e» → «Scheiße»


def _latinize_names(text: str) -> str:
    head, sep, body = text.partition(": ")
    if not sep:
        return text

    def fix(match: re.Match) -> str:
        group = match.group(1)
        if group.lower() in CHANNEL_LABELS or not re.search(r"[A-Za-z]", group):
            return match.group(0)
        return f"[{group.translate(_CYR_TO_LAT)}]"

    return _NAME_GROUP_RE.sub(fix, head) + sep + body


def _fuzzy_equal(seen: str, known: str, allowed: int | None = None) -> bool:
    """Слово из распознавания — это known с парой ошибок? («говорт» → «говорит»)."""
    if seen == known:
        return True
    if allowed is None:
        allowed = 0 if len(known) < 4 else 1 if len(known) < 8 else 2
    if not allowed or abs(len(seen) - len(known)) > allowed:
        return False
    return _distance(seen, known) <= allowed


_SECOND_GROUP_RE = re.compile(r"^[\])\s]*\[")


def _match_label(text: str) -> tuple[str, int] | None:
    """Подпись канала в начале строки (без «[»): (подпись, сколько символов она заняла).
    Распознавание часто путает пару букв («Лидер групбј», «[pyппa]») — сравниваем нестрого."""
    stripped = text.lstrip(_JUNK_PREFIX).lower()
    for label in CHANNEL_LABELS:
        if stripped.startswith(label) and (len(stripped) == len(label) or not stripped[len(label)].isalpha()):
            return label, len(label)
    candidates = []  # (что прочиталось, «за ним сразу [Имя]» — тогда это точно канал)
    bracket = stripped.find("]")
    if 0 < bracket <= 25:
        candidates.append((stripped[:bracket], bool(_SECOND_GROUP_RE.match(stripped[bracket:]))))
    words = re.match(r"[^\W\d_]+(?: [^\W\d_]+)?", stripped)
    if words:
        first = words.group(0).split(" ")
        candidates += [(" ".join(first[:n]), False) for n in (1, 2) if n <= len(first)]
    best = None
    for seen, strong in candidates:
        if not seen or not seen[:1].isalpha():
            continue
        for label in CHANNEL_LABELS:
            if strong:  # «[X] [Имя]: …» — X может быть только каналом: ищем ближайший
                allowed = max(2, len(label) // 3) if len(label) >= 5 else 1
            else:
                allowed = 0 if len(label) < 4 else 1 if len(label) < 8 else 2
            if not allowed or abs(len(seen) - len(label)) > allowed:
                continue
            distance = _distance(seen, label)
            if distance <= allowed and (best is None or distance < best[0]):
                best = (distance, label, len(seen))
    if best is None:
        # «[Pe] [Mira]: …» — распознавание потеряло конец подписи («Рейд» → «Pe»). Если обрубок
        # однозначно начинает одну подпись канала, это она.
        for seen, strong in candidates:
            if not strong or len(seen) < 2 or not seen[:1].isalpha():
                continue
            mapped = seen.replace("bı", "ы").replace("ı", "ы").translate(_LOOKALIKES)
            starts = [label for label in CHANNEL_LABELS
                      if label.startswith(seen if label.isascii() else mapped)]
            if len(starts) == 1:
                return starts[0], len(seen)
            # обрезано с обеих сторон: «[ep pea]», «[Pea]» — буквы идут по порядку только в «Лидер рейда»
            if len(seen) >= 3:
                inside = [label for label in CHANNEL_LABELS
                          if _is_subsequence(seen if label.isascii() else mapped, label)]
                if len(inside) == 1:
                    return inside[0], len(seen)
            # искажено сильнее обычного: «[Pena]» → «Рейд» (две ошибки) — если ближайшая подпись одна
            close = sorted((_distance(seen, label), label) for label in CHANNEL_LABELS
                           if abs(len(seen) - len(label)) <= 2)
            if close and close[0][0] <= 2 and (len(close) == 1 or close[1][0] > close[0][0]):
                return close[0][1], len(seen)
    return (best[1], best[2]) if best else None


def _is_subsequence(part: str, whole: str) -> bool:
    letters = iter(whole)
    return all(ch in letters for ch in part)


def _label_prefix(text: str) -> str | None:
    match = _match_label(text)
    return match[0] if match else None


_VERBS = ["шепчет", "говорит", "кричит", "whispers", "says", "yells"]
_VERB_HEADER_RE = re.compile(r"^(\[[^\]]{1,40}\])\s+([^\s:\[\]]{3,12})((?:\s+[^\s:\[\]]{1,4})?\s?:\s)")


def _looks_like_yell(word: str) -> bool:
    """Сильно искажённое «кричит» на месте глагола: «крт», «RpuT», «кpит». Тонкие «и» и «ч» мелкий шрифт
    теряет, а «к» распознаётся как K/k/R. Обычная проверка (одна ошибка) такое не ловит; здесь —
    только последнее слово заголовка: «к…т», 3–7 букв и ближе к «кричит», чем к «говорит» и «шепчет»."""
    if not 3 <= len(word) <= 7:
        return False
    seen = (("к" + word[1:]) if word[:1] in "KkRК" else word).lower()
    seen = seen.replace("bı", "ы").replace("bi", "ы").translate(_LOOKALIKES)
    if not (seen.startswith("к") and seen.endswith("т")):
        return False
    yell = _edit_distance(seen, "кричит")
    return yell <= 3 and yell < _edit_distance(seen, "говорит") and yell < _edit_distance(seen, "шепчет")


def _repair_verb(text: str) -> str:
    """«[Arvel] wenчet: …» → «[Arvel] шепчет: …» — по глаголу программа узнаёт шёпот (ответ /r)."""
    match = _VERB_HEADER_RE.match(text)
    if not match:
        return text
    seen = match.group(2).lower()
    for verb in _VERBS:
        if seen != verb and _fuzzy_equal(seen, verb):
            return f"{match.group(1)} {verb}{match.group(3)}{text[match.end():]}"
    if seen not in _VERBS and _looks_like_yell(match.group(2)):
        return f"{match.group(1)} кричит{match.group(3)}{text[match.end():]}"
    return text


# Сообщение аддона: «LFG Forever: Players left your party…», «DBM: …» — название латиницей и двоеточие.
_ADDON_START_RE = re.compile(r"^[A-Za-z][A-Za-z0-9!'’ ._-]{1,24}:\s+\S")


# Крик (/крик, красный шрифт): «[Имя] кричит: …» — в клиентах на разных языках
_YELL_VERBS = ("кричит", "yells", "schreit", "crie", "grita", "urla", "krzyczy")


_WHISPER_VERBS = ("шепчет", "whispers")


def is_whisper_header(header: str) -> bool:
    """Входящий шёпот «[Имя] шепчет вам» — и с ошибками распознавания («wenyet Bam», «wепчет»):
    по нему цвет шёпота в окне переводов и ответ через /r."""
    _time, head = split_timestamp(header)
    if is_own_whisper(head):
        return False
    bracket = head.rfind("]")
    rest = (head[bracket + 1:] if bracket >= 0 else head).lower()
    return any(_fuzzy_equal(word, verb) for word in re.findall(r"[^\W\d_]+", rest) for verb in _WHISPER_VERBS)


def is_yell_header(header: str) -> bool:
    """Заголовок крика, в том числе с ошибками распознавания («крИчит», «кpичит» с латинской p)."""
    _time, head = split_timestamp(header)
    rest = _NAME_GROUP_RE.sub(" ", head)  # имя в [скобках] не смотрим — только глагол
    words = re.findall(r"[^\W\d_]+", rest)
    if words and _looks_like_yell(words[-1]):
        return True
    return any(_fuzzy_equal(word.lower(), verb) for word in words for verb in _YELL_VERBS)


def is_addon_header(header: str) -> bool:
    """Заголовок без [Имени игрока] и без «говорит/шепчет» — аддон или система, им не отвечают."""
    return "[" not in header and "]" not in header and not _SAY_VERB_RE.search(header) \
        and not _OWN_OUTGOING_RE.search(header)


def _starts_message(text: str) -> bool:
    if _MESSAGE_START_RE.match(text) or _HEADER_INSIDE_RE.match(text) or _CHAT_VERB_RE.match(text):
        return True
    if _ADDON_START_RE.match(text) and len(text.split(":", 1)[0].split()) <= 4:
        return True
    has_colon = bool(_HEADER_COLON_RE.match(text))
    return has_colon and bool(_label_prefix(text) or _NUMBERED_START_RE.match(text))


def _repair_header(text: str) -> str:
    """Возвращает потерянные скобки и убирает пробел перед двоеточием заголовка:
    «Лидер группы Brann Oakley : Guys» → «[Лидер группы] Brann Oakley: Guys»."""
    text = re.sub(r"^(.{1,70}?)\s+:\s", r"\1: ", text, count=1)
    match = _match_label(text)
    if match:  # подпись канала — как её пишет игра, даже если распознавание исказило буквы
        label, length = match
        stripped = text.lstrip(_JUNK_PREFIX)
        rest = stripped[length:].lstrip("]) ")
        return _latinize_names(f"[{_LABEL_DISPLAY[label]}] {rest}")
    text = _repair_verb(text)
    if _LOST_BRACKET_RE.match(text) or (_NUMBERED_START_RE.match(text) and not text.startswith("[")):
        text = "[" + text.lstrip(_JUNK_PREFIX)
    return _latinize_names(text)


def _same_color(a: OcrLine | None, b: OcrLine) -> bool:
    if a is None or a.color is None or b.color is None:
        return True
    return sum((x - y) ** 2 for x, y in zip(a.color, b.color)) ** 0.5 < 70


class NameColors:
    """Какого цвета ник каждого игрока в чате (цвет класса). Класс у игрока один, поэтому снимки
    голосуют: случайная ошибка на пёстром фоне не меняет цвет. Пишет поток распознавания, читает окно
    переводов — поэтому голоса не меняются на месте, а заменяются целиком."""

    def __init__(self, limit: int = 600):
        self.limit = limit
        self._votes: dict[str, dict[str, int]] = {}

    def add(self, name_key: str, color: str) -> None:
        if not name_key:
            return
        votes = dict(self._votes.get(name_key, {}))
        votes[color] = votes.get(color, 0) + 1
        self._votes[name_key] = votes
        while len(self._votes) > self.limit:
            self._votes.pop(next(iter(self._votes)))

    def get(self, name_key: str) -> str | None:
        """«#rrggbb» или None — красить ник цветом канала."""
        votes = self._votes.get(name_key)
        return (max(votes, key=votes.get) or None) if votes else None


def name_span(text: str) -> tuple[int, int] | None:
    """Где в строке чата стоит [имя автора] — номера символов внутри скобок."""
    ends = [end for end in (text.find(": "), text.find("]:") + 1) if end > 0]
    if not ends:
        return None  # не заголовок: в скобках может быть и предмет
    groups = list(_NAME_GROUP_RE.finditer(text[:min(ends)]))
    if not groups:
        return None
    last = groups[-1]
    if last.group(1).strip().lower() in CHANNEL_LABELS or _NUMBERED_LABEL_RE.match(last.group(1)):
        return None  # скобки имени потерялись — в последних скобках канал
    return last.start(1), last.end(1)


def name_box(words: list[OcrWord]) -> tuple[float, float] | None:
    """Где на снимке стоит [имя автора]: (слева, справа) — по положению прочитанных слов строки."""
    text, places = "", []  # places — (слева, справа) для каждого символа text
    for word in words:
        if not word.text:
            continue
        if text:
            text += " "
            places.append((word.x, word.x))
        step = word.w / len(word.text)
        places += [(word.x + step * i, word.x + step * (i + 1)) for i in range(len(word.text))]
        text += word.text
    span = name_span(text)
    return (places[span[0]][0], places[span[1] - 1][1]) if span else None


def assemble_messages(lines: list[OcrLine], image_width: float, name_colors: NameColors | None = None) -> list[str]:
    """Склеивает перенесённые строки. Сообщение начинается с «[» ([Группа], [Имя] шепчет…);
    строка без «[» считается продолжением, только если предыдущая дошла до правого края
    и цвет букв тот же (системные строки жёлтые, шёпот розовый, группа синяя…).
    name_colors — сюда запоминаются цвета ников."""
    messages: list[str] = []
    prev_full = False
    prev_line: OcrLine | None = None
    # Любая строка чата (и сообщение, и перенос) начинается от левого края. Строка,
    # начавшаяся посередине, — обрывок: начало распознавание потеряло («…ev]: Hola amigo»).
    lefts = [line.left for line in lines if line.text.strip()]
    left_edge = min(lefts) if lefts else 0
    fragment_from = left_edge + max(30.0, image_width * 0.08)
    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        if line.left > fragment_from:
            prev_full, prev_line = False, None
            continue
        if _starts_message(text):
            messages.append(_repair_header(text))
            if name_colors is not None and line.name_color is not None:
                parsed = parse_line(messages[-1])
                if parsed:
                    name_colors.add(header_key(parsed.header), line.name_color)
        elif messages and prev_full and _same_color(prev_line, line):
            messages[-1] += " " + text
        else:
            prev_full = False
            prev_line = None
            continue  # обрывок сверху или системная строка
        prev_full = line.right >= image_width * 0.8
        prev_line = line
    return messages


def message_key(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


_HEADER_GROUP_RE = re.compile(r"\[([^\]]+)\]")
_HEADER_VERB_RE = re.compile(r"\s+(?:шепчет|говорит|кричит|whispers|says|yells)\s*$", re.IGNORECASE)


_NUMBERED_LABEL_RE = re.compile(r"^\s*\d{1,2}\s*\.")


def player_name(header: str) -> str:
    """Только имя автора — без канала, времени и «говорит / шепчет» (в том числе искажённых:
    «[Pablo] roopt» → «Pablo»). У аддонов и системных строк скобок нет — остаётся их название."""
    header = _HEADER_VERB_RE.sub("", split_timestamp(header)[1].strip())
    groups = list(_HEADER_GROUP_RE.finditer(header))
    if groups:
        last = groups[-1]
        label = last.group(1).strip()
        if (label.lower() in CHANNEL_LABELS or _NUMBERED_LABEL_RE.match(label)) and header[last.end():].strip():
            name = header[last.end():]  # «[Лидер группы] Brann Oakley» — скобки имени потерялись
        else:
            name = last.group(1)
    else:
        name = header
    return name.strip(" []")


def header_key(header: str) -> str:
    """Ключ автора сообщения — только имя, без канала и времени: «[Лидер группы] [Pablo-Sanguino]»
    и «[Группа] [Pablo-Sanguino]» — один человек. Так разные люди с похожими фразами
    («thanks for the group» / «thanks for the carry») не сливаются в одно сообщение."""
    return message_key(player_name(header))


def message_keys(message: str) -> tuple[str, str]:
    """(ключ автора, ключ текста) — сравниваются по отдельности."""
    head, sep, text = message.partition(": ")
    if not sep:
        return "", message_key(message)
    return header_key(head), message_key(text)


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, 1):
        current = [i]
        for j, char_b in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]


# Буквы, которые распознавание путает в латинских репликах (h/n, кириллица-двойник) — только для сравнения.
_OCR_FOLD = str.maketrans("hаеорсухкмтвнилі1", "naeopcyxkmtbhuiii")


def same_message(a: tuple[str, str], b: tuple[str, str], threshold: float = 0.85) -> bool:
    """Одно ли это сообщение (с поправкой на ошибки распознавания)? Заголовок и текст
    сравниваются отдельно: иначе длинный «[Группа] [Pablo-Sanguino]» делает похожими
    любые короткие реплики одного человека («hola» и «vamos»)."""
    (head_a, text_a), (head_b, text_b) = a, b
    if len(head_a) >= 3 and len(head_b) >= 3 and not similar(head_a, head_b, 0.5):
        return False  # явно разные авторы — разные сообщения, даже если фразы похожи
    shortest = min(len(text_a), len(text_b))
    if shortest < 8:
        if head_a and head_b and not similar(head_a, head_b, 0.5):
            return False  # короткие реплики разных людей («ty» и «ty») — разные сообщения
        fold_a, fold_b = text_a.translate(_OCR_FOLD), text_b.translate(_OCR_FOLD)
        if shortest >= 4:  # «helio» ≈ «hello»: одна ошибочная буква
            return _edit_distance(fold_a, fold_b) <= 1
        return fold_a == fold_b  # совсем короткие («ty», «inc», «gg») — только точно
    # Длинные: на пёстром фоне заголовок читается как попало («[rpynna] [Danviy Mica…»),
    # а текст плывёт («Sag:lldáre dasse gu aussieht») — сравниваем текст, и нестрого.
    return similar(text_a, text_b, min(threshold, 0.75 if shortest < 14 else 0.62))


def best_reading(lines: list[ChatLine]) -> ChatLine:
    """Из нескольких прочтений одного сообщения — самое «среднее» (наименее искажённое):
    то, что больше всех похоже на остальные. Ник берётся отдельно — самый полный: распознавание
    чаще теряет буквы, чем добавляет, и с текстом «посредине» приходил ник «[rikel …]» вместо «[Arikel …]»."""
    if len(lines) <= 2:
        text_line = max(lines, key=lambda line: len(line.text))
    else:
        keys = [message_key(line.text) for line in lines]

        def score(index: int) -> float:
            return sum(difflib.SequenceMatcher(None, keys[index], other).ratio()
                       for j, other in enumerate(keys) if j != index)

        text_line = lines[max(range(len(lines)), key=lambda i: (score(i), len(keys[i])))]
    names = [header_key(line.header) for line in lines]
    best = max(range(len(lines)), key=lambda i: (len(names[i]), names.count(names[i]), lines[i] is text_line))
    if names[best] == header_key(text_line.header):
        return text_line
    return ChatLine(lines[best].header, text_line.text, lines[best].numbered_channel)


def restore_clipped_name(header: str, known_names) -> str:
    """Распознавание потеряло букву ника во всех прочтениях («[rikel Toreador]»), а этот игрок недавно
    писал с полным ником — подставляем полный. Только если ник ровно на одну букву короче знакомого
    и такой знакомый один; знакомые ники и ники длиннее не трогаем (обрезанный не заменит полный)."""
    name = player_name(header)
    if len(name) < 4 or is_addon_header(header):
        return header
    lowered = name.lower()
    known = {known_name for known_name in known_names if known_name}
    if lowered in {known_name.lower() for known_name in known}:
        return header
    candidates = {known_name for known_name in known if len(known_name) == len(name) + 1
                  and _edit_distance(known_name.lower(), lowered) == 1}
    if len(candidates) != 1:
        return header
    full = candidates.pop()
    at = header.rfind(name)
    return header[:at] + full + header[at + len(name):]


def similar(a: str, b: str, threshold: float) -> bool:
    if not a or not b:
        return False
    matcher = difflib.SequenceMatcher(None, a, b)
    return matcher.real_quick_ratio() >= threshold and matcher.quick_ratio() >= threshold \
        and matcher.ratio() >= threshold


class ChatDiff:
    """Находит новые сообщения между снимками чата.

    Сообщение считается новым, если его нет среди уже виденных, и оно прочиталось
    одинаково на двух снимках подряд (защита от случайных ошибок распознавания).
    На самом первом снимке — история: переводим только последние `keep_on_start` сообщений.
    """

    def __init__(self, confirm_frames: int = 2, threshold: float = 0.85, forget_after: float = 600,
                 keep_on_start: int = 3):
        self.confirm_frames = confirm_frames
        self.threshold = threshold
        self.forget_after = forget_after
        self.keep_on_start = keep_on_start
        self._seen: list[list] = []  # [ключ, когда последний раз видели]
        self._pending: list[list] = []  # [ключ, текст, сколько снимков подряд]
        self._first = True

    def reset(self) -> None:
        self._first = True
        self._pending = []

    def update(self, messages: list[str], now: float | None = None) -> list[str]:
        now = now if now is not None else time.time()
        self._seen = [s for s in self._seen if now - s[1] < self.forget_after]
        keys = [message_keys(m) for m in messages]
        if self._first:
            self._first = False
            items = [(k, m) for k, m in zip(keys, messages) if k[1]]
            split = max(0, len(items) - self.keep_on_start)
            self._seen.extend([k, now] for k, _ in items[:split])
            # Последние сообщения подтвердятся на следующем снимке и будут переведены.
            self._pending = [[k, m, self.confirm_frames - 1] for k, m in items[split:]]
            return []

        used: set[int] = set()
        fresh: list[tuple[tuple[str, str], str]] = []
        last_seen_pos = -1  # где в чате (сверху вниз) последнее уже знакомое сообщение
        candidates: list[tuple[int, tuple[str, str], str]] = []
        for pos, (key, text) in enumerate(zip(keys, messages)):
            if not key[1]:
                continue
            match = next((i for i, (seen_key, _) in enumerate(self._seen)
                          if i not in used and same_message(key, seen_key, self.threshold)), None)
            if match is not None:
                used.add(match)
                self._seen[match][1] = now
                last_seen_pos = pos
            else:
                candidates.append((pos, key, text))
        for pos, key, text in candidates:
            if pos < last_seen_pos:
                # Выше уже знакомых сообщений — это прокрученная вверх история, а не новое:
                # новые сообщения в чате WoW появляются только снизу.
                self._seen.append([key, now])
            else:
                fresh.append((key, text))

        confirmed, pending = [], []
        for key, text in fresh:
            prev = next((p for p in self._pending if same_message(key, p[0], self.threshold)), None)
            count = prev[2] + 1 if prev else 1
            if count >= self.confirm_frames:
                confirmed.append(text)
                self._seen.append([key, now])
            else:
                pending.append([key, text, count])
        self._pending = pending
        return confirmed


# Если на одном снимке «новых» сообщений сразу столько — это не чат ожил, а ты
# переключил вкладку (Общий → Шепот…) и стали видны старые сообщения.
TAB_SWITCH_MIN_FRESH = 3


@dataclass
class ChatEntry:
    """Сообщение чата, которое программа видела, и его перевод (переживает смену вкладок)."""
    id: int
    key: tuple[str, str]    # (ключ заголовка, ключ текста) — см. same_message
    line: ChatLine
    header: str             # заголовок без метки времени: «[Группа] [Pablo]»
    timestamp: str | None   # «17:18:44» из чата, если в WoW включены метки времени
    first_seen: float
    state: str = "pending"  # pending → done
    result: Translation | None = None
    skip_reason: str | None = None  # перевод не нужен: «уже на русском», «это твой ответ»…
    done_at: float = 0.0
    fresh: bool = False     # пришло при тебе, а не стало видно при смене вкладки
    own: bool = False       # твоё сообщение (показывается, только если включено «свои сообщения»)
    announced: bool = False

    def time_label(self) -> str:
        """«17:18» из чата или «~17:20» — когда программа впервые увидела сообщение."""
        if self.timestamp:
            return self.timestamp[:5]
        return "~" + time.strftime("%H:%M", time.localtime(self.first_seen))

    @property
    def shown(self) -> bool:
        """Есть что показать в окне переводов."""
        return self.state == "done" and self.skip_reason is None and self.result is not None


class MessageBook:
    """Все сообщения, которые видела программа. Одно и то же сообщение на разных снимках
    (с ошибками распознавания) находится по похожести и переводится один раз."""

    def __init__(self, threshold: float = 0.78, limit: int = 800):
        self.threshold = threshold
        self.limit = limit
        self._entries: dict[int, ChatEntry] = {}
        self._order: deque = deque()  # id от старых к новым
        self._next_id = 1
        self._lock = threading.Lock()

    def get(self, entry_id: int) -> ChatEntry | None:
        return self._entries.get(entry_id)

    def recent(self, limit: int = 20) -> list[ChatEntry]:
        """Последние сообщения, от старых к новым (контекст для нейросети)."""
        with self._lock:
            return [self._entries[i] for i in list(self._order)[-limit:] if i in self._entries]

    @staticmethod
    def keys_for(line: ChatLine) -> tuple[str, str]:
        return header_key(line.header), message_key(line.text)

    def find(self, line: ChatLine) -> ChatEntry | None:
        """Уже знакомое сообщение (в том числе прочитанное с мелкими ошибками) или None."""
        timestamp, _ = split_timestamp(line.header)
        key = self.keys_for(line)
        with self._lock:
            for entry_id in reversed(self._order):
                entry = self._entries[entry_id]
                if timestamp and entry.timestamp and timestamp[:5] != entry.timestamp[:5]:
                    continue  # одинаковый текст, но отправлен в другую минуту — другое сообщение
                if same_message(key, entry.key, self.threshold):
                    return entry
        return None

    def lookup(self, line: ChatLine, now: float | None = None) -> tuple[ChatEntry, bool]:
        """(запись, создана ли сейчас)."""
        found = self.find(line)
        if found is not None:
            return found, False
        timestamp, header = split_timestamp(line.header)
        key = self.keys_for(line)
        with self._lock:
            entry = ChatEntry(self._next_id, key, line, header, timestamp,
                              now if now is not None else time.time())
            self._next_id += 1
            self._entries[entry.id] = entry
            self._order.append(entry.id)
            while len(self._order) > self.limit:
                self._entries.pop(self._order.popleft(), None)
            return entry, True
