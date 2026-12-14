"""Мат и чатовый сленг: перевод по смыслу, а не дословно, и живой стиль перевода.

Бесплатные переводчики переводят мат как попало: Яндекс «охуеть» → «fuck you», Google
«заебись» → «fuck yourself» (а это «отлично»), на испанский Яндекс оставляет мат русскими
буквами. Поэтому:
  * междометия (вся фраза, начало «бля, …» или конец «…, пиздец») берём из словаря по смыслу,
    а переводчику отдаём только остальное;
  * мат внутри фразы заменяем словами, которые переводчики понимают правильно
    («нихуя не понял» → «ни черта не понял»), чатовый сленг раскрываем («спс» → «спасибо»);
  * перевод приводим к стилю чата: без точки в конце, если её не было, с маленькой буквы,
    если ты начал с маленькой, «)))» → «:)».
С выключенной настройкой «мат — матом» вместо мата подставляются мягкие слова.
"""

from __future__ import annotations

import re
from dataclasses import replace

import core

# ---------------------------------------------------------------------------
# Твои ответы: русский → язык собеседника
# ---------------------------------------------------------------------------
# (формы на русском, «междометие» — можно без запятой в начале фразы, мат по языкам, мягко по языкам)
RU_EXCLAMATIONS: list[tuple[str, bool, dict[str, str], dict[str, str]]] = [
    (r"(?:ну\s+)?(?:ни\s*хуя\s+себе|нихуясе(?:бе)?|ни\s*хрена\s+себе|ни\s*фига\s+себе|нифигасе)",
     True,
     {"en": "holy shit", "es": "hostia", "de": "heilige Scheiße", "fr": "putain", "pt": "puta merda",
      "it": "porca puttana", "pl": "o kurwa"},
     {"en": "no way", "es": "madre mía", "de": "krass", "fr": "waouh", "pt": "nossa", "it": "mamma mia",
      "pl": "o rany"}),
    (r"[оа]ху(?:еть|еть\s+можно|ел|ела|ели|еваю)|[оа]хр[еи]неть|[оа]фигеть",
     True,
     {"en": "holy shit", "es": "hostia", "de": "heilige Scheiße", "fr": "putain", "pt": "puta merda",
      "it": "porca puttana", "pl": "o kurwa"},
     {"en": "wow", "es": "madre mía", "de": "krass", "fr": "waouh", "pt": "nossa", "it": "mamma mia",
      "pl": "o rany"}),
    (r"заебись|зашибись|заебц[аы]|пиздато|[оа]хуенчик|[оа]хуенно|[оа]хуительно|[оа]фигенно",
     False,  # «охуенно сыграли» — это наречие, а не «охуенно, …»
     {"en": "fucking awesome", "es": "de puta madre", "de": "verdammt geil", "fr": "putain, génial",
      "pt": "do caralho", "it": "una figata", "pl": "zajebiście"},
     {"en": "awesome", "es": "genial", "de": "super", "fr": "génial", "pt": "incrível", "it": "fantastico",
      "pl": "super"}),
    (r"пиздец|пздц|писец|капец|трындец",
     True,
     {"en": "this is fucked", "es": "qué puta mierda", "de": "so eine Scheiße", "fr": "c'est la merde",
      "pt": "que merda", "it": "che cazzo", "pl": "kurwa mać"},
     {"en": "what a mess", "es": "vaya desastre", "de": "so ein Mist", "fr": "quelle galère",
      "pt": "que droga", "it": "che disastro", "pl": "masakra"}),
    (r"(?:иди|пош[её]л|пошла|пошли|идите)\s+(?:на\s*хуй|нахуй|на\s*хер|нахер|в\s+жопу|в\s+пизду)",
     False,
     {"en": "fuck off", "es": "vete a la mierda", "de": "verpiss dich", "fr": "va te faire foutre",
      "pt": "vai se foder", "it": "vaffanculo", "pl": "spierdalaj"},
     {"en": "get lost", "es": "vete por ahí", "de": "hau ab", "fr": "dégage", "pt": "some daqui",
      "it": "vattene", "pl": "spadaj"}),
    (r"(?:да\s+)?(?:ну\s+)?(?:его\s+)?(?:на\s*хуй|нахуй|на\s*хер|нахер|нафиг|нахрен|в\s+пизду)",
     False,
     {"en": "no fucking way", "es": "ni de puta coña", "de": "scheiß drauf", "fr": "putain, non",
      "pt": "foda-se", "it": "col cazzo", "pl": "chuj z tym"},
     {"en": "no way", "es": "ni hablar", "de": "auf keinen Fall", "fr": "pas question", "pt": "nem pensar",
      "it": "neanche per sogno", "pl": "nie ma mowy"}),
    (r"хуйня|херня|хрень|фигня",
     False,
     {"en": "bullshit", "es": "menuda mierda", "de": "Bullshit", "fr": "conneries", "pt": "merda",
      "it": "cazzata", "pl": "chujnia"},
     {"en": "nonsense", "es": "tontería", "de": "Quatsch", "fr": "n'importe quoi", "pt": "besteira",
      "it": "sciocchezza", "pl": "bzdura"}),
    # связки ругательств — раньше одиночных, иначе «сука ебаная» разобралось бы по частям
    (r"(?:сука\s+)?[её]бан(?:ая|ый|ые|ое|ыйв\s+рот)(?:\s+сука)?|сука\s+бл[яе](?:ть|дь)?|бл[яе](?:ть|дь)\s+сука"
     r"|[её]баный\s+в\s+рот|ёб\s+твою\s+мать|еб\s+твою\s+мать|твою\s+мать|пиздец\s+нахуй",
     True,
     {"en": "fucking hell", "es": "me cago en la puta", "de": "verdammte Scheiße", "fr": "putain de merde",
      "pt": "puta que pariu", "it": "porca puttana", "pl": "kurwa mać"},
     {"en": "damn it", "es": "maldita sea", "de": "verdammt", "fr": "zut alors", "pt": "droga",
      "it": "accidenti", "pl": "cholera jasna"}),
    (r"бл[яе](?:ть|дь|ха|я)?(?:\s*муха)?|ёпт[аь]?|епт[аь]?|ебать|сука",
     True,
     {"en": "fuck", "es": "joder", "de": "Scheiße", "fr": "putain", "pt": "porra", "it": "cazzo", "pl": "kurwa"},
     {"en": "damn", "es": "vaya", "de": "Mist", "fr": "zut", "pt": "droga", "it": "accidenti", "pl": "cholera"}),
    (r"блин|блинский|чёрт|черт|ёлки\s+палки|елки\s+палки",
     True,
     {"en": "damn", "es": "vaya", "de": "Mist", "fr": "zut", "pt": "droga", "it": "accidenti", "pl": "cholera"},
     {"en": "damn", "es": "vaya", "de": "Mist", "fr": "zut", "pt": "droga", "it": "accidenti", "pl": "cholera"}),
]

