import hashlib
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from .errors import Blocked, LoginRequired, ProxyRequired, RateLimited

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CLIENT_HINTS = {
    "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
}
NAVIGATE = {
    **CLIENT_HINTS,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
XHR = {
    **CLIENT_HINTS,
    "Accept": "*/*",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}
DEFAULT_CACHE_DIR = Path(os.environ.get("IG_SCOUT_CACHE_DIR", ".cache/http"))
PROXY_HINT = (
    "прокси не задан. Один раз: bash setup.sh --proxy http://127.0.0.1:PORT "
    "(запишет IG_SCOUT_PROXY в ~/.ig-blog/scout.env), или export IG_SCOUT_PROXY=URL, или --proxy URL. "
    "Без прокси - только в облачной среде: --direct или IG_SCOUT_DIRECT=1"
)


def config_path():
    return Path.home() / ".ig-blog" / "scout.env"


def read_env_file(path):
    values = {}
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        values[key] = value.strip().strip("'\"")
    return values


def resolve_proxy(cli_proxy=None, environ=None, path=None):
    environ = os.environ if environ is None else environ
    return (cli_proxy or environ.get("IG_SCOUT_PROXY")
            or read_env_file(path or config_path()).get("IG_SCOUT_PROXY") or None)


def direct_requested(cli_direct=False, environ=None):
    environ = os.environ if environ is None else environ
    return bool(cli_direct) or environ.get("IG_SCOUT_DIRECT", "").strip().lower() in ("1", "true", "yes")


@dataclass
class Reply:
    status: int
    url: str
    text: str
    location: str = ""
    from_cache: bool = False

    def json(self):
        return json.loads(self.text)


@dataclass
class Stats:
    network: int = 0
    cache: int = 0
    retries: int = 0
    log: list = field(default_factory=list)


class Http:
    def __init__(self, cache_dir=DEFAULT_CACHE_DIR, cache_ttl=12 * 3600, min_interval=3.0, jitter=1.5,
                 retries=2, backoff=20.0, transport=None, sleep=time.sleep, clock=time.monotonic, verbose=False,
                 proxy=None, direct=False):
        if direct:
            proxy = None
        elif not proxy:
            raise ProxyRequired(PROXY_HINT)
        self.proxy = proxy
        self.direct = direct
        self.client = httpx.Client(
            timeout=30, follow_redirects=False, transport=transport, proxy=None if transport else proxy,
            headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9,ru;q=0.8"},
        )
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl = cache_ttl
        self.min_interval = min_interval
        self.jitter = jitter
        self.retries = retries
        self.backoff = backoff
        self.sleep = sleep
        self.clock = clock
        self.verbose = verbose
        self.stats = Stats()
        self._last = {}

    def cookie(self, name):
        for c in self.client.cookies.jar:
            if c.name == name:
                return c.value
        return None

    def _cache_path(self, key):
        return self.cache_dir / f"{hashlib.sha1(key.encode()).hexdigest()}.json"

    def _cache_get(self, key):
        if not self.cache_dir or not key:
            return None
        p = self._cache_path(key)
        if not p.exists():
            return None
        d = json.loads(p.read_text())
        if time.time() - d["t"] > self.cache_ttl:
            return None
        return Reply(d["status"], d["url"], d["text"], from_cache=True)

    def _cache_put(self, key, reply):
        if not self.cache_dir or not key:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_path(key).write_text(json.dumps(
            {"t": time.time(), "key": key, "status": reply.status, "url": reply.url, "text": reply.text},
            ensure_ascii=False))

    def _pace(self, host):
        last = self._last.get(host)
        if last is not None:
            wait = last + self.min_interval + random.uniform(0, self.jitter) - self.clock()
            if wait > 0:
                self.sleep(wait)
        self._last[host] = self.clock()

    def _send(self, method, url, headers, params, data):
        host = urlsplit(url).netloc
        for attempt in range(self.retries + 1):
            self._pace(host)
            t = time.time()
            try:
                r = self.client.request(method, url, headers=headers, params=params, data=data)
            except httpx.TransportError as e:
                self.stats.network += 1
                self._log(method, url, f"ERR {type(e).__name__}", time.time() - t, 0)
                if attempt == self.retries:
                    raise
                self.stats.retries += 1
                self.sleep(self.backoff * (3 ** attempt))
                continue
            self.stats.network += 1
            self._log(method, str(r.url), r.status_code, time.time() - t, len(r.content))
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.retries:
                    if r.status_code == 429:
                        raise RateLimited(f"429 Too Many Requests: {url}")
                    raise Blocked(f"HTTP {r.status_code}: {url}")
                self.stats.retries += 1
                self.sleep(self.backoff * (3 ** attempt))
                continue
            return r
        raise RuntimeError("unreachable")

    def _log(self, method, url, status, dt, size):
        line = f"{status} {dt:.2f}s {size}B {method} {url[:140]}"
        self.stats.log.append(line)
        if self.verbose:
            print(line, file=sys.stderr, flush=True)

    def request(self, method, url, *, headers=None, params=None, data=None, cache_key=None, cacheable=None,
                max_redirects=3):
        if cache_key is None and method == "GET":
            cache_key = str(httpx.URL(url, params=params))
        hit = self._cache_get(cache_key)
        if hit:
            self.stats.cache += 1
            return hit
        for _ in range(max_redirects + 1):
            r = self._send(method, url, headers, params, data)
            if r.status_code in (301, 302, 303, 307, 308):
                loc = urljoin(str(r.url), r.headers.get("location", ""))
                if "/accounts/login" in loc or "/login" in urlsplit(loc).path:
                    raise LoginRequired(f"редирект на вход: {url}")
                url, params, data, method = loc, None, None, "GET"
                continue
            reply = Reply(r.status_code, str(r.url), r.text, r.headers.get("location", ""))
            if r.status_code == 200 and (cacheable is None or cacheable(reply)):
                self._cache_put(cache_key, reply)
            return reply
        raise Blocked(f"слишком много редиректов: {url}")
