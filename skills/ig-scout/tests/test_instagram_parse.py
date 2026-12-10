import pytest

from ig_scout.errors import LoginRequired
from ig_scout.instagram import (
    dash_duration, extract_lsd, extract_query_ids, merge_ssr_user, normalize_keyword, parse_popular, parse_post,
    parse_profile, parse_reels_tab, pk_to_shortcode, shortcode_from_url, shortcode_to_pk,
)


def test_shortcode_pk_roundtrip():
    assert shortcode_to_pk("DejEYkfAPMZ") == 4009067373918221081
    assert pk_to_shortcode(4009067373918221081) == "DejEYkfAPMZ"


@pytest.mark.parametrize("value", [
    "https://www.instagram.com/reel/DejEYkfAPMZ/",
    "https://www.instagram.com/stellan.lab/reel/DejEYkfAPMZ/?igsh=abc",
    "https://instagram.com/p/DejEYkfAPMZ",
    "DejEYkfAPMZ",
])
def test_shortcode_from_url(value):
    assert shortcode_from_url(value) == "DejEYkfAPMZ"


def test_normalize_keyword():
    assert normalize_keyword("  #лаги   в играх ") == "лаги в играх"


@pytest.mark.parametrize("manifest,expected", [
    ('<MPD mediaPresentationDuration="PT80.746666S">', 80.75),
    ('<MPD mediaPresentationDuration=\\"PT1M20.5S\\">', 80.5),
    ('<MPD mediaPresentationDuration="PT1H0M2S">', 3602.0),
    ("", None),
    (None, None),
])
def test_dash_duration(manifest, expected):
    assert dash_duration(manifest) == expected


def test_parse_popular(fixture_json):
    page = parse_popular(fixture_json("ig_popular.json")["data"], source="ig:search:пинг")
    assert len(page.videos) == 3
    v = page.videos[0]
    assert v.platform == "instagram"
    assert v.url == f"https://www.instagram.com/reel/{v.id}/"
    assert v.author and v.caption
    assert isinstance(v.views, int) and v.views > 0
    assert isinstance(v.taken_at, int) and v.date.startswith("20")
    assert v.likes is None and v.comments is None
    assert v.source == "ig:search:пинг"
    assert page.has_next and page.cursor
    assert len(page.related) == 3 and all(isinstance(r, str) for r in page.related)


def test_parse_popular_empty(fixture_json):
    page = parse_popular(fixture_json("ig_popular_empty.json")["data"])
    assert page.videos == [] and not page.has_next and page.related == []


def test_parse_post(fixture_json):
    res = parse_post(fixture_json("ig_post.json")["data"])
    v = res["video"]
    assert v.id == "DejEYkfAPMZ"
    assert v.author == "stellan.lab"
    assert v.likes == 28079 and v.comments == 219
    assert v.duration == 80.75
    assert v.date == "2026-10-16"
    assert "за стеной" in v.caption
    assert v.product_type == "clips"
    assert "ping" in v.topics and "latency" in v.topics
    assert v.views is None
    assert len(res["author_recent"]) == 3
    assert len(res["comments"]) == 2 and res["comments"][0]["text"]


def test_parse_post_gated(fixture_json):
    with pytest.raises(LoginRequired):
        parse_post(fixture_json("ig_post_gated.json")["data"])


def test_parse_post_missing():
    assert parse_post({"other": 1}) is None


def test_parse_reels_tab(fixture_json):
    page = parse_reels_tab(fixture_json("ig_reels_page.json")["data"], "stellan.lab")
    ref = next(v for v in page.videos if v.id == "DejEYkfAPMZ")
    assert ref.views == 949316 and ref.likes == 28079 and ref.comments == 219
    assert ref.author == "stellan.lab"
    assert page.has_next and page.cursor


def test_profile_html(fixture_text):
    html = fixture_text("ig_profile_reels.html")
    assert extract_lsd(html)
    ids = extract_query_ids(html)
    assert ids["PolarisLoggedOutDesktopWWWProfileReelsTabContentQuery"].isdigit()
    user = merge_ssr_user(html)
    profile = parse_profile(user)
    assert profile.username == "stellan.lab"
    assert profile.followers == 76695
    assert profile.id == "32617421928"
    page = parse_reels_tab({"xig_user_by_username": user}, "stellan.lab")
    assert len(page.videos) == 2
    assert all(v.views and v.likes is not None for v in page.videos)
    assert all(v.author == "stellan.lab" for v in page.videos)
