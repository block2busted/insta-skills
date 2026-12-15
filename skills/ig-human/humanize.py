#!/usr/bin/env python3
"""
humanize.py - убирает машинный отпечаток из черновика. Русская версия.

Три прохода, по порядку:

  1. НЕВИДИМОЕ    удалить или нормализовать символы, которых не даёт обычная
                  клавиатура: zero-width, word joiner, мягкие переносы, BOM,
                  теговые символы Unicode, неразрывные и узкие пробелы.
  2. ТИПОГРАФИКА  два режима (--typography):
                  phone (по умолчанию, для Инстаграма) - как набирают с телефона:
                    «—» -> « - » (тире остаётся тире, грамматика не ломается),
                    «ёлочки» и “лапки” -> прямые кавычки, … -> ...
                  literary - для сайта, статьи, книги: длинное тире и ёлочки
                    остаются (это норма русской типографики), английские
                    кавычки переводятся в «ёлочки», трогаются только невидимые.
  3. СЛОВАРЬ      замена штампов из slop.json с учётом морфологии: у
                  прилагательных и глаголов меняется основа, окончание
                  сохраняется («ключевую роль» -> «основную роль»). Регистр
                  сохраняется, ссылки не трогаются. Слова с "auto": false
                  («идеальный», «оптимальный», «осуществлять») не меняются,
                  а попадают в раздел «Проверь сам»: у них есть нормальное
                  значение («идеальный газ»), и слепая замена портит смысл.

ВАЖНОЕ ОТЛИЧИЕ ОТ ОРИГИНАЛА. Английская версия заменяет длинное тире на
запятую. В русском тире - обязательный знак («Москва — столица»), и запятая на
его месте ломает предложение. Поэтому здесь тире заменяется на дефис с
пробелами, как его и набирают с телефона, или не трогается вовсе.

Структурные приметы («это не просто X, это Y», тройки, канцелярит, стены
хэштегов) ПОМЕЧАЮТСЯ, но не переписываются: чтобы поменять форму предложения,
нужно суждение, а это работа модели, а не регулярки.

Запуск
  python3 humanize.py draft.txt
  python3 humanize.py draft.txt --report
  python3 humanize.py draft.txt --typography literary --report
  pbpaste | python3 humanize.py - --report
  python3 humanize.py draft.txt --json
  python3 humanize.py draft.txt -o clean.txt
"""

import argparse
import json
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
LEX = os.path.join(HERE, "slop.json")

URL_RE = re.compile(r"https?://\S+|www\.\S+|\S+@\S+\.\S+")
SENT_RE = re.compile(r"[^.!?…\n]+[.!?…]*")

ADJ_HARD = r"(?:ыми|ого|ому|ый|ой|ая|ое|ые|ым|ом|ую|ых|о|а|ы)"
ADJ_SOFT = r"(?:ими|его|ему|ий|ая|ее|ие|им|ем|ую|их|ей|е)"
SOFT_TO_HARD = {"ими": "ыми", "его": "ого", "ему": "ому", "ий": "ый", "ая": "ая",
                "ее": "ое", "ие": "ые", "им": "ым", "ем": "ом", "ую": "ую",
                "их": "ых", "ей": "ой", "е": "о"}


def load_lexicon(path=LEX):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _cp(spec):
    if "-" in spec:
        a, b = spec.split("-")
        return (int(a[2:], 16), int(b[2:], 16))
    return int(spec[2:], 16)


def yo(pattern):
    """«е» в образце совпадает и с «ё», и наоборот."""
    return pattern.replace("ё", "е").replace("е", "[её]")


def _match_case(src, repl):
    if not repl:
        return repl
    if src.isupper() and len(src) > 1:
        return repl.upper()
    if src[0].isupper():
        return repl[0].upper() + repl[1:]
    return repl


def compile_entry(entry):
    """Вернуть (regex, функцию замены) для записи словаря."""
    mode = entry.get("mode", "exact")
    find, repl = entry["find"], entry["replace"]
    if mode == "regex":
        pattern = re.compile(r"\b" + yo(find) + r"\b", re.IGNORECASE)
        return pattern, lambda m: _match_case(m.group(0), m.expand(repl))
    if mode in ("adj", "adj_soft", "stem"):
        tail = {"adj": ADJ_HARD, "adj_soft": ADJ_SOFT, "stem": r"[а-яё]*"}[mode]
        pattern = re.compile(r"\b(" + yo(re.escape(find)) + r")(" + tail + r")\b", re.IGNORECASE)

        def sub(m, repl=repl, mode=mode):
            ending = m.group(2)
            if mode == "adj_soft":
                ending = SOFT_TO_HARD.get(ending.lower(), ending)
            return _match_case(m.group(1), repl) + ending
        return pattern, sub
    body = yo(re.escape(find)).replace(r"\ ", r"\s+")
    lead = r"\b" if find[:1].isalnum() else ""
    trail = r"\b" if find[-1:].isalnum() else ""
    pattern = re.compile(lead + body + trail, re.IGNORECASE)
    return pattern, lambda m: _match_case(m.group(0), repl)


