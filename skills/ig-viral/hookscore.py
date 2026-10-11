#!/usr/bin/env python3
"""
hookscore.py - оценка первой строки рилса по пяти свойствам сильных хуков
и ранжирование нескольких вариантов между собой. Русская версия.

Что это: пять локальных эвристик, считаются на вашей машине только по тексту.
Длина, которую можно произнести за пару секунд; конкретика (число, имя, цена);
ставка (что можно потерять); полезная нагрузка в начале, а не в конце; и
адресат - конкретный зритель.

Чем это НЕ является: предсказателем просмотров. Английский оригинал проверяли
на 74 реальных хуках: плохие хуки он отсеивал хорошо (AUC 0.83), а хиты от
провалов одного и того же автора почти не отличал (AUC 0.56 при 0.50 у монетки).
РУССКАЯ ВЕРСИЯ НЕ ВАЛИДИРОВАНА НИ НА КАКОМ КОРПУСЕ. Словари и пороги перенесены
по смыслу и подогнаны под русскую морфологию. Используйте как фильтр мусора
(приветствия, преамбулы, хуки без конкретики, хуки на пять секунд), а не как
судью. Решает график удержания, а не этот скрипт.

Отличия от оригинала:
  - длина считается в слогах (в русском слог = гласная), а не в словах;
  - словари ставок, чисел, обращений и императивов русские, с учётом падежей
    (сопоставление по основам);
  - числа «18 000», «18к», «2 млн», «300 ₽» читаются как одна конкретика.

Каждая проверка возвращает 0..100. Больше - лучше.

Запуск
  python3 hookscore.py hooks.txt              # по хуку на строку, с ранжированием
  python3 hookscore.py --hook "180 000 ₽ стоил мне один пункт в договоре."
  pbpaste | python3 hookscore.py -
  python3 hookscore.py hooks.txt --json
  python3 hookscore.py hooks.txt --sps 5.5    # свой темп речи, слогов в секунду
"""

import argparse
import json
import re
import statistics
import sys

VOWELS = set("аеёиоуыэюяaeiouy")
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9$€₽%'’-]+")
NUMBER_RE = re.compile(
    r"[$€₽]\s?\d[\d]*(?:[.,]\d+)?"
    r"|\b\d[\d]*(?:[.,]\d+)?\s?"
    r"(?:%|₽|\$|€|руб\w*|р\.|тыс\w*|млн|млрд|к\b|k\b|x\b|х\b|раз\w*|сек\w*|мин\w*"
    r"|час\w*|ч\b|дн\w*|день|недел\w*|мес\w*|год\w*|лет|кг|км|шаг\w*)?",
    re.IGNORECASE)
HASHTAG_RE = re.compile(r"(?:^|\s)#\w+")
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF☀-➿]")

# Числительные вслух. «Один» и «первый» намеренно не считаются: это чаще
# слово-связка, чем количество.
NUM_EXACT = {
    "ноль", "нуля", "два", "две", "двух", "двум", "три", "трех", "трем", "четыре",
    "четырех", "пять", "пяти", "шесть", "шести", "семь", "семи", "восемь",
    "восьми", "девять", "девяти", "десять", "десяти", "сто", "ста", "сотня",
    "сотни", "полтора", "полторы", "дважды", "трижды", "вдвое", "втрое",
}
NUM_STEMS = (
    "одиннадцат", "двенадцат", "тринадцат", "четырнадцат", "пятнадцат",
    "шестнадцат", "семнадцат", "восемнадцат", "девятнадцат", "двадцат",
    "тридцат", "сорок", "пятьдесят", "пятидесят", "шестьдесят", "шестидесят",
    "семьдесят", "семидесят", "восемьдесят", "восьмидесят", "девяност",
    "двест", "двухсот", "трист", "трехсот", "четырест", "пятьсот", "пятисот",
    "шестьсот", "семьсот", "восемьсот", "девятьсот", "тысяч", "миллион",
    "миллиард", "дюжин", "половин", "десятк",
)
MONEY_STEMS = (
    "рубл", "руб", "доллар", "бакс", "евро", "копе", "процент", "зарплат",
    "выручк", "прибыл", "доход", "аренд", "ипотек", "кредит", "долг",
    "стоимост", "бюджет", "лям", "косар",
)

