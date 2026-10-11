#!/usr/bin/env python3
"""Синтетические клипы для проверки ig-edit: два дубля с бипами вместо слов
(и таймкодом исходника на кадре), три перебивки (одна HDR и с поворотом),
готовые расшифровки и подписи перебивок.
    python3 tests/make_edit_fixture.py <папка>
"""
import json, os, subprocess, sys, wave
import array
import math
D = sys.argv[1]
os.makedirs(D, exist_ok=True)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "ig-edit"))
os.environ["IG_EDIT_NO_REEXEC"] = "1"
from reel_edit import font_file  # noqa: E402
FONT = font_file()

def words_seq(start, text, gap=0.08, wdur=0.32, pauses=None):
    t, out = start, []
    for i, w in enumerate(text.split()):
        if pauses and i in pauses:
            t += pauses[i]
        d = wdur + 0.03 * len(w) / 3
        out.append({"w": w, "s": round(t, 3), "e": round(t + d, 3), "p": 0.95})
        t += d + gap
    return out

def make_talk(name, label, dur, words, color):
    sr = 48000
    a = array.array("h", bytes(2 * int(dur * sr)))
    for i, w in enumerate(words):
        f = 300 + 40 * (i % 8)
        for n in range(int(w["s"] * sr), min(len(a), int(w["e"] * sr))):
            a[n] = int(9800 * math.sin(2 * math.pi * f * n / sr))
    wav = os.path.join(D, name + ".wav")
    with wave.open(wav, "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(sr)
        f.writeframes(a.tobytes())
    vf = (f"drawtext=fontfile={FONT}:text='{label}':x=60:y=700:fontsize=110:fontcolor=white:box=1:boxcolor={color}@0.8,"
          f"drawtext=fontfile={FONT}:text='%{{pts\\:hms}}':x=60:y=900:fontsize=90:fontcolor=yellow:box=1:boxcolor=black@0.7")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1080x1920:r=30:d={dur}",
                    "-i", wav, "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                    os.path.join(D, name)], check=True)
    os.remove(wav)

l1_bad = words_seq(0.5, "Раньше меню на неделю занимало у меня э три часа.")
l2 = words_seq(l1_bad[-1]["e"] + 0.9, "Теперь двадцать минут, и вот как.")
make_talk("talk1.mov", "DUBL 1", l2[-1]["e"] + 1.0, l1_bad + l2, "red")
l1 = words_seq(0.4, "Раньше меню на неделю занимало у меня три часа.")
l3 = words_seq(l1[-1]["e"] + 1.0, "Я составляю список у моря по воскресеньям.")
l4 = words_seq(l3[-1]["e"] + 0.8, "Беру пять базовых продуктов и комбинирую их.", pauses={3: 0.9})
l5 = words_seq(l4[-1]["e"] + 0.8, "Попробуй на этой неделе и напиши МЕНЮ в комментариях.")
make_talk("talk2.mov", "DUBL 2", l5[-1]["e"] + 1.0, l1 + l3 + l4 + l5, "blue")

subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=s=1920x1080:r=30", "-t", "6",
                "-vf", f"drawtext=fontfile={FONT}:text='MORE %{{pts\\:hms}}':x=(w-tw)/2:y=500:fontsize=90:fontcolor=white:box=1:boxcolor=black@0.6",
                "-c:v", "libx264", "-preset", "ultrafast", os.path.join(D, "loc_more.mov")], check=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "smptehdbars=s=1080x1920:r=30", "-f", "lavfi",
                "-i", "anullsrc=r=48000:cl=stereo", "-t", "5",
                "-vf", f"drawtext=fontfile={FONT}:text='GORY %{{pts\\:hms}}':x=(w-tw)/2:y=500:fontsize=90:fontcolor=white:box=1:boxcolor=black@0.6",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", os.path.join(D, "loc_gory.mov")], check=True)

src = os.path.join(D, "_rot_src.mov")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=4",
                "-vf", "format=yuv420p10le", "-c:v", "libx265", "-x265-params", "log-level=none",
                "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", src], check=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-display_rotation:v:0", "90", "-i", src, "-c", "copy",
                os.path.join(D, "loc_hdr_rot.mov")], check=True)
os.remove(src)
tdir = os.path.join(D, "_ig_edit", "work", "transcripts")
os.makedirs(tdir, exist_ok=True)
for name, ws in (("talk1.mov", l1_bad + l2), ("talk2.mov", l1 + l3 + l4 + l5)):
    json.dump({"size": os.path.getsize(os.path.join(D, name)), "words": ws},
              open(os.path.join(tdir, name + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
json.dump({"loc_more.mov": {"label": "море, закат, волны"}, "loc_gory.mov": {"label": "горы", "skip": True},
           "loc_hdr_rot.mov": {"label": "рынок, продукты"}},
          open(os.path.join(D, "_ig_edit", "work", "labels.json"), "w", encoding="utf-8"), ensure_ascii=False)
open(os.path.join(D, "script.txt"), "w", encoding="utf-8").write(
"""ЭКРАН: 3 ЧАСА → 20 МИН
Раньше меню на неделю занимало у меня три часа.
Теперь двадцать минут, и вот как. [лицо]
Я составляю список у моря по воскресеньям. [b: море]
Беру пять базовых продуктов и комбинирую их.
Попробуй на этой неделе и напиши МЕНЮ в комментариях.
""")
print("клипы готовы:", D)