def protect_urls(text):
    found = []

    def stash(m):
        found.append(m.group(0))
        return f"\x00URL{len(found) - 1}\x00"
    return URL_RE.sub(stash, text), found


def restore_urls(text, found):
    for i, url in enumerate(found):
        text = text.replace(f"\x00URL{i}\x00", url)
    return text


def pass_invisible(text, lex):
    hits = []
    for entry in lex["invisible"]:
        cp = _cp(entry["cp"])
        if isinstance(cp, tuple):
            pattern = "[" + re.escape(chr(cp[0])) + "-" + re.escape(chr(cp[1])) + "]"
        else:
            pattern = re.escape(chr(cp))
        n = len(re.findall(pattern, text))
        if n:
            hits.append({"name": entry["cp"] + " " + entry["name"], "count": n,
                         "action": entry["action"]})
            text = re.sub(pattern, "" if entry["action"] == "delete" else " ", text)
    stray = [c for c in text if unicodedata.category(c) == "Cf" and c != "\x00"]
    if stray:
        hits.append({"name": "прочие невидимые символы форматирования", "count": len(stray),
                     "action": "delete"})
        text = "".join(c for c in text if unicodedata.category(c) != "Cf" or c == "\x00")
    return text, hits


def pass_typographic(text, lex, mode):
    hits = []
    for entry in lex["typographic"][mode]:
        ch = entry["from"]
        n = text.count(ch)
        if not n:
            continue
        hits.append({"name": f"{ch} {entry['name']}", "count": n,
                     "to": entry["to"].strip() or "(пробел)"})
        if ch == "—":
            text = re.sub(r"(?m)^([ \t]*)—[ \t]*", r"\1- ", text)   # реплика / пункт списка
            text = re.sub(r"(?<=\d)\s*—\s*(?=\d)", "-", text)          # 5—10
            text = re.sub(r"[ \t]*—[ \t]*", " - ", text)               # всё остальное
        elif ch == "–":
            text = re.sub(r"(?<=\d)\s*–\s*(?=\d)", "-", text)
            text = re.sub(r"[ \t]+–[ \t]+", " - ", text)
            text = text.replace("–", "-")
        else:
            text = text.replace(ch, entry["to"])
    return text, hits