# Мат внутри фразы → слова, которые переводчики понимают правильно (смысл сохраняется).
RU_INNER = {
    "нихуя": "вообще ничего", "нихера": "вообще ничего", "ни хуя": "вообще ничего", "нифига": "ничего",
    "дохуя": "очень много", "дохера": "очень много", "дофига": "очень много",
    "похуй": "плевать", "похер": "плевать", "пофиг": "плевать", "насрать": "плевать",
    "хуй знает": "чёрт знает", "хер знает": "чёрт знает", "хз": "не знаю",
    "охуенно": "чертовски круто", "охуенный": "чертовски крутой", "охуенная": "чертовски крутая",
    "охуенные": "чертовски крутые", "ахуенно": "чертовски круто", "пиздато": "круто",
    "заебал": "достал", "заебала": "достала", "заебали": "достали", "заебало": "достало",
    "заебался": "задолбался", "заебалась": "задолбалась", "заебались": "задолбались",
    "ебанутый": "чокнутый", "ебанутая": "чокнутая", "ебанутые": "чокнутые",
    "блядский": "чёртов", "блядская": "чёртова", "блядское": "чёртово", "ёбаный": "чёртов",
    "ебаный": "чёртов", "ебучий": "чёртов", "ебучая": "чёртова", "ебаная": "чёртова", "ёбаная": "чёртова",
    "ебаное": "чёртово", "ёбаное": "чёртово", "ебаные": "чёртовы", "ёбаные": "чёртовы", "ебучие": "чёртовы",
    "сука": "зараза", "суки": "заразы", "суке": "заразе", "блядь": "зараза", "бля": "блин",
    "пиздеть": "врать", "пиздишь": "врёшь", "пиздит": "врёт",
    "проебали": "просрали", "проебал": "просрал", "обосрались": "облажались", "обосрался": "облажался",
    "мудак": "придурок", "долбоёб": "придурок", "долбоеб": "придурок", "еблан": "придурок",
}
# Игровые глаголы во всех формах: переводчики оставляют их русскими («wieder вайпнулись») или
# переводят дико (Google: «вайпнулись» → «gewischt», «реснул тебя» — вообще как оскорбление).
GAME_VERBS: list[tuple[str, str]] = [
    (r"вайпнул(?:ись|ся|ась|и)", "все погибли"), (r"вайпнем(?:ся|с)", "все погибнем"),
    (r"вайпаем(?:ся|с)", "все погибаем"), (r"вайпались", "все погибали"), (r"вайпает", "убивает всех"),
    (r"вайпнут(?:ь|ься)", "погибнуть всей группой"), (r"вайп(?:а|ы|ов)", "гибели группы"),
    (r"(?:с|за)пулил(?:и)|пульнули|пулили", "начали бой"), (r"(?:с|за)пулил|пульнул|пулил", "начал бой"),
    (r"(?:с|за)пулила|пульнула", "начала бой"), (r"пулл", "начало боя"),
    (r"реснул(?:и)", "воскресили"), (r"реснула", "воскресила"), (r"реснул", "воскресил"),
    (r"ресаю", "воскрешаю"), (r"реснусь", "воскресну"), (r"ресайте|ресните", "воскресите"),
    (r"сагрил(?:и)", "привлекли врагов"), (r"сагрила", "привлекла врагов"), (r"сагрил", "привлёк врагов"),
    (r"переагрил", "перетянул врагов на себя"), (r"агрит", "привлекает врагов"), (r"сагри", "привлеки врагов"),
    (r"агро|агр", "внимание врагов"),
    (r"отхилил(?:и)", "вылечили"), (r"отхилила", "вылечила"), (r"отхилил", "вылечил"),
    (r"хилить", "лечить"), (r"хилю", "лечу"), (r"хилишь", "лечишь"), (r"хилит", "лечит"),
    (r"хильни|подхиль|похиль", "подлечи"),
    (r"залутал(?:и)|облутали", "собрали добычу"), (r"залутал|облутал", "собрал добычу"),
    (r"лутать", "собирать добычу"), (r"лутни", "собери добычу"),
    (r"застанил|станил", "оглушил"), (r"станю", "оглушаю"), (r"стани|застань", "оглуши"),
    (r"кайтить", "водить врагов"), (r"кайти", "води врагов"), (r"кайчу", "вожу врагов"),
    (r"танчить", "держать врагов"), (r"танчу|танкую", "держу врагов"), (r"танкует|танчит", "держит врагов"),
    (r"дамажить", "наносить урон"), (r"дамажу", "наношу урон"), (r"дамага", "урона"), (r"дамаг", "урон"),
    (r"бафнуть", "дать усиление"), (r"бафни|забафай", "дай усиление"), (r"бафнул", "дал усиление"),
    (r"трайнем", "попробуем ещё раз"), (r"трайнуть", "попробовать"),
    (r"апнул|апнулся", "достиг уровня"), (r"апнула|апнулась", "достигла уровня"), (r"апнуть", "поднять уровень"),
    (r"отвалился", "потерял связь"), (r"отвалилась", "потеряла связь"), (r"отвалились", "потеряли связь"),
    (r"отвалюсь", "потеряю связь"), (r"выкинуло", "отключило"),
]
_GAME_VERB_RES = [(re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.IGNORECASE), meaning)
                  for pattern, meaning in GAME_VERBS]

