#!/usr/bin/env python3
"""
caption.py - проверка подписи к посту и показ того, что видно в ленте до
«... ещё». Русская версия.

Инстаграм показывает в ленте около 125 символов подписи, остальное прячет за
тапом. Почти каждая неудачная подпись проваливается именно там: хук в третьем
предложении, первая строка - приветствие, или всё начинается с хэштега.
Скрипт печатает видимое окно рамкой, чтобы прочитать его глазами листающего
незнакомца, и проверяет то, что стоит проверять.

125 символов - приблизительно: реальная граница зависит от устройства, шрифта
и переносов. Поэтому нужен запас, а не подпись, подогнанная ровно под 125.
Русские слова длиннее английских, так что в те же 125 символов влезает меньше
мысли - режьте первую строку жёстче. Другую границу можно задать --truncate.

Отличия от английского оригинала:
  - хэштеги и упоминания на кириллице распознаются (оригинал видел только
    #latin и пропускал #веганство целиком);
  - призывы к действию русские («напиши СЛОВО», «сохрани», «в директ»,
    «ссылка в шапке»), английские тоже остаются;
  - поисковые фразы ищутся с учётом падежей: «веганские рецепты» находится
    в тексте «веганских рецептов» (грубое сравнение по основам);
  - мусорные теги дополнены русскими (#рекомендации, #хочуврек и т.п.).

Запуск
  python3 caption.py caption.txt
  python3 caption.py caption.txt --keywords "веганские рецепты,ужин без мяса"
  pbpaste | python3 caption.py -
  python3 caption.py caption.txt --json
"""

import argparse
import json
import re
import sys
import textwrap

LIMIT = 2200             # жёсткий лимит подписи в Инстаграме
TRUNCATE = 125           # примерно здесь лента обрезает до «... ещё»
HASHTAG_LIMIT = 5        # лимит на пост или рилс с 18.12.2025 (было 30)

HASHTAG_RE = re.compile(r"(?:^|\s)(#\w+)")
MENTION_RE = re.compile(r"(?:^|\s)(@[\w.]+)")
LINK_RE = re.compile(r"https?://\S+|\bwww\.\S+|\b[a-z0-9-]+\.(?:com|co|io|net|org|ai|app|ru|рф|me|link|bio)/\S*",
                     re.IGNORECASE)
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF☀-➿←-⇿️]")
CONCRETE_RE = re.compile(
    r"[$€₽]\s?\d|\b\d[\d\s,.]*\b|\b(?:два|две|три|четыре|пять|шесть|семь|восемь|девять"
    r"|десять|двадцать|тридцать|сорок|сто|тысяч\w*|миллион\w*)\b", re.IGNORECASE)

ASKS = [
    (re.compile(r"(?i)\b(?:напиши|напишите|пиши|пишите|оставь|оставьте)\s+(?:в комментари\w+\s+|в комменты\s+)?"
                r"(?:слово\s+)?[«\"]?[A-ZА-ЯЁ0-9+]{2,}\b|\bкомментарий\s+[«\"]?[A-ZА-ЯЁ]{2,}\b"
                r"|\bcomment (?:the word |\")?[A-Z0-9]{2,}\b"), "кодовое слово в комментариях"),
    (re.compile(r"(?i)\b(?:в директ|в личк\w|в лс|в личные сообщения|напиши(?:те)? мне|dm me|message me)\b"),
     "написать в директ"),
    (re.compile(r"(?i)\b(?:сохрани|сохраните|сохраняй|сохраняйте|save (?:this|it))\b"), "сохранить"),
    (re.compile(r"(?i)\b(?:перешли|перешлите|отправь|отправьте|поделись|поделитесь|share (?:this|it))\b"),
     "переслать"),
    (re.compile(r"(?i)\b(?:подпишись|подпишитесь|подписывайся|подписывайтесь|follow (?:me|for))\b"),
     "подписаться"),
    (re.compile(r"(?i)\bссылк\w* (?:в|во) (?:шапке|профиле|био|описании профиля)\b|\blink in (?:my )?bio\b"),
     "ссылка в шапке"),
    (re.compile(r"(?i)(?<!не )\b(?:листай|листайте|свайпай|свайпайте|жми|жмите|tap|swipe)\b"), "листать или нажать"),
    (re.compile(r"(?i)\b(?:а (?:ты|вы) как|расскажи(?:те)?|какой вариант|что выбер\w+|как (?:думаешь|думаете)"
                r"|tell me|which one)\b"), "ответить на вопрос"),
]

