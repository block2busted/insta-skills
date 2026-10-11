#!/usr/bin/env python3
"""Проверка ig-vault: сборка заметки, слияние без потери ваших правок, реестр, поиск.
    python3 tests/test_vault.py
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VD = os.path.join(ROOT, "skills", "ig-vault")
sys.path.insert(0, VD)
import vault_note as V  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("  ok   " if cond else "  FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    failed += not cond


def run(*args, stdin=None):
    r = subprocess.run([sys.executable, os.path.join(VD, "vault_note.py"), *args], input=stdin,
                       capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


tmp = tempfile.mkdtemp(prefix="igvault_")
reel = os.path.join(tmp, "menu")
work = os.path.join(reel, "_ig_edit", "work")
out = os.path.join(reel, "_ig_edit", "out")
os.makedirs(work)
os.makedirs(out)
open(os.path.join(reel, "script.txt"), "w", encoding="utf-8").write(
    "ЭКРАН: 3 ЧАСА → 20 МИН\nРаньше меню занимало три часа.\nТеперь двадцать минут. [b: море]\n")
W = lambda t, s: [{"w": w, "s": s + i * 0.4, "e": s + i * 0.4 + 0.3, "p": 0.9} for i, w in enumerate(t.split())]
json.dump({"fps": 30, "style": "dynamic", "hook_text": "3 ЧАСА → 20 МИН",
           "pieces": [{"id": 1, "src": "a.mov", "in": 0, "out": 2.0, "line": 1,
                       "script": "Раньше меню занимало три часа.", "words": W("Раньше меню занимало три часа.", 0)},
                      {"id": 2, "src": "b.mov", "in": 1, "out": 2.5, "line": 2,
                       "script": "Теперь двадцать минут. [b: море]", "words": W("Теперь двадцать минут.", 1)}],
           "broll": [{"piece": 1, "offset": 0, "dur": 1.5, "src": "c.mov", "label": "море, закат"}]},
          open(os.path.join(work, "plan.json"), "w", encoding="utf-8"), ensure_ascii=False)
open(os.path.join(out, "draft.mp4"), "wb").close()
vault = os.path.join(tmp, "vault")

print("шапка")
it = V.fm_parse(['a: 1', 'tags:', '  - x', '  - y', 'b: "q: w"'])
check("многострочный список сохраняется как есть", V.fm_lines(it)[1:4] == ['tags:', '  - x', '  - y'])
check("значение с двоеточием читается", V.fm_value(it, "b") == "q: w")
check("emit: 84.0 -> 84, список, кавычки", V.emit(84.0) == "84" and V.emit(["a", "b"]) == "[a, b]"
      and V.emit("http://x") == '"http://x"')

print("сохранение и слияние")
code, o, e = run("save", reel, "--vault", vault, "--title", "Меню за 20 минут", "--formula", "5")
check("save создал заметку", code == 0 and "создана" in o, e)
notes = os.listdir(os.path.join(vault, "Instagram", "Ролики"))
note_p = os.path.join(vault, "Instagram", "Ролики", notes[0])
note = open(note_p, encoding="utf-8").read()
check("имя заметки: дата + название", notes[0].endswith("Меню за 20 минут.md"), notes[0])
check("перебивки и хук в шапке", "broll: [море]" in note and "hook: Раньше меню" in note)
check("сказанный текст по строкам", "- Теперь двадцать минут." in note)
check("init: реестр, настройки, Dataview", all(os.path.exists(os.path.join(vault, "Instagram", f))
      for f in ("_реестр.md", "_ig-vault.md", "Ролики (Dataview).md")))

code, edited, _ = run("set", note_p, "status=опубликован", "views=12400", "mood=хорошее")
code, edited, _ = run("section", "-", "Выводы", "-", stdin=edited)
check("section из stdin пустой - раздел остаётся пустым", "## Выводы" in edited)
edited = edited.replace("## Выводы\n", "## Выводы\n\nПовторить формат.\n")
open(note_p, "w", encoding="utf-8").write(edited)
code, o, e = run("save", reel, "--vault", vault, "--title", "Меню за 20 минут")
note = open(note_p, encoding="utf-8").read()
check("повторный save обновил ту же заметку", "обновлена" in o and len(os.listdir(os.path.dirname(note_p))) == 1, o)
check("статус «опубликован» не откатился", "status: опубликован" in note)
check("ваши поля и выводы сохранились", "mood: хорошее" in note and "Повторить формат." in note
      and "views: 12400" in note)
check("номер формулы не стёрт пустым значением", "hook_formula: 5" in note)

print("реестр, поиск, индекс")
reg = open(os.path.join(vault, "Instagram", "_реестр.md"), encoding="utf-8").read()
rows = [l for l in reg.splitlines() if l.startswith("| 20")]
check("в реестре одна строка на ролик", len(rows) == 1, str(rows))
check("строка реестра обновилась", "опубликован" in rows[0] and "12400" in rows[0])
code, o, _ = run("find", "--vault", vault, "--text", "раньше меню занимало три часа")
check("поиск по хуку", code == 0 and o.strip() == note_p)
code, o, _ = run("index", "--vault", vault)
check("индекс одной строкой", o.count("\n") == 1 and "#5" in o)
code, o, _ = run("merge", note_p, "-", stdin="---\nviews: 20000\n---\n\n## Монтаж\n\nновый\n")
check("merge через stdin", "views: 20000" in o and "новый" in o and "Повторить формат." in o)

import shutil  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)
print("\nИТОГ:", "всё ок" if not failed else f"провалено {failed}")
sys.exit(1 if failed else 0)
