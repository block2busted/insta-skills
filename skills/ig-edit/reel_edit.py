#!/usr/bin/env python3
"""
reel_edit.py - черновой монтаж рилса из кусков: дубли «говорю в камеру» +
перебивки локаций. Для macOS (работает и на Linux). Русская речь.

Что делает:
  scan    находит клипы, определяет, где вы говорите, а где перебивки,
          распознаёт речь с таймкодами слов (локально, whisper), делает
          превью-листы кадров
  plan    собирает план монтажа: лучший дубль на каждую строку сценария
          (или сам вырезает повторы, если сценария нет), режет паузы,
          расставляет перебивки, пишет _ig_edit/work/plan.json
  render  монтирует по плану: 1080x1920, 30 fps, субтитры с подсветкой
          слова, карточка хука, выравнивание громкости, опционально музыка
  auto    scan + plan + render одной командой
  doctor  проверить, всё ли установлено

Результат в <папка>/_ig_edit/out/:
  draft.mp4       черновик с субтитрами и карточкой хука
  clean.mp4       тот же монтаж без текста - для доработки в CapCut
  captions.srt    субтитры отдельным файлом
  edit_list.txt   что откуда взято, по таймкодам
  contact.jpg     кадры результата листом - быстро глянуть монтаж

Запуск
  python3 reel_edit.py doctor
  python3 reel_edit.py auto ~/Movies/reel-12 --script script.txt
  python3 reel_edit.py auto ~/Movies/reel-12 --style calm --preview
  python3 reel_edit.py render ~/Movies/reel-12 --music ~/Music/bed.mp3

Скорость на Маке: исходники (HEVC/4K/HDR с айфона) читает видеодвижок
(VideoToolbox), промежуточные куски - ProRes (в M1 Pro/Max аппаратный),
финал сжимает видеодвижок, куски рендерятся параллельно. Если что-то из этого
не поддерживается, скрипт сам откатывается на процессор.
  --no-hw   всё процессором (если на видео артефакты)
  --x264    финал процессором: медленнее, чуть выше качество при том же размере
  --jobs N  сколько кусков рендерить одновременно

Без внешних Python-зависимостей, кроме распознавания речи:
  Apple Silicon: mlx-whisper    Intel / Linux: faster-whisper
setup_mac.sh ставит всё в ~/.ig-blog/venv, скрипт сам переключается на него.
"""

import argparse
import difflib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

VENV_PY = os.path.expanduser("~/.ig-blog/venv/bin/python")


def _has_whisper():
    for mod in ("mlx_whisper", "faster_whisper", "whisper"):
        try:
            __import__(mod)
            return True
        except Exception:
            continue
    return False


if (not os.environ.get("IG_EDIT_NO_REEXEC") and os.path.exists(VENV_PY)
        and os.path.realpath(sys.executable) != os.path.realpath(VENV_PY) and not _has_whisper()):
    os.environ["IG_EDIT_NO_REEXEC"] = "1"
    os.execv(VENV_PY, [VENV_PY, os.path.abspath(__file__)] + sys.argv[1:])

VIDEO_EXT = {".mov", ".mp4", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".3gp", ".webm"}
WORKDIR = "_ig_edit"
A_DIRS = {"a", "aroll", "a-roll", "a_roll", "говорю", "я", "лицо", "talk", "речь"}
B_DIRS = {"b", "broll", "b-roll", "b_roll", "локации", "перебивки", "вставки", "фон", "places"}

STYLES = {
    # broll: доля времени под перебивками; punch: наезд на jump-cut; gap: макс. пауза
    # внутри фразы, дальше режем; push: медленный наезд на перебивках
    "calm":    {"broll": 0.25, "punch": 1.08, "gap": 0.55, "push": 0.05, "broll_len": (2.4, 3.4),
                "face_min": 3.0},
    "dynamic": {"broll": 0.38, "punch": 1.14, "gap": 0.35, "push": 0.08, "broll_len": (1.6, 2.6),
                "face_min": 1.6},
}
FILLERS = {"э", "ээ", "эээ", "эм", "эмм", "ммм", "мм", "м", "а-а", "ээм", "хм"}
HALLUCINATIONS = re.compile(
    r"продолжение следует|субтитр|dimatorzok|редактор субтитров|корректор|спасибо за просмотр"
    r"|подписывайтесь на (?:наш )?канал|ставьте лайки|amara\.org|игорь негода", re.I)

FPS = 30
IS_MAC = platform.system() == "Darwin"
HW = {"decode": False, "encode": False}
_HW_BAD = set()


# ---------------------------------------------------------------- утилиты

def log(*a):
    print(*a, file=sys.stderr, flush=True)


def run(cmd, quiet=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        tail = "\n".join(p.stderr.strip().splitlines()[-15:])
        raise RuntimeError(f"команда упала: {' '.join(map(str, cmd[:6]))} ...\n{tail}")
    return p.stdout


def ffmpeg(*args):
    return run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)])


_FILTERS = None


def has_filter(name):
    global _FILTERS
    if _FILTERS is None:
        try:
            _FILTERS = run(["ffmpeg", "-hide_banner", "-filters"])
        except Exception:
            _FILTERS = ""
    return re.search(rf"^\s*\S+\s+{re.escape(name)}\s", _FILTERS, re.M) is not None


_ENCODERS = None


def has_encoder(name):
    global _ENCODERS
    if _ENCODERS is None:
        try:
            _ENCODERS = run(["ffmpeg", "-hide_banner", "-encoders"])
        except Exception:
            _ENCODERS = ""
    return re.search(rf"\s{re.escape(name)}\s", _ENCODERS) is not None


def hwaccels():
    try:
        return run(["ffmpeg", "-hide_banner", "-hwaccels"])
    except Exception:
        return ""


def setup_hw(args):
    """На Маке: декодирование и сжатие видеодвижком (VideoToolbox), если ffmpeg его умеет."""
    off = getattr(args, "no_hw", False)
    force = os.environ.get("IG_EDIT_FORCE_HW") == "1"     # для тестов на не-Маке
    HW["decode"] = not off and (force or (IS_MAC and "videotoolbox" in hwaccels()))
    HW["encode"] = not off and not getattr(args, "x264", False) and has_encoder("h264_videotoolbox")


def ffdec(src, before=(), after=()):
    """ffmpeg с одним видеовходом. На Маке исходник читает видеодвижок; если этот файл
    ему не по зубам - тихо переходим на процессор и больше этот файл аппаратно не трогаем."""
    if HW["decode"] and src not in _HW_BAD:
        try:
            return ffmpeg(*before, "-hwaccel", "videotoolbox", "-i", src, *after)
        except RuntimeError:
            out = ffmpeg(*before, "-i", src, *after)    # упало и без видеодвижка - дело не в чтении
            if src not in _HW_BAD:
                _HW_BAD.add(src)
                log(f"  {os.path.basename(src)}: аппаратное чтение не подошло, читаю процессором")
            return out
    return ffmpeg(*before, "-i", src, *after)


