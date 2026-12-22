"""A money limit for live mode, on the estimate the session already prints.

Per session and per day (the day's total is kept in a small file). It is an
estimate from token counts and list prices, not the provider's bill.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def _money(name: str) -> float:
    try:
        return max(float(os.environ.get(name) or 0), 0.0)
    except ValueError:
        return 0.0


class Spend:
    """`add` what the session has cost so far; it answers why to stop, if so."""

    def __init__(self, session_cap: float, day_cap: float, path: Path):
        self.session_cap, self.day_cap, self.path = session_cap, day_cap, path
        self.session = 0.0

    @classmethod
    def from_env(cls) -> Spend:
        """FREEFALL_LIVE_MAX_USD and FREEFALL_LIVE_MAX_USD_DAY; 0 is no limit."""
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        return cls(
            _money("FREEFALL_LIVE_MAX_USD"), _money("FREEFALL_LIVE_MAX_USD_DAY"), state / "freefall-live/spend.json"
        )

    def today(self) -> float:
        try:
            return float(json.loads(self.path.read_text()).get(time.strftime("%Y-%m-%d"), 0))
        except (OSError, ValueError, AttributeError, TypeError):
            return 0.0

    def _save(self, extra: float) -> None:
        try:
            days = json.loads(self.path.read_text())
        except (OSError, ValueError):
            days = {}
        day = time.strftime("%Y-%m-%d")
        days[day] = round(float(days.get(day, 0)) + extra, 6)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(days))

    def over_day(self) -> str | None:
        if self.day_cap and self.today() >= self.day_cap:
            return f"đã đạt giới hạn ${self.day_cap:g} trong ngày (đã dùng ~${self.today():.2f})"
        return None

    def add(self, session_total: float) -> str | None:
        extra, self.session = max(session_total - self.session, 0.0), max(session_total, self.session)
        if extra and self.day_cap:
            self._save(extra)
        if self.session_cap and self.session >= self.session_cap:
            return f"đã đạt giới hạn ${self.session_cap:g} mỗi phiên (~${self.session:.2f})"
        return self.over_day()
