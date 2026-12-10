import statistics
import threading
import time

import httpx
from ig_scout.errors import Blocked, LoginRequired, ScoutError
from ig_scout.http import Http, direct_requested, resolve_proxy
from ig_scout.instagram import Instagram, normalize_keyword
from ig_scout.tiktok import TikTok

CAPTION_MAX = 200
COMMENT_MAX = 150
MAX_QUERIES = 6
MAX_ENRICH = 5
MAX_RESULTS = 30
SEARCH_PAGE = 24


def clip(text, n):
    text = " ".join((text or "").split())
    if len(text) > n:
        text = text[: n - 1].rstrip() + "…"
    return text or None


def compact(v):
    return {
        "url": v.url,
        "author": v.author,
        "date": v.date,
        "views": v.views,
        "likes": v.likes,
        "comments": v.comments,
        "duration": None if v.duration is None else round(v.duration),
        "caption": clip(v.caption, CAPTION_MAX),
    }


def median_views(videos):
    values = [v.views for v in videos if v.views is not None]
    return round(statistics.median(values)) if values else None


def compact_profile(p):
    return {"username": p.username, "full_name": p.full_name, "followers": p.followers,
            "media_count": p.media_count, "is_verified": p.is_verified, "is_private": p.is_private}


def sort_videos(videos, key):
    if key == "none":
        return list(videos)
    field = {"views": "views", "likes": "likes", "date": "taken_at"}[key]
    return sorted(videos, key=lambda v: getattr(v, field) or 0, reverse=True)


class Scout:
    """Один клиент на площадку на всё время жизни сервера: токен сессии и паузы между запросами общие."""

    def __init__(self, budget, cache_dir=None, cache_ttl_hours=12, interval=3.0, proxy=None, direct=None,
                 session_ttl=1800, http_factory=None, clock=time.monotonic):
        self.budget = budget
        self.direct = direct_requested() if direct is None else direct
        self.proxy = None if self.direct else resolve_proxy(proxy)
        self.cache_dir = cache_dir
        self.cache_ttl = cache_ttl_hours * 3600
        self.interval = interval
        self.session_ttl = session_ttl
        self.http_factory = http_factory or self._make_http
        self.clock = clock
        self._lock = threading.Lock()
        self._clients = {}

    def _make_http(self):
        return Http(cache_dir=self.cache_dir, cache_ttl=self.cache_ttl, min_interval=self.interval,
                    proxy=self.proxy, direct=self.direct)

    def _client(self, platform):
        entry = self._clients.get(platform)
        if entry and self.clock() - entry[0] < self.session_ttl:
            return entry[1], entry[2]
        http = self.http_factory()
        client = Instagram(http) if platform == "ig" else TikTok(http)
        self._clients[platform] = (self.clock(), client, http)
        return client, http

    def _run(self, platform, need, fn):
        with self._lock:
            self.budget.check(need)
            client, http = self._client(platform)
            net, cache = http.stats.network, http.stats.cache
            try:
                result = fn(client)
            except (Blocked, LoginRequired, httpx.HTTPError):
                self._clients.pop(platform, None)
                raise
            finally:
                self.budget.add(http.stats.network - net)
            result["requests"] = {"network": http.stats.network - net, "cache": http.stats.cache - cache}
            return result

    def ig_search(self, queries, enrich=0, limit=10):
        words = []
        for q in queries:
            kw = normalize_keyword(q)
            if kw and kw.lower() not in {w.lower() for w in words}:
                words.append(kw)
        if not words:
            raise ScoutError("нужна хотя бы одна формулировка")
        words = words[:MAX_QUERIES]
        enrich = max(0, min(enrich, MAX_ENRICH))
        limit = max(1, min(limit, MAX_RESULTS))

        def go(ig):
            found, empty, related = {}, [], []
            for kw in words:
                page = ig.search(kw, limit=SEARCH_PAGE)
                if not page.videos:
                    empty.append(kw)
                for v in page.videos:
                    found.setdefault(v.id, v)
                related += [r for r in page.related if r not in related]
            ranked = sort_videos(found.values(), "views")
            errors = ig.enrich(ranked, enrich) if enrich else []
            return {"queries": words, "empty_queries": empty, "found": len(found),
                    "videos": [compact(v) for v in ranked[:limit]],
                    "related_queries": [r for r in related if r.lower() not in {w.lower() for w in words}][:10],
                    "errors": errors}

        return self._run("ig", 1 + len(words) + enrich, go)

    def ig_profile(self, username, limit=12, sort="views"):
        limit = max(1, min(limit, 48))

        def go(ig):
            profile, videos = ig.profile_reels(username, limit=limit)
            return {"profile": compact_profile(profile), "median_views": median_views(videos),
                    "videos": [compact(v) for v in sort_videos(videos, sort)]}

        return self._run("ig", 2 + limit // 12, go)

    def ig_post(self, url):
        def go(ig):
            res = ig.post_details(url)
            comments = [{"author": c["author"], "text": clip(c["text"], COMMENT_MAX), "likes": c["likes"]}
                        for c in res["comments"][:3]]
            return {"video": compact(res["video"]), "topics": res["video"].topics,
                    "author_recent": res["author_recent"][:12], "comments_preview": comments,
                    "note": "у отдельного рилса Instagram без входа не отдаёт просмотры: смотри ig_profile автора"}

        return self._run("ig", 2, go)

    def tt_profile(self, username, limit=15):
        limit = max(1, min(limit, 60))

        def go(tt):
            profile, videos = tt.user_videos(username, limit=limit)
            return {"profile": {**compact_profile(profile), "likes_total": profile.likes_total},
                    "median_views": median_views(videos), "videos": [compact(v) for v in videos]}

        return self._run("tt", 2 + limit // 15, go)

    def tt_video(self, url):
        return self._run("tt", 1, lambda tt: {"video": compact(tt.video(url))})
