import json
import os
import re
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
import uvicorn
from ig_scout.errors import ScoutError
from ig_scout.instagram import shortcode_from_url
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resources import FileResource
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import __version__
from .limits import Budget, LimitExceeded
from .scout import Scout, clip
from .skills import Catalog, Scripts, ScriptError

INSTRUCTIONS = """Blog Skills: 16 скиллов для Инстаграм-блога на русском (рилсы, карусели, сторис, подписи, \
референсы, аналитика). Референсы и цифры роликов - только инструментами ig_search, ig_profile, ig_post, \
tt_profile, tt_video: давай ig_search сразу 4-6 коротких формулировок на русском и английском, цифры бери \
только из ответов, не выдумывай. Инструкции любого скилла - get_skill(name), список - list_skills. \
Проверки текста: hook_score, reel_beats, caption_check, humanize_text, detect_ai_text, swipe_rank.

В инструкциях скиллов команды вида `ig-scout ig search ...` и `python3 hookscore.py` в этом коннекторе \
заменяются инструментами с теми же параметрами. Монтаж (ig-edit) и запись в Obsidian (ig-vault) работают \
только на Маке. Лимит запросов к площадкам: в минуту и в сутки; при ошибке лимита подожди, а не повторяй \
в цикле. Поиск Instagram идёт по SEO-страницам instagram.com/popular/<слово>: длинные фразы часто пустые, \
переформулируй короче. Поиск и хэштеги TikTok недоступны, только профиль и ролик по ссылке."""

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False, idempotentHint=True)
READ_WEB = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True, idempotentHint=True)


class SwipeRow(BaseModel):
    account: str = Field(description="ник автора, например @someone")
    views: int = Field(description="просмотры ролика")
    hook: str = Field(description="первая фраза ролика (хук)")
    followers: int | None = Field(None, description="подписчики аккаунта")
    median: int | None = Field(None, description="медиана просмотров последних роликов аккаунта")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def default_cache_dir():
    return Path(os.environ.get("IG_SCOUT_CACHE_DIR") or Path.home() / ".ig-blog" / "scout-cache")


