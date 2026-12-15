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
out, rep = humanize.humanize("Это потрясающее и исчерпывающий.", lex, "phone")
check("мягкие окончания -> твёрдые", "полный" in out, out.strip())
check("«потрясающее» не меняется на просторечное «классное», а показано «проверь сам»",
      "потрясающее" in out and any(h["find"] == "потрясающ" and h.get("auto") is False for h in rep["lexical"]),
      out.strip())
out, _ = humanize.humanize("Данные показывают рост. Данный подход прост.", lex, "phone")
check("«данные» (data) не тронуты, «данный» заменён", out.startswith("Данные") and "Этот подход" in out,
      out.strip())
out, _ = humanize.humanize("Я расскажу о ключевой идее.", lex, "phone")
check("«о основной» -> «об основной»", "об основной" in out, out.strip())

# Нормальные фразы, где «штамп» стоит в своём значении: автозамена не должна их трогать.
NORMAL = [
    "Идеальный газ - это модель, а не настоящий газ.",
    "Ключ подходит к замку идеально.",
    "Оптимальная температура для батареи - около двадцати градусов.",
    "Фундаментальных взаимодействий в физике всего четыре.",
    "Значительная часть тепла уходит через окна.",
    "У каждого телефона уникальный номер IMEI.",
    "Незаменимые аминокислоты организм сам не делает.",
    "С горы открывается захватывающий дух вид.",
    "Инженеры реализовали идею за год.",
    "Целый ряд домов остался без света.",
    "Солнце излучает широкий спектр волн.",
    "В этом видео нет ни одного кадра графики.",
    "Не листай ленту перед сном: свет экрана мешает уснуть.",
    "Это бомба замедленного действия для батареи.",
    "Невероятно, но факт: вода расширяется при замерзании.",
    "Звучит невероятно.",
    "Погрузи термометр в воду и подожди минуту.",
    "Нужны мука, вода и соль.",
    "Как не было восьмёрки, так и нет.",
]
broken = [t for t in NORMAL if humanize.humanize(t, lex, "literary")[0].strip() != t]
check("нормальные фразы не портятся автозаменой", not broken, "; ".join(broken[:3]))
flagged = [t for t in NORMAL if humanize.humanize(t, lex, "literary")[1]["structures"]]
check("нормальные фразы не помечаются приметами", not flagged, "; ".join(flagged[:3]))
out, _ = humanize.humanize("Невероятно быстро. Кроме того, лёд легче воды. Таким образом, всё ясно.", lex, "literary")
check("«невероятно» перед словом -> «очень»", out.startswith("Очень быстро"), out.strip())
check("связки не превращаются в «ещё» и «так что»", "ещё" not in out.lower() and "так что" not in out.lower()
      and "Лёд легче воды" in out, out.strip())


def flags(t):
    return {f["name"].split(" ")[0] for f in humanize.scan_structures(t, lex)}


tells = humanize.scan_structures(
    "Экран молчит. Почему? Палец далеко. И вот главный трюк: поле. Ну да, обидно.\n"
    "Ветка. Провод. Твоя машина.\nТак что экран не сломан, просто палец далеко.", lex)
names = " ".join(f["name"] for f in tells)
for key in ("Финал-итог", "Нагнетание", "Фальшиво-разговорное", "Вопрос, на который", "Цепочка обрывков"):
    check(f"примета «{key}» находится", key in names, names[:200])
check("отсчёт «Раз. Два. Три.» - не цепочка обрывков",
      "Цепочка" not in " ".join(f["name"] for f in humanize.scan_structures("Раз. Два. Три.", lex)))
check("одно «же» - не примета, четыре - примета",
      not any("же»" in f["name"] for f in humanize.scan_structures("Ты же знаешь.", lex))
      and any("же»" in f["name"] for f in humanize.scan_structures("Же раз. Же два. Же три. Же четыре.", lex)))

print("detect.py")
text = open(os.path.join(EX, "caption_slop.txt"), encoding="utf-8").read()
human = open(os.path.join(EX, "caption_human.txt"), encoding="utf-8").read()
_, s_bad, v_bad = detect.run(text, lex)
_, s_hum, v_hum = detect.run(human, lex)
check("кириллица считается словами", len(detect.words(text)) > 50)
check("штамповый текст помечен", v_bad == "FLAGGED", f"{s_bad:.1f} {v_bad}")
check("живой текст проходит", v_hum == "PASS", f"{s_hum:.1f} {v_hum}")
# Рваный текст из обрывков не должен выигрывать у связного: первая версия ставила его выше.
CHOPPY = ("Ты нажал 8 в перчатке.\nКалькулятор молчит.\nБудто экран сломался.\nТы снял перчатку.\n"
          "Голым пальцем нажал ту же клавишу.\n8 на экране.\nЭкран работает.\nГде же палец?\n"
          "За слоем пряжи.\nТы нажимаешь сильнее.\nПряжа сминается.\nПалец ближе к стеклу.\n"
          "Иногда этого хватает.\nЭкран не сломан.\n")
SMOOTH = ("Перчатка давит на 8, но экран молчит.\nПервая мысль: нажал слабо, надо посильнее.\n"
          "Давишь сильнее, а на калькуляторе всё тот же 0.\n"
          "Потому что экран ловит не силу нажатия, а палец рядом со стеклом.\n"
          "А ведь перчатка лежит на стекле вплотную.\nПерчатка лежит, а палец внутри неё, за слоем пряжи.\n"
          "Снимаешь перчатку и касаешься той же клавиши голым пальцем.\nИ 8 тут же на экране.\n"
          "Экран молчит и ждёт палец, а палец застрял в пряже.\n")
r_ch, s_ch, _ = detect.run(CHOPPY, lex)
r_sm, s_sm, _ = detect.run(SMOOTH, lex)
check("связный текст выше рваного", s_sm > s_ch, f"связный {s_sm:.1f}, рваный {s_ch:.1f}")
check("РИТМ видит телеграф", r_ch["BURSTINESS"][0] < 50, r_ch["BURSTINESS"][1])
check("число словами считается конкретикой",
      detect.check_specificity("Сто сорок четыре раза в секунду меняется картинка на мониторе, " * 3)[0] > 50)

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
