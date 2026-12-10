import json
import re
from urllib.parse import quote

from .errors import Blocked, LoginRequired, NotAvailable
from .http import NAVIGATE, XHR
from .models import Page, Profile, Video

BASE = "https://www.instagram.com"
APP_ID = "936619743392459"
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
DOC_IDS = {
    "PolarisLoggedOutPopularSearchPageQuery": "29276075812002952",
    "PolarisLoggedOutDesktopWWWPostRootContentQuery": "29859733656967441",
    "PolarisLoggedOutDesktopWWWProfileReelsTabContentQuery": "30218390884417269",
    "PolarisLoggedOutDesktopWWWProfileRootContentQuery": "27981003384861049",
}
SSR_RE = re.compile(r'<script type="application/json"[^>]*>(.*?)</script>', re.S)
LSD_RE = re.compile(r'"LSD",\[\],\{"token":"([^"]+)"')
QUERY_RE = re.compile(r'"preloaderID":"adp_(Polaris\w+?Query)RelayPreloader_[^"]*","queryID":"(\d+)"')
DASH_DURATION_RE = re.compile(r'mediaPresentationDuration=\\?"PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?')
PAGE_SIZE = 50


def shortcode_to_pk(code):
    pk = 0
    for c in code[:11]:
        pk = pk * 64 + ALPHABET.index(c)
    return pk


def pk_to_shortcode(pk):
    pk = int(pk)
    out = ""
    while pk:
        pk, r = divmod(pk, 64)
        out = ALPHABET[r] + out
    return out or "A"


def shortcode_from_url(value):
    m = re.search(r"instagram\.com/(?:[^/]+/)?(?:p|reels?|tv)/([A-Za-z0-9_-]+)", value)
    return m.group(1) if m else value.strip().strip("/")


def reel_url(code):
    return f"{BASE}/reel/{code}/"


def extract_lsd(html):
    m = LSD_RE.search(html)
    return m.group(1) if m else None


def extract_query_ids(html):
    return {name: qid for name, qid in QUERY_RE.findall(html)}


def iter_ssr_results(html):
    for blob in SSR_RE.findall(html):
        if "__bbox" not in blob:
            continue
        try:
            stack = [json.loads(blob)]
        except json.JSONDecodeError:
            continue
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                bbox = o.get("__bbox")
                if isinstance(bbox, dict) and isinstance(bbox.get("result"), dict) and "data" in bbox["result"]:
                    yield bbox["result"]["data"]
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)


def dash_duration(manifest):
    if not manifest:
        return None
    m = DASH_DURATION_RE.search(manifest)
    if not m or not any(m.groups()):
        return None
    h, mi, s = m.groups()
    return round(int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0), 2)


def _first_url(items):
    return (items or [{}])[0].get("url") if items else None


def _caption(node):
    return ((node.get("caption") or {}).get("text") or None) if node else None


def parse_popular(data, source=None):
    media = (data or {}).get("xig_logged_out_popular_search_media_info") or {}
    videos = []
    for e in media.get("edges") or []:
        n = e.get("node") or {}
        if not n.get("code"):
            continue
        videos.append(Video(
            platform="instagram", id=n["code"], url=reel_url(n["code"]),
            author=(n.get("user") or {}).get("username"), caption=_caption(n),
            taken_at=n.get("taken_at"), views=n.get("play_count"),
            thumbnail=n.get("display_uri"), video_url=_first_url(n.get("video_versions")),
            product_type="clips" if n.get("__typename") == "XIGPolarisVideoMedia" else None,
            source=source,
        ))
    info = media.get("page_info") or {}
    related = [
        (e.get("node") or {}).get("query_text")
        for e in ((data or {}).get("popular_search_related_keywords_connection") or {}).get("edges") or []
    ]
    return Page(videos, info.get("end_cursor"), bool(info.get("has_next_page")), [r for r in related if r])


