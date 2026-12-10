import pytest

from blog_mcp.limits import Budget, LimitExceeded


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_minute_window():
    clock = Clock()
    b = Budget(per_minute=5, per_day=100, clock=clock)
    b.check(3)
    b.add(3)
    b.check(2)
    with pytest.raises(LimitExceeded, match="в минуту"):
        b.check(3)
    clock.t += 61
    b.check(5)


def test_day_limit_persists_and_resets(tmp_path):
    clock = Clock()
    state = tmp_path / "budget.json"
    b = Budget(per_minute=100, per_day=4, state_path=state, clock=clock)
    b.add(4)
    again = Budget(per_minute=100, per_day=4, state_path=state, clock=clock)
    with pytest.raises(LimitExceeded, match="дневной"):
        again.check()
    clock.t += 86400
    again.check()
    assert again.status()["day_used"] == 0


def test_big_call_fits_into_empty_window():
    b = Budget(per_minute=5, per_day=100, clock=Clock())
    b.check(50)
