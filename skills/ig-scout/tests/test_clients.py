import json
from urllib.parse import parse_qs

import httpx
import pytest

from ig_scout import cli
from ig_scout.errors import LoginRequired, ProxyRequired, RateLimited
from ig_scout.http import Http, config_path, direct_requested, resolve_proxy
from ig_scout.instagram import Instagram, merge_ssr_user

HOME = '<html><script>["LSD",[],{"token":"TESTLSD"},123]</script></html>'


def make_http(handler, tmp_path=None, **kw):
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("min_interval", 0)
    kw.setdefault("proxy", "http://proxy.test:3128")
    return Http(cache_dir=tmp_path, transport=httpx.MockTransport(handler), **kw)


def graphql_form(request):
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def test_proxy_required():
    with pytest.raises(ProxyRequired):
        Http(cache_dir=None, proxy=None)
    with pytest.raises(ProxyRequired):
        make_http(lambda r: httpx.Response(200), proxy=None)


def test_cli_without_proxy_fails_with_hint(capsys):
    assert resolve_proxy() is None
    assert cli.main(["ig", "post", "DejEYkfAPMZ"]) == 2
    err = capsys.readouterr().err
    assert "ProxyRequired" in err and "scout.env" in err and "--direct" in err


def test_proxy_from_scout_env(monkeypatch):
    path = config_path()
    path.parent.mkdir(parents=True)
    path.write_text("# локальная настройка\nIG_SCOUT_PROXY=http://user:pass@proxy.test:8080\n")
    assert resolve_proxy() == "http://user:pass@proxy.test:8080"
    monkeypatch.setenv("IG_SCOUT_PROXY", "http://env.test:1")
    assert resolve_proxy() == "http://env.test:1"
    assert resolve_proxy("http://cli.test:2") == "http://cli.test:2"


def test_cli_uses_proxy_from_scout_env(monkeypatch):
    config_path().parent.mkdir(parents=True)
    config_path().write_text("IG_SCOUT_PROXY=http://proxy.test:8080\n")
    seen = {}

    def fake_http(**kw):
        seen.update(kw)
        raise ProxyRequired("стоп до сети")

    monkeypatch.setattr(cli, "Http", fake_http)
    assert cli.main(["ig", "post", "DejEYkfAPMZ"]) == 2
    assert seen["proxy"] == "http://proxy.test:8080" and not seen["direct"]


def test_direct_flag_and_env(monkeypatch):
    assert not direct_requested()
    assert direct_requested(True)
    monkeypatch.setenv("IG_SCOUT_DIRECT", "1")
    assert direct_requested()
    assert Http(cache_dir=None, proxy=None, direct=True).proxy is None


def test_cli_direct_works_without_proxy(monkeypatch, capsys, fixture_json):
    post = fixture_json("ig_post.json")
    ssr = {"require": [[{"__bbox": {"result": post}}]]}
    page = f'<script type="application/json">{json.dumps(ssr, ensure_ascii=False)}</script>'

    def handler(request):
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        if request.url.path == "/api/graphql":
            return httpx.Response(200, text="<html>blocked</html>")
        return httpx.Response(200, text=page)

    seen = {}

    def mocked_http(**kw):
        seen.update(kw)
        return Http(transport=httpx.MockTransport(handler), sleep=lambda s: None, **kw)

    monkeypatch.setattr(cli, "Http", mocked_http)
    assert cli.main(["--direct", "--no-cache", "ig", "post", "DejEYkfAPMZ", "--json"]) == 0
    assert seen["proxy"] is None and seen["direct"] is True
    assert json.loads(capsys.readouterr().out)["likes"] == 28079


def test_retry_on_429_then_success():
    sleeps, n = [], {"c": 0}

    def handler(request):
        n["c"] += 1
        return httpx.Response(429) if n["c"] == 1 else httpx.Response(200, text="ok")

    http = make_http(handler, sleep=sleeps.append, backoff=7)
    assert http.request("GET", "https://example.com/x").text == "ok"
    assert http.stats.network == 2 and http.stats.retries == 1
    assert 7 in sleeps


def test_rate_limited_after_retries():
    http = make_http(lambda r: httpx.Response(429), retries=2)
    with pytest.raises(RateLimited):
        http.request("GET", "https://example.com/x")
    assert http.stats.network == 3


def test_cache_hit_and_cacheable(tmp_path):
    n = {"c": 0}

    def handler(request):
        n["c"] += 1
        return httpx.Response(200, text="<html>" if "html" in request.url.path else '{"a":1}')

    http = make_http(handler, tmp_path)
    http.request("GET", "https://example.com/json")
    assert http.request("GET", "https://example.com/json").from_cache
    is_json = lambda r: r.text.startswith("{")
    http.request("GET", "https://example.com/html", cacheable=is_json)
    assert not http.request("GET", "https://example.com/html", cacheable=is_json).from_cache
    assert n["c"] == 3 and http.stats.cache == 1


