#!/usr/bin/env python3
"""
vault_note.py - архив роликов в Obsidian: заметка на каждый ролик + реестр.

Механику делает скрипт (без токенов Claude), Claude только решает, куда писать.

Команды
  build    <папка ролика> [опции]       собрать заметку из _ig_edit (сценарий,
                                         сказанный текст, монтаж, файлы) -> stdout
  save     <папка ролика> --vault DIR   build + найти существующую заметку +
                                         аккуратно слить + записать + обновить реестр
                                         (для хранилища-папки: Мак или git-клон)
  merge    <старая.md> <новая.md>        слить: поля шапки из новой, авто-разделы
                                         из новой, ваши разделы из старой -> stdout
  set      <заметка.md|-> ключ=значение  поменять поля шапки (status=опубликован views=1200)
  section  <заметка.md|-> "Заголовок" <файл|->   заменить или добавить раздел
  registry <реестр.md|-> <заметка.md> [--name ИМЯ]  обновить строку реестра -> stdout
  find     --vault DIR (--reel-id ID | --text "хук")  найти заметку ролика
  index    --vault DIR                  короткий список всех роликов (для плана)
  init     --vault DIR                  создать папки, реестр и Dataview-индекс

«-» вместо файла - читать из stdin (удобно, когда заметку отдаёт MCP-сервер).
Пути внутри хранилища по умолчанию: Instagram/Ролики, Instagram/_реестр.md.
"""

import argparse
import datetime as dt
import difflib
import glob
import json
import os
import re
import sys

ROOT = "Instagram"
REELS = "Ролики"
REGISTRY = "_реестр.md"
SYSTEM = "_система"
AUTO_SECTIONS = ["Сценарий", "Что сказано", "Монтаж"]          # перезаписываются при обновлении
USER_SECTIONS = ["Подпись", "Итоги", "Выводы"]                 # не трогаются, если уже есть
FIELDS = ["type", "reel_id", "date", "status", "account", "title", "topic", "hook",
          "hook_formula", "hook_score", "on_screen", "duration", "style", "broll", "files",
          "published", "url", "views", "multiple", "hold_3s", "sends", "saves", "follows"]
REG_COLS = ["Дата", "Ролик", "Статус", "Формула", "Длина", "Просмотры", "Кратность", "Пересылки"]


# ------------------------------------------------------------ шапка (frontmatter)

def split_note(text):
    """-> (список строк шапки или None, тело)."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            fm = text[4:end].split("\n")
            body = text[end + 4:].lstrip("\n")
            return fm, body
    return None, text


def fm_parse(lines):
    """Упорядоченно: [(ключ, [сырые строки])]. Сложные значения (многострочные
    списки) сохраняются как есть, мы их не разбираем и не портим."""
    items = []
    for ln in lines or []:
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:", ln)
        if m:
            items.append([m.group(1), [ln]])
        elif items:
            items[-1][1].append(ln)
        else:
            items.append([None, [ln]])
    return items


def fm_value(items, key):
    for k, raw in items:
        if k == key:
            v = raw[0].split(":", 1)[1].strip()
            if len(raw) > 1 and not v:
                return [re.sub(r"^\s*-\s*", "", x).strip().strip('"') for x in raw[1:] if x.strip()]
            return unquote(v)
    return None


def unquote(v):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [unquote(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"|[^,]+', inner) if x.strip()] if inner else []
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1].replace('\\"', '"')
    return v


def emit(v):
    if v is None or v == "" or v == []:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(round(v, 2))
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(emit(x) or '""' for x in v) + "]"
    s = str(v)
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return s
    if re.search(r"[:#\[\]{},&*!|>'\"%@`]|^\s|\s$|^-", s) or s.lower() in ("true", "false", "null", "yes", "no"):
        return '"' + s.replace('"', '\\"') + '"'
    return s


def fm_set(items, key, value):
    line = f"{key}: {emit(value)}".rstrip()
    for it in items:
        if it[0] == key:
            it[1] = [line]
            return
    items.append([key, [line]])


def fm_lines(items):
    return [ln for _, raw in items for ln in raw]


def join_note(items, body):
    return "---\n" + "\n".join(fm_lines(items)) + "\n---\n\n" + body.rstrip() + "\n"


# ------------------------------------------------------------ разделы

def sections(body):
    """-> (вступление, [(заголовок, текст)]) по заголовкам «## »."""
    parts = re.split(r"(?m)^## +(.+?)\s*$", body)
    intro = parts[0]
    secs = [(parts[i].strip(), parts[i + 1].strip("\n")) for i in range(1, len(parts), 2)]
    return intro, secs


