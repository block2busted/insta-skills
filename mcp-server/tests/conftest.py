import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from ig_scout.http import Http

from blog_mcp.limits import Budget
from blog_mcp.scout import Scout

FIXTURES = Path(__file__).resolve().parents[2] / "skills" / "ig-scout" / "tests" / "fixtures"
HOME = "<html><script>[\"LSD\",[],{\"token\":\"TESTLSD\"},123]</script></html>"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    for name in ("IG_SCOUT_PROXY", "IG_SCOUT_DIRECT", "BLOG_MCP_TOKEN", "BLOG_SKILLS_DIR"):
        monkeypatch.delenv(name, raising=False)


class FakeInstagram:
    """Instagram за httpx.MockTransport: главная, поиск /popular/ и пост из сохранённых ответов."""

    def __init__(self):
        popular = fixture("ig_popular.json")
        popular["data"]["xig_logged_out_popular_search_media_info"]["page_info"]["has_next_page"] = False
        self.popular = popular
        self.post = fixture("ig_post.json")
        self.calls = []

    def __call__(self, request):
        self.calls.append(request.url.path)
        if request.url.path == "/":
            return httpx.Response(200, text=HOME)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        name = form.get("fb_api_req_friendly_name")
        if name == "PolarisLoggedOutPopularSearchPageQuery":
            return httpx.Response(200, json=self.popular)
        if name == "PolarisLoggedOutDesktopWWWPostRootContentQuery":
            return httpx.Response(200, json=self.post)
        return httpx.Response(404)


@pytest.fixture
def fake_ig():
    return FakeInstagram()


@pytest.fixture
def make_scout(fake_ig):
    def make(per_minute=20, per_day=300):
        budget = Budget(per_minute, per_day)
        http = lambda: Http(cache_dir=None, transport=httpx.MockTransport(fake_ig), sleep=lambda s: None,
                            min_interval=0, proxy="http://proxy.test:3128")
        return Scout(budget, http_factory=http, proxy="http://proxy.test:3128")
    return make