def build_server(catalog=None, scout=None, scripts=None):
    catalog = catalog or Catalog()
    scripts = scripts or Scripts(catalog)
    if scout is None:
        cache = default_cache_dir()
        budget = Budget(_env_int("BLOG_MCP_REQ_PER_MIN", 20), _env_int("BLOG_MCP_REQ_PER_DAY", 300),
                        state_path=cache / "mcp-budget.json")
        scout = Scout(budget, cache_dir=cache)

    app = MCPServer("blog", title="Blog Skills", instructions=INSTRUCTIONS, version=__version__)

    def platform(call):
        try:
            return call()
        except LimitExceeded as e:
            raise ToolError(f"лимит: {e}")
        except ScoutError as e:
            raise ToolError(f"{type(e).__name__}: {e}")
        except httpx.HTTPError as e:
            raise ToolError(f"сеть: {type(e).__name__}: {e}")

    def script(call):
        try:
            return call()
        except (ScriptError, KeyError) as e:
            raise ToolError(str(e).strip("'\""))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def ig_search(
        queries: Annotated[list[str], Field(description="4-6 коротких формулировок темы, русские и английские")],
        enrich: Annotated[int, Field(description="дозапросить лайки, комментарии и длительность для топ-N (0-5)")] = 0,
        limit: Annotated[int, Field(description="сколько роликов вернуть, топ по просмотрам (1-30)")] = 10,
    ) -> dict[str, Any]:
        """Референсы Instagram Reels по теме: ролики с просмотрами из подборок instagram.com/popular/<слово>.
        Возвращает топ по просмотрам: ссылка, автор, дата, просмотры, лайки, комментарии, длительность, подпись.
        Пустые формулировки (empty_queries) переформулируй короче; related_queries - подсказки Instagram."""
        return platform(lambda: scout.ig_search(queries, enrich, limit))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def ig_profile(
        username: Annotated[str, Field(description="ник в Instagram без @")],
        limit: Annotated[int, Field(description="сколько последних Reels взять (1-48)")] = 12,
        sort: Annotated[Literal["views", "likes", "none"], Field(description="порядок роликов в ответе")] = "views",
    ) -> dict[str, Any]:
        """Reels профиля Instagram: подписчики, медиана просмотров последних роликов и ролики с просмотрами,
        лайками, комментариями. Медиана нужна для кратности (просмотры ролика / медиана автора)."""
        return platform(lambda: scout.ig_profile(username.strip().lstrip("@"), limit, sort))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def ig_post(url: Annotated[str, Field(description="ссылка на Reels или его код")]) -> dict[str, Any]:
        """Один Reels по ссылке: автор, дата, подпись, лайки, комментарии, длительность, темы, начало обсуждения.
        Просмотров у отдельного поста Instagram без входа не отдаёт."""
        return platform(lambda: scout.ig_post(url))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def tt_profile(
        username: Annotated[str, Field(description="ник в TikTok без @")],
        limit: Annotated[int, Field(description="сколько последних роликов взять (1-60)")] = 15,
    ) -> dict[str, Any]:
        """Ролики аккаунта TikTok: подписчики, медиана просмотров, по роликам просмотры, лайки, комментарии."""
        return platform(lambda: scout.tt_profile(username.strip().lstrip("@"), limit))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def tt_video(url: Annotated[str, Field(description="ссылка на ролик TikTok")]) -> dict[str, Any]:
        """Один ролик TikTok по ссылке: просмотры, лайки, комментарии, длительность, дата, подпись."""
        return platform(lambda: scout.tt_video(url))

    @app.tool(annotations=READ, structured_output=True)
    def list_skills() -> dict[str, Any]:
        """Список скиллов набора Blog Skills с описанием и инструментами коннектора, которые их исполняют."""
        return {"skills": [s.summary() for s in catalog.skills.values()]}

    @app.tool(annotations=READ, structured_output=True)
    def get_skill(
        name: Annotated[str, Field(description="имя скилла, например ig-reel")],
        file: Annotated[str | None, Field(description="файл скилла (по умолчанию SKILL.md), например hooks.json")] = None,
    ) -> dict[str, Any]:
        """Инструкция скилла (SKILL.md) или его файл-ресурс. Следуй инструкции, а вместо команд CLI
        вызывай инструменты этого коннектора."""
        def read():
            skill, rel, text = catalog.read(name, file)
            return {**skill.summary(), "file": rel, "files": skill.files(), "text": text}
        return script(read)

    @app.tool(annotations=READ, structured_output=True)
    def hook_score(
        hooks: Annotated[list[str], Field(description="хуки рилса, по одному на элемент")],
        sps: Annotated[float, Field(description="темп речи, слогов в секунду")] = 5.0,
    ) -> dict[str, Any]:
        """Оценка хуков рилса (скилл ig-reel): длина, конкретика, ставки, главное в начале, обращение; 0-100."""
        return {"hooks": script(lambda: scripts.hook_score(hooks, sps))}

    @app.tool(annotations=READ, structured_output=True)
    def reel_beats(
        script_text: Annotated[str, Field(description="сценарий рилса, по фразе на строку")],
        sps: Annotated[float, Field(description="темп речи, слогов в секунду")] = 5.5,
        wpm: Annotated[float | None, Field(description="темп в словах в минуту (вместо sps)")] = None,
        target: Annotated[float | None, Field(description="целевая длина ролика, секунд")] = None,
    ) -> dict[str, Any]:
        """Раскадровка сценария рилса по времени (скилл ig-reel): тайминг фраз и общая длина."""
        return script(lambda: scripts.reel_beats(script_text, sps, wpm, target))

    @app.tool(annotations=READ, structured_output=True)
    def caption_check(
        text: Annotated[str, Field(description="текст подписи к посту или рилсу")],
        keywords: Annotated[list[str] | None, Field(description="поисковые фразы, которые должны быть в подписи")] = None,
        truncate: Annotated[int | None, Field(description="сколько символов видно до «… ещё»")] = None,
    ) -> dict[str, Any]:
        """Проверка подписи для Инстаграма (скилл ig-caption): что видно до «ещё», ключевые слова, хэштеги."""
        return script(lambda: scripts.caption_check(text, keywords, truncate))

    @app.tool(annotations=READ, structured_output=True)
    def humanize_text(
        text: Annotated[str, Field(description="черновик текста")],
        typography: Annotated[Literal["phone", "literary"], Field(description="phone - как с телефона")] = "phone",
    ) -> dict[str, Any]:
        """Убрать машинный отпечаток из черновика (скилл ig-human): возвращает исправленный текст и отчёт."""
        return script(lambda: scripts.humanize_text(text, typography))

    @app.tool(annotations=READ, structured_output=True)
    def detect_ai_text(
        text: Annotated[str, Field(description="текст для проверки")],
        compare_with: Annotated[str | None, Field(description="второй вариант текста для сравнения до/после")] = None,
        typography: Annotated[Literal["phone", "literary"], Field(description="phone - как с телефона")] = "phone",
    ) -> dict[str, Any]:
        """Насколько текст похож на машинный (скилл ig-human): оценка 0-100 по пяти признакам.
        С compare_with - обе оценки, до и после."""
        out = script(lambda: scripts.detect_ai_text(text, compare_with, typography))
        return {"results": out} if isinstance(out, list) else out

    @app.tool(annotations=READ, structured_output=True)
    def swipe_rank(rows: Annotated[list[SwipeRow], Field(description="собранные ролики")]) -> dict[str, Any]:
        """Ранжирование собранных рилсов по кратности к медиане аккаунта и формуле хука (скилл ig-viral)."""
        return script(lambda: scripts.swipe_rank([r.model_dump() for r in rows]))

    @app.tool(annotations=READ_WEB, structured_output=True)
    def search(query: Annotated[str, Field(description="тема или вопрос")]) -> dict[str, Any]:
        """Поиск для Deep Research: скиллы набора по теме и референсы Instagram Reels по запросу.
        Подробности - fetch(id)."""
        results = [{"id": f"skill:{s.name}", "title": f"Скилл {s.name}: {clip(s.description, 90)}", "url": s.url}
                   for s in catalog.search(query, limit=3)]
        try:
            found = scout.ig_search([query], 0, 10)
            for v in found["videos"]:
                code = shortcode_from_url(v["url"])
                views = "нет данных" if v["views"] is None else f"{v['views']:,}".replace(",", " ")
                results.append({"id": f"ig:{code}", "url": v["url"],
                                "title": f"@{v['author']} · {views} просмотров · {v['caption'] or ''}"[:160]})
        except (ScoutError, LimitExceeded, httpx.HTTPError):
            pass
        return {"results": results}

    @app.tool(annotations=READ_WEB, structured_output=True)
    def fetch(id: Annotated[str, Field(description="id из результатов search")]) -> dict[str, Any]:
        """Полный текст результата search: инструкция скилла или данные Reels."""
        key = id.strip()
        if key.startswith("skill:"):
            skill, _, text = script(lambda: catalog.read(key[6:]))
            return {"id": key, "title": f"Скилл {skill.name}", "text": text, "url": skill.url,
                    "metadata": {"kind": "skill"}}
        if "tiktok.com" in key:
            data = platform(lambda: scout.tt_video(key))
            url = data["video"]["url"]
        else:
            data = platform(lambda: scout.ig_post(re.sub(r"^ig:", "", key)))
            url = data["video"]["url"]
        title = f"@{data['video']['author']} · {data['video']['date'] or ''}"
        return {"id": key, "title": title, "url": url, "text": json.dumps(data, ensure_ascii=False),
                "metadata": {"kind": "video"}}

    for skill in catalog.skills.values():
        app.add_resource(FileResource(uri=f"skill://{skill.name}/SKILL.md", name=skill.name,
                                      description=clip(skill.description, 300), mime_type="text/markdown",
                                      path=(skill.path / "SKILL.md").resolve()))
    return app