# Чатовый сленг → полные слова (переводчики сокращений не знают: «спс» → «mpn»).
RU_CHAT = {
    "го": "пошли", "гоу": "пошли", "спс": "спасибо", "спасиб": "спасибо", "пасиб": "спасибо",
    "сяб": "спасибо", "спасибки": "спасибо", "пж": "пожалуйста", "пжл": "пожалуйста",
    "пжлст": "пожалуйста", "плз": "пожалуйста", "плиз": "пожалуйста", "ща": "сейчас", "щас": "сейчас",
    "щя": "сейчас", "норм": "хорошо", "изи": "легко", "мб": "может быть", "сорян": "извини",
    "сори": "извини", "сорри": "извини", "чел": "чувак", "оч": "очень", "прив": "привет",
    "кст": "кстати", "кста": "кстати", "тож": "тоже", "пон": "понял", "рил": "реально",
    "ваще": "вообще", "оке": "ок", "окей": "ок", "лан": "ладно", "ладн": "ладно", "щито": "что",
    "чо": "что", "чё": "что", "шо": "что", "имба": "очень сильно", "нуб": "новичок", "пати": "группа",
    "инст": "подземелье", "данж": "подземелье", "мили": "ближний бой", "баф": "бафф",
    "дс": "отключился", "дц": "отключился", "дисконект": "отключение", "дисконнект": "отключение",
}


