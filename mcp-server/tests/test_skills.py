import pytest

from blog_mcp.skills import Catalog, Scripts, ScriptError, parse_frontmatter


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


@pytest.fixture(scope="module")
def scripts(catalog):
    return Scripts(catalog)


def test_frontmatter_folded():
    meta = parse_frontmatter("---\nname: x\ndescription: >-\n  первая\n  вторая\n---\nтело")
    assert meta == {"name": "x", "description": "первая вторая"}


def test_catalog_has_all_skills(catalog):
    assert {"ig-scout", "ig-reel", "ig-viral", "ig-edit"} <= set(catalog.skills)
    assert all(s.description for s in catalog.skills.values())
    assert "ig_search" in catalog.get("ig-scout").summary()["connector_tools"]
    assert "limitation" in catalog.get("ig-edit").summary()


def test_read_skill_and_resource(catalog):
    skill, rel, text = catalog.read("ig-reel")
    assert rel == "SKILL.md" and text.startswith("---")
    _, _, hooks = catalog.read("ig-reel", "hooks.json")
    assert hooks.lstrip().startswith(("{", "["))


@pytest.mark.parametrize("bad", ["../ig-viral/SKILL.md", "/etc/passwd", "hookscore.py", "нет.md"])
def test_read_rejects_outside_and_code(catalog, bad):
    with pytest.raises(KeyError):
        catalog.read("ig-reel", bad)


def test_search_finds_scout(catalog):
    assert catalog.search("референсы рилсов")[0].name == "ig-scout"


def test_hook_score(scripts):
    out = scripts.hook_score(["Я потерял 300 000 рублей на одной ошибке", "Сегодня поговорим о важном"])
    assert len(out) == 2 and all(0 <= h["score"] <= 100 for h in out)
    assert out[0]["score"] > out[1]["score"]


def test_caption_and_beats(scripts):
    cap = scripts.caption_check("Как убрать лаги в играх за 5 минут\n\nПодробности ниже", ["лаги"])
    assert "verdict" in cap
    beats = scripts.reel_beats("Первая фраза хука.\nВторая фраза про суть.\nПризыв подписаться.")
    assert isinstance(beats, dict) and beats


def test_humanize_and_detect(scripts):
    text = "В современном мире важно отметить, что данный подход является ключевым — и это не просто слова."
    clean = scripts.humanize_text(text)
    assert clean["text"] and "report" in clean
    pair = scripts.detect_ai_text(text, clean["text"])
    assert [p["source"] for p in pair] == ["text", "compare_with"]
    assert all("human_score" in p for p in pair)


def test_swipe_rank(scripts):
    rows = [{"account": "@a", "followers": 4000, "median": 2000, "views": 400000, "hook": "никто не говорит, что первые 30 провалятся"},
            {"account": "@b", "followers": 2000000, "median": 500000, "views": 400000, "hook": "смотри, что будет дальше"}]
    out = scripts.swipe_rank(rows)
    assert out


def test_script_input_checks(scripts):
    with pytest.raises(ScriptError):
        scripts.hook_score(["  "])
    with pytest.raises(ScriptError):
        scripts.humanize_text("x" * 30000)