def font_file():
    for cand in ["/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/Library/Fonts/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
        if os.path.exists(cand):
            return cand
    if shutil.which("fc-match"):
        try:
            p = run(["fc-match", "-f", "%{file}", "sans:bold"]).strip()
            if os.path.exists(p):
                return p
        except Exception:
            pass
    return None


def esc_filter_path(p):
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def tc(sec):
    m, s = divmod(max(0.0, sec), 60)
    return f"{int(m):02d}:{s:04.1f}"


def norm_word(w):
    w = w.lower().replace("ё", "е")
    return re.sub(r"[^\w-]", "", w).strip("-")


def same_root(a, b):
    """«море»~«моря», «горы»~«горах», но не «мост»~«море»."""
    a, b = norm_word(a), norm_word(b)
    if not a or not b:
        return False
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n >= 3 and n >= min(len(a), len(b)) - 2


def stem(w):
    w = norm_word(w)
    return w if len(w) <= 5 else w[:5]


# ---------------------------------------------------------------- пробы

def probe(path):
    out = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json",
                          "-show_streams", "-show_format", path]))
    v = next((s for s in out["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in out["streams"] if s.get("codec_type") == "audio"), None)
    if not v:
        return None
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = int(v.get("tags", {}).get("rotate", rot) or rot)
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(out["format"].get("duration") or v.get("duration") or 0)
    tags = {**out["format"].get("tags", {}), **v.get("tags", {})}
    created = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
    return {
        "w": w, "h": h, "duration": round(dur, 3),
        "has_audio": a is not None,
        "transfer": v.get("color_transfer", ""),
        "hdr": v.get("color_transfer", "") in ("arib-std-b67", "smpte2084"),
        "created": created,
    }


def mean_volume(path):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn",
                        "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", p.stderr)
    return float(m.group(1)) if m else -99.0


# ---------------------------------------------------------------- распознавание

def load_backend(name="auto"):
    order = ["mlx", "faster", "openai"] if name == "auto" else [name]
    for b in order:
        try:
            if b == "mlx":
                import mlx_whisper  # noqa: F401
            elif b == "faster":
                import faster_whisper  # noqa: F401
            elif b == "openai":
                import whisper  # noqa: F401
            return b
        except Exception:
            continue
    return None


DEFAULT_MODEL = {"mlx": "mlx-community/whisper-large-v3-turbo",
                 "faster": "large-v3-turbo", "openai": "turbo"}
_MODEL_CACHE = {}


def transcribe(wav, backend, model, prompt=None):
    """Вернуть список сегментов: {text, no_speech, logprob, words:[{w,s,e,p}]}."""
    segs = []
    if backend == "mlx":
        import mlx_whisper
        kw = dict(path_or_hf_repo=model, language="ru", word_timestamps=True,
                  condition_on_previous_text=False, initial_prompt=prompt,
                  hallucination_silence_threshold=2.0)
        try:
            res = mlx_whisper.transcribe(wav, **kw)
        except TypeError:
            kw.pop("hallucination_silence_threshold")
            res = mlx_whisper.transcribe(wav, **kw)
        for s in res.get("segments", []):
            segs.append({"text": s.get("text", ""), "no_speech": s.get("no_speech_prob", 0),
                         "logprob": s.get("avg_logprob", 0),
                         "words": [{"w": x["word"].strip(), "s": x["start"], "e": x["end"],
                                    "p": x.get("probability", 1)} for x in s.get("words", [])]})
    elif backend == "faster":
        from faster_whisper import WhisperModel
        if model not in _MODEL_CACHE:
            try:
                _MODEL_CACHE[model] = WhisperModel(model, device="auto", compute_type="int8")
            except Exception as e:
                log(f"  модель {model} не загрузилась ({e}); беру medium")
                _MODEL_CACHE[model] = WhisperModel("medium", device="auto", compute_type="int8")
        it, _ = _MODEL_CACHE[model].transcribe(
            wav, language="ru", word_timestamps=True, vad_filter=True,
            condition_on_previous_text=False, initial_prompt=prompt)
        for s in it:
            segs.append({"text": s.text, "no_speech": s.no_speech_prob, "logprob": s.avg_logprob,
                         "words": [{"w": x.word.strip(), "s": x.start, "e": x.end,
                                    "p": x.probability} for x in (s.words or [])]})
    elif backend == "openai":
        import whisper
        if model not in _MODEL_CACHE:
            _MODEL_CACHE[model] = whisper.load_model(model)
        res = _MODEL_CACHE[model].transcribe(wav, language="ru", word_timestamps=True,
                                             condition_on_previous_text=False, initial_prompt=prompt)
        for s in res.get("segments", []):
            segs.append({"text": s.get("text", ""), "no_speech": s.get("no_speech_prob", 0),
                         "logprob": s.get("avg_logprob", 0),
                         "words": [{"w": x["word"].strip(), "s": x["start"], "e": x["end"],
                                    "p": x.get("probability", 1)} for x in s.get("words", [])]})
    return segs


def clean_words(segs):
    words = []
    for s in segs:
        if HALLUCINATIONS.search(s["text"] or ""):
            continue
        if s["no_speech"] > 0.6 and s["logprob"] < -1.0:
            continue
        for w in s["words"]:
            if not norm_word(w["w"]):
                continue
            if w["e"] <= w["s"]:
                w["e"] = w["s"] + 0.08
            words.append({"w": w["w"], "s": round(w["s"], 3), "e": round(w["e"], 3),
                          "p": round(float(w["p"]), 3)})
    return words


# ---------------------------------------------------------------- scan

def list_clips(folder):
    clips = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".", "_"))]
        rel = os.path.relpath(root, folder)
        top = rel.split(os.sep)[0].lower() if rel != "." else ""
        for f in files:
            if os.path.splitext(f)[1].lower() in VIDEO_EXT and not f.startswith("."):
                role = "a" if top in A_DIRS else ("b" if top in B_DIRS else None)
                clips.append((os.path.join(root, f), role))
    return clips


def make_sheets(clip_path, info, out_jpg, mid_jpg):
    d = info["duration"]
    tmp = []
    for i, frac in enumerate((0.1, 0.37, 0.63, 0.9)):
        t = max(0.0, min(d - 0.1, d * frac))
        p = out_jpg + f".{i}.jpg"
        ffdec(clip_path, ("-ss", f"{t:.2f}"), ("-frames:v", "1", "-vf", "scale=-2:360", p))
        tmp.append(p)
    ins = []
    for p in tmp:
        ins += ["-i", p]
    ffmpeg(*ins, "-filter_complex",
           "".join(f"[{i}:v]scale=-2:360,setsar=1[v{i}];" for i in range(4))
           + "".join(f"[v{i}]" for i in range(4)) + "hstack=4", out_jpg)
    ffmpeg("-i", tmp[1], "-vf",
           "scale=270:480:force_original_aspect_ratio=decrease,pad=270:480:(ow-iw)/2:(oh-ih)/2:color=black",
           mid_jpg)
    for p in tmp:
        os.remove(p)