FILLER_TAGS = {
    "#viral", "#fyp", "#explore", "#explorepage", "#foryou", "#foryoupage", "#trending",
    "#instagood", "#love", "#follow", "#like4like", "#reels", "#reelsinstagram",
    "#viralreels", "#instadaily",
    "#рекомендации", "#реки", "#рек", "#хочуврек", "#хочувтоп", "#втоп", "#тренды",
    "#тренд", "#рилс", "#рилсы", "#рилз", "#инстаграм", "#лайк", "#лайки", "#подписка",
    "#взаимныеподписки", "#взаимныелайки", "#взаимнаяподписка", "#популярное",
    "#интересное", "#хочувпопулярное", "#топ",
}


def stem(word):
    w = word.lower().replace("ё", "е")
    return w if len(w) <= 4 else w[:max(4, len(w) - 2)]


def keyword_found(keyword, text):
    """Все основы ключевой фразы встречаются подряд (с допуском в одно слово)."""
    kws = [stem(w) for w in re.findall(r"[\wА-Яа-яЁё-]+", keyword)]
    if not kws:
        return False
    toks = [t.lower().replace("ё", "е") for t in re.findall(r"[\wА-Яа-яЁё-]+", text)]
    for i, t in enumerate(toks):
        if not t.startswith(kws[0]):
            continue
        j, ok = i, True
        for k in kws[1:]:
            window = toks[j + 1:j + 3]
            hit = next((n for n, x in enumerate(window) if x.startswith(k)), None)
            if hit is None:
                ok = False
                break
            j += hit + 1
        if ok:
            return True
    return False


def visible_window(text, cut):
    flat = text.strip()
    return flat if len(flat) <= cut else flat[:cut]


def render_box(window, truncated, out=sys.stdout, width=52):
    print("\n  ЧТО ВИДНО В ЛЕНТЕ", file=out)
    print("  +" + "-" * (width + 2) + "+", file=out)
    lines = []
    for raw in window.split("\n"):
        lines.extend(textwrap.wrap(raw, width) or [""])
    for line in lines[:8]:
        print(f"  | {line:<{width}} |", file=out)
    tail = "... ещё" if truncated else "(подпись влезает целиком)"
    print("  +" + "-" * (width + 2 - len(tail) - 2) + f" {tail} " + "+", file=out)


