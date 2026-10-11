#!/usr/bin/env python3
"""
detect.py - панель из пяти проверок: насколько черновик похож на машинный.
Русская версия.

Что это: пять локальных эвристик по мотивам сигналов, на которые смотрят
публичные детекторы: разброс длины предложений, конкретика, штампы,
типографский отпечаток и живость голоса. Всё считается на вашей машине,
ничего никуда не отправляется.

Чем это НЕ является: GPTZero, Originality, Copyleaks, Winston, Turnitin или
любой русскоязычный антиплагиат. Их API не вызываются, их вердикт не
обещается. Скрипт ловит то, на что они все смотрят, поэтому исправления
обычно двигают и их цифры, но честное утверждение - только это.

Отличия от английского оригинала:
  - слова считаются по кириллице (оригинальная регулярка видела только латиницу
    и на русском тексте выдавала «слишком коротко» на всё);
  - в VOICE вместо английских сокращений (don't, it's) - разговорные маркеры:
    частицы «ну», «же», «ведь», «типа», «кстати» и скобочки-смайлы «)))»;
  - в FINGERPRINT длинное тире весит меньше: в русском это законный знак, а не
    только примета модели. В режиме --typography literary тире и «ёлочки» не
    штрафуются вовсе.

Каждая проверка - ЧЕЛОВЕЧНОСТЬ от 0 до 100. Больше - лучше.

Запуск
  python3 detect.py draft.txt
  pbpaste | python3 detect.py -
  python3 detect.py draft.txt --json
  python3 detect.py before.txt after.txt         # сравнить два черновика
  python3 detect.py draft.txt --typography literary
"""

import argparse
import json
import os
import re
import statistics
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
LEX = os.path.join(HERE, "slop.json")
sys.path.insert(0, HERE)
from humanize import compile_entry  # noqa: E402  (тот же разбор словаря, что и при чистке)

SENT_RE = re.compile(r"[^.!?…\n]+[.!?…]*")
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)?")
NUMBERS = re.compile(r"\b\d[\d\s,.]*%?|[$€₽]\s?\d|\d\s?(?:₽|руб)")
PRONOUNS = re.compile(
    r"\b(?:я|меня|мне|мной|мой|моя|моё|мое|мои|моего|моей|моих|мы|нас|нам|нами|наш|наша"
    r"|наше|наши|ты|тебя|тебе|тобой|твой|твоя|твоё|твое|твои|вы|вас|вам|вами|ваш|ваша"
    r"|ваше|ваши)\b", re.IGNORECASE)
COLLOQUIAL = re.compile(
    r"\b(?:ну|вот|же|ж|ведь|типа|короче|кстати|блин|прям|прямо|реально|вообще|честно"
    r"|капец|ваще|щас|чё|че|норм|ок|окей|ага|ой|ох|эх|походу|вроде|наверно|мда|хах"
    r"|хаха|лол|имхо|кароч|чуть-чуть|по-моему)\b", re.IGNORECASE)
SMILEY = re.compile(r"(?<![(\d])\)+")


def clamp(n):
    return max(0.0, min(100.0, n))


def scale(value, human, machine):
    """value -> 0..100, где human -> 100, machine -> 0."""
    if human == machine:
        return 50.0
    return clamp((value - machine) / (human - machine) * 100)


def sentences(text):
    return [s.strip() for s in SENT_RE.findall(text) if len(s.split()) > 2]


def words(text):
    return WORD_RE.findall(text)


def proper_names(text):
    found = set()
    for m in re.finditer(r"\b[А-ЯЁA-Z][а-яёa-z]{2,}\b", text):
        before = text[:m.start()].rstrip()
        if not before or before[-1] in ".!?…:\"«\n-":
            continue
        found.add(m.group(0))
    return found


def check_burstiness(text):
    """Люди сильно меняют длину предложений. Модели пишут ровно."""
    lens = [len(s.split()) for s in sentences(text)]
    if len(lens) < 4:
        return 50.0, "слишком коротко, чтобы судить"
    mean = statistics.mean(lens)
    cv = statistics.pstdev(lens) / mean if mean else 0
    return scale(cv, human=0.70, machine=0.22), \
        f"разброс {cv:.2f} по {len(lens)} предложениям (норма 0.55+)"