# Слова, которые ставят что-то на кон. Без них строка - утверждение,
# с одним - повод досмотреть.
STAKES_EXACT = {
    "не", "ни", "нет", "никто", "никогда", "нигде", "ничего", "нельзя", "но",
    "вместо", "кроме", "только", "без", "против", "vs", "уже", "еще", "пока",
    "хватит", "стоп", "зря", "ложь", "лжи", "врут", "врал", "врала", "вру",
    "вранье", "боль", "болит", "навсегда", "наконец", "слил", "слила", "слили",
    "раньше", "теперь",
}
STAKES_STEMS = (
    "ошиб", "потер", "теря", "проигр", "провал", "уволи", "удал", "бесплат",
    "заплат", "переплат", "стоил", "стоит", "сэконом", "эконом", "запрет",
    "худш", "ненави", "правд", "секрет", "скрыт", "тайн", "укра", "обман",
    "развод", "проблем", "риск", "опасн", "жале", "сожале", "долж", "дорог",
    "денег", "деньг", "разори", "банкрот", "штраф", "выгор", "болез", "вред",
    "яд", "токсич", "страх", "боюсь", "боит", "перв", "единствен", "никак",
    "бросил", "бросила", "уволил", "сорвал",
)
STAKES_PHRASES = ("на самом деле", "пока не", "никто не", "больше не", "до сих пор")

# Начала, которые тратят первую секунду впустую.
WEAK_OPENERS = [
    "итак", "так", "ну", "ок", "окей", "привет", "всем привет", "приветик", "хай",
    "здравствуйте", "добрый", "ребят", "ребята", "друзья", "девочки", "девчонки",
    "дорогие", "сегодня", "короче", "честно", "слушайте", "давайте", "давай",
    "в этом", "в сегодняшнем", "я хочу", "хочу", "хотела", "хотел", "я решила",
    "я решил", "многие", "наверное", "наверняка", "знаете", "вы знали", "а вы",
    "вы когда", "ты когда", "как известно", "в общем", "кстати", "вот", "так вот",
    "всем", "есть такая", "есть такое", "у меня есть",
]

# Повелительные формы, которые заслуживают первого места.
_IMP_BASE = [
    "перестань", "прекрати", "брось", "забудь", "укради", "кради", "забирай",
    "забери", "сохрани", "сохраняй", "попробуй", "смотри", "посмотри", "глянь",
    "читай", "прочитай", "используй", "сделай", "делай", "пиши", "напиши",
    "отправь", "перешли", "бери", "возьми", "начни", "начинай", "удали",
    "проверь", "повтори", "запомни", "купи", "ешь", "пей", "выкинь", "выброси",
    "замени", "добавь", "убери", "откажись", "спроси", "поставь", "включи",
]
IMPERATIVES = set(_IMP_BASE) | {w + "те" for w in _IMP_BASE} | {
    "стоп", "хватит", "никогда", "всегда", "не"}

SECOND_PERSON = re.compile(
    r"\b(ты|тебя|тебе|тобой|твой|твоя|твое|твои|твоего|твоей|твоих|твоим|твоими"
    r"|вы|вас|вам|вами|ваш|ваша|ваше|ваши|вашего|вашей|ваших|вашим|вашими)\b")
SECOND_PERSON_VERB = re.compile(r"\b[а-я]{2,}(?:ешь|ишь)\b")
FIRST_PERSON = re.compile(
    r"\b(я|меня|мне|мной|мой|моя|мое|мои|моего|моей|моих|моим|мы|нас|нам|нами"
    r"|наш|наша|наше|наши|нашего|нашей|наших|нашим)\b")

