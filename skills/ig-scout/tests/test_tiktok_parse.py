import json

import httpx
import pytest

from ig_scout.errors import NotAvailable
from ig_scout.http import Http
from ig_scout.tiktok import TikTok, parse_item, parse_udr, parse_user, parse_video_page


def test_parse_user(fixture_text):
    p = parse_user(parse_udr(fixture_text("tt_user.html")))
    assert p.username == "stellan.lab"
    assert p.sec_uid.startswith("MS4wLjABAAAA")
    assert p.media_count == 12 and p.followers == 2494


def test_parse_item(fixture_json):
    item = fixture_json("tt_creator_items.json")["itemList"][0]
    v = parse_item(item)
    assert v.platform == "tiktok"
    assert v.url == f"https://www.tiktok.com/@stellan.lab/video/{item['id']}"
    assert v.views == 753 and v.likes == 19 and v.comments == 4 and v.shares == 1 and v.saves == 4
    assert v.duration == 70
    assert v.date == "2026-12-05"


def test_parse_video_page_unavailable():
    with pytest.raises(NotAvailable):
        parse_video_page({"webapp.video-detail": {"statusCode": 10204, "statusMsg": "item doesn't exist"}})


def test_user_videos(fixture_text, fixture_json):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/@stellan.lab":
            return httpx.Response(200, text=fixture_text("tt_user.html"))
        if request.url.path == "/api/creator/item_list/":
            assert request.url.params["secUid"].startswith("MS4wLjABAAAA")
            return httpx.Response(200, text=json.dumps(fixture_json("tt_creator_items.json")))
        return httpx.Response(404)

    http = Http(cache_dir=None, transport=httpx.MockTransport(handler), sleep=lambda s: None, min_interval=0,
                proxy="http://proxy.test:3128")
    profile, videos = TikTok(http).user_videos("@stellan.lab", limit=10)
    assert profile.username == "stellan.lab"
    assert len(videos) == 2
    assert calls == ["/@stellan.lab", "/api/creator/item_list/"]


def test_search_not_available():
    http = Http(cache_dir=None, transport=httpx.MockTransport(lambda r: httpx.Response(500)),
                proxy="http://proxy.test:3128")
    with pytest.raises(NotAvailable):
        TikTok(http).search("netcode")
