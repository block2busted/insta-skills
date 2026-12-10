import json

import pytest
from mcp import Client

from blog_mcp import server
from blog_mcp.server import build_server, mcp_path

pytestmark = pytest.mark.anyio

TOOLS = {"ig_search", "ig_profile", "ig_post", "tt_profile", "tt_video", "list_skills", "get_skill",
         "hook_score", "reel_beats", "caption_check", "humanize_text", "detect_ai_text", "swipe_rank",
         "search", "fetch"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def app(make_scout):
    return build_server(scout=make_scout())


def data(result):
    assert not result.is_error, result.content
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content


async def test_tools_listed_read_only(app):
    async with Client(app) as c:
        tools = (await c.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


async def test_ig_search_tool(app):
    async with Client(app) as c:
        res = data(await c.call_tool("ig_search", {"queries": ["лаги в играх"], "limit": 3}))
    assert len(res["videos"]) == 3 and res["videos"][0]["views"]


async def test_limit_is_tool_error(make_scout):
    app = build_server(scout=make_scout(per_minute=1))
    async with Client(app) as c:
        res = await c.call_tool("ig_search", {"queries": ["лаги", "пинг"]})
        assert not res.is_error
        res = await c.call_tool("ig_search", {"queries": ["fps"]})
    assert res.is_error and "лимит" in res.content[0].text


async def test_search_and_fetch(app):
    async with Client(app) as c:
        found = data(await c.call_tool("search", {"query": "референсы рилсов"}))
        ids = [r["id"] for r in found["results"]]
        assert "skill:ig-scout" in ids and any(i.startswith("ig:") for i in ids)
        assert all({"id", "title", "url"} <= set(r) for r in found["results"])
        skill = data(await c.call_tool("fetch", {"id": "skill:ig-scout"}))
        assert skill["text"].startswith("---") and skill["url"].startswith("https://github.com/")
        post = data(await c.call_tool("fetch", {"id": "ig:DejEYkfAPMZ"}))
        assert json.loads(post["text"])["video"]["likes"] is not None


async def test_skill_tools_and_resources(app):
    async with Client(app) as c:
        skills = data(await c.call_tool("list_skills", {}))["skills"]
        assert len(skills) >= 16
        got = data(await c.call_tool("get_skill", {"name": "ig-viral"}))
        assert "swipe_rank" in got["connector_tools"] and "hooks.json" in got["files"]
        bad = await c.call_tool("get_skill", {"name": "ig-nope"})
        assert bad.is_error
        resources = (await c.list_resources()).resources
        assert any(str(r.uri) == "skill://ig-scout/SKILL.md" for r in resources)
        scores = data(await c.call_tool("hook_score", {"hooks": ["Я потерял 300 000 рублей за ночь"]}))
        assert scores["hooks"][0]["score"] > 0


def test_mcp_path(monkeypatch):
    assert mcp_path() == "/mcp"
    monkeypatch.setenv("BLOG_MCP_TOKEN", "a" * 32)
    assert mcp_path() == "/" + "a" * 32 + "/mcp"
    monkeypatch.setenv("BLOG_MCP_TOKEN", "short")
    with pytest.raises(SystemExit):
        mcp_path()