DEALBREAKERS = [
    (re.compile(r"(?i)^\s*(?:стоп[!.,]?\s*)?(?:не листай|не пролистывай|не скролль|остановись)"),
     "Начало с «не листай». Просьба о внимании доказывает, что вы его ещё не заработали."),
    (re.compile(r"(?i)\b(?:в (?:этом|сегодняшнем) (?:видео|ролике|рилсе|посте)"
                r"|сегодня (?:я )?(?:хочу |хотела |хотел )?(?:расскажу|покажу|поговорим"
                r"|рассказать|показать|поговорить)|я (?:расскажу|покажу) вам)\b"),
     "Видео-преамбула. Удалите её и начните с результата."),
    (re.compile(r"(?i)^\s*(?:привет|всем привет|здравствуйте|добрый (?:день|вечер|утро)"
                r"|хай|приветики|приветствую)\b"),
     "Приветствие. В ленту никто не приходит, чтобы с ним поздоровались."),
    (HASHTAG_RE,
     "Хэштег в хуке. Хэштеги - внизу подписи, если вообще нужны."),
    (EMOJI_RE,
     "Эмодзи в хуке. В тексте на экране размера хука есть место для слов или для эмодзи, не для обоих."),
]


def clamp(n):
    return max(0.0, min(100.0, n))


def norm(text):
    return text.lower().replace("ё", "е")


def collapse_numbers(text):
    """«18 000», «18,000», «18.000» - одно число, когда его произносят."""
    return re.sub(r"(?<=\d)[ \u00a0\u202f,.](?=\d{3}\b)", "", text)


def words(text):
    return WORD_RE.findall(collapse_numbers(text))


def number_syllables(token):
    """Сколько слогов в числе вслух. Грубо: «восемнадцать тысяч» ~ 6."""
    digits = re.sub(r"\D", "", token)
    if not digits:
        return 0
    n = int(digits[:15])
    syl = 2 * sum(1 for d in digits if d != "0")
    if n >= 1000:
        syl += 2                      # тысяч
    if n >= 1_000_000:
        syl += 2                      # миллионов
    if "%" in token:
        syl += 3                      # процентов
    if any(c in token for c in "$₽€"):
        syl += 2                      # рублей / долларов
    return max(syl, 1)


def syllables(text):
    total = 0
    for w in words(text):
        if re.search(r"\d", w):
            total += number_syllables(w)
        elif w in ("$", "₽", "€", "%"):
            total += 2
        else:
            total += max(1, sum(1 for c in w.lower() if c in VOWELS))
    return total


def is_number_word(w):
    return w in NUM_EXACT or w.startswith(NUM_STEMS)


def is_money_word(w):
    return w.startswith(MONEY_STEMS)


def is_stake(w):
    return w in STAKES_EXACT or w.startswith(STAKES_STEMS)


def proper_names(text):
    """Слова с заглавной не в начале предложения: имена, бренды, города."""
    found = set()
    for m in re.finditer(r"\b[А-ЯЁA-Z][а-яёa-z]{2,}\b", text):
        before = text[:m.start()].rstrip()
        if not before or before[-1] in ".!?…:\"«":
            continue
        found.add(m.group(0))
    return found


def check_length(text, sps):
    """Хук должен прозвучать раньше, чем двинется палец. Около двух-трёх секунд."""
    n = len(words(text))
    syl = syllables(text)
    secs = syl / sps
    chars = len(text.strip())
    if 8 <= syl <= 20:
        score = 100.0
    elif syl < 8:
        score = clamp(100 - (8 - syl) * 10)
    else:
        score = clamp(100 - (syl - 20) * 6)
    if chars > 70:                       # две строки крупного текста на экране
        score -= 12
    return clamp(score), (f"{n} слов, {syl} слогов, {chars} симв., ~{secs:.1f} с вслух "
                          f"(норма 8-20 слогов)")