def overview(mid_dir, out_jpg, labels):
    files = sorted(f for f in os.listdir(mid_dir) if f.endswith(".jpg"))
    if not files:
        return
    cols = 4
    rows = (len(files) + cols - 1) // cols
    fnt = font_file()
    vf = []
    if fnt:
        vf.append(f"drawtext=fontfile='{esc_filter_path(fnt)}':text='%{{eif\\:n+1\\:d}}':"
                  "x=10:y=10:fontsize=40:fontcolor=white:box=1:boxcolor=black@0.6")
    vf.append(f"tile={cols}x{rows}:padding=4:color=gray")
    ffmpeg("-framerate", "1", "-i", os.path.join(mid_dir, "%03d.jpg"), "-vf", ",".join(vf),
           "-frames:v", "1", out_jpg)


def cmd_scan(folder, args):
    work = os.path.join(folder, WORKDIR, "work")
    os.makedirs(os.path.join(work, "transcripts"), exist_ok=True)
    sheets = os.path.join(work, "sheets")
    mids = os.path.join(sheets, "_mid")
    shutil.rmtree(mids, ignore_errors=True)
    os.makedirs(mids, exist_ok=True)

    found = list_clips(folder)
    if not found:
        raise SystemExit(f"В {folder} нет видео ({', '.join(sorted(VIDEO_EXT))}).")
    prompt = None
    if args.script and os.path.exists(args.script):
        prompt = " ".join(parse_script(open(args.script, encoding="utf-8").read())["text_lines"])[:600]

    labels = load_json(os.path.join(work, "labels.json"), {})
    backend = None
    clips = []
    for path, dir_role in found:
        info = probe(path)
        if not info:
            continue
        clips.append({"path": os.path.relpath(path, folder), "abs": path, "dir_role": dir_role, **info})
    clips.sort(key=lambda c: (c["created"] or "~", c["path"]))

    for idx, c in enumerate(clips, 1):
        c["n"] = idx
        name = c["path"]
        log(f"[{idx}/{len(clips)}] {name}  {c['duration']:.1f}с  {c['w']}x{c['h']}"
            + ("  HDR" if c["hdr"] else ""))
        base = re.sub(r"[^\w.-]", "_", name)
        make_sheets(c["abs"], c, os.path.join(sheets, f"{idx:02d}_{base}.jpg"),
                    os.path.join(mids, f"{idx:03d}.jpg"))

        forced = (labels.get(name) or {}).get("role") or c["dir_role"]
        words = []
        vol = mean_volume(c["abs"]) if c["has_audio"] else -99.0
        c["volume_db"] = vol
        need_asr = c["has_audio"] and vol > -45 and forced != "b"
        cache = os.path.join(work, "transcripts", base + ".json")
        if need_asr:
            cached = load_json(cache, None)
            if cached and cached.get("size") == os.path.getsize(c["abs"]):
                words = cached["words"]
            else:
                if backend is None:
                    backend = load_backend(args.asr)
                    if not backend:
                        raise SystemExit("Нет распознавания речи. Запустите setup_mac.sh "
                                         "или pip install mlx-whisper / faster-whisper.")
                    log(f"  распознавание: {backend}, модель {args.model or DEFAULT_MODEL[backend]}")
                wav = os.path.join(work, "_tmp.wav")
                ffmpeg("-i", c["abs"], "-vn", "-ac", "1", "-ar", "16000", wav)
                t0 = time.time()
                words = clean_words(transcribe(wav, backend, args.model or DEFAULT_MODEL[backend], prompt))
                os.remove(wav)
                log(f"  {len(words)} слов за {time.time() - t0:.0f}с")
                json.dump({"size": os.path.getsize(c["abs"]), "words": words},
                          open(cache, "w", encoding="utf-8"), ensure_ascii=False)
        speech = sum(w["e"] - w["s"] for w in words)
        c["words"] = len(words)
        c["speech_ratio"] = round(speech / c["duration"], 2) if c["duration"] else 0
        c["text"] = " ".join(w["w"] for w in words)[:300]
        if forced in ("a", "b"):
            c["role"] = forced
        else:
            c["role"] = "a" if (len(words) >= 4 and c["speech_ratio"] >= 0.2) else "b"
        c.pop("abs")

    overview(mids, os.path.join(sheets, "_overview.jpg"), labels)
    save_json(os.path.join(work, "scan.json"), {"folder": os.path.abspath(folder), "clips": clips})
    na = sum(c["role"] == "a" for c in clips)
    log(f"\nКлипов: {len(clips)}. Говорю в камеру: {na}. Перебивки: {len(clips) - na}.")
    for c in clips:
        tag = "ГОВОРЮ " if c["role"] == "a" else "ЛОКАЦИЯ"
        log(f"  {c['n']:>2}. {tag}  {c['path']:<32} {c['duration']:5.1f}с  "
            + (f"«{c['text'][:60]}»" if c["role"] == "a" else ""))
    log(f"Превью: {sheets}/_overview.jpg (номера = порядок выше)")
    return clips


# ---------------------------------------------------------------- сценарий

def parse_script(raw):
    """Строка = бит. Метки: [b] / [b: море] перебивка, [лицо] без перебивки.
    ЭКРАН: текст / [экран: текст] - карточка хука. Пустые строки и # - пропуск."""
    lines, hook = [], None
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"(?i)^(?:экран|на экране|hook|хук на экране)\s*:\s*(.+)$", s)
        if m:
            hook = m.group(1).strip()
            continue
        m = re.search(r"(?i)\[экран\s*:\s*([^\]]+)\]", s)
        if m:
            hook = hook or m.group(1).strip()
            s = s.replace(m.group(0), "").strip()
        broll, face, kw = False, False, None
        m = re.search(r"(?i)\[(?:b|б|перебивка)(?:\s*:\s*([^\]]+))?\]", s)
        if m:
            broll, kw = True, (m.group(1) or "").strip() or None
            s = s.replace(m.group(0), "").strip()
        m = re.search(r"(?i)\[(?:лицо|face)\]", s)
        if m:
            face = True
            s = s.replace(m.group(0), "").strip()
        s = re.sub(r"^\s*(?:\d+[.)]|[-–—•])\s*", "", s)
        s = re.sub(r"^\s*\d{1,2}:\d{2}(?:\.\d)?\s*", "", s)
        if norm_word(s):
            lines.append({"text": s, "broll": broll, "face": face, "kw": kw})
    return {"lines": lines, "hook": hook, "text_lines": [l["text"] for l in lines]}


# ---------------------------------------------------------------- план

