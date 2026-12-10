import json
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path


class LimitExceeded(Exception):
    pass


class Budget:
    """Лимит сетевых запросов к площадкам: скользящая минута и сутки (UTC), сутки переживают перезапуск."""

    def __init__(self, per_minute=20, per_day=300, state_path=None, clock=time.time):
        self.per_minute = per_minute
        self.per_day = per_day
        self.state_path = Path(state_path) if state_path else None
        self.clock = clock
        self.recent = deque()
        self.day, self.day_count = self._load()

    def _today(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%d")

    def _load(self):
        if self.state_path and self.state_path.exists():
            try:
                d = json.loads(self.state_path.read_text())
                return d["day"], int(d["count"])
            except (ValueError, KeyError, OSError):
                pass
        return self._today(), 0

    def _save(self):
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": self.day, "count": self.day_count}))
        tmp.replace(self.state_path)

    def _roll(self):
        now = self.clock()
        while self.recent and now - self.recent[0] >= 60:
            self.recent.popleft()
        today = self._today()
        if today != self.day:
            self.day, self.day_count = today, 0
        return now

    def check(self, need=1):
        now = self._roll()
        if len(self.recent) + min(need, self.per_minute) > self.per_minute:
            wait = int(60 - (now - self.recent[0])) + 1 if self.recent else 60
            raise LimitExceeded(
                f"лимит {self.per_minute} запросов к площадкам в минуту исчерпан, повторите через {wait} с")
        if self.day_count + min(need, self.per_day) > self.per_day:
            raise LimitExceeded(
                f"дневной лимит {self.per_day} запросов к площадкам исчерпан, он обнулится в 00:00 UTC")

    def add(self, n):
        if n <= 0:
            return
        now = self._roll()
        self.recent.extend([now] * n)
        self.day_count += n
        self._save()

    def status(self):
        self._roll()
        return {"minute_used": len(self.recent), "minute_limit": self.per_minute,
                "day_used": self.day_count, "day_limit": self.per_day}
