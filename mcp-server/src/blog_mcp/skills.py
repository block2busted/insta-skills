import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_URL = "https://github.com/block2busted/insta-skills/blob/main/skills"
TEXT_SUFFIXES = {".md", ".json", ".txt", ".tsv", ".csv"}
MAX_FILE_BYTES = 200_000
MAX_TEXT = 20_000

# Какие инструменты коннектора закрывают исполняемую часть скилла.
SKILL_TOOLS = {
    "ig-scout": ["ig_search", "ig_profile", "ig_post", "tt_profile", "tt_video"],
    "ig-reel": ["hook_score", "reel_beats"],
    "ig-viral": ["hook_score", "swipe_rank", "ig_search", "ig_profile", "ig_post", "tt_profile"],
    "ig-caption": ["caption_check"],
    "ig-human": ["humanize_text", "detect_ai_text"],
}
MAC_ONLY = {
    "ig-edit": "монтаж на Маке: FFmpeg и распознавание речи, в коннекторе не запускается",
    "ig-vault": "пишет заметки в Obsidian на Маке, в коннекторе не запускается",
}


def default_skills_dir():
    env = os.environ.get("BLOG_SKILLS_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[3] / "skills"


def parse_frontmatter(text):
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta, key, folded = {}, None, []
    for line in text[3:end].splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            if key and folded:
                meta[key] = " ".join(folded)
            key, value = m.group(1), m.group(2).strip()
            folded = []
            if value in (">", ">-", "|", "|-"):
                meta[key] = ""
            else:
                meta[key] = value.strip("'\"")
                key = None
        elif key and line.strip():
            folded.append(line.strip())
    if key and folded:
        meta[key] = " ".join(folded)
    return meta


@dataclass
class Skill:
    name: str
    description: str
    path: Path

    @property
    def url(self):
        return f"{REPO_URL}/{self.name}/SKILL.md"

    def files(self):
        return sorted(str(p.relative_to(self.path)) for p in self.path.rglob("*")
                      if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts
                      and not any(part.startswith(".") for part in p.relative_to(self.path).parts))

    def summary(self):
        d = {"name": self.name, "description": self.description}
        if self.name in SKILL_TOOLS:
            d["connector_tools"] = SKILL_TOOLS[self.name]
        if self.name in MAC_ONLY:
            d["limitation"] = MAC_ONLY[self.name]
        return d


class Catalog:
    def __init__(self, skills_dir=None):
        self.dir = Path(skills_dir or default_skills_dir())
        self.skills = {}
        for md in sorted(self.dir.glob("*/SKILL.md")):
            meta = parse_frontmatter(md.read_text(encoding="utf-8"))
            name = meta.get("name") or md.parent.name
            self.skills[name] = Skill(name, meta.get("description", ""), md.parent)

    def get(self, name):
        skill = self.skills.get((name or "").strip().lower())
        if not skill:
            raise KeyError(f"нет скилла {name!r}; есть: {', '.join(self.skills)}")
        return skill

    def read(self, name, file=None):
        skill = self.get(name)
        rel = file or "SKILL.md"
        path = (skill.path / rel).resolve()
        if skill.path.resolve() not in path.parents or path.suffix not in TEXT_SUFFIXES or not path.is_file():
            raise KeyError(f"файла {rel!r} нет в скилле {skill.name}; есть: {', '.join(skill.files())}")
        data = path.read_bytes()[:MAX_FILE_BYTES]
        return skill, rel, data.decode("utf-8", errors="replace")

    def search(self, query, limit=5):
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
        if not terms:
            return []
        scored = []
        for s in self.skills.values():
            head = f"{s.name} {s.description}".lower()
            body = (s.path / "SKILL.md").read_text(encoding="utf-8").lower()
            score = sum(3 * head.count(t[:6]) + min(body.count(t[:6]), 5) for t in terms)
            if score:
                scored.append((score, s))
        scored.sort(key=lambda x: -x[0])
        return [s for _, s in scored[:limit]]


class ScriptError(Exception):
    pass


def check_text(text, what="текст"):
    if not text or not text.strip():
        raise ScriptError(f"пустой {what}")
    if len(text) > MAX_TEXT:
        raise ScriptError(f"{what} длиннее {MAX_TEXT} символов")
    return text


class Scripts:
    """Скрипты скиллов на стандартной библиотеке Python: запуск отдельным процессом с --json."""

    def __init__(self, catalog, timeout=20):
        self.catalog = catalog
        self.timeout = timeout

    def run(self, skill, script, args=(), stdin="", files=None):
        path = self.catalog.get(skill).path / script
        with tempfile.TemporaryDirectory() as tmp:
            extra = []
            for i, text in enumerate(files or []):
                p = Path(tmp) / f"text{i}.txt"
                p.write_text(text, encoding="utf-8")
                extra.append(str(p))
            try:
                r = subprocess.run([sys.executable, "-I", str(path), *extra, *args], input=stdin,
                                   capture_output=True, text=True, timeout=self.timeout, cwd=tmp)
            except subprocess.TimeoutExpired:
                raise ScriptError(f"{script}: не уложился в {self.timeout} с")
        try:
            return json.loads(r.stdout)
        except json.JSONDecodeError:
            raise ScriptError(f"{script}: {(r.stderr or r.stdout).strip()[-500:] or 'нет вывода'}")

    def hook_score(self, hooks, sps=5.0):
        lines = [" ".join(h.split()) for h in hooks if h and h.strip()]
        if not lines:
            raise ScriptError("нужен хотя бы один хук")
        check_text("\n".join(lines), "список хуков")
        out = self.run("ig-reel", "hookscore.py", ["-", "--json", "--sps", str(sps)], "\n".join(lines))
        return out if isinstance(out, list) else [out]

    def reel_beats(self, script, sps=5.5, wpm=None, target=None):
        args = ["-", "--json"] + (["--wpm", str(wpm)] if wpm else ["--sps", str(sps)])
        if target:
            args += ["--target", str(target)]
        return self.run("ig-reel", "beats.py", args, check_text(script, "сценарий"))

    def caption_check(self, text, keywords=None, truncate=None):
        args = ["-", "--json", "--keywords", ",".join(k.strip() for k in keywords or [] if k.strip())]
        if truncate:
            args += ["--truncate", str(truncate)]
        return self.run("ig-caption", "caption.py", args, check_text(text, "текст подписи"))

    def humanize_text(self, text, typography="phone"):
        return self.run("ig-human", "humanize.py", ["-", "--json", "--typography", typography],
                        check_text(text))

    def detect_ai_text(self, text, compare_with=None, typography="phone"):
        files = [check_text(text)] + ([check_text(compare_with, "второй текст")] if compare_with else [])
        out = self.run("ig-human", "detect.py", ["--json", "--typography", typography], files=files)
        items = out if isinstance(out, list) else [out]
        for item, label in zip(items, ("text", "compare_with")):
            item["source"] = label
        return items if compare_with else items[0]

    def swipe_rank(self, rows):
        def cell(v):
            return "" if v is None else " ".join(str(v).split())

        lines = ["аккаунт\tподписчики\tмедиана\tпросмотры\tхук"]
        for r in rows:
            lines.append("\t".join(cell(r.get(k)) for k in ("account", "followers", "median", "views", "hook")))
        if len(lines) == 1:
            raise ScriptError("нужна хотя бы одна строка")
        return self.run("ig-viral", "swipe.py", ["-", "--json"], check_text("\n".join(lines), "таблица"))