def analyse(text, cut=TRUNCATE, keywords=None):
    stripped = text.strip()
    chars = len(stripped)
    lines = stripped.split("\n")
    first_line = lines[0].strip() if lines else ""
    tags = HASHTAG_RE.findall(stripped)
    mentions = MENTION_RE.findall(stripped)
    links = LINK_RE.findall(stripped)
    emoji = EMOJI_RE.findall(stripped)
    window = visible_window(stripped, cut)
    truncated = chars > cut
    asks = [name for pattern, name in ASKS if pattern.search(stripped)]
    filler = [t for t in tags if t.lower() in FILLER_TAGS]
    keywords = [k.strip() for k in (keywords or []) if k.strip()]

    checks = []

    def add(name, status, detail):
        checks.append({"check": name, "status": status, "detail": detail})

    add("ДЛИНА", "FAIL" if chars > LIMIT else "PASS",
        f"{chars} / {LIMIT} символов" + (f", на {chars - LIMIT} больше лимита" if chars > LIMIT else ""))

    if not first_line:
        add("ПЕРВАЯ СТРОКА", "FAIL", "подпись начинается с пустой строки")
    elif first_line.startswith("#") or first_line.startswith("@"):
        add("ПЕРВАЯ СТРОКА", "FAIL",
            "начинается с хэштега или упоминания - единственное место, которое стоит целого предложения")
    elif re.match(r"(?i)^\s*(?:привет|всем привет|здравствуйте|добр\w+ (?:утро|день|вечер)|друзья|девочки|ребята"
                  r"|стоп\b|не листай|не пролистывай)", first_line):
        add("ПЕРВАЯ СТРОКА", "WARN", "начинается с приветствия, обращения к толпе или «не листай». "
            "В ленте это прочитают и пролистают")
    elif len(first_line) > cut:
        add("ПЕРВАЯ СТРОКА", "WARN",
            f"{len(first_line)} символов, обрежется на {cut} посреди мысли. "
            "Нормально, если обрыв - интрига, плохо, если это придаточное")
    else:
        add("ПЕРВАЯ СТРОКА", "PASS", f"{len(first_line)} символов, влезает целиком")

    n_concrete = len(CONCRETE_RE.findall(window))
    add("КОНКРЕТИКА В ХУКЕ", "PASS" if n_concrete else "WARN",
        f"{n_concrete} чисел или сумм в видимом окне"
        + ("" if n_concrete else " - до тапа нечего проверить"))

    if len(tags) > HASHTAG_LIMIT:
        add("ХЭШТЕГИ", "FAIL", f"{len(tags)} тегов, больше лимита Инстаграма ({HASHTAG_LIMIT}). "
                               "Теги после пятого не учитываются, а блок выглядит устаревшим")
    elif len(tags) == HASHTAG_LIMIT and filler:
        add("ХЭШТЕГИ", "WARN", f"{len(tags)} тегов, ровно лимит, и {len(filler)} из них пустые. "
                               "Потратьте пять на темы")
    elif filler:
        add("ХЭШТЕГИ", "WARN", f"{len(tags)} тегов, {len(filler)} пустых "
                               f"({', '.join(filler[:3])}). Они ничего не описывают")
    else:
        add("ХЭШТЕГИ", "PASS", f"{len(tags)} тег(ов)" + (f": {' '.join(tags)}" if tags else ""))

    if not tags:
        add("МЕСТО ТЕГОВ", "PASS", "тегов нет")
    elif any(re.search(r"(?:^|\s)" + re.escape(t) + r"\b", window) for t in tags):
        add("МЕСТО ТЕГОВ", "WARN", "хэштег внутри видимого окна - место в ленте потрачено на ярлык")
    else:
        add("МЕСТО ТЕГОВ", "PASS", "теги ниже обреза")

    add("ССЫЛКИ", "WARN" if links else "PASS",
        f"{len(links)} ссылк(и) в подписи, а подписи не кликабельны. Перенесите в шапку профиля или в директ"
        if links else "мёртвых ссылок в тексте нет")

    if len(asks) == 1:
        add("ОДИН ПРИЗЫВ", "PASS", f"один призыв: {asks[0]}")
    elif not asks:
        add("ОДИН ПРИЗЫВ", "WARN", "призыва нет. Решите, зачем этот пост")
    else:
        add("ОДИН ПРИЗЫВ", "WARN", f"{len(asks)} призыва ({', '.join(asks)}). Два призыва - то же, что ни одного")

    density = len(emoji) * 100 / max(chars, 1)
    add("ЭМОДЗИ", "WARN" if density > 4 else "PASS",
        f"{len(emoji)} эмодзи, {density:.1f} на 100 символов" + (" - читается как украшательство" if density > 4 else ""))

    if keywords:
        found = [k for k in keywords if keyword_found(k, stripped)]
        missing = [k for k in keywords if k not in found]
        in_window = [k for k in found if keyword_found(k, window)]
        status = "PASS" if not missing else ("WARN" if found else "FAIL")
        add("ПОИСКОВЫЕ ФРАЗЫ", status,
            f"{len(found)}/{len(keywords)} есть в тексте"
            + (f", {len(in_window)} в видимом окне" if found else "")
            + (f". Нет: {', '.join(missing)}" if missing else ""))

    fails = sum(1 for c in checks if c["status"] == "FAIL")
    warns = sum(1 for c in checks if c["status"] == "WARN")
    verdict = "FIX" if fails else ("REVIEW" if warns else "READY")
    return {
        "characters": chars, "limit": LIMIT, "truncate_at": cut,
        "visible": window, "truncated": truncated, "first_line_chars": len(first_line),
        "hashtags": tags, "mentions": mentions, "links": links, "emoji": len(emoji),
        "asks": asks, "checks": checks, "verdict": verdict,
    }


STATUS = {"PASS": "ОК", "WARN": "ВНИМ", "FAIL": "ОШИБ"}
VERDICT = {"FIX": "ИСПРАВИТЬ", "REVIEW": "ПРОВЕРИТЬ", "READY": "ГОТОВО"}


def render(a, out=sys.stdout):
    head = (f"ПРОВЕРКА ПОДПИСИ  ·  {a['characters']} / {a['limit']} симв.  ·  "
            f"хэштегов: {len(a['hashtags'])}  ·  призывов: {len(a['asks'])}")
    print("\n" + head, file=out)
    print("=" * max(len(head), 62), file=out)
    render_box(a["visible"], a["truncated"], out=out)
    print("", file=out)
    for c in a["checks"]:
        print(f"  {STATUS[c['status']]:<5} {c['check']:<18} {c['detail']}", file=out)
    print("-" * max(len(head), 62), file=out)
    print(f"  ВЕРДИКТ  {VERDICT[a['verdict']]}\n", file=out)


def main():
    ap = argparse.ArgumentParser(description="Проверка подписи для Инстаграма (RU).")
    ap.add_argument("input", nargs="?", default="-", help="файл подписи или - для stdin")
    ap.add_argument("--truncate", type=int, default=TRUNCATE,
                    help=f"сколько символов видно до «... ещё» (по умолчанию {TRUNCATE})")
    ap.add_argument("--keywords", default="", help="поисковые фразы через запятую")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    a = analyse(raw, cut=args.truncate, keywords=args.keywords.split(","))
    if args.json:
        print(json.dumps(a, indent=2, ensure_ascii=False))
    else:
        render(a)
    sys.exit(0 if a["verdict"] == "READY" else 1)


if __name__ == "__main__":
    main()