def load_json(p, default):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(obj, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def words_for(folder, clip):
    base = re.sub(r"[^\w.-]", "_", clip["path"])
    d = load_json(os.path.join(folder, WORKDIR, "work", "transcripts", base + ".json"), {})
    return d.get("words", [])


def make_pieces(clip, words, i0, i1, style, pad_in=0.06, pad_out=0.12):
    """Слова [i0..i1] одного клипа -> куски без длинных пауз и слов-паразитов."""
    keep = [k for k in range(i0, i1 + 1) if norm_word(words[k]["w"]) not in FILLERS]
    if not keep:
        return []
    groups, cur = [], [keep[0]]
    for k in keep[1:]:
        prev = cur[-1]
        if words[k]["s"] - words[prev]["e"] > style["gap"] or k != prev + 1 and \
                words[k]["s"] - words[prev]["e"] > 0.2:
            groups.append(cur)
            cur = [k]
        else:
            cur.append(k)
    groups.append(cur)
    pieces = []
    for g in groups:
        a, b = g[0], g[-1]
        lo = words[a - 1]["e"] + 0.02 if a > 0 else 0.0
        hi = words[b + 1]["s"] - 0.02 if b + 1 < len(words) else clip["duration"]
        s = max(lo, words[a]["s"] - pad_in, 0.0)
        e = min(hi, words[b]["e"] + pad_out, clip["duration"])
        if e - s < 0.2:
            continue
        pieces.append({"src": clip["path"], "in": round(s, 3), "out": round(e, 3),
                       "words": [dict(words[k]) for k in g]})
    return pieces


def match_line(line_stems, takes):
    """takes: [(clip_idx, words, stems)]. Лучшее окно; при равенстве - более поздний дубль."""
    n = len(line_stems)
    cands = []
    for ci, (clip, words, stems) in enumerate(takes):
        for i in range(len(stems)):
            for m in range(max(1, n - 3), n + 4):
                if i + m > len(stems):
                    break
                win = stems[i:i + m]
                sm = difflib.SequenceMatcher(None, line_stems, win, autojunk=False)
                r = sm.ratio()
                if r < 0.45:
                    continue
                blocks = [b for b in sm.get_matching_blocks() if b.size]
                if not blocks:
                    continue
                j0 = i + blocks[0].b
                j1 = i + blocks[-1].b + blocks[-1].size - 1
                cands.append((r, ci, j0, j1))
    if not cands:
        return None
    best = max(c[0] for c in cands)
    near = [c for c in cands if c[0] >= best - 0.04]
    near.sort(key=lambda c: (c[1], c[2]))
    return near[-1]


def plan_with_script(folder, clips, script, style):
    takes = []
    for c in clips:
        if c["role"] != "a":
            continue
        w = words_for(folder, c)
        if w:
            takes.append((c, w, [stem(x["w"]) for x in w]))
    pieces, missing = [], []
    for li, line in enumerate(script["lines"], 1):
        ls = [stem(x) for x in line["text"].split() if norm_word(x)]
        hit = match_line(ls, takes)
        if not hit:
            missing.append(li)
            continue
        r, ci, j0, j1 = hit
        clip, words, _ = takes[ci]
        for p in make_pieces(clip, words, j0, j1, style):
            p.update(line=li, match=round(r, 2), script=line["text"])
            pieces.append(p)
    return pieces, missing


def plan_free(folder, clips, style):
    """Без сценария: фразы по паузам, повторы (новые дубли) вытесняют старые."""
    phrases = []
    for c in clips:
        if c["role"] != "a":
            continue
        w = words_for(folder, c)
        if not w:
            continue
        cur = [0]
        for k in range(1, len(w)):
            gap = w[k]["s"] - w[k - 1]["e"]
            if gap > 0.7 or re.search(r"[.!?…]$", w[k - 1]["w"]):
                phrases.append((c, w, cur))
                cur = [k]
            else:
                cur.append(k)
        phrases.append((c, w, cur))
    # Новый дубль заменяет старый НА ЕГО МЕСТЕ: переснятое вступление остаётся вступлением.
    good = [i for i, (c, w, idx) in enumerate(phrases)
            if sum(w[k]["p"] for k in idx) / len(idx) >= 0.35]
    st = {i: [stem(phrases[i][1][k]["w"]) for k in phrases[i][2]] for i in good}
    replaced_by = {}
    for pos, i in enumerate(good):
        for j in good[pos + 1:]:
            if j - i > 8:
                break
            a, b = st[i], st[j]
            if difflib.SequenceMatcher(None, a, b[:len(a)], autojunk=False).ratio() > 0.6 or \
                    (len(a) >= 3 and a[:3] == b[:3]):
                replaced_by[i] = j
                break
    consumed, keep = set(), []
    for i in good:
        if i in consumed:
            continue
        j = i
        while j in replaced_by:
            j = replaced_by[j]
            consumed.add(j)
        keep.append(phrases[j])
    pieces = []
    for li, (c, w, idx) in enumerate(keep, 1):
        for p in make_pieces(c, w, idx[0], idx[-1], style):
            p.update(line=li, script=" ".join(w[k]["w"] for k in idx))
            pieces.append(p)
    return pieces


def assign_zoom(pieces, style):
    z = 1.0
    for i, p in enumerate(pieces):
        if i and pieces[i - 1]["src"] == p["src"]:
            z = style["punch"] if z == 1.0 else 1.0
        else:
            z = 1.0
        p["zoom"] = z
        p.setdefault("focus", [0.5, 0.42])


def place_broll(pieces, clips, labels, script, style):
    """Перебивки поверх речи. Возвращает список {piece, offset, dur, src, src_in, label}."""
    fps = FPS
    starts, t = [], 0.0
    for p in pieces:
        starts.append(t)
        t += round((p["out"] - p["in"]) * fps) / fps
    total = t
    if total < 4 or not pieces:
        return []
    pool = []
    for c in clips:
        lab = labels.get(c["path"], {})
        if c["role"] != "b" or lab.get("skip"):
            continue
        a, b = 0.7, max(0.7, c["duration"] - 0.5)
        if c["duration"] < 2.0:
            a, b = 0.1, c["duration"] - 0.1
        if b - a < 1.0:
            continue
        pool.append({"src": c["path"], "label": lab.get("label") or os.path.splitext(
            os.path.basename(c["path"]))[0], "free": a, "end": b, "used": 0,
            "focus": [lab.get("focus_x", 0.5), lab.get("focus_y", 0.5)]})
    if not pool:
        return []

    lines = script["lines"] if script else []
    line_of = lambda p: lines[p["line"] - 1] if lines and 0 < p.get("line", 0) <= len(lines) else {}
    first_line = pieces[0].get("line")
    last_line = pieces[-1].get("line")
    hook_end = max(2.0, sum(round((p["out"] - p["in"]) * fps) / fps
                            for p in pieces if p.get("line") == first_line) if lines else 2.0)
    hook_end = min(hook_end, 4.0)
    cta_start = min(starts[i] for i, p in enumerate(pieces) if p.get("line") == last_line)

    eps = 0.06
    qdur = lambda p: round((p["out"] - p["in"]) * fps) / fps

    def forbidden(a, b):
        if a < hook_end - eps or b > cta_start + eps:
            return True
        for i, p in enumerate(pieces):
            if line_of(p).get("face") and a < starts[i] + qdur(p) - eps and b > starts[i] + eps:
                return True
        return False

    word_starts = []
    for i, p in enumerate(pieces):
        for w in p["words"]:
            word_starts.append((starts[i] + max(0.0, w["s"] - p["in"]), i, w))
    word_starts.sort(key=lambda x: x[0])

    def pick(text, need):
        st = [x for x in (text or "").split() if len(norm_word(x)) >= 3]
        best = None
        for c in pool:
            avail = c["end"] - c["free"]
            if avail < 1.2:
                continue
            lab = [x for x in re.split(r"[\s_,.;-]+", c["label"]) if len(norm_word(x)) >= 3]
            hit = any(same_root(a, b) for a in st for b in lab)
            score = (10 if hit else 0) - c["used"] * 3 + min(avail, need)
            if best is None or score > best[0]:
                best = (score, c)
        return best[1] if best else None

    out, used_until = [], -1.0
    lo, hi = style["broll_len"]

    def overlaps(a, b):
        for x in out:
            s0 = starts[x["piece"]] + x["offset"]
            if a < s0 + x["dur"] + 0.3 and b > s0 - 0.3:
                return True
        return False

    def add(a, dur, text):
        nonlocal used_until
        c = pick(text, dur)
        if not c:
            return False
        dur = min(dur, c["end"] - c["free"])
        if dur < 1.2:
            return False
        pi = max(i for i, s in enumerate(starts) if s <= a + 1e-6)
        out.append({"piece": pi, "offset": round(a - starts[pi], 3), "dur": round(dur, 2),
                    "src": c["src"], "src_in": round(c["free"], 2), "label": c["label"],
                    "focus": c["focus"]})
        c["free"] += dur + 0.3
        c["used"] += 1
        used_until = a + dur
        return True

    # 1) строки с [b]
    for i, p in enumerate(pieces):
        ln = line_of(p)
        if ln.get("broll") and (i == 0 or pieces[i - 1].get("line") != p.get("line")):
            span = sum(qdur(q) for q in pieces if q.get("line") == p["line"])
            a = starts[i] + 0.04
            dur = min(max(span - 0.04, lo), 3.5)
            if not forbidden(a, a + dur) and not overlaps(a, a + dur):
                add(a, dur, (ln.get("kw") or "") + " " + ln.get("text", ""))
    # 2) равномерно до целевой доли
    if style["broll"] > 0:
        avg = (lo + hi) / 2
        usable = max(0.0, cta_start - hook_end)
        k = max(1, round(style["broll"] * total / avg))
        gap = max(style["face_min"], (usable - k * avg) / k)
        ends = sorted(starts[j] + (x["e"] - q["in"]) for j, q in enumerate(pieces) for x in q["words"])
        nxt = hook_end + min(gap / 2, 1.0)
        for ws, i, w in word_starts:
            if ws < nxt or not (ws >= used_until + style["face_min"] or not out):
                continue
            if sum(b["dur"] for b in out) / total >= style["broll"]:
                break
            ok = [e for e in ends if ws + lo <= e <= ws + hi]
            dur = (min(ok, key=lambda e: abs(e - ws - avg)) - ws + 0.08) if ok else avg
            if forbidden(ws, ws + dur):
                shorter = [e for e in ends if ws + 1.2 <= e - 0.0 and not forbidden(ws, e + 0.08)]
                if not shorter:
                    continue
                dur = max(shorter) - ws + 0.08
                if dur > hi:
                    continue
            if overlaps(ws, ws + dur):
                continue
            text = " ".join(x["w"] for j, q in enumerate(pieces) for x in q["words"]
                            if ws <= starts[j] + x["s"] - q["in"] <= ws + dur)
            if add(ws, dur, text):
                nxt = ws + dur + gap
    out.sort(key=lambda b: (b["piece"], b["offset"]))
    return out


def plan_name(args):
    return f"plan_{args.tag}.json" if getattr(args, "tag", None) else "plan.json"


def cmd_plan(folder, args):
    work = os.path.join(folder, WORKDIR, "work")
    scan = load_json(os.path.join(work, "scan.json"), None)
    if not scan:
        raise SystemExit("Сначала scan.")
    clips = scan["clips"]
    labels = load_json(os.path.join(work, "labels.json"), {})
    for c in clips:
        r = (labels.get(c["path"]) or {}).get("role")
        if r in ("a", "b"):
            c["role"] = r
    style = dict(STYLES[args.style])
    if args.broll is not None:
        style["broll"] = args.broll
    script = None
    sp = args.script or (os.path.join(folder, "script.txt") if os.path.exists(os.path.join(folder, "script.txt")) else None)
    if sp:
        script = parse_script(open(sp, encoding="utf-8").read())
    if script and script["lines"]:
        pieces, missing = plan_with_script(folder, clips, script, style)
    else:
        pieces, missing = plan_free(folder, clips, style), []
    if not pieces:
        raise SystemExit("Не нашлось ни одного куска речи. Проверьте, что дубли распознались (scan).")
    assign_zoom(pieces, style)
    broll = place_broll(pieces, clips, labels, script, style)
    hook = args.hook or (script or {}).get("hook")
    plan = {
        "version": 1, "style": args.style, "fps": FPS,
        "hook_text": hook, "hook_dur": 2.5,
        "captions": {"on": True, "font": args.font, "size": 82, "highlight": "#FFD400",
                     "upper": False, "max_words": 3},
        "grade": "soft", "push": style["push"], "music": args.music, "music_db": -20,
        "pieces": [{"id": i + 1, **p} for i, p in enumerate(pieces)],
        "broll": broll,
        "missing_lines": missing,
    }
    save_json(os.path.join(work, plan_name(args)), plan)
    total = sum(round((p["out"] - p["in"]) * FPS) / FPS for p in pieces)
    cov = sum(b["dur"] for b in broll)
    log(f"План: {len(pieces)} кусков речи, {len(broll)} перебивок, ~{total:.1f}с, "
        f"перебивки {cov / total * 100:.0f}% времени.")
    if missing:
        log(f"Не нашлись в дублях строки сценария: {', '.join(map(str, missing))}")
    return plan


# ---------------------------------------------------------------- рендер

def timeline(plan):
    fps = plan["fps"]
    pieces = plan["pieces"]
    F, frames = [], 0
    for p in pieces:
        n = max(1, round((p["out"] - p["in"]) * fps))
        p["_n"], p["_F"] = n, frames
        p["_out_q"] = p["in"] + n / fps
        F.append(frames)
        frames += n
    owner = [("a", i) for i, p in enumerate(pieces) for _ in range(p["_n"])]
    for bi, b in enumerate(plan.get("broll", [])):
        if b.get("piece") is None or b["piece"] - 0 >= len(pieces) + 1:
            continue
        pi = b["piece"]
        if pi >= len(pieces):
            continue
        s = pieces[pi]["_F"] + round(b.get("offset", 0) * fps)
        n = round(b["dur"] * fps)
        b["_S"], b["_N"] = s, n
        for f in range(max(0, s), min(frames, s + n)):
            owner[f] = ("b", bi)
    # огрызки лица короче ~0.33с рядом с перебивкой отдаём перебивке: иначе мелькание
    f = 0
    while f < frames:
        k = owner[f]
        g = f
        while g < frames and owner[g] == k:
            g += 1
        if k[0] == "a" and g - f < 10:
            left = owner[f - 1] if f > 0 else None
            right = owner[g] if g < frames else None
            take = left if left and left[0] == "b" else (right if right and right[0] == "b" else None)
            if take:
                for x in range(f, g):
                    owner[x] = take
        f = g
    segs, f = [], 0
    while f < frames:
        k = owner[f]
        g = f
        while g < frames and owner[g] == k:
            g += 1
        if k[0] == "a":
            p = pieces[k[1]]
            segs.append({"kind": "a", "src": p["src"], "t": p["in"] + (f - p["_F"]) / fps,
                         "n": g - f, "zoom": p.get("zoom", 1.0), "focus": p.get("focus", [0.5, 0.42]),
                         "f0": f, "ref": p["id"]})
        else:
            b = plan["broll"][k[1]]
            segs.append({"kind": "b", "src": b["src"], "t": max(0.0, b.get("src_in", 0) + (f - b["_S"]) / fps),
                         "n": g - f, "focus": b.get("focus", [0.5, 0.5]), "f0": f,
                         "k0": f - b["_S"], "N": b["_N"], "label": b.get("label", "")})
        f = g
    return segs, frames


def seg_filter(seg, info, W, H, plan):
    chain = []
    if info.get("hdr"):
        if has_filter("zscale"):
            chain.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                         "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
        else:
            chain.append("format=yuv420p")
    chain.append(f"fps={FPS}")
    sw, sh = info["w"], info["h"]
    fx, fy = seg["focus"]
    if seg["kind"] == "b" and plan.get("push", 0) > 0 and has_filter("zoompan"):
        u = 1.5
        cw, ch = int(W * u) // 2 * 2, int(H * u) // 2 * 2
        s = max(cw / sw, ch / sh)
        tw, th = int(round(sw * s / 2) * 2), int(round(sh * s / 2) * 2)
        x, y = int((tw - cw) * fx), int((th - ch) * fy)
        push = plan["push"]
        N = max(1, seg["N"])
        chain.append(f"scale={tw}:{th}:flags=bicubic,crop={cw}:{ch}:{x}:{y}")
        chain.append(f"zoompan=z='max(1,1+{push}*({seg['k0']}+on)/{N})':"
                     f"x='(iw-iw/zoom)*{fx}':y='(ih-ih/zoom)*{fy}':d=1:s={W}x{H}:fps={FPS}")
    else:
        z = seg.get("zoom", 1.0)
        s = max(W / sw, H / sh) * z
        tw, th = int(round(sw * s / 2) * 2), int(round(sh * s / 2) * 2)
        tw, th = max(tw, W), max(th, H)
        x, y = int((tw - W) * fx), int((th - H) * fy)
        chain.append(f"scale={tw}:{th}:flags=lanczos,crop={W}:{H}:{x}:{y}")
    if plan.get("grade") == "soft":
        chain.append("eq=contrast=1.04:saturation=1.08,unsharp=5:5:0.3:5:5:0")
    chain.append("setsar=1")
    chain.append("tpad=stop_mode=clone:stop_duration=3")
    return ",".join(chain)


def ass_color(hexrgb, alpha=0):
    h = hexrgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def caption_words(plan):
    fps = plan["fps"]
    out = []
    for p in plan["pieces"]:
        base = p["_F"] / fps
        for w in p["words"]:
            s = base + max(0.0, w["s"] - p["in"])
            e = base + min(p["_out_q"] - p["in"], w["e"] - p["in"])
            if e <= s:
                continue
            txt = w["w"].replace("«", "").replace("»", "").replace('"', "")
            txt = re.sub(r"[.,;:…]+$", "", txt)
            if not norm_word(txt) or norm_word(txt) in FILLERS:
                continue
            out.append({"w": txt, "s": s, "e": e, "brk": bool(re.search(r"[,;:]$", w["w"])),
                        "end": bool(re.search(r"[.!?…]$", w["w"]))})
    return out


def chunk_words(words, max_words=3, max_chars=20):
    chunks, cur = [], []
    for i, w in enumerate(words):
        txt = " ".join(x["w"] for x in cur + [w])
        tail_ok = w["end"] and len(cur) <= max_words and len(txt) <= max_chars + 7 \
            and w["s"] - (cur[-1]["e"] if cur else w["s"]) <= 0.35
        if cur and not tail_ok and (len(cur) >= max_words or len(txt) > max_chars
                                    or w["s"] - cur[-1]["e"] > 0.35):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if w["end"] or (w["brk"] and len(cur) >= 2):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def build_captions(plan, total_sec, ass_path, srt_path):
    cap = plan.get("captions", {})
    font = cap.get("font") or "Arial"
    size = int(cap.get("size", 82))
    hl = ass_color(cap.get("highlight", "#FFD400"))
    white = "&H00FFFFFF"
    words = caption_words(plan)
    chunks = chunk_words(words, cap.get("max_words", 3))
    up = cap.get("upper")
    esc = lambda s: s.replace("\\", "/").replace("{", "(").replace("}", ")")
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{font},{size},{white},{white},&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,90,90,520,204",
        f"Style: Hook,{font},86,&H00141414,&H00141414,&H00FFFFFF,&H00000000,-1,0,0,0,100,100,0,0,3,18,0,8,110,110,300,204",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    srt, n = [], 0
    for ci, ch in enumerate(chunks):
        c_end = ch[-1]["e"] + 0.15
        nxt = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else total_sec
        if nxt - ch[-1]["e"] < 0.35:
            c_end = nxt
        c_end = min(c_end, nxt, total_sec)
        toks = [esc(w["w"].upper() if up else w["w"]) for w in ch]
        if cap.get("on", True):
            for wi, w in enumerate(ch):
                s = ch[0]["s"] if wi == 0 else w["s"]
                e = ch[wi + 1]["s"] if wi + 1 < len(ch) else c_end
                if e <= s:
                    continue
                body = " ".join((f"{{\\1c{hl}}}{t}{{\\1c{white}}}" if k == wi else t)
                                for k, t in enumerate(toks))
                pop = "{\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}" if wi == 0 else ""
                lines.append(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Cap,,0,0,0,,{pop}{body}")
        n += 1
        fmt = lambda t: f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(round(t % 1 * 1000)) % 1000:03d}"
        srt += [str(n), f"{fmt(ch[0]['s'])} --> {fmt(c_end)}", " ".join(w["w"] for w in ch), ""]
    if plan.get("hook_text"):
        d = min(plan.get("hook_dur", 2.5), total_sec)
        lines.append(f"Dialogue: 1,{ass_time(0)},{ass_time(d)},Hook,,0,0,0,,{{\\fad(0,150)}}"
                     + esc(plan["hook_text"].upper() if up else plan["hook_text"]))
    open(ass_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    open(srt_path, "w", encoding="utf-8").write("\n".join(srt))
    return len(chunks)


def contact_sheet(video, segs, total, out_jpg, fps):
    picks = [s["f0"] + s["n"] // 2 for s in segs]
    if len(picks) > 24:
        step = len(picks) / 24
        picks = [picks[int(i * step)] for i in range(24)]
    cols = 4
    rows = (len(picks) + cols - 1) // cols
    sel = "+".join(f"eq(n\\,{p})" for p in picks)
    vf = [f"select='{sel}'", "scale=270:480"]
    fnt = font_file()
    if fnt:
        vf.append(f"drawtext=fontfile='{esc_filter_path(fnt)}':text='%{{pts\\:hms}}':x=8:y=8:"
                  "fontsize=26:fontcolor=white:box=1:boxcolor=black@0.6")
    vf.append(f"tile={cols}x{rows}:padding=4:color=gray")
    ffmpeg("-i", video, "-vf", ",".join(vf), "-fps_mode", "vfr", "-frames:v", "1", out_jpg)


def cmd_render(folder, args):
    work = os.path.join(folder, WORKDIR, "work")
    outd = os.path.join(folder, WORKDIR, "out")
    os.makedirs(outd, exist_ok=True)
    plan = load_json(os.path.join(work, plan_name(args)), None)
    scan = load_json(os.path.join(work, "scan.json"), None)
    if not plan or not scan:
        raise SystemExit("Сначала scan и plan.")
    if args.music:
        plan["music"] = args.music
    info = {c["path"]: c for c in scan["clips"]}
    W, H = (540, 960) if args.preview else (1080, 1920)
    t_start = time.time()
    color = ["-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-colorspace", "bt709"]
    x264 = ["-c:v", "libx264", "-preset", "ultrafast" if args.preview else "medium",
            "-crf", "23" if args.preview else "18"] + color
    prores_sw = ["-c:v", "prores_ks", "-profile:v", "0" if args.preview else "1",
                 "-vendor", "apl0", "-pix_fmt", "yuv422p10le"]
    sim = os.environ.get("IG_EDIT_SIM_HW") == "1"     # тест Мак-пути на машине без видеодвижка
    if HW["encode"] or sim:
        # Мак: промежуточные куски в ProRes (каждый кадр сам по себе - склейка копированием
        # безопасна; в M1 Pro/Max для ProRes отдельный аппаратный блок), финал - видеодвижком.
        inter = {"opts": (["-c:v", "prores_videotoolbox"] if has_encoder("prores_videotoolbox") or sim
                          else prores_sw), "ext": ".mov"}
        final = (["-c:v", "h264_videotoolbox", "-b:v", "6M" if args.preview else "16M",
                  "-profile:v", "high"] + color) if has_encoder("h264_videotoolbox") else x264
        enc_name = "видеодвижок Mac"
        clean_copy = False
    else:
        # без видеодвижка: куски сразу в H.264 с одинаковыми настройками, чистая версия -
        # копированием, сжатие один раз на кусок и один раз на черновик с субтитрами.
        inter = {"opts": x264 + ["-video_track_timescale", "15360"], "ext": ".mp4"}
        final = x264
        enc_name = "x264 (процессор)"
        clean_copy = True
    jobs = args.jobs or max(2, min(6, (os.cpu_count() or 4) // 2))
    segs, frames = timeline(plan)
    total = frames / FPS
    tmp = os.path.join(work, "render")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)

    log(f"Монтаж: {len(segs)} склеек, {total:.1f}с, {W}x{H}; чтение: "
        f"{'видеодвижок Mac' if HW['decode'] else 'процессор'}, сжатие: {enc_name}, потоков: {jobs}")

    def render_seg(item):
        i, sg = item
        src = os.path.join(folder, sg["src"])
        out = os.path.join(tmp, f"v{i:03d}{inter['ext']}")
        args_ = lambda o: ("-vf", seg_filter(sg, info[sg["src"]], W, H, plan), "-frames:v", sg["n"],
                           "-an", *o, "-r", FPS, out)
        used = inter["opts"]
        try:
            ffdec(src, ("-ss", f"{max(0.0, sg['t']):.3f}"), args_(used))
        except RuntimeError:
            if used[:2] != ["-c:v", "prores_videotoolbox"]:
                raise
            if inter["opts"] is used:
                inter["opts"] = prores_sw
                log("  аппаратный ProRes не подошёл, промежуточные куски сжимаю процессором")
            ffdec(src, ("-ss", f"{max(0.0, sg['t']):.3f}"), args_(prores_sw))
        return out

    with ThreadPoolExecutor(jobs) as ex:
        vparts = list(ex.map(render_seg, enumerate(segs)))
    listf = os.path.join(tmp, "v.txt")
    with open(listf, "w") as lf:
        lf.writelines(f"file '{p}'\n" for p in vparts)
    vcut = os.path.join(tmp, "video" + inter["ext"])
    ffmpeg("-f", "concat", "-safe", "0", "-i", listf, "-c", "copy", vcut)

    # звук: куски речи с точной длиной в сэмплах, короткие фейды против щелчков
    def render_audio(item):
        i, p = item
        n = p["_n"]
        dur = n / FPS
        ap = os.path.join(tmp, f"a{i:03d}.wav")
        src = os.path.join(folder, p["src"])
        if info[p["src"]]["has_audio"]:
            ffmpeg("-ss", f"{p['in']:.3f}", "-i", src, "-t", f"{dur + 0.2:.3f}", "-vn",
                   "-ac", "2", "-ar", "48000",
                   "-af", f"apad,atrim=end_sample={n * 1600},"
                          f"afade=t=in:d=0.012,afade=t=out:st={dur - 0.012:.3f}:d=0.012",
                   "-c:a", "pcm_s16le", ap)
        else:
            ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{dur:.4f}",
                   "-c:a", "pcm_s16le", ap)
        return ap

    with ThreadPoolExecutor(jobs) as ex:
        aparts = list(ex.map(render_audio, enumerate(plan["pieces"])))
    alist = os.path.join(tmp, "a.txt")
    with open(alist, "w") as lf:
        lf.writelines(f"file '{p}'\n" for p in aparts)
    speech = os.path.join(tmp, "speech.wav")
    ffmpeg("-f", "concat", "-safe", "0", "-i", alist, "-c", "copy", speech)
    voice_fx = ("highpass=f=80,acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2,"
                "loudnorm=I=-14:TP=-1.5:LRA=11")
    audio = os.path.join(tmp, "audio.m4a")
    fade = f"afade=t=out:st={max(0.0, total - 0.4):.3f}:d=0.4"
    music = plan.get("music")
    if music and os.path.exists(os.path.expanduser(music)):
        mdb = plan.get("music_db", -20)
        ffmpeg("-i", speech, "-stream_loop", "-1", "-i", os.path.expanduser(music), "-filter_complex",
               f"[0:a]{voice_fx},asplit=2[v][sc];"
               f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={mdb}dB,atrim=0:{total:.3f}[m];"
               f"[m][sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[md];"
               f"[v][md]amix=inputs=2:duration=first:normalize=0,{fade}[out]",
               "-map", "[out]", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", audio)
    else:
        ffmpeg("-i", speech, "-af", f"{voice_fx},{fade}", "-c:a", "aac", "-b:a", "192k",
               "-t", f"{total:.3f}", audio)

    tg = f"_{args.tag}" if args.tag else ""
    ass = os.path.join(outd, f"captions{tg}.ass")
    srt = os.path.join(outd, f"captions{tg}.srt")
    nchunks = build_captions(plan, total, ass, srt)

    suffix = (f"_{args.tag}" if args.tag else "") + ("_preview" if args.preview else "")
    clean = os.path.join(outd, f"clean{suffix}.mp4")
    draft = os.path.join(outd, f"draft{suffix}.mp4")
    sub = f"ass='{esc_filter_path(ass)}'"
    if args.fontsdir:
        sub = f"ass='{esc_filter_path(ass)}':fontsdir='{esc_filter_path(os.path.expanduser(args.fontsdir))}'"
    mux = ["-map", "0:v", "-map", "1:a", "-c:a", "copy", "-movflags", "+faststart", "-shortest"]
    with ThreadPoolExecutor(2) as ex:          # чистая версия и черновик с субтитрами одновременно
        futs = [ex.submit(ffmpeg, "-i", vcut, "-i", audio, *(["-c:v", "copy"] if clean_copy else final),
                          *mux, clean),
                ex.submit(ffmpeg, "-i", vcut, "-i", audio, "-vf", sub, *final, *mux, draft)]
        for f in futs:
            f.result()
    contact_sheet(draft, segs, total, os.path.join(outd, f"contact{suffix}.jpg"), FPS)
    write_edl(plan, segs, os.path.join(outd, f"edit_list{tg}.txt"))
    shutil.rmtree(tmp, ignore_errors=True)
    nb = sum(s["kind"] == "b" for s in segs)
    log(f"\nГотово за {time.time() - t_start:.0f}с: {draft}\n  {total:.1f}с, склеек {len(segs)}, из них перебивок {nb}, "
        f"субтитров {nchunks}\n  без текста для CapCut: {clean}\n  субтитры: {srt}")
    return draft


def write_edl(plan, segs, path):
    pieces = {p["id"]: p for p in plan["pieces"]}
    lines = ["МОНТАЖНЫЙ ЛИСТ", "время в ролике    что       исходник                 в исходнике   текст", ""]
    for s in segs:
        a = s["f0"] / FPS
        b = (s["f0"] + s["n"]) / FPS
        src_b = s["t"] + s["n"] / FPS
        if s["kind"] == "a":
            p = pieces[s["ref"]]
            txt = " ".join(w["w"] for w in p["words"] if s["t"] - 0.05 <= w["s"] < src_b)
            what = "ЛИЦО" + (" +наезд" if s.get("zoom", 1) > 1 else "")
        else:
            txt = f"(перебивка: {s['label']})"
            what = "ЛОКАЦИЯ"
        lines.append(f"{tc(a)}-{tc(b)}  {what:<12} {s['src'][:24]:<24} {s['t']:6.2f}-{src_b:6.2f}  {txt}")
    if plan.get("missing_lines"):
        lines += ["", "Не нашлись в дублях строки сценария: " + ", ".join(map(str, plan["missing_lines"]))]
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- doctor

def cmd_doctor(_folder, args):
    ok = True

    def line(good, text):
        nonlocal ok
        ok &= good
        print(("  ok    " if good else "  НЕТ   ") + text)

    print(f"Python {platform.python_version()}  ({sys.executable})  {platform.machine()}")
    line(shutil.which("ffmpeg") is not None, "ffmpeg" + ("" if shutil.which("ffmpeg") else
                                                         "  -> brew install ffmpeg"))
    if shutil.which("ffmpeg"):
        line(has_filter("ass"), "субтитры (libass)")
        line(has_filter("zoompan"), "наезд на перебивках (zoompan)")
        z = has_filter("zscale")
        print(("  ok    " if z else "  нет   ") + "HDR -> SDR (zscale)" +
              ("" if z else "  - выключите HDR-видео в настройках камеры iPhone"))
        line(has_encoder("libx264") or has_encoder("h264_videotoolbox"), "кодек H.264")
        line(has_encoder("prores_ks"), "промежуточный кодек ProRes")
        if IS_MAC:
            d = "videotoolbox" in hwaccels()
            e = has_encoder("h264_videotoolbox")
            print(("  ok    " if d else "  нет   ") + "чтение видео видеодвижком Mac (VideoToolbox)")
            print(("  ok    " if e else "  нет   ") + "сжатие видеодвижком Mac (VideoToolbox)")
    b = load_backend(args.asr)
    line(b is not None, f"распознавание речи: {b or 'нет'}" +
         ("" if b else "  -> bash setup_mac.sh"))
    if b:
        print(f"        модель по умолчанию: {DEFAULT_MODEL[b]} (скачается при первом запуске)")
    f = font_file()
    print(("  ok    " if f else "  нет   ") + f"шрифт для превью: {f or '-'}")
    print("\nВСЁ ГОТОВО" if ok else "\nЕСТЬ ПРОБЛЕМЫ, см. выше")
    return ok


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="Черновой монтаж рилса из кусков (RU).")
    ap.add_argument("cmd", choices=["doctor", "scan", "plan", "render", "auto"])
    ap.add_argument("folder", nargs="?", default=".", help="папка с клипами")
    ap.add_argument("--script", help="сценарий: строка = бит; метки [b], [b: море], [лицо], ЭКРАН: текст")
    ap.add_argument("--hook", help="текст карточки хука на первые 2.5 с")
    ap.add_argument("--style", choices=list(STYLES), default="dynamic", help="calm | dynamic")
    ap.add_argument("--broll", type=float, help="доля времени под перебивками, 0..0.6")
    ap.add_argument("--music", help="фоновая музыка (будет приглушаться под голос)")
    ap.add_argument("--font", default="Arial", help="шрифт субтитров (с кириллицей)")
    ap.add_argument("--fontsdir", help="папка со своими шрифтами")
    ap.add_argument("--asr", default="auto", choices=["auto", "mlx", "faster", "openai"])
    ap.add_argument("--model", help="модель whisper")
    ap.add_argument("--preview", action="store_true", help="быстрый рендер 540x960")
    ap.add_argument("--tag", help="имя варианта: свой plan_<tag>.json и draft_<tag>.mp4")
    ap.add_argument("--no-hw", action="store_true", help="не использовать видеодвижок Mac")
    ap.add_argument("--x264", action="store_true",
                    help="финал сжимать процессором (x264): медленнее, чуть лучше при том же размере")
    ap.add_argument("--jobs", type=int, help="сколько кусков рендерить параллельно")
    args = ap.parse_args()
    folder = os.path.abspath(os.path.expanduser(args.folder))
    setup_hw(args)
    if args.cmd == "doctor":
        sys.exit(0 if cmd_doctor(folder, args) else 1)
    if not os.path.isdir(folder):
        raise SystemExit(f"Нет такой папки: {folder}")
    if args.cmd in ("scan", "auto"):
        cmd_scan(folder, args)
    if args.cmd in ("plan", "auto"):
        cmd_plan(folder, args)
    if args.cmd in ("render", "auto"):
        cmd_render(folder, args)


if __name__ == "__main__":
    main()