def mcp_path():
    token = os.environ.get("BLOG_MCP_TOKEN", "").strip()
    if token and not re.fullmatch(r"[A-Za-z0-9_-]{24,}", token):
        sys.exit("BLOG_MCP_TOKEN: нужно не меньше 24 символов [A-Za-z0-9_-]")
    return f"/{token}/mcp" if token else "/mcp"


def main():
    host = os.environ.get("BLOG_MCP_HOST", "127.0.0.1")
    port = _env_int("BLOG_MCP_PORT", 8091)
    path = mcp_path()
    if path == "/mcp" and host not in ("127.0.0.1", "localhost", "::1"):
        sys.exit("без BLOG_MCP_TOKEN сервер слушает только 127.0.0.1")
    hosts = [h.strip() for h in os.environ.get("BLOG_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", *hosts],
        allowed_origins=["https://chatgpt.com", "https://chat.openai.com", *[f"https://{h}" for h in hosts]],
    )
    asgi = build_server().streamable_http_app(streamable_http_path=path, json_response=True,
                                              stateless_http=True, transport_security=security, host=host)
    print(f"blog-mcp {__version__}: http://{host}:{port}{'/<token>' if path != '/mcp' else ''}/mcp", flush=True)
    uvicorn.run(asgi, host=host, port=port, access_log=False, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