def test_pacing_sleeps_between_requests():
    sleeps, now = [], {"t": 0.0}
    http = make_http(lambda r: httpx.Response(200, text="x"), min_interval=3, sleep=sleeps.append,
                     clock=lambda: now["t"])
    http.jitter = 0
    http.request("GET", "https://example.com/a")
    now["t"] = 1.0
    http.request("GET", "https://example.com/b")
    assert sleeps == [2.0]


def test_login_redirect():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://www.instagram.com/accounts/login/?next=x"})

    with pytest.raises(LoginRequired):
        make_http(handler).request("GET", "https://www.instagram.com/explore/search/keyword/?q=x")


def test_search_paginates_and_sends_session(fixture_json):
    page = fixture_json("ig_popular.json")
    last = json.loads(json.dumps(page))
    last["data"]["xig_logged_out_popular_search_media_info"]["page_info"]["has_next_page"] = False
    for i, e in enumerate(last["data"]["xig_logged_out_popular_search_media_info"]["edges"]):
        e["node"]["code"] = f"NEXTCODE{i}"
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, text=HOME, headers={"set-cookie": "csrftoken=CSRF1; Path=/"})
        form = graphql_form(request)
        assert request.headers["X-FB-LSD"] == "TESTLSD" and form["lsd"] == "TESTLSD"
        assert request.headers["X-CSRFToken"] == "CSRF1"
        assert request.headers["Sec-Fetch-Mode"] == "cors"
        v = json.loads(form["variables"])
        seen.append(v.get("after"))
        assert v["keyword"] == "пинг" and v["include_post_date"] is True
        return httpx.Response(200, text=json.dumps(last if v.get("after") else page))

    ig = Instagram(make_http(handler))
    res = ig.search("#пинг", limit=100)
    assert len(res.videos) == 6
    assert seen[0] is None and seen[1]
    assert len(res.related) == 3


def test_post_falls_back_to_page(fixture_json):
    post = fixture_json("ig_post.json")
    ssr = {"require": [[{"__bbox": {"result": post}}]]}
    page = f'<script type="application/json">{json.dumps(ssr, ensure_ascii=False)}</script>'

    def handler(request):
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        if request.url.path == "/api/graphql":
            return httpx.Response(200, text="<!DOCTYPE html><html>blocked</html>")
        assert request.url.path == "/p/DejEYkfAPMZ/"
        return httpx.Response(200, text=page)

    v = Instagram(make_http(handler)).post("https://www.instagram.com/reel/DejEYkfAPMZ/")
    assert v.likes == 28079 and v.duration == 80.75


def test_profile_reels_graphql(fixture_text, fixture_json):
    user = merge_ssr_user(fixture_text("ig_profile_reels.html"))
    root = {k: v for k, v in user.items() if k != "polaris_clips_connection"}
    first = {"pk": user["pk"], "polaris_clips_connection": user["polaris_clips_connection"]}
    reels_page = fixture_json("ig_reels_page.json")
    reels_page["data"]["xig_user_by_username"]["polaris_clips_connection"]["page_info"]["has_next_page"] = False
    names = []

    def handler(request):
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        assert request.url.path == "/api/graphql"
        name = request.headers["X-FB-Friendly-Name"]
        names.append(name)
        v = json.loads(graphql_form(request)["variables"])
        assert v["username"] == "stellan.lab"
        if name.endswith("RootContentQuery"):
            return httpx.Response(200, text=json.dumps({"data": {"xig_user_by_username": root}}))
        if "after" not in v:
            return httpx.Response(200, text=json.dumps({"data": {"xig_user_by_username": first}}))
        return httpx.Response(200, text=json.dumps(reels_page))

    profile, videos = Instagram(make_http(handler)).profile_reels("@stellan.lab", limit=50)
    assert profile.followers == 76695
    assert len(videos) == 5
    assert any(v.id == "DejEYkfAPMZ" and v.views == 949316 for v in videos)
    assert len(names) == 3


def test_profile_falls_back_to_page(fixture_text):
    def handler(request):
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        if request.url.path == "/api/graphql":
            return httpx.Response(200, text="<html>blocked</html>")
        assert request.url.path == "/stellan.lab/reels/"
        return httpx.Response(200, text=fixture_text("ig_profile_reels.html"))

    profile, page = Instagram(make_http(handler)).profile("stellan.lab")
    assert profile.followers == 76695 and len(page.videos) == 2


def test_profile_login_wall():
    def handler(request):
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        if request.url.path == "/api/graphql":
            return httpx.Response(200, text="<html>blocked</html>")
        return httpx.Response(302, headers={"location": "/accounts/login/"})

    with pytest.raises(LoginRequired):
        Instagram(make_http(handler)).profile("stellan.lab")
