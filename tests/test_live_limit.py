"""The money limit of live mode."""

from freefall.live.limit import Spend


def test_a_session_stops_at_its_limit(tmp_path):
    spend = Spend(1.0, 0, tmp_path / "s.json")
    assert spend.add(0.4) is None
    assert "mỗi phiên" in spend.add(1.01)


def test_the_day_adds_up_across_sessions(tmp_path):
    path = tmp_path / "deep" / "s.json"
    first = Spend(0, 1.0, path)
    assert first.add(0.6) is None and first.add(0.6) is None  # counted once
    second = Spend(0, 1.0, path)
    assert second.over_day() is None
    assert "trong ngày" in second.add(0.5)
    assert "trong ngày" in Spend(0, 1.0, path).over_day()


def test_no_limit_writes_nothing(tmp_path):
    spend = Spend(0, 0, tmp_path / "s.json")
    assert spend.add(100) is None and not (tmp_path / "s.json").exists()
