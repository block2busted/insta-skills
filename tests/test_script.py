#!/usr/bin/env python3
"""Проверка ig-script: сканер формы закадра scan.py на коротких текстах. Без зависимостей.
    python3 tests/test_script.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SD = os.path.join(ROOT, "skills", "ig-script")
SCAN = os.path.join(SD, "scan.py")

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("  ok   " if cond else "  FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    failed += not cond


tmp = tempfile.mkdtemp(prefix="ig-script-test-")


def write(name, text):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def scan(*args):
    r = subprocess.run([sys.executable, SCAN, *args], capture_output=True, text=True)
    return r.returncode, r.stdout


def row(out, start):
    return next((s for s in out.splitlines() if start in s), "")


GOOD = """Спидтест: 1 гигабит, но ты лагаешь.
Первая мысль: позвонить провайдеру и взять тариф ещё быстрее.
Но гигабит говорит только, сколько данных пролезает за секунду.
А лаг про другое, про время ответа от сервера игры.
Игре много данных не нужно, её сообщения совсем крошечные.
А задержать сообщение может твой собственный роутер дома.
Пусть брат в соседней комнате в это время качает большую игру.
Роутер копит пакеты в длинной очереди, и твоё сообщение ждёт.
Как ты с одной жвачкой на кассе за тремя полными тележками.
Поэтому гигабит и не спасает, очередь он не убирает.
Но спидтест ведь показал отличный пинг, разве нет?
Потому что пинг он меряет на пустой линии, когда очереди нет.
Спидтест не врал: гигабит есть, только ты стоишь за тележками.
"""

SLOP = """Экран молчит.
Надень перчатку.
Смотри на пряжу.
Сигнал слабый.
Ноль отклика.
Голый палец.
Сработало.
Ткань отдаляет палец, поэтому экран может пропустить касание.
Порог не пройден, и отклик пропал.
А ещё есть режим для перчаток в некоторых телефонах.
Кроме того, бывают перчатки с нитью.
Выходит, экран не сломан, просто ткани слишком много.
"""

FACTS = {
    "claims": [
        {"id": "F1", "text": "Гигабитный тариф говорит о пропускной способности, а не о задержке.",
         "status": "verified"},
        {"id": "F2", "text": "Под загрузкой задержка выросла больше чем до 1000 мс.", "status": "verified"},
        {"id": "F3", "text": "Зимой ломается 77 роутеров из ста.", "status": "disputed"},
    ],
    "misconceptions": [{"myth": "Тариф быстрее уберёт лаги."}],
}

print("scan.py")
good, slop = write("good.txt", GOOD), write("slop.txt", SLOP)
facts = write("facts.json", json.dumps(FACTS, ensure_ascii=False))

code, out = scan(good)
check("связный текст проходит (код 0)", code == 0, out)
check("связный текст: медиана и связки в шапке", out.startswith("Реплик 13"), out.splitlines()[0])
check("связный текст: финал без итога", row(out, "финал-итог").startswith("ОК"))

code, out = scan(slop)
check("рваный текст с итогом не проходит (код 1)", code == 1)
check("телеграф: обрывки", row(out, "реплики из 3 слов").startswith("ПРАВЬ"))
check("команды камере найдены", "реплики 2, 3" in row(out, "команды камере"))
check("финал-итог «Выходит»", row(out, "финал-итог").startswith("ПРАВЬ"))
check("вторая причина «а ещё» / «кроме того»", row(out, "вторая причина").startswith("ПРАВЬ"))
check("медиана меньше 6 слов", "ПРАВЬ  медиана реплики" in out)
check("связок в начале меньше четверти", "ПРАВЬ  связкой" in out)
check("слова прибора", row(out, "слова прибора").startswith("ПРАВЬ"))

code, out = scan(good, "--facts", facts)
check("числа из фактов и мифа не ловятся", row(out, "числа, которых нет").startswith("ОК"), row(out, "числа"))
bad = write("bad.txt", GOOD.replace("1 гигабит", "77 гигабит"))
code, out = scan(bad, "--facts", facts)
check("число из disputed-факта — ПРАВЬ", row(out, "числа, которых нет").startswith("ПРАВЬ") and "77" in out)

prev = write("prev.txt", "И вот главный трюк: всё дело в очереди.\n")
cur = write("cur.txt", GOOD.replace("Поэтому гигабит", "И вот главный трюк: гигабит"))
code, out = scan(cur, "--prev", prev)
check("та же фирменная связка, что в прошлом ролике", row(out, "та же связка").startswith("ПРАВЬ"))

code, out = scan()
check("без аргументов — подсказка запуска", code != 0)

import shutil  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)
print("\nИТОГ:", "всё ок" if not failed else f"провалено {failed}")
sys.exit(1 if failed else 0)