def parse_post(data, source=None):
    media = (data or {}).get("xig_polaris_media")
    if not media:
        return None
    p = media.get("if_not_gated_logged_out")
    if not p:
        raise LoginRequired(f"пост {media.get('code')} недоступен без входа")
    code = p.get("code") or media.get("code")
    user = p.get("user") or {}
    video = Video(
        platform="instagram", id=code, url=reel_url(code), author=user.get("username"), caption=_caption(p),
        taken_at=p.get("taken_at"), views=p.get("play_count") or p.get("view_count"),
        likes=p.get("like_count"), comments=p.get("comment_count"),
        duration=p.get("video_duration") or dash_duration(p.get("video_dash_manifest")),
        thumbnail=p.get("display_uri"), video_url=_first_url(p.get("video_versions")),
        product_type=p.get("product_type"),
        topics=[t.get("topic_name") for t in p.get("related_topic_pills") or [] if t.get("topic_name")],
        source=source,
    )
    recent = [
        (e.get("node") or {}).get("code")
        for e in (user.get("polaris_ordered_timeline_connection") or {}).get("edges") or []
    ]
    comments = [
        {
            "author": ((e.get("node") or {}).get("user") or {}).get("username"),
            "text": (e.get("node") or {}).get("text"),
            "likes": (e.get("node") or {}).get("comment_like_count"),
            "created_at": (e.get("node") or {}).get("created_at"),
        }
        for e in (media.get("comments_connection") or {}).get("edges") or []
        if (e.get("node") or {}).get("text")
    ]
    return {"video": video, "author_recent": [c for c in recent if c], "comments": comments}


def parse_profile(user):
    return Profile(
        platform="instagram", username=user.get("username"), id=user.get("pk"),
        full_name=user.get("full_name"), biography=user.get("biography"),
        followers=user.get("follower_count"), following=user.get("following_count"),
        media_count=user.get("all_media_count"), is_private=user.get("is_private"),
        is_verified=user.get("is_verified"),
    )


def parse_reels_tab(data, username=None, source=None):
    user = (data or {}).get("xig_user_by_username") or {}
    conn = user.get("polaris_clips_connection") or {}
    videos = []
    for e in conn.get("edges") or []:
        n = e.get("node") or {}
        if not n.get("code"):
            continue
        author = ((n.get("user") or {}).get("user_dict") or {}).get("username") or (n.get("user") or {}).get("username")
        videos.append(Video(
            platform="instagram", id=n["code"], url=reel_url(n["code"]), author=author or username,
            views=n.get("play_count"), likes=n.get("like_count"), comments=n.get("comment_count"),
            thumbnail=n.get("display_uri"), product_type=n.get("product_type"), source=source,
        ))
    info = conn.get("page_info") or {}
    return Page(videos, info.get("end_cursor"), bool(info.get("has_next_page")))


def merge_ssr_user(html):
    user = {}
    for data in iter_ssr_results(html):
        u = data.get("xig_user_by_username")
        if isinstance(u, dict):
            user.update({k: v for k, v in u.items() if v is not None})
    return user


def normalize_keyword(keyword):
    return re.sub(r"\s+", " ", keyword.strip().lstrip("#")).strip()


def _is_json(reply):
    return reply.text.lstrip().startswith("{")


