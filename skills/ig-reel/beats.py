#!/usr/bin/env python3
"""
beats.py - превращает сценарий рилса в раскадровку по времени до съёмки.
Русская версия.

Оценивает, сколько звучит каждая строка, складывает таймкоды и отмечает
четыре вещи, которые убивают рилс на монтаже: хук длиннее трёх секунд, бит
настолько длинный, что зритель успевает уйти, серия строк без единой
конкретики, и отсутствие петли (последняя строка не возвращает к первой).

Главное отличие от английского оригинала: время считается по СЛОГАМ, а не по
словам. Русские слова в среднем длиннее английских, и «слов в минуту»
систематически врёт. Слогов в русском слове ровно столько, сколько гласных,
так что счёт точный. Числа («18 000», «30%», «500 ₽») переводятся в
примерное число слогов вслух.

Темп по умолчанию - 5 слогов в секунду: бодрая разговорная речь. Замерьте себя:
прочитайте сценарий вслух с секундомером, посчитайте гласные, разделите.
Обычно выходит от 4 до 6. Можно задать и по-старому, словами: --wpm.

Запуск
  python3 beats.py script.txt
  python3 beats.py script.txt --target 30
  python3 beats.py script.txt --sps 5.6 --target 45
  python3 beats.py script.txt --wpm 130
  pbpaste | python3 beats.py -
  python3 beats.py script.txt --json
"""

import argparse
import json
import re
import sys

VOWELS = set("аеёиоуыэюяaeiouy")
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9$€₽%'’-]+")
SENT_RE = re.compile(r"[^.!?…]+[.!?…]*")
CONCRETE_RE = re.compile(
    r"[$€₽]\s?\d|\b\d[\d\s.,]*\b|\b(?:ноль|два|две|три|четыре|пять|шесть|семь|восемь"
    r"|девять|десять|двадцать|тридцать|сорок|пятьдесят|сто|тысяч\w*|миллион\w*)\b",
    re.IGNORECASE)
STOPWORDS = {
    "и", "а", "но", "или", "если", "то", "в", "во", "на", "с", "со", "к", "ко", "по",
    "за", "из", "от", "до", "для", "у", "о", "об", "про", "что", "это", "этот", "эта",
    "как", "так", "не", "ни", "да", "нет", "же", "бы", "ли", "вот", "ну", "я", "мы",
    "ты", "вы", "он", "она", "они", "оно", "мой", "моя", "мои", "твой", "ваш", "наш",
    "меня", "мне", "тебя", "тебе", "вас", "вам", "нас", "нам", "его", "ее", "их",
    "был", "была", "было", "были", "есть", "будет", "уже", "еще", "все", "всё", "весь",
    "один", "одна", "одно", "тут", "там", "здесь", "когда", "потом", "очень", "только",
}

HOOK_WINDOW = 3.0        # секунды. Дальше палец уже всё решил.
MAX_BEAT = 4.0           # секунды на одну мысль без смены картинки.
ABSTRACT_RUN = 3         # битов подряд без ничего проверяемого.


def collapse_numbers(text):
    return re.sub(r"(?<=\d)[ \u00a0\u202f,.](?=\d{3}\b)", "", text)


def words(text):
    return WORD_RE.findall(collapse_numbers(text))


def number_syllables(token):
    digits = re.sub(r"\D", "", token)
    if not digits:
        return 0
    n = int(digits[:15])
    syl = 2 * sum(1 for d in digits if d != "0")
    if n >= 1000:
        syl += 2
    if n >= 1_000_000:
        syl += 2
    if "%" in token:
        syl += 3
    if any(c in token for c in "$₽€"):
        syl += 2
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


def stem(w):
    """Грубая основа для поиска петли: «рублей» и «рубля» - одно слово."""
    w = w.lower().replace("ё", "е")
    if re.search(r"\d", w):
        return re.sub(r"\D", "", w)
    return w[:5] if len(w) > 5 else w


def pretty(token):
    """Вернуть разделитель тысяч для вывода: 180000 -> 180 000."""
    return re.sub(r"(\d)(?=(\d{3})+(?!\d))", r"\1 ", token)


def tc(seconds):
    m, s = divmod(seconds, 60)
    return f"{int(m)}:{s:04.1f}"


class Rate:
    """Темп: по слогам (по умолчанию) или по словам, если задан --wpm."""
    def __init__(self, sps=5.0, wpm=None):
        self.sps, self.wpm = sps, wpm

    def seconds(self, text):
        if self.wpm:
            return len(words(text)) / (self.wpm / 60.0)
        return syllables(text) / self.sps

    def units_for(self, secs):
        if self.wpm:
            return f"{int(secs * self.wpm / 60)} слов"
        n = int(secs * self.sps)
        return f"{n} слогов (~{max(1, round(n / 2.4))} слов)"

    def label(self):
        return f"{self.wpm:g} слов/мин" if self.wpm else f"{self.sps:g} слог/с"


def split_beats(raw, rate):
    """Одна строка - один бит, если строка не слишком длинная для одного."""
    beats = []
    for line in [l.strip() for l in raw.splitlines()]:
        if not line:
            continue
        if rate.seconds(line) <= MAX_BEAT * 1.5:
            beats.append(line)
            continue
        parts = [p.strip() for p in SENT_RE.findall(line) if p.strip()]
        buf = ""
        for part in parts:
            candidate = (buf + " " + part).strip()
            if buf and rate.seconds(candidate) > MAX_BEAT:
                beats.append(buf)
                buf = part
            else:
                buf = candidate
        if buf:
            beats.append(buf)
    return beats