# Частые фразы чата целиком (без знаков и регистра): мат — мягко.
RU_PHRASES: dict[str, tuple[dict[str, str], dict[str, str]]] = {}


def _phrase(keys: list[str], rude: dict[str, str], mild: dict[str, str] | None = None) -> None:
    for key in keys:
        RU_PHRASES[key] = (rude, mild or rude)


_phrase(["охуенно сыграли", "охуенно сыграно", "заебись сыграли", "охуительно сыграли", "пиздато сыграли"],
        {"en": "fucking well played", "es": "jugamos de puta madre", "de": "verdammt gut gespielt",
         "fr": "putain, bien joué", "pt": "jogamos pra caralho", "it": "giocato da paura", "pl": "zajebiście zagrane"},
        {"en": "well played", "es": "bien jugado", "de": "gut gespielt", "fr": "bien joué", "pt": "bem jogado",
         "it": "ben giocato", "pl": "dobrze zagrane"})
_phrase(["гг", "гг вп", "гг вп всем", "хорошо сыграли", "отлично сыграли", "красиво сыграли"],
        {"en": "gg wp", "es": "gg, bien jugado", "de": "gg, gut gespielt", "fr": "gg, bien joué",
         "pt": "gg, bem jogado", "it": "gg, ben giocato", "pl": "gg, dobrze zagrane"})
_phrase(["го некст", "го дальше", "го го", "го го го", "погнали", "погнали дальше", "пошли дальше"],
        {"en": "let's go", "es": "vamos", "de": "los geht's", "fr": "on y va", "pt": "bora", "it": "andiamo",
         "pl": "lecimy"})
_phrase(["спасибо за группу", "спс за группу", "спасибо за пати", "спс за пати", "всем спасибо", "всем спс"],
        {"en": "thanks for the group", "es": "gracias por el grupo", "de": "danke für die Gruppe",
         "fr": "merci pour le groupe", "pt": "valeu pelo grupo", "it": "grazie per il gruppo",
         "pl": "dzięki za grupę"})
_phrase(["щас вернусь", "ща вернусь", "сейчас вернусь", "отойду на минуту", "отошел", "отошёл"],
        {"en": "brb", "es": "ahora vuelvo", "de": "bin gleich zurück", "fr": "je reviens", "pt": "já volto",
         "it": "torno subito", "pl": "zaraz wracam"})