class Instagram:
    def __init__(self, http):
        self.http = http
        self.lsd = None
        self.doc_ids = dict(DOC_IDS)

    def _absorb(self, html):
        self.doc_ids.update(extract_query_ids(html))

    def _page(self, path, cache=True):
        r = self.http.request("GET", BASE + path, headers=NAVIGATE, cache_key=None if cache else "")
        if r.status == 404:
            raise NotAvailable(f"страница не найдена: {path}")
        if r.status != 200:
            raise Blocked(f"HTTP {r.status}: {path}")
        self._absorb(r.text)
        if not r.from_cache:
            self.lsd = extract_lsd(r.text) or self.lsd
        return r.text

    def _ensure_session(self):
        if not self.lsd:
            self._page("/", cache=False)
        if not self.lsd:
            raise Blocked("не удалось получить LSD-токен с главной страницы")

    def graphql(self, name, variables, referer, cache_key=None):
        self._ensure_session()
        headers = {
            **XHR,
            "X-IG-App-ID": APP_ID,
            "X-ASBD-ID": "359341",
            "X-IG-WWW-Claim": "0",
            "X-Requested-With": "XMLHttpRequest",
            "X-FB-Friendly-Name": name,
            "X-FB-LSD": self.lsd,
            "X-CSRFToken": self.http.cookie("csrftoken") or "",
            "Origin": BASE,
            "Referer": referer,
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "lsd": self.lsd,
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": name,
            "server_timestamps": "true",
            "variables": json.dumps(variables, separators=(",", ":"), ensure_ascii=False),
            "doc_id": self.doc_ids[name],
        }
        r = self.http.request("POST", BASE + "/api/graphql", headers=headers, data=data,
                              cache_key=cache_key and f"ig:{name}:{cache_key}", cacheable=_is_json)
        if r.status != 200 or not _is_json(r):
            raise Blocked(f"{name}: Instagram ответил не JSON (HTTP {r.status}) — антибот или устаревший doc_id")
        j = r.json()
        if not j.get("data"):
            raise Blocked(f"{name}: пустой ответ, ошибки: {str(j.get('errors'))[:300]}")
        return j["data"]

    def search(self, keyword, limit=24, cursor=None):
        kw = normalize_keyword(keyword)
        slug = quote(kw.replace(" ", "-"))
        videos, related, has_next = [], [], False
        while len(videos) < limit:
            variables = {
                "debug": None, "include_description": False, "include_post_date": True,
                "include_reel_experience_fields": True, "include_trending_pills": False,
                "keyword": kw, "media_count": PAGE_SIZE, "related_keywords_count": 10,
            }
            if cursor:
                variables["after"] = cursor
            data = self.graphql("PolarisLoggedOutPopularSearchPageQuery", variables, f"{BASE}/popular/{slug}/",
                                cache_key=f"{kw}:{cursor or ''}")
            page = parse_popular(data, source=f"ig:search:{kw}")
            videos.extend(page.videos)
            related = related or page.related
            cursor, has_next = page.cursor, page.has_next
            if not page.videos or not has_next:
                break
        return Page(videos[:limit], cursor, has_next, related)

    def post_details(self, code_or_url):
        code = shortcode_from_url(code_or_url)
        try:
            data = self.graphql("PolarisLoggedOutDesktopWWWPostRootContentQuery",
                                {"media_id": str(shortcode_to_pk(code))}, f"{BASE}/p/{code}/", cache_key=code)
            res = parse_post(data, source="ig:post")
            if res:
                return res
        except Blocked:
            pass
        html = self._page(f"/p/{code}/")
        for data in iter_ssr_results(html):
            res = parse_post(data, source="ig:post")
            if res:
                return res
        raise NotAvailable(f"нет данных поста {code} без входа")

    def post(self, code_or_url):
        return self.post_details(code_or_url)["video"]

    def profile(self, username):
        username = username.strip().lstrip("@").strip("/")
        try:
            root = self.graphql("PolarisLoggedOutDesktopWWWProfileRootContentQuery", {"username": username},
                                f"{BASE}/{username}/", cache_key=username)
            user = dict(root.get("xig_user_by_username") or {})
            if user:
                clips = self.graphql("PolarisLoggedOutDesktopWWWProfileReelsTabContentQuery",
                                     {"first": 12, "username": username}, f"{BASE}/{username}/reels/",
                                     cache_key=f"{username}:")
                user.update({k: v for k, v in (clips.get("xig_user_by_username") or {}).items() if v is not None})
        except Blocked:
            user = merge_ssr_user(self._page(f"/{username}/reels/"))
        if not user.get("username"):
            raise NotAvailable(f"профиль {username} не найден или скрыт без входа")
        return parse_profile(user), parse_reels_tab({"xig_user_by_username": user}, username, "ig:profile")

    def profile_reels(self, username, limit=36):
        profile, page = self.profile(username)
        videos = list(page.videos)
        cursor, has_next = page.cursor, page.has_next
        while has_next and cursor and len(videos) < limit:
            data = self.graphql("PolarisLoggedOutDesktopWWWProfileReelsTabContentQuery",
                                {"first": 12, "after": cursor, "username": profile.username},
                                f"{BASE}/{profile.username}/reels/", cache_key=f"{profile.username}:{cursor}")
            page = parse_reels_tab(data, profile.username, "ig:profile")
            videos.extend(page.videos)
            cursor, has_next = page.cursor, page.has_next
            if not page.videos:
                break
        return profile, videos[:limit]

    def enrich(self, videos, limit):
        errors = []
        for v in videos[:limit]:
            try:
                v.merge(self.post(v.id))
            except (LoginRequired, NotAvailable, Blocked) as e:
                errors.append(f"{v.id}: {e}")
        return errors