def check_specificity(text):
    """Числа, имена, названия. Штампы абстрактны."""
    w = words(text)
    if len(w) < 25:
        return 50.0, "слишком коротко, чтобы судить"
    hits = len(NUMBERS.findall(text)) + len(proper_names(text))
    density = hits * 100 / len(w)
    return scale(density, human=6.0, machine=0.5), \
        f"{hits} маркеров конкретики, {density:.1f} на 100 слов (норма 4+)"


def check_slop(text, lex):
    """Плотность штампов по словарю."""
    w = words(text)
    if not w:
        return 50.0, "пусто"
    hits, found = 0, []
    scratch = text
    # Длинные записи первыми и с вымарыванием найденного, чтобы «важно отметить, что»
    # не считалось ещё раз как «важно отметить,».
    for entry in sorted(lex["words"] + lex["phrases"], key=lambda e: len(e["find"]), reverse=True):
        pattern, _ = compile_entry(entry)
        n = len(pattern.findall(scratch))
        if n:
            hits += n
            found.append(entry["find"])
            scratch = pattern.sub(" \x00 ", scratch)
    density = hits * 100 / len(w)
    detail = f"{hits} штампов, {density:.1f} на 100 слов"
    if found:
        detail += " (" + ", ".join(sorted(found)[:4]) + (", ..." if len(found) > 4 else "") + ")"
    return scale(density, human=0.0, machine=4.0), detail


def check_fingerprint(text, typography):
    """Символы, которых не даёт клавиатура телефона."""
    invisible = sum(1 for c in text if unicodedata.category(c) == "Cf")
    em = text.count("—")
    curly = sum(text.count(c) for c in "‘’“”„")
    guil = sum(text.count(c) for c in "«»")
    ellip = text.count("…")
    nbsp = sum(text.count(c) for c in "\u00a0\u202f\u2009")
    if typography == "literary":
        total = invisible * 4 + curly + nbsp
    else:
        total = invisible * 4 + em * 1 + curly + guil * 0.5 + ellip + nbsp
    per1k = total * 1000 / max(len(text), 1)
    detail = (f"{invisible} невидимых, {em} длинных тире, {guil} ёлочек, {curly} англ. кавычек, "
              f"{ellip} многоточий-символов, {nbsp} неразрывных пробелов")
    return scale(per1k, human=0.0, machine=12.0), detail


def check_voice(text, lex):
    """Разговорность, лицо, и формы, в которые модели скатываются по умолчанию."""
    w = words(text)
    if len(w) < 25:
        return 50.0, "слишком коротко, чтобы судить"
    per100 = 100 / len(w)
    colloquial = (len(COLLOQUIAL.findall(text)) + len(SMILEY.findall(text))) * per100
    person = len(PRONOUNS.findall(text)) * per100
    tells, names = 0, []
    for s in lex["structures"]:
        try:
            n = len(re.compile(s["regex"], re.MULTILINE).findall(text))
        except re.error:
            continue
        if n:
            tells += n
            names.append(s["id"])
    bullets = [len(b.split()) for b in re.findall(r"(?m)^\s*[-*•—]\s+(.+)$", text)]
    uniform = len(bullets) >= 3 and statistics.pstdev(bullets) < 1.6
    score = (scale(colloquial, human=3.0, machine=0.0) * 0.35
             + scale(person, human=6.0, machine=1.0) * 0.35
             + clamp(100 - tells * 22) * 0.30)
    if uniform:
        score -= 12
        names.append("uniform-bullets")
    detail = (f"{colloquial:.1f} разговорных маркеров, {person:.1f} личных местоимений "
              f"на 100 слов, {tells} структурных примет")
    if names:
        detail += " [" + ", ".join(names[:4]) + "]"
    return clamp(score), detail