_phrase(["я готов", "готов", "рдй", "рди"],
        {"en": "ready", "es": "listo", "de": "bereit", "fr": "prêt", "pt": "pronto", "it": "pronto", "pl": "gotowy"})


def _phrase_key(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


# Игровые слова собеседника, которые переводчики понимают не так («wipe» → «вытереть»).
FOREIGN_GAME = {
    "wiped": "all died", "wipe": "everyone died", "wiping": "dying", "pulling": "starting the fight",
    "pull": "start the fight", "pulled": "started the fight", "rez": "resurrect", "res me": "resurrect me",
    "aggro": "threat", "oom": "out of mana", "afk": "away", "dps": "damage dealers", "heal pls": "heal please",
}

# ---------------------------------------------------------------------------
# Входящие: язык собеседника → русский
# ---------------------------------------------------------------------------
# (формы, язык, «междометие», мат по-русски, мягко по-русски)
FOREIGN_EXCLAMATIONS: list[tuple[str, str, bool, str, str]] = [
    (r"what\s+the\s+fuck|wtf|wth|what\s+the\s+hell", "en", False, "какого хуя", "что за чёрт"),
    (r"holy\s+(?:shit|fuck|crap)|omfg|omg", "en", True, "охуеть", "офигеть"),
    (r"fuck\s+(?:you|off)|stfu", "en", False, "иди нахуй", "отвали"),
    (r"fuck\s+(?:yeah|yes)", "en", True, "охуенно, да", "круто, да"),
    (r"f+u+c+k+(?:ing)?|f+\*+k|ffs|god\s?damn(?:it)?|shit+", "en", True, "бля", "чёрт"),
    (r"damn(?:\s+it)?|dammit|crap", "en", True, "чёрт", "чёрт"),
    (r"puta\s+madre|me\s+cago\s+en\s+(?:todo|la\s+leche|dios|la\s+puta)", "es", True, "ёб твою мать", "чёрт побери"),
    (r"no\s+mames|no\s+jodas|hostia(?:\s+puta)?|ostia", "es", True, "охуеть", "офигеть"),
    (r"vete\s+a\s+la\s+mierda|que\s+te\s+jodan|chinga\s+tu\s+madre", "es", False, "иди нахуй", "отвали"),
    (r"joder|coño|mierda|carajo|puta|verga|chingada", "es", True, "бля", "чёрт"),
    (r"heilige\s+scheiße|heilige\s+scheisse|alter\s+schwede", "de", True, "охуеть", "офигеть"),
    (r"fick\s+dich|verpiss\s+dich", "de", False, "иди нахуй", "отвали"),
    (r"schei(?:ß|ss)e|verdammt(?:\s+nochmal)?|verfickt", "de", True, "бля", "чёрт"),
    (r"nique\s+ta\s+m[eè]re|va\s+te\s+faire\s+foutre|ta\s+gueule", "fr", False, "иди нахуй", "отвали"),
    (r"putain(?:\s+de\s+merde)?|merde|bordel(?:\s+de\s+merde)?", "fr", True, "бля", "чёрт"),
    (r"puta\s+merda|caralho|foda-?se|porra", "pt", True, "бля", "чёрт"),
    (r"vaffanculo", "it", False, "иди нахуй", "отвали"),
    (r"porca\s+(?:puttana|miseria|troia)|cazzo|merda", "it", True, "бля", "чёрт"),
    (r"o\s+kurwa|ja\s+pierdol[eę]", "pl", True, "охуеть", "офигеть"),
    (r"kurwa(?:\s+ma[cć])?|cholera|spierdalaj", "pl", True, "бля", "чёрт"),
    (r"cyka\s+blyat|suka\s+blyat|blyat", "ru", True, "сука блять", "блин"),
]

_SEP = r"[,!.…?—-]+"


def _compile(pattern: str) -> dict[str, re.Pattern]:
    return {
        "full": re.compile(rf"\s*(?:{pattern})\s*(?P<p>[!?.…]*)\s*", re.IGNORECASE),
        "head_sep": re.compile(rf"\s*(?:{pattern})\s*{_SEP}\s*(?P<rest>\S.*)$", re.IGNORECASE | re.DOTALL),
        "head_space": re.compile(rf"\s*(?:{pattern})\s+(?P<rest>\S.*)$", re.IGNORECASE | re.DOTALL),
        "tail": re.compile(rf"^(?P<rest>.*?\S)\s*{_SEP}\s*(?:{pattern})\s*(?P<p>[!?.…]*)\s*$",
                           re.IGNORECASE | re.DOTALL),
        "tail_space": re.compile(rf"^(?P<rest>.*?\S)\s+(?:{pattern})\s*(?P<p>[!?.…]*)\s*$",
                                 re.IGNORECASE | re.DOTALL),
    }


_RU_COMPILED = [(_compile(p), interj, rude, mild) for p, interj, rude, mild in RU_EXCLAMATIONS]
_FOREIGN_COMPILED = [(_compile(p), lang, interj, rude, mild) for p, lang, interj, rude, mild in FOREIGN_EXCLAMATIONS]
_FOREIGN_NO_SPACE = [(compiled, lang, False, rude, mild) for compiled, lang, _i, rude, mild in _FOREIGN_COMPILED]


def _word_re(words) -> re.Pattern:
    return re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(words, key=len, reverse=True)))
                      + r")(?![\w-])", re.IGNORECASE)


