import pytest

from blog_mcp.limits import LimitExceeded
from blog_mcp.scout import CAPTION_MAX, MAX_QUERIES


def test_search_compact_sorted_and_counted(make_scout, fake_ig):
    scout = make_scout()
    res = scout.ig_search(["лаги в играх", "#лаги в играх", "lag"], limit=2)
    assert res["queries"] == ["лаги в играх", "lag"]
    assert len(res["videos"]) == 2 and res["found"] >= 3
    views = [v["views"] for v in res["videos"]]
    assert views == sorted(views, reverse=True) and views[0] > 0
    v = res["videos"][0]
    assert set(v) == {"url", "author", "date", "views", "likes", "comments", "duration", "caption"}
    assert v["url"].startswith("https://www.instagram.com/reel/")
    assert all(x["caption"] is None or len(x["caption"]) <= CAPTION_MAX for x in res["videos"])
    assert res["requests"] == {"network": 3, "cache": 0}
    assert scout.budget.status()["minute_used"] == 3


def test_session_is_reused_between_calls(make_scout, fake_ig):
    scout = make_scout()
    scout.ig_search(["лаги"])
    scout.ig_search(["пинг"])
    assert fake_ig.calls.count("/") == 1


def test_queries_capped(make_scout):
    res = make_scout().ig_search([f"слово{i}" for i in range(10)], limit=1)
    assert len(res["queries"]) == MAX_QUERIES


def test_limit_stops_before_network(make_scout, fake_ig):
    scout = make_scout(per_minute=2)
    scout.ig_search(["лаги"])
    with pytest.raises(LimitExceeded):
        scout.ig_search(["пинг"])
    assert len(fake_ig.calls) == 2


def test_post_has_no_views_note(make_scout):
    res = make_scout().ig_post("https://www.instagram.com/reel/DejEYkfAPMZ/")
    assert res["video"]["url"].endswith("/DejEYkfAPMZ/")
    assert res["video"]["likes"] is not None and "просмотры" in res["note"]
    assert len(res["comments_preview"]) <= 3