def join_sections(intro, secs):
    out = intro.rstrip() + "\n\n" if intro.strip() else ""
    for h, t in secs:
        out += f"## {h}\n\n{t.strip()}\n\n" if t.strip() else f"## {h}\n\n"
    return out.rstrip() + "\n"


def set_section(body, title, text):
    intro, secs = sections(body)
    for i, (h, _) in enumerate(secs):
        if h == title:
            secs[i] = (h, text)
            break
    else:
        secs.append((title, text))
    return join_sections(intro, secs)


# ------------------------------------------------------------ сборка из _ig_edit

def slug(s, n=40):
    s = re.sub(r"[^\wА-Яа-яЁё -]", "", s).strip().lower()
    s = re.sub(r"[\s_]+", "-", s)
    return s[:n].strip("-") or "reel"


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "", s).strip()[:90] or "Ролик"


def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) if p.endswith(".json") else f.read()
    except Exception:
        return default


def latest(pattern):
    files = glob.glob(pattern)
    return max(files, key=os.path.getmtime) if files else None


def build(folder, a):
    folder = os.path.abspath(os.path.expanduser(folder))
    work = os.path.join(folder, "_ig_edit", "work")
    out = os.path.join(folder, "_ig_edit", "out")
    plan_p = os.path.join(work, f"plan_{a.tag}.json") if a.tag else latest(os.path.join(work, "plan*.json"))
    plan = load(plan_p, {}) if plan_p else {}
    pieces = plan.get("pieces", [])
    script = load(os.path.join(folder, "script.txt"), "") or ""
    if a.script:
        script = load(a.script, "") or a.script
    sc_lines = [l for l in script.splitlines() if l.strip()]

    fps = plan.get("fps", 30)
    duration = round(sum(round((p["out"] - p["in"]) * fps) / fps for p in pieces), 1) if pieces else None
    broll = []
    for b in plan.get("broll", []):
        lab = (b.get("label") or "").split(",")[0].strip()
        if lab and lab not in broll:
            broll.append(lab)
    first = pieces[0].get("script") if pieces else (sc_lines[0] if sc_lines else "")
    first = re.sub(r"\[[^\]]*\]", "", first or "").strip()

    meta_p = os.path.join(work, "vault.json")
    meta = load(meta_p, {}) or {}
    date = a.date or meta.get("date") or dt.date.today().isoformat()
    title = a.title or meta.get("title") or (first[:50].rstrip(" ,.") if first else os.path.basename(folder))
    reel_id = meta.get("reel_id") or f"{date}-{slug(os.path.basename(folder))}"
    tagsfx = f"_{a.tag}" if a.tag else ""
    files = [p for p in (os.path.join(out, f"draft{tagsfx}.mp4"), os.path.join(out, f"clean{tagsfx}.mp4"))
             if os.path.exists(p)]

    fm = []
    vals = {
        "type": "reel", "reel_id": reel_id, "date": date,
        "status": a.status or ("смонтирован" if files else "сценарий"),
        "account": a.account, "title": title,
        "topic": [t.strip() for t in a.topic.split(",")] if a.topic else None,
        "hook": first or None, "hook_formula": a.formula, "hook_score": a.hook_score,
        "on_screen": plan.get("hook_text"), "duration": duration,
        "style": plan.get("style"), "broll": broll or None, "files": files[0] if files else None,
        "published": None, "url": None, "views": None, "multiple": None, "hold_3s": None,
        "sends": None, "saves": None, "follows": None,
    }
    for k in FIELDS:
        fm_set(fm, k, vals.get(k))

    body = f"# {title}\n"
    secs = []
    if sc_lines:
        secs.append(("Сценарий", "\n".join(sc_lines)))
    if pieces:
        said, last_line = [], None
        for p in pieces:
            words = " ".join(w["w"] for w in p.get("words", []))
            if p.get("line") == last_line and said:
                said[-1] += " " + words
            else:
                said.append(words)
            last_line = p.get("line")
        secs.append(("Что сказано", "\n".join(f"- {s}" for s in said)))
        mont = []
        srcs = sorted({p["src"] for p in pieces})
        mont.append(f"- Длина: {duration} с, кусков речи: {len(pieces)}, перебивок: {len(plan.get('broll', []))}"
                    + (f", стиль: {plan.get('style')}" if plan.get("style") else ""))
        mont.append("- Дубли: " + ", ".join(srcs))
        if broll:
            mont.append("- Перебивки: " + ", ".join(broll))
        if plan.get("missing_lines"):
            mont.append("- Не нашлись в дублях строки сценария: " + ", ".join(map(str, plan["missing_lines"])))
        for f in files:
            mont.append(f"- Файл: `{f}`")
        edl = load(latest(os.path.join(out, f"edit_list{tagsfx}.txt")) or "", "") if os.path.isdir(out) else ""
        if edl:
            rows = [l for l in edl.splitlines()[3:] if re.match(r"\d\d:\d", l)]
            mont.append("\n```\n" + "\n".join(rows) + "\n```")
        secs.append(("Монтаж", "\n".join(mont)))
    for h in USER_SECTIONS:
        secs.append((h, ""))
    note = join_note(fm, join_sections(body, secs))
    meta.update(reel_id=reel_id, date=date, title=title)
    try:
        os.makedirs(work, exist_ok=True)
        with open(meta_p, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
    except OSError:
        pass
    return note, reel_id, title, date


# ------------------------------------------------------------ слияние

def merge(old, new):
    """Шапка: значения из новой, если они не пустые; ключи, которых в новой нет
    (ваши), остаются. Авто-разделы - из новой. Ваши разделы - из старой, если там
    уже что-то написано. Разделы, которые есть только в старой, сохраняются."""
    ofm, obody = split_note(old)
    nfm, nbody = split_note(new)
    oi, ni = fm_parse(ofm), fm_parse(nfm)
    for k, raw in ni:
        if k is None:
            continue
        v = raw[0].split(":", 1)[1].strip()
        if v or len(raw) > 1:
            if k == "status" and fm_value(oi, "status") == "опубликован":
                continue                                   # не откатываем статус назад
            fm_set(oi, k, None)
            for it in oi:
                if it[0] == k:
                    it[1] = raw
        elif fm_value(oi, k) is None and not any(it[0] == k for it in oi):
            oi.append([k, raw])
    o_intro, o_secs = sections(obody)
    n_intro, n_secs = sections(nbody)
    od = dict(o_secs)
    result = []
    for h, t in n_secs:
        if h in AUTO_SECTIONS or not od.get(h, "").strip():
            result.append((h, t if (h in AUTO_SECTIONS or t.strip()) else od.get(h, "")))
        else:
            result.append((h, od[h]))
    for h, t in o_secs:
        if h not in dict(n_secs):
            result.append((h, t))
    return join_note(oi, join_sections(o_intro if o_intro.strip() else n_intro, result))


# ------------------------------------------------------------ реестр

def registry_row(note, name):
    fm, _ = split_note(note)
    it = fm_parse(fm)
    g = lambda k: fm_value(it, k)
    title = g("title") or name
    cells = [g("date") or "", f"[[{name}\\|{title}]]", g("status") or "",
             str(g("hook_formula") or ""), (f"{g('duration')} с" if g("duration") else ""),
             str(g("views") or ""), (f"{g('multiple')}x" if g("multiple") else ""), str(g("sends") or "")]
    return "| " + " | ".join(c.replace("\n", " ") for c in cells) + " |"


def registry_header():
    return ("# Реестр роликов\n\nОдна строка на ролик. Обновляется автоматически (ig-vault).\n\n"
            "| " + " | ".join(REG_COLS) + " |\n|" + "---|" * len(REG_COLS) + "\n")


def registry_upsert(reg, note, name):
    if not reg.strip() or "| Дата |" not in reg:
        reg = registry_header()
    row = registry_row(note, name)
    lines = reg.rstrip("\n").split("\n")
    key = f"[[{name}\\|"
    for i, ln in enumerate(lines):
        if key in ln:
            lines[i] = row
            break
    else:
        lines.append(row)
    hdr_end = next(i for i, ln in enumerate(lines) if ln.startswith("|---"))
    rows = sorted(lines[hdr_end + 1:], key=lambda r: r.split("|")[1].strip(), reverse=True)
    return "\n".join(lines[:hdr_end + 1] + rows) + "\n"


# ------------------------------------------------------------ хранилище-папка

def paths(vault, root):
    base = os.path.join(os.path.abspath(os.path.expanduser(vault)), root)
    return base, os.path.join(base, REELS), os.path.join(base, REGISTRY)


def find_note(reels_dir, reel_id=None, text=None):
    best = (0.0, None)
    for p in glob.glob(os.path.join(reels_dir, "**", "*.md"), recursive=True):
        fm, _ = split_note(load(p, "") or "")
        it = fm_parse(fm)
        if reel_id and fm_value(it, "reel_id") == reel_id:
            return p
        if text:
            h = fm_value(it, "hook") or ""
            r = difflib.SequenceMatcher(None, text.lower(), str(h).lower()).ratio()
            if r > best[0]:
                best = (r, p)
    return best[1] if best[0] >= 0.75 else None


def init_vault(vault, root):
    base, reels, reg = paths(vault, root)
    os.makedirs(reels, exist_ok=True)
    os.makedirs(os.path.join(base, SYSTEM), exist_ok=True)
    if not os.path.exists(reg):
        with open(reg, "w", encoding="utf-8") as f:
            f.write(registry_header())
    tpl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
    for name in ("Ролики (Dataview).md", "_ig-vault.md"):
        dst = os.path.join(base, name)
        if not os.path.exists(dst) and os.path.exists(os.path.join(tpl, name)):
            txt = load(os.path.join(tpl, name), "").replace("{{ROOT}}", root)
            with open(dst, "w", encoding="utf-8") as f:
                f.write(txt)
    return base


def save(folder, a):
    base = init_vault(a.vault, a.root)
    _, reels, reg = paths(a.vault, a.root)
    note, reel_id, title, date = build(folder, a)
    target = find_note(reels, reel_id=reel_id) or (find_note(reels, text=a.match) if a.match else None)
    if target:
        with open(target, encoding="utf-8") as f:
            note = merge(f.read(), note)
        action = "обновлена"
    else:
        target = os.path.join(reels, safe_name(f"{date} {title}") + ".md")
        action = "создана"
    with open(target, "w", encoding="utf-8") as f:
        f.write(note)
    name = os.path.splitext(os.path.basename(target))[0]
    with open(reg, encoding="utf-8") as f:
        r = f.read()
    with open(reg, "w", encoding="utf-8") as f:
        f.write(registry_upsert(r, note, name))
    print(f"Заметка {action}: {os.path.relpath(target, a.vault)}")
    print(f"Реестр: {os.path.relpath(reg, a.vault)}")


def index(vault, root):
    _, reels, _ = paths(vault, root)
    rows = []
    for p in glob.glob(os.path.join(reels, "**", "*.md"), recursive=True):
        fm, _ = split_note(load(p, "") or "")
        it = fm_parse(fm)
        if fm_value(it, "type") != "reel":
            continue
        g = lambda k: fm_value(it, k)
        rows.append((str(g("date") or ""), f"{g('date')} | #{g('hook_formula') or '-'} | {g('status') or '-'} | "
                     f"{g('title')} | хук: {g('hook') or '-'} | просм: {g('views') or '-'} | "
                     f"x{g('multiple') or '-'} | перес: {g('sends') or '-'}"))
    for _, r in sorted(rows, reverse=True):
        print(r)
    if not rows:
        print("роликов в архиве пока нет")


# ------------------------------------------------------------ CLI

def read_arg(p):
    return sys.stdin.read() if p == "-" else open(p, encoding="utf-8").read()


def main():
    ap = argparse.ArgumentParser(description="Архив роликов в Obsidian.")
    ap.add_argument("cmd", choices=["build", "save", "merge", "set", "section", "registry", "find", "index", "init"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--vault", help="папка хранилища Obsidian (или git-клон)")
    ap.add_argument("--root", default=ROOT, help="корневая папка Инстаграма в хранилище")
    ap.add_argument("--title")
    ap.add_argument("--date")
    ap.add_argument("--status", help="идея | сценарий | снят | смонтирован | опубликован")
    ap.add_argument("--account")
    ap.add_argument("--topic", help="темы через запятую")
    ap.add_argument("--formula", type=int, help="номер формулы хука")
    ap.add_argument("--hook-score", type=float)
    ap.add_argument("--script", help="сценарий: файл или текст")
    ap.add_argument("--tag", help="вариант монтажа (plan_<tag>.json)")
    ap.add_argument("--match", help="текст хука, чтобы найти заметку, созданную до монтажа")
    ap.add_argument("--reel-id")
    ap.add_argument("--text")
    ap.add_argument("--name", help="имя заметки (без .md) для реестра")
    a = ap.parse_args()

    if a.cmd == "build":
        note, *_ = build(a.args[0] if a.args else ".", a)
        sys.stdout.write(note)
    elif a.cmd == "save":
        if not a.vault:
            sys.exit("нужен --vault")
        save(a.args[0] if a.args else ".", a)
    elif a.cmd == "merge":
        sys.stdout.write(merge(read_arg(a.args[0]), read_arg(a.args[1])))
    elif a.cmd == "set":
        text = read_arg(a.args[0])
        fm, body = split_note(text)
        it = fm_parse(fm)
        for kv in a.args[1:]:
            k, _, v = kv.partition("=")
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                v = unquote(v)
            fm_set(it, k.strip(), v)
        sys.stdout.write(join_note(it, body))
    elif a.cmd == "section":
        text = read_arg(a.args[0])
        fm, body = split_note(text)
        content = read_arg(a.args[2]) if len(a.args) > 2 else ""
        sys.stdout.write(join_note(fm_parse(fm), set_section(body, a.args[1], content)))
    elif a.cmd == "registry":
        reg = read_arg(a.args[0]) if a.args[0] != "new" else ""
        note = read_arg(a.args[1])
        name = a.name or os.path.splitext(os.path.basename(a.args[1]))[0]
        sys.stdout.write(registry_upsert(reg, note, name))
    elif a.cmd == "find":
        _, reels, _ = paths(a.vault, a.root)
        p = find_note(reels, a.reel_id, a.text)
        print(p or "")
        sys.exit(0 if p else 1)
    elif a.cmd == "index":
        index(a.vault, a.root)
    elif a.cmd == "init":
        print("Готово:", init_vault(a.vault, a.root))


if __name__ == "__main__":
    main()