_RU_INNER_RE = _word_re(RU_INNER)
_FOREIGN_GAME_RE = _word_re(FOREIGN_GAME)
_RU_CHAT_RE = _word_re(RU_CHAT)
_SMILE_RE = re.compile(r"\s*(\){1,}|\({2,}|:\)+|:\(+|xd+|хд+)\s*$", re.IGNORECASE)


class Split:
    """Фраза, разобранная на междометия и то, что надо перевести переводчиком."""

    def __init__(self, head: str = "", rest: str = "", tail: str = "", punct: str = "", lang: str | None = None):
        self.head, self.rest, self.tail, self.punct, self.lang = head, rest, tail, punct, lang

    @property
    def whole(self) -> bool:
        return not self.rest


def _split(text: str, table, pick) -> Split | None:
    """pick(запись) → (замена, язык). Возвращает None, если междометий нет."""
    for entry in table:
        compiled = entry[0]
        match = compiled["full"].fullmatch(text)
        if match:
            phrase, lang = pick(entry)
            return Split(head=phrase, punct=match.group("p"), lang=lang)
    head, rest, lang = "", text, None
    for entry in table:
        compiled, interjection = entry[0], entry[1] if isinstance(entry[1], bool) else entry[2]
        match = compiled["head_sep"].match(rest) or (interjection and compiled["head_space"].match(rest))
        if match:
            head, lang = pick(entry)
            rest = match.group("rest")
            break
    tail, punct = "", ""
    for entry in table:
        interjection = entry[1] if isinstance(entry[1], bool) else entry[2]
        match = entry[0]["tail"].match(rest) or (interjection and entry[0]["tail_space"].match(rest))
        if match:
            tail, tail_lang = pick(entry)
            lang = lang or tail_lang
            rest, punct = match.group("rest"), match.group("p")
            break
    if not head and not tail:
        return None
    return Split(head, rest, tail, punct, lang)


def split_russian(text: str, target: str, profanity: bool = True) -> Split | None:
    lang = target.split("-")[0]

    def pick(entry):
        _compiled, _interj, rude, mild = entry
        table = rude if profanity else mild
        return table.get(lang) or table["en"], None

    return _split(text, _RU_COMPILED, pick)


def split_foreign(text: str, profanity: bool = True) -> Split | None:
    """Только целое сообщение или междометие через запятую: без запятой переводчик и сам
    понимает лучше («joder tío» → «бля, чувак», а по частям вышло бы «бля, дядя»)."""
    def pick(entry):
        _compiled, lang, _interj, rude, mild = entry
        return (rude if profanity else mild), lang

    return _split(text, _FOREIGN_NO_SPACE, pick)