def check_specificity(text):
    """Одна конкретная вещь лучше трёх абстрактных."""
    nums = [n.strip() for n in NUMBER_RE.findall(collapse_numbers(text)) if n.strip()]
    propers = proper_names(text)
    low = [norm(w).strip("'’") for w in words(text)]
    spoken = [w for w in low if is_number_word(w) or is_money_word(w)]
    hits = len(nums) + len(propers) + len(spoken)
    score = 15.0 if hits == 0 else clamp(45 + hits * 30)
    found = ", ".join(nums[:2] + sorted(propers)[:2] + spoken[:2])
    return score, (f"{hits} маркер(ов) конкретики" + (f": {found}" if found else
                   " - ни числа, ни имени, нечего проверить"))


def check_stakes(text):
    """Напряжение, цена, отрицание. То, что зритель может потерять."""
    low_text = norm(text)
    w = [norm(x).strip("'’") for x in words(text)]
    markers = sorted({x for x in w if is_stake(x)})
    markers += [p for p in STAKES_PHRASES if p in low_text and p.split()[0] not in markers]
    if re.search(r"\d[\d\s]*\s?(?:₽|руб|\$|€)|[$€₽]\s?\d", text):
        markers.append("цена")
    n = len(set(markers))
    score = {0: 20.0, 1: 70.0}.get(n, 100.0)
    detail = f"{n} маркер(ов) напряжения" + (f": {', '.join(markers[:4])}" if markers else
                                             " - в этой строке ничего не стоит на кону")
    return clamp(score), detail


def check_frontload(text):
    """Самое интересное слово не может стоять девятым."""
    w = words(text)
    if not w:
        return 0.0, "пусто"
    low = [norm(x).strip("'’") for x in w]
    joined = " ".join(low[:3])
    penalty, hit_opener = 0, None
    for weak in WEAK_OPENERS:
        if low[0] == weak or joined == weak or joined.startswith(weak + " "):
            penalty, hit_opener = 30, weak
            break
    propers = proper_names(text)
    payload = None
    for i, token in enumerate(low):
        if (is_stake(token) or is_number_word(token) or is_money_word(token)
                or re.match(r"[$€₽]?\d", w[i]) or (i and w[i] in propers)):
            payload = i
            break
    if payload is None:
        base, where = 30.0, "в строке нет ни одного «цепляющего» слова"
    elif payload <= 2:
        base, where = 100.0, f"нагрузка на слове {payload + 1}"
    elif payload <= 5:
        base, where = 70.0, f"нагрузка на слове {payload + 1}, можно ближе к началу"
    else:
        base, where = 40.0, f"нагрузка на слове {payload + 1}, слишком поздно"
    detail = where + (f"; слабое начало «{hit_opener}»" if hit_opener else "")
    return clamp(base - penalty), detail


def check_address(text):
    """Обращено к одному зрителю или висит в воздухе."""
    low = norm(text)
    w = [norm(x).strip("'’") for x in words(text)]
    if SECOND_PERSON.search(low) or SECOND_PERSON_VERB.search(low):
        return 100.0, "обращение к зрителю"
    if w and w[0] in IMPERATIVES:
        return 90.0, f"начало с повелительного (\"{w[0]}\")"
    if FIRST_PERSON.search(low):
        return 70.0, "первое лицо, зритель не назван"
    return 35.0, "третье лицо, в комнате никого"


CHECKS = ["LENGTH", "SPECIFICITY", "STAKES", "FRONTLOAD", "ADDRESS"]
LABELS = {"LENGTH": "ДЛИНА", "SPECIFICITY": "КОНКРЕТИКА", "STAKES": "СТАВКА",
          "FRONTLOAD": "НАЧАЛО", "ADDRESS": "АДРЕСАТ"}
VERDICTS = {"STRONG": "СИЛЬНЫЙ", "OK": "НОРМ", "WEAK": "СЛАБЫЙ"}


