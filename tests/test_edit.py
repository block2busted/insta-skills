#!/usr/bin/env python3
"""Проверка ig-edit.
    python3 tests/test_edit.py           # логика, без видео (секунды)
    python3 tests/test_edit.py --video   # + полный монтаж синтетических клипов (минута-две)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ED = os.path.join(ROOT, "skills", "ig-edit")
sys.path.insert(0, ED)
os.environ["IG_EDIT_NO_REEXEC"] = "1"
import reel_edit as R  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("  ok   " if cond else "  FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    failed += not cond


print("сценарий и сопоставление")
sc = R.parse_script("ЭКРАН: 3 ЧАСА → 20 МИН\n1. Первая строка.\nВторая строка [b: море]\n"
                    "# комментарий\nТретья [лицо]\n")
check("карточка хука", sc["hook"] == "3 ЧАСА → 20 МИН")
check("метки [b: море] и [лицо]", sc["lines"][1]["kw"] == "море" and sc["lines"][2]["face"])
check("номера строк убраны", sc["lines"][0]["text"] == "Первая строка.")
check("море ~ моря, горы ~ горах", R.same_root("море", "моря") and R.same_root("горы", "горах"))
check("мост !~ море", not R.same_root("мост", "море"))

W = lambda txt, t0: [{"w": w, "s": t0 + i * 0.4, "e": t0 + i * 0.4 + 0.3, "p": 0.9}
                     for i, w in enumerate(txt.split())]
take1 = W("раньше меню занимало э три часа", 0)
take2 = W("раньше меню занимало три часа", 0)
takes = [({"path": "a"}, take1, [R.stem(x["w"]) for x in take1]),
         ({"path": "b"}, take2, [R.stem(x["w"]) for x in take2])]
hit = R.match_line([R.stem(x) for x in "раньше меню занимало три часа".split()], takes)
check("при равном качестве берётся поздний дубль", hit and hit[1] == 1, str(hit))

clip = {"path": "a", "duration": 10}
ws = W("один два три", 0) + W("четыре пять", 3.0)
ps = R.make_pieces(clip, ws, 0, len(ws) - 1, R.STYLES["dynamic"])
check("длинная пауза режется", len(ps) == 2, str(len(ps)))
ws2 = W("раз э два", 0)
ps2 = R.make_pieces(clip, ws2, 0, 2, R.STYLES["dynamic"])
check("«э» выбрасывается", all(w["w"] != "э" for p in ps2 for w in p["words"]))

print("таймлайн")
plan = {"fps": 30, "pieces": [
    {"id": 1, "src": "a", "in": 0.0, "out": 3.0, "words": []},
    {"id": 2, "src": "a", "in": 5.0, "out": 8.0, "words": []}],
    "broll": [{"piece": 0, "offset": 0.05, "dur": 2.0, "src": "b", "src_in": 1.0}]}
segs, frames = R.timeline(plan)
check("длина в кадрах точная", frames == 180, str(frames))
check("огрызок лица перед перебивкой поглощён", segs[0]["kind"] == "b", str([s["kind"] for s in segs]))
check("кадры не теряются", sum(s["n"] for s in segs) == frames)

print("субтитры")
words = [{"w": w.rstrip(".,"), "s": i * 0.4, "e": i * 0.4 + 0.3, "brk": w.endswith(","),
          "end": w.endswith(".")}
         for i, w in enumerate("Теперь двадцать минут, и вот как. Я составляю".split())]
ch = [" ".join(x["w"] for x in c) for c in R.chunk_words(words)]
check("предложение не склеивается со следующим", not any("как Я" in c for c in ch), str(ch))
check("последнее слово предложения не отрывается", "как" not in ch, str(ch))

if "--video" in sys.argv:
    print("полный монтаж (синтетика)")
    if not shutil.which("ffmpeg"):
        check("ffmpeg установлен", False)
    else:
        d = tempfile.mkdtemp(prefix="igedit_")
        subprocess.run([sys.executable, os.path.join(ROOT, "tests", "make_edit_fixture.py"), d], check=True)
        r = subprocess.run([sys.executable, os.path.join(ED, "reel_edit.py"), "auto", d, "--preview"],
                           capture_output=True, text=True)
        check("auto отработал", r.returncode == 0, r.stderr[-500:])
        out = os.path.join(d, "_ig_edit", "out")
        for f in ("draft_preview.mp4", "clean_preview.mp4", "captions.srt", "edit_list.txt",
                  "contact_preview.jpg"):
            check(f"есть {f}", os.path.exists(os.path.join(out, f)))
        if r.returncode == 0:
            pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json",
                                            "-show_streams", os.path.join(out, "draft_preview.mp4")],
                                           capture_output=True, text=True).stdout)
            v = next(s for s in pr["streams"] if s["codec_type"] == "video")
            a = next(s for s in pr["streams"] if s["codec_type"] == "audio")
            check("9:16", int(v["width"]) * 16 == int(v["height"]) * 9)
            check("звук и видео одной длины", abs(float(v["duration"]) - float(a["duration"])) < 0.1)
            edl = open(os.path.join(out, "edit_list.txt"), encoding="utf-8").read().splitlines()
            check("взят чистый дубль вступления", "talk2.mov" in edl[3], edl[3])
            check("на «у моря» стоит море", any("море" in l for l in edl))
            check("брак (skip) не использован", not any("loc_gory" in l for l in edl))
            env = dict(os.environ, IG_EDIT_FORCE_HW="1", IG_EDIT_SIM_HW="1")
            r2 = subprocess.run([sys.executable, os.path.join(ED, "reel_edit.py"), "render", d, "--preview"],
                                capture_output=True, text=True, env=env)
            check("Мак-путь (ProRes + откаты видеодвижка) собирается", r2.returncode == 0, r2.stderr[-500:])
            check("откат с аппаратного чтения сработал", "читаю процессором" in r2.stderr)
            pr2 = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                                             os.path.join(out, "clean_preview.mp4")],
                                            capture_output=True, text=True).stdout)
            v2 = next(x for x in pr2["streams"] if x["codec_type"] == "video")
            check("чистая версия - H.264 bt709", v2["codec_name"] == "h264" and v2.get("color_transfer") == "bt709")
        print(f"  папка: {d}")

print("\nИТОГ:", "всё ок" if not failed else f"провалено {failed}")
sys.exit(1 if failed else 0)