def soften_russian(text: str, profanity: bool = True) -> str:
    """Мат внутри фразы → понятные переводчику слова; чатовый сленг → полные слова."""
    text = _RU_INNER_RE.sub(lambda m: RU_INNER[m.group(1).lower()], text)
    for pattern, meaning in _GAME_VERB_RES:
        text = pattern.sub(meaning, text)
    return _RU_CHAT_RE.sub(lambda m: RU_CHAT[m.group(1).lower()], text)


CYRILLIC_LANGS = {"ru", "uk", "be", "bg", "sr", "mk", "kk"}
_CYRILLIC_WORD_RE = re.compile(r"[А-Яа-яЁёІіЇїЄєЎў]+")


def leftover_russian(translated: str, target: str) -> list[str]:
    """Русские слова, которые переводчик оставил как есть (для языков не на кириллице)."""
    if target.split("-")[0] in CYRILLIC_LANGS:
        return []
    return _CYRILLIC_WORD_RE.findall(translated)


def _smiley(original: str) -> tuple[str, str]:
    """Отрезает смайл в конце: «привет)))» → («привет», «:)»)."""
    match = _SMILE_RE.search(original)
    if not match or match.start() == 0:
        return original, ""
    smile = match.group(1).lower()
    if smile.startswith("(") or smile.startswith(":("):
        face = ":("
    elif smile.startswith("x") or smile.startswith("х"):
        face = "xD"
    else:
        face = ":)"
    return original[:match.start()], face


def casual(original: str, translated: str) -> str:
    """Перевод в стиле оригинала: без точки, если её не было; с маленькой, если с маленькой."""
    out = translated.strip()
    orig = original.strip()
    if not out or not orig:
        return out
    if not orig.endswith((".", "…")) and out.endswith(".") and not out.endswith(".."):
        out = out[:-1].rstrip()
    first = next((c for c in orig if c.isalpha()), "")
    if first and first.islower():
        index = next((i for i, c in enumerate(out) if c.isalpha()), None)
        if index is not None and out[:index].count("[") <= out[:index].count("]"):  # ссылку «[[60R] …]» не трогаем
            word = re.match(r"\w+", out[index:])
            word = word.group(0) if word else ""
            if not (word == "I" or word.startswith("I'") or (len(word) > 1 and word.isupper())):
                out = out[:index] + out[index].lower() + out[index + 1:]
    return out


def _join(split: Split, middle: str) -> str:
    parts = [p for p in (split.head, middle) if p]
    text = ", ".join(parts)
    if split.tail:
        text = f"{text}, {split.tail}" if text else split.tail
    return text + split.punct


