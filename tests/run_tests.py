#!/usr/bin/env python3
"""Быстрая самопроверка русской адаптации. Без зависимостей.

    python3 tests/run_tests.py
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "skills")
EX = os.path.join(ROOT, "examples")
sys.path[:0] = [os.path.join(S, "ig-reel"), os.path.join(S, "ig-human"),
                os.path.join(S, "ig-caption")]

import hookscore      # noqa: E402
import humanize       # noqa: E402
import detect         # noqa: E402
import caption        # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("  ok   " if cond else "  FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    failed += not cond


print("hooks.json")
d = json.load(open(os.path.join(S, "ig-reel", "hooks.json"), encoding="utf-8"))
by = {h["id"]: h for h in d["hooks"]}
pats = [(i, re.compile(by[i]["match"], re.I)) for i in d["classify_order"]]


def classify(t):
    t = t.lower().replace("ё", "е")
    return next((i for i, p in pats if p.search(t)), None)


check("26 формул", len(d["hooks"]) == 26)
wrong = [h["id"] for h in d["hooks"] if classify(h["example"]) != h["id"]]
check("каждый пример распознаётся своей формулой", not wrong, f"не свои: {wrong}")
check("приветствие не распознаётся как формула",
      classify("Всем привет, сегодня я хотела поговорить о питании") is None)

print("hookscore.py")
_, good, _, _ = hookscore.run("180 000 ₽ стоил мне один пропущенный пункт в договоре.")
_, bad, _, flags = hookscore.run("Всем привет, сегодня я хотела поговорить о контент-стратегии")
check("конкретный хук > 70", good > 70, f"{good:.1f}")
check("приветствие < 20 и со стоп-фактором", bad < 20 and flags, f"{bad:.1f}")
check("«18 000» - одно число", len(hookscore.words("18 000 рублей")) == 2)

print("humanize.py")
lex = humanize.load_lexicon()
out, rep = humanize.humanize("Москва — столица. Это играет ключевую роль.", lex, "phone")
check("тире не превращается в запятую", "Москва - столица" in out, out.strip())
check("прилагательное меняется с окончанием", "основную роль" in out, out.strip())
out, _ = humanize.humanize("Москва — столица, «цитата».", lex, "literary")
check("literary сохраняет тире и ёлочки", "—" in out and "«" in out, out.strip())
out, _ = humanize.humanize("Это потрясающее и исчерпывающий.", lex, "phone")
check("мягкие окончания -> твёрдые", "классное" in out and "полный" in out, out.strip())
out, _ = humanize.humanize("Данные показывают рост. Данный подход прост.", lex, "phone")
check("«данные» (data) не тронуты, «данный» заменён", out.startswith("Данные") and "Этот подход" in out,
      out.strip())
out, _ = humanize.humanize("Я расскажу о ключевой идее.", lex, "phone")
check("«о основной» -> «об основной»", "об основной" in out, out.strip())

print("detect.py")
text = open(os.path.join(EX, "caption_slop.txt"), encoding="utf-8").read()
human = open(os.path.join(EX, "caption_human.txt"), encoding="utf-8").read()
_, s_bad, v_bad = detect.run(text, lex)
_, s_hum, v_hum = detect.run(human, lex)
check("кириллица считается словами", len(detect.words(text)) > 50)
check("штамповый текст помечен", v_bad == "FLAGGED", f"{s_bad:.1f} {v_bad}")
check("живой текст проходит", v_hum == "PASS", f"{s_hum:.1f} {v_hum}")

print("caption.py")
a = caption.analyse(text)
check("кириллические хэштеги видны", len(a["hashtags"]) == 7, str(a["hashtags"]))
check("«не листай» не считается призывом", "листать или нажать" not in a["asks"], str(a["asks"]))
check("поиск с падежами", caption.keyword_found("веганские рецепты", "много веганских рецептов тут"))

print("beats.py / swipe.py (запуск)")
r = subprocess.run([sys.executable, os.path.join(S, "ig-reel", "beats.py"),
                    os.path.join(EX, "script.txt"), "--json"], capture_output=True, text=True)
check("beats.py работает", r.returncode == 0 and json.loads(r.stdout)["total_syllables"] > 0, r.stderr)
r = subprocess.run([sys.executable, os.path.join(S, "ig-viral", "swipe.py"),
                    os.path.join(EX, "captured.tsv"), "--json"], capture_output=True, text=True)
ok = r.returncode == 0 and json.loads(r.stdout)["reels"][0]["formula_id"] == 9
check("swipe.py читает русские заголовки и называет формулы", ok, r.stderr[:200])

print("\nИТОГ:", "всё ок" if not failed else f"провалено {failed}")
sys.exit(1 if failed else 0)