def pass_lexical(text, lex):
    """Замена штампов. Длинные записи первыми, чтобы фразы выигрывали у слов."""
    hits = []
    entries = sorted(lex["phrases"] + lex["words"], key=lambda e: len(e["find"]), reverse=True)
    for entry in entries:
        pattern, sub = compile_entry(entry)
        found = [m.group(0) for m in pattern.finditer(text)]
        if not found:
            continue
        hit = {"find": entry["find"], "replace": entry["replace"] or "(удалено)",
               "count": len(found), "family": entry["family"]}
        if not entry.get("auto", True):
            hit.update(auto=False, seen=sorted(set(found))[:3], why=entry.get("why", ""))
            hits.append(hit)
            continue
        hits.append(hit)
        text = pattern.sub(sub, text)
    # Уборка после удалений: удалённый оборот оставляет висящую пунктуацию.
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"(?m)^[ \t]*(?:[,.;:!]+[ \t]*)+", "", text)
    text = re.sub(r"(?m)^[ \t](?=\S)", "", text)
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    text = re.sub(r",\s*([,.;:!?])", r"\1", text)
    text = text.replace("...", "\x00ELL\x00")
    text = re.sub(r"\.\s*\.+", ".", text)
    text = re.sub(r"([!?])\s*\.", r"\1", text)
    text = text.replace("\x00ELL\x00", "...")
    text = re.sub(r"(?<=[.!?]) ([,;:])", "", text)
    text = re.sub(r"(?m)^[ \t]+$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Замена слова могла поставить гласную после предлога «о»: «о основной» -> «об основной».
    text = re.sub(r"(?<![\w-])([оО]) (?=[аоуэиыАОУЭИЫ])", r"\1б ", text)
    return text, hits


def scan_structures(text, lex):
    flags = []
    for s in lex["structures"]:
        try:
            pattern = re.compile(s["regex"], re.MULTILINE)
        except re.error:
            continue
        found = [m.group(0) for m in pattern.finditer(text)]
        if len(found) >= s.get("min_count", 1):
            where = sorted({re.sub(r"\s+", " ", f).strip()[:60] for f in found})[:3]
            flags.append({"name": s["name"], "count": len(found), "fix": s["fix"], "where": where})
    lens = [len(re.findall(r"[A-Za-zА-Яа-яЁё]+", s)) for s in SENT_RE.findall(text)]
    lens = [n for n in lens if n]
    if len(lens) >= 4:
        mean = sum(lens) / len(lens)
        var = sum((n - mean) ** 2 for n in lens) / len(lens)
        cv = (var ** 0.5) / mean if mean else 0
        short = sum(1 for n in lens if n <= 3)
        med = sorted(lens)[len(lens) // 2] if len(lens) % 2 else sum(sorted(lens)[len(lens) // 2 - 1:len(lens) // 2 + 1]) / 2
        if short / len(lens) > 0.15 and med < 6:
            flags.append({
                "name": f"Телеграф: обрывков в 1-3 слова {short} из {len(lens)}, медиана {med:g} слов",
                "count": short,
                "fix": "Склейте обрывки в связные мысли: «Снимаешь перчатку и касаешься той же клавиши. "
                       "И 8 тут же на экране», а не «Снял перчатку. Нажал. Сработало.»",
            })
        elif cv < 0.2:
            flags.append({
                "name": f"Одинаковая длина предложений (разброс {cv:.2f})",
                "count": len(lens),
                "fix": "Одну мысль разверните подробнее, другую скажите короче. Не рубите предложения "
                       "на обрывки ради разброса: телеграф звучит машиннее ровного текста.",
            })
    return flags


def restore_capitals(original, text):
    """Удалённый оборот в начале оставляет следующее слово со строчной.
    Чиним только у тех, кто вообще пишет предложения с заглавной: намеренно
    строчный стиль - это голос, а не артефакт."""
    starts = re.findall(r"(?:^|[.!?]\s+|\n)\s*([A-Za-zА-Яа-яЁё])", original)
    if not starts or sum(1 for c in starts if c.isupper()) * 2 < len(starts):
        return text
    return re.sub(r"(?:^|(?<=[.!?] )|(?<=[.!?]\n)|(?<=\n))([ \t\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]*)([a-zа-яё])",
                  lambda m: m.group(1) + m.group(2).upper(), text)


def humanize(text, lex, typography="phone"):
    raw_for_case = text
    text, urls = protect_urls(text)
    text, inv = pass_invisible(text, lex)
    text, typo = pass_typographic(text, lex, typography)
    text, lexi = pass_lexical(text, lex)
    text = restore_capitals(raw_for_case, text)
    text = restore_urls(text, urls)
    return text.strip() + "\n", {
        "invisible": inv, "typographic": typo, "lexical": lexi,
        "structures": scan_structures(text, lex),
    }


def render_report(report, typography, out=sys.stderr):
    def head(title):
        print(f"\n{title}\n" + "-" * len(title), file=out)

    total = sum(h["count"] for k in ("invisible", "typographic", "lexical") for h in report[k]
                if h.get("auto", True))
    head("ОТЧЁТ HUMANIZE")
    print(f"убрано машинных артефактов: {total}; структурных примет на переписывание: "
          f"{len(report['structures'])}; режим типографики: {typography}", file=out)
    if report["invisible"]:
        head("1. НЕВИДИМЫЕ СИМВОЛЫ")
        for h in report["invisible"]:
            print(f"  {h['count']:>3}x  {h['name']}  -> {h['action']}", file=out)
    if report["typographic"]:
        head("2. ТИПОГРАФИКА")
        for h in report["typographic"]:
            print(f"  {h['count']:>3}x  {h['name']}  -> {h['to']}", file=out)
    auto = [h for h in report["lexical"] if h.get("auto", True)]
    maybe = [h for h in report["lexical"] if not h.get("auto", True)]
    if auto:
        head("3. ШТАМПЫ")
        for h in auto:
            print(f"  {h['count']:>3}x  {h['find']}  -> {h['replace']}   [{h['family']}]", file=out)
    if report["structures"]:
        head("4. СТРУКТУРНЫЕ ПРИМЕТЫ  (не исправлены автоматически - перепишите сами)")
        for h in report["structures"]:
            where = ("  «" + "», «".join(h["where"]) + "»") if h.get("where") else ""
            print(f"  {h['count']:>3}x  {h['name']}{where}\n        {h['fix']}", file=out)
    if maybe:
        head("5. ПРОВЕРЬ САМ  (не заменено: у слова бывает нормальное значение)")
        for h in maybe:
            print(f"  {h['count']:>3}x  {', '.join(h['seen'])}  -> {h['replace']}?  {h['why']}", file=out)
    if not any(report.values()):
        head("ЧИСТО")
        print("  Убирать нечего.", file=out)
    print("", file=out)


def main():
    ap = argparse.ArgumentParser(description="Убрать машинный отпечаток из черновика (RU).")
    ap.add_argument("input", nargs="?", default="-", help="файл или - для stdin")
    ap.add_argument("-o", "--out", help="записать результат в файл вместо stdout")
    ap.add_argument("--report", action="store_true", help="напечатать, что изменилось (в stderr)")
    ap.add_argument("--json", action="store_true", help="вывести {text, report} в JSON")
    ap.add_argument("--typography", choices=["phone", "literary"], default="phone",
                    help="phone - как с телефона (Инстаграм); literary - тире и ёлочки остаются")
    ap.add_argument("--lexicon", default=LEX, help="путь к slop.json")
    args = ap.parse_args()

    raw = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8").read()
    lex = load_lexicon(args.lexicon)
    clean, report = humanize(raw, lex, args.typography)

    if args.json:
        print(json.dumps({"text": clean, "report": report}, indent=2, ensure_ascii=False))
        return
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(clean)
        print(f"записано: {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(clean)
    if args.report:
        render_report(report, args.typography)


if __name__ == "__main__":
    main()
