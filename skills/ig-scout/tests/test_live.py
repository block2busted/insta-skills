import pytest

from ig_scout.errors import NotAvailable
from ig_scout.http import Http, direct_requested, resolve_proxy
from ig_scout.instagram import Instagram
from ig_scout.tiktok import TikTok

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def http():
    direct = direct_requested()
    proxy = resolve_proxy()
    if not proxy and not direct:
        pytest.skip("нужен прокси: IG_SCOUT_PROXY или ~/.ig-blog/scout.env")
    return Http(min_interval=4.0, proxy=proxy, direct=direct)


def test_ig_post_reference(http):
    v = Instagram(http).post("https://www.instagram.com/reel/DejEYkfAPMZ/")
    assert v.author == "stellan.lab"
    assert v.likes >= 28000 and v.comments >= 200
    assert 79 < v.duration < 82
    assert v.date == "2026-10-16"


def test_ig_search_keyword(http):
    page = Instagram(http).search("лаги в играх", limit=24)
    assert len(page.videos) >= 12
    assert all(v.views is not None and v.taken_at for v in page.videos)


def test_ig_search_unknown_keyword_is_empty(http):
    assert Instagram(http).search("почему попадают за стеной", limit=24).videos == []


def test_ig_profile_reels_have_views(http):
    profile, videos = Instagram(http).profile_reels("stellan.lab", limit=48)
    assert profile.followers > 50000
    assert len(videos) == 48
    ref = [v for v in videos if v.id == "DejEYkfAPMZ"]
    assert ref and ref[0].views > 900000


def test_tt_profile(http):
    profile, videos = TikTok(http).user_videos("stellan.lab", limit=30)
    assert profile.media_count == len(videos) or len(videos) == 30
    assert all(v.views is not None and v.likes is not None for v in videos)


def test_tt_search_not_available(http):
    with pytest.raises(NotAvailable):
        TikTok(http).search("netcode")