def analyse(raw, rate, target=None):
    beats = split_beats(raw, rate)
    if not beats:
        return None

    rows, clock = [], 0.0
    for i, text in enumerate(beats):
        dur = rate.seconds(text)
        rows.append({
            "n": i + 1, "start": round(clock, 2), "dur": round(dur, 2),
            "words": len(words(text)), "syllables": syllables(text), "text": text,
            "concrete": len(CONCRETE_RE.findall(text)), "label": "", "flags": [],
        })
        clock += dur
    total = clock

    for r in rows:
        if r["n"] == 1 or r["start"] + r["dur"] <= HOOK_WINDOW:
            r["label"] = "ХУК"
    rows[-1]["label"] = "ПРИЗЫВ" if rows[-1]["label"] != "ХУК" else "ХУК/ПРИЗЫВ"
    half = total / 2
    for r in rows:
        if not r["label"] and r["start"] <= half < r["start"] + r["dur"]:
            r["label"] = "СЕРЕДИНА"

    notes = []
    if rows[0]["dur"] > HOOK_WINDOW:
        rows[0]["flags"].append(f"хук звучит {rows[0]['dur']:.1f} с, дольше {HOOK_WINDOW:.0f} с")
        notes.append(f"Бит 1 звучит {rows[0]['dur']:.1f} с. Сократите до "
                     f"{rate.units_for(HOOK_WINDOW)}, иначе хук прозвучит после того, "
                     "как решение уже принято.")
    if rows[0]["concrete"] == 0:
        notes.append("В бите 1 нет ни числа, ни суммы. Хуки без проверяемой конкретики "
                     "пролистывают первыми.")

    for r in rows:
        if r["dur"] > MAX_BEAT:
            r["flags"].append(f"{r['dur']:.1f} с на одном бите")
    long_beats = [r["n"] for r in rows if r["dur"] > MAX_BEAT]
    if long_beats:
        notes.append(f"Бит(ы) {', '.join(map(str, long_beats))} длиннее {MAX_BEAT:.0f} с. "
                     "Разбейте строку или смените картинку внутри неё. "
                     "Статичный кадр - то место, где уходят.")

    run, start = 0, None
    for r in rows:
        if r["concrete"] == 0:
            run += 1
            start = start if start is not None else r["n"]
            if run == ABSTRACT_RUN:
                notes.append(f"В битах {start}-{r['n']} нет ничего конкретного. "
                             "Поставьте в один из них число, сумму или имя.")
        else:
            run, start = 0, None

    first_words = [w for w in words(rows[0]["text"]) if w.lower() not in STOPWORDS]
    last_stems = {stem(w) for w in words(rows[-1]["text"]) if w.lower() not in STOPWORDS}
    loop = sorted({w for w in first_words if stem(w) in last_stems and len(stem(w)) >= 3})
    if loop:
        notes.append(f"Петля: последний бит повторяет «{', '.join(pretty(w) for w in loop[:3])}» из хука. "
                     "Повторные просмотры - бесплатный охват.")
    else:
        notes.append("Петли нет. Последний бит не делит с хуком ни одного слова, видео "
                     "заканчивается плоско. Эхо одного слова из бита 1 - самый дешёвый повтор.")

    if target:
        delta = total - target
        if abs(delta) <= target * 0.1:
            notes.append(f"Длина в цель ({total:.1f} с при цели {target:g} с).")
        elif delta > 0:
            notes.append(f"На {delta:.1f} с длиннее цели. Вырежьте около {rate.units_for(delta)}.")
        else:
            notes.append(f"На {-delta:.1f} с короче цели. Добавьте около "
                         f"{rate.units_for(-delta)} или снимайте коротко. Коротко обычно правильно.")

    return {
        "rate": rate.label(), "target": target,
        "total_seconds": round(total, 2),
        "total_words": sum(r["words"] for r in rows),
        "total_syllables": sum(r["syllables"] for r in rows),
        "beats": rows, "notes": notes,
    }


def render(a, out=sys.stdout):
    head = (f"РАСКАДРОВКА  ·  {a['total_words']} слов, {a['total_syllables']} слогов  ·  "
            f"~{a['total_seconds']:.1f} с при {a['rate']}"
            + (f"  ·  цель {a['target']:g} с" if a["target"] else ""))
    print("\n" + head, file=out)
    print("=" * max(len(head), 72), file=out)
    for r in a["beats"]:
        label = f"{r['label']:<11}" if r["label"] else " " * 11
        print(f"  {tc(r['start'])}  {r['dur']:4.1f}с  {label}{r['text']}", file=out)
        for f in r["flags"]:
            print(f"  {'':>6}  {'':>5}  {'':<11}^ {f}", file=out)
    print("-" * max(len(head), 72), file=out)
    for n in a["notes"]:
        print(f"  - {n}", file=out)
    print("", file=out)


def main():
    ap = argparse.ArgumentParser(description="Раскадровка сценария рилса по времени (RU).")
    ap.add_argument("input", nargs="?", default="-", help="файл сценария или - для stdin")
    ap.add_argument("--sps", type=float, default=5.0,
                    help="темп, слогов в секунду (по умолчанию 5.0)")
    ap.add_argument("--wpm", type=float, help="темп в словах в минуту (вместо --sps)")
    ap.add_argument("--target", type=float, help="целевая длина в секундах")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    a = analyse(raw, Rate(sps=args.sps, wpm=args.wpm), target=args.target)
    if not a:
        print("пустой сценарий", file=sys.stderr)
        sys.exit(2)
    if args.json:
        print(json.dumps(a, indent=2, ensure_ascii=False))
    else:
        render(a)
    sys.exit(0)


if __name__ == "__main__":
    main()