CHECKS = ["BURSTINESS", "SPECIFICITY", "SLOP DENSITY", "FINGERPRINT", "VOICE"]
LABELS = {"BURSTINESS": "РИТМ", "SPECIFICITY": "КОНКРЕТИКА", "SLOP DENSITY": "ШТАМПЫ",
          "FINGERPRINT": "ОТПЕЧАТОК", "VOICE": "ГОЛОС"}
VERDICTS = {"PASS": "ПРОШЁЛ", "REVIEW": "ПРОВЕРИТЬ", "FLAGGED": "ПОМЕЧЕН"}


def run(text, lex, typography="phone"):
    results = {
        "BURSTINESS": check_burstiness(text),
        "SPECIFICITY": check_specificity(text),
        "SLOP DENSITY": check_slop(text, lex),
        "FINGERPRINT": check_fingerprint(text, typography),
        "VOICE": check_voice(text, lex),
    }
    scores = [results[c][0] for c in CHECKS]
    # Самая слабая проверка тянет вердикт вниз: детектору хватает одного сигнала.
    overall = statistics.mean(scores) * 0.6 + min(scores) * 0.4
    verdict = "PASS" if overall >= 70 and min(scores) >= 55 else (
        "REVIEW" if overall >= 50 else "FLAGGED")
    return results, overall, verdict


def bar(score, width=24):
    filled = round(score / 100 * width)
    return "#" * filled + "." * (width - filled)


def render(results, overall, verdict, label=None, out=sys.stdout):
    title = "ПАНЕЛЬ ДЕТЕКЦИИ ИИ" + (f"  -  {label}" if label else "")
    print("\n" + title, file=out)
    print("=" * max(len(title), 62), file=out)
    for name in CHECKS:
        score, detail = results[name]
        print(f"  {LABELS[name]:<12} {bar(score)} {score:5.1f}", file=out)
        print(f"  {'':<12} {detail}", file=out)
    print("-" * 62, file=out)
    print(f"  {'ЧЕЛОВЕЧНОСТЬ':<12} {bar(overall)} {overall:5.1f}   {VERDICTS[verdict]}", file=out)
    if verdict != "PASS":
        weakest = min(CHECKS, key=lambda c: results[c][0])
        print(f"\n  Самый слабый сигнал: {LABELS[weakest]}. Начните с него.", file=out)
    print("", file=out)


def main():
    ap = argparse.ArgumentParser(description="Насколько текст похож на машинный (RU).")
    ap.add_argument("input", nargs="?", default="-", help="файл или - для stdin")
    ap.add_argument("compare", nargs="?", help="второй файл, для сравнения до/после")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--typography", choices=["phone", "literary"], default="phone")
    ap.add_argument("--lexicon", default=LEX)
    args = ap.parse_args()

    lex = json.load(open(args.lexicon, encoding="utf-8"))
    read = lambda p: sys.stdin.read() if p == "-" else open(p, encoding="utf-8").read()
    targets = [(args.input, read(args.input))]
    if args.compare:
        targets.append((args.compare, read(args.compare)))

    payload = []
    for name, text in targets:
        results, overall, verdict = run(text, lex, args.typography)
        payload.append({
            "source": name,
            "checks": {k: {"score": round(v[0], 1), "detail": v[1]} for k, v in results.items()},
            "human_score": round(overall, 1),
            "verdict": verdict,
        })

    if args.json:
        print(json.dumps(payload if args.compare else payload[0], indent=2, ensure_ascii=False))
        return
    for (name, text), p in zip(targets, payload):
        results, overall, verdict = run(text, lex, args.typography)
        render(results, overall, verdict, label=os.path.basename(name) if args.compare else None)
    if args.compare:
        a, b = payload
        delta = b["human_score"] - a["human_score"]
        print(f"  {a['human_score']:.1f} {VERDICTS[a['verdict']]}  ->  "
              f"{b['human_score']:.1f} {VERDICTS[b['verdict']]}   ({delta:+.1f})\n")
    sys.exit(0 if payload[-1]["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
