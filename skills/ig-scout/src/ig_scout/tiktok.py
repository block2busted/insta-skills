import json
import random
import re
import time

from .errors import Blocked, NotAvailable
from .http import NAVIGATE, XHR
from .models import Profile, Video

BASE = "https://www.tiktok.com"
UDR_RE = re.compile(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)
SIGNED_ONLY = (
    "TikTok отдаёт пустой ответ на поиск и хэштеги без подписи X-Bogus/X-Gnarly "
    "(антибот-защита), обход не делаем"
)


def parse_udr(html):
    m = UDR_RE.search(html)
    if not m:
        return {}
    return json.loads(m.group(1)).get("__DEFAULT_SCOPE__", {})


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def parse_user(scope):
    info = (scope.get("webapp.user-detail") or {}).get("userInfo") or {}
    u, s = info.get("user") or {}, info.get("stats") or {}
    if not u.get("uniqueId"):
        return None
    return Profile(
        platform="tiktok", username=u["uniqueId"], id=u.get("id"), full_name=u.get("nickname"),
        biography=u.get("signature"), followers=_int(s.get("followerCount")),
        following=_int(s.get("followingCount")), media_count=_int(s.get("videoCount")),
        likes_total=_int(s.get("heartCount") or s.get("heart")), is_private=u.get("privateAccount"),
        is_verified=u.get("verified"), sec_uid=u.get("secUid"),
    )


def parse_item(item, source=None):
    st = item.get("statsV2") or item.get("stats") or {}
    st1 = item.get("stats") or {}
    author = (item.get("author") or {}).get("uniqueId")
    video = item.get("video") or {}
    tags = [c.get("title") for c in item.get("challenges") or [] if c.get("title")]
    if not tags:
        tags = [t.get("hashtagName") for t in item.get("textExtra") or [] if t.get("hashtagName")]
    return Video(
        platform="tiktok", id=str(item["id"]), url=f"{BASE}/@{author}/video/{item['id']}",
        author=author, caption=item.get("desc") or None, taken_at=_int(item.get("createTime")),
        views=_int(st.get("playCount", st1.get("playCount"))), likes=_int(st.get("diggCount", st1.get("diggCount"))),
        comments=_int(st.get("commentCount", st1.get("commentCount"))),
        shares=_int(st.get("shareCount", st1.get("shareCount"))),
        saves=_int(st.get("collectCount", st1.get("collectCount"))),
        duration=video.get("duration") or None, thumbnail=video.get("cover"), topics=tags, source=source,
    )


def parse_video_page(scope):
    detail = scope.get("webapp.video-detail") or {}
    item = (detail.get("itemInfo") or {}).get("itemStruct")
    if not item:
        raise NotAvailable(f"видео недоступно: statusCode={detail.get('statusCode')} {detail.get('statusMsg', '')}")
    return parse_item(item, source="tt:video")


def _is_json(reply):
    return reply.text.lstrip().startswith("{")


class TikTok:
    def __init__(self, http):
        self.http = http
        self.device_id = str(random.randint(7250000000000000000, 7351147085025500000))

    def _page(self, url):
        r = self.http.request("GET", url, headers=NAVIGATE)
        if r.status != 200:
            raise Blocked(f"HTTP {r.status}: {url}")
        return parse_udr(r.text)

    def user(self, username):
        username = username.strip().lstrip("@")
        profile = parse_user(self._page(f"{BASE}/@{username}"))
        if not profile:
            raise NotAvailable(f"аккаунт @{username} не найден")
        return profile

    def video(self, url):
        return parse_video_page(self._page(url))

    def _query(self, sec_uid, cursor):
        return {
            "aid": "1988", "app_language": "en", "app_name": "tiktok_web", "browser_language": "en-US",
            "browser_name": "Mozilla", "browser_online": "true", "browser_platform": "MacIntel",
            "browser_version": "5.0 (Macintosh)", "channel": "tiktok_web", "cookie_enabled": "true",
            "device_id": self.device_id, "device_platform": "web_pc", "focus_state": "true",
            "history_len": "2", "is_fullscreen": "false", "is_page_visible": "true", "language": "en",
            "region": "US", "webcast_language": "en", "secUid": sec_uid, "count": "15", "type": "1",
            "from_page": "user", "cursor": str(cursor),
        }

    def user_videos(self, username, limit=30):
        profile = self.user(username)
        videos, seen = [], set()
        cursor = int(time.time() * 1000)
        page = 0
        while len(videos) < limit:
            r = self.http.request(
                "GET", f"{BASE}/api/creator/item_list/", params=self._query(profile.sec_uid, cursor),
                headers={**XHR, "Accept": "application/json, text/plain, */*", "Referer": f"{BASE}/@{profile.username}"},
                cache_key=f"tt:items:{profile.sec_uid}:{page}", cacheable=_is_json,
            )
            if not _is_json(r):
                raise Blocked("TikTok вернул пустой ответ на список роликов (вероятно, нужна подпись)")
            j = r.json()
            items = [i for i in j.get("itemList") or [] if str(i.get("id")) not in seen]
            if not items:
                break
            for i in items:
                seen.add(str(i["id"]))
                videos.append(parse_item(i, source="tt:profile"))
            cursor = min(int(i["createTime"]) for i in items) * 1000 - 1
            page += 1
            if not j.get("hasMorePrevious"):
                break
        return profile, videos[:limit]

    def search(self, keyword):
        raise NotAvailable(SIGNED_ONLY)

    def tag(self, tag):
        raise NotAvailable(SIGNED_ONLY)