def run(text, sps=5.0):
    results = {
        "LENGTH": check_length(text, sps),
        "SPECIFICITY": check_specificity(text),
        "STAKES": check_stakes(text),
        "FRONTLOAD": check_frontload(text),
        "ADDRESS": check_address(text),
    }
    flags = [msg for pattern, msg in DEALBREAKERS if pattern.search(text)]
    scores = [results[c][0] for c in CHECKS]
    # Самое слабое свойство ограничивает хук: одного провала хватает, чтобы
    # палец поехал дальше.
    overall = clamp(statistics.mean(scores) * 0.6 + min(scores) * 0.4 - len(flags) * 15)
    verdict = "STRONG" if overall >= 70 and min(scores) >= 55 and not flags else (
        "OK" if overall >= 50 else "WEAK")
    return results, overall, verdict, flags


def bar(score, width=24):
    filled = round(score / 100 * width)
    return "#" * filled + "." * (width - filled)


def render_one(text, results, overall, verdict, flags, out=sys.stdout):
    print("\nОЦЕНКА ХУКА", file=out)
    print("=" * 62, file=out)
    print(f"  «{text.strip()}»\n", file=out)
    for name in CHECKS:
        score, detail = results[name]
        print(f"  {LABELS[name]:<11} {bar(score)} {score:5.1f}", file=out)
        print(f"  {'':<11} {detail}", file=out)
    print("-" * 62, file=out)
    print(f"  {'ИТОГ':<11} {bar(overall)} {overall:5.1f}   {VERDICTS[verdict]}", file=out)
    for f in flags:
        print(f"\n  СТОП-ФАКТОР  {f}", file=out)
    if verdict != "STRONG":
        weakest = min(CHECKS, key=lambda c: results[c][0])
        print(f"\n  Самое слабое: {LABELS[weakest]}. Исправьте это и прогоните снова.", file=out)
    print("", file=out)


def render_table(rows, out=sys.stdout):
    print("\nРЕЙТИНГ ХУКОВ\n" + "=" * 78, file=out)
    for i, r in enumerate(rows, 1):
        mark = "->" if i == 1 else "  "
        hook = r["hook"] if len(r["hook"]) <= 60 else r["hook"][:57] + "..."
        print(f"{mark} {r['score']:5.1f} {VERDICTS[r['verdict']]:<8} {hook}", file=out)
        print(f"        слабее всего: {LABELS[r['weakest']]} "
              f"({r['checks'][r['weakest']]['score']:.0f})", file=out)
        for f in r["flags"]:
            print(f"        стоп-фактор: {f}", file=out)
    print("\nСнимайте верхний. Если верхний ниже 50, хука среди этих нет.\n", file=out)


def main():
    ap = argparse.ArgumentParser(description="Оценка хука рилса по пяти свойствам (RU).")
    ap.add_argument("input", nargs="?", default="-", help="файл, по хуку на строку, или -")
    ap.add_argument("--hook", help="оценить один хук из командной строки")
    ap.add_argument("--sps", type=float, default=5.0,
                    help="темп речи, слогов в секунду (по умолчанию 5.0)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.hook:
        lines = [args.hook]
    else:
        raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
        lines = [l.strip() for l in raw.splitlines() if l.strip()]
    if not lines:
        print("нечего оценивать", file=sys.stderr)
        sys.exit(2)

    payload = []
    for line in lines:
        results, overall, verdict, flags = run(line, args.sps)
        payload.append({
            "hook": line,
            "checks": {k: {"score": round(v[0], 1), "detail": v[1]} for k, v in results.items()},
            "weakest": min(CHECKS, key=lambda c: results[c][0]),
            "flags": flags,
            "score": round(overall, 1),
            "verdict": verdict,
        })

    if args.json:
        print(json.dumps(payload if len(payload) > 1 else payload[0], indent=2, ensure_ascii=False))
        return
    if len(payload) == 1:
        results, overall, verdict, flags = run(lines[0], args.sps)
        render_one(lines[0], results, overall, verdict, flags)
    else:
        render_table(sorted(payload, key=lambda r: -r["score"]))
    sys.exit(0 if max(p["score"] for p in payload) >= 70 else 1)


if __name__ == "__main__":
    main()
