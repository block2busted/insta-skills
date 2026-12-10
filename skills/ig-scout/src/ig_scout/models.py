from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class Video:
    platform: str
    id: str
    url: str
    author: str | None = None
    caption: str | None = None
    taken_at: int | None = None
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    duration: float | None = None
    thumbnail: str | None = None
    video_url: str | None = None
    product_type: str | None = None
    topics: list[str] = field(default_factory=list)
    source: str | None = None

    @property
    def date(self):
        if self.taken_at is None:
            return None
        return datetime.fromtimestamp(self.taken_at, timezone.utc).strftime("%Y-%m-%d")

    def merge(self, other):
        for k, v in asdict(other).items():
            if k in ("platform", "id", "url", "source"):
                continue
            if v not in (None, [], "") and getattr(self, k) in (None, [], ""):
                setattr(self, k, v)
        return self

    def to_dict(self):
        d = asdict(self)
        d["date"] = self.date
        return d


@dataclass
class Profile:
    platform: str
    username: str
    id: str | None = None
    full_name: str | None = None
    biography: str | None = None
    followers: int | None = None
    following: int | None = None
    media_count: int | None = None
    likes_total: int | None = None
    is_private: bool | None = None
    is_verified: bool | None = None
    sec_uid: str | None = None

    def to_dict(self):
        return asdict(self)


@dataclass
class Page:
    videos: list[Video]
    cursor: str | None = None
    has_next: bool = False
    related: list[str] = field(default_factory=list)