# Мягкий режим: если переводчик сам подставил мат («сука ебаная» → «you fucking bitch»), меняем его.
MILD_FILTER: dict[str, list[tuple[str, str]]] = {
    "en": [(r"mother\s?fuck(?:er|ing)", "jerk"), (r"fucking|fuckin'?|freaking", "darn"), (r"fucked", "messed"),
           (r"fuck", "damn"), (r"bitch(?:es)?", "jerk"), (r"bullshit", "nonsense"), (r"shit", "crap"),
           (r"asshole", "idiot"), (r"cunt", "jerk"), (r"dick", "jerk")],
    "es": [(r"joder", "vaya"), (r"puta(?:s)?", "maldita"), (r"mierda", "porquería"), (r"coño", "caramba"),
           (r"cabr[oó]n(?:es)?", "idiota"), (r"gilipollas", "idiota"), (r"hostia", "madre mía")],
    "de": [(r"schei(?:ß|ss)e?", "Mist"), (r"verfickt\w*", "verdammt"), (r"fick\w*", "verdammt"),
           (r"arschloch", "Idiot"), (r"hure|schlampe|miststück", "Mistkerl")],
    "fr": [(r"putain", "zut"), (r"merde", "mince"), (r"connard|salope|enculé", "crétin"), (r"bordel", "zut")],
    "pt": [(r"porra|caralho", "droga"), (r"puta", "maldita"), (r"merda", "droga"), (r"foda-?se", "droga")],
    "it": [(r"cazzo", "accidenti"), (r"puttana|troia", "maledetta"), (r"merda", "accidenti"),
           (r"vaffanculo", "vattene")],
    "pl": [(r"kurw\w*", "cholera"), (r"chuj\w*", "cholera"), (r"pierdol\w*", "cholera"), (r"zajebi\w*", "super")],
    # входящие, переведённые нейросетью на русский, в мягком режиме
    "ru": [(r"бля(?:ть|дь|ха)?", "блин"), (r"сук(?:а|и|ой|у)|сучк\w*", "зараза"), (r"нахуй|нахер", "нафиг"),
           (r"похуй|похер", "пофиг"), (r"хуйн\w*", "фигня"), (r"хуй|хер", "фиг"), (r"оху(е\w*)", r"офиг\1"),
           (r"пиздец\w*", "капец"), (r"пизд\w*", "фиг"), (r"заебись", "зашибись"), (r"заеба\w*", "достал"),
           (r"[её]бан\w*|[её]бучи\w*", "чёртов"), (r"[её]ба\w*|[её]б", "блин"), (r"долбо[её]б\w*", "дурак"),
           (r"мудак\w*|мудил\w*|пид[оа]р\w*", "придурок")],
}
_MILD_FILTER_RES = {lang: [(re.compile(rf"(?<!\w){p}(?!\w)", re.IGNORECASE), mild) for p, mild in pairs]
                    for lang, pairs in MILD_FILTER.items()}


def soften_output(text: str, target: str) -> str:
    for pattern, mild in _MILD_FILTER_RES.get(target.split("-")[0], []):
        text = pattern.sub(mild, text)
    return text


def translate_outgoing(text: str, target: str, translate, profanity: bool = True) -> core.Translation:
    """Твой ответ по-русски → язык собеседника. translate(текст, язык) — обычный переводчик."""
    body, face = _smiley(text.strip())
    phrase = RU_PHRASES.get(_phrase_key(body))
    if phrase:
        table = phrase[0] if profanity else phrase[1]
        out = table.get(target.split("-")[0]) or table["en"]
        return core.Translation(text, casual(body, out) + (" " + face if face else ""), "ru", from_glossary=True)
    split = split_russian(body, target, profanity)
    if split is not None and split.whole:
        out = _join(split, "")
        return core.Translation(text, (out + (" " + face if face else "")).strip(), "ru", from_glossary=True)
    rest = split.rest if split is not None else body
    result = translate(core.expand_russian_slang(soften_russian(rest, profanity)), target)
    if result.error:
        return replace(result, original=text)
    middle = casual(rest, result.translated)
    out = _join(split, middle) if split is not None else middle
    out = casual(body, out)
    if not profanity:
        out = soften_output(out, target)
    if face and not out.rstrip().endswith((":)", ":(", "xD", ")")):
        out = f"{out} {face}"
    return replace(result, original=text, translated=out)


def translate_incoming(text: str, translate, profanity: bool = True) -> core.Translation:
    """Сообщение собеседника → русский. translate(текст) — обычный переводчик (на русский)."""
    split = split_foreign(text, profanity)
    if split is not None and split.whole:
        return core.Translation(text, split.head + split.punct, split.lang, from_glossary=True)
    rest = split.rest if split is not None else text
    result = translate(_FOREIGN_GAME_RE.sub(lambda m: FOREIGN_GAME[m.group(1).lower()], rest))
    if result.error or split is None:
        return replace(result, original=text, translated=casual(text, result.translated)) if not result.error \
            else replace(result, original=text)
    middle = casual(rest, result.translated)
    return replace(result, original=text, translated=casual(text, _join(split, middle)),
                   source_lang=result.source_lang or split.lang)
