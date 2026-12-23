"""The window over freefall-ptt: what it makes of a line, and where it hands focus."""

import importlib.util
import json
from importlib.machinery import SourceFileLoader
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "scripts/linux-live/freefall-app"


def _app():
    loader = SourceFileLoader("freefall_app", str(PATH))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def test_lines_become_what_the_window_shows():
    app = _app()
    for line, shown in [
        ("● sẵn sàng\n", ("ready", "")),
        ("🎤 đang nghe…\n", ("listening", "")),
        ("⏳ đang xử lý…\n", ("thinking", "")),
        ("🗣  bạn: mở YouTube\n", ("you", "mở YouTube")),
        ("⌨  bạn: cuộn xuống\n", ("you", "cuộn xuống")),
        ("🤖 freefall: ⚡ cuộn xuống\n", ("machine", "⚡ cuộn xuống")),
        ("✓ bấm phím pagedown\n", ("done", "✓ bấm phím pagedown")),
        ("✗ bấm phím k (bị chặn)\n", ("error", "✗ bấm phím k (bị chặn)")),
        ("dừng: bạn bấm dừng\n", ("stopped", "bạn bấm dừng")),
        (
            "  Chi phí ước tính: phiên này $0.01 · hôm nay $0.02\n",
            ("cost", "Chi phí ước tính: phiên này $0.01 · hôm nay $0.02"),
        ),
        ("   [live] bỏ qua commands.json: lỗi\n", ("info", "bỏ qua commands.json: lỗi")),
        ("Freefall chỉ gửi lên model những gì bạn nói\n", None),
        ("\n", None),
    ]:
        assert app.read_line(line) == shown, line


def test_focus_goes_back_to_the_window_used_before():
    app = _app()
    windows = [
        {"id": 1, "pid": 10},
        {"id": 2, "pid": 20},
        {"id": 3, "pid": 30, "minimized": True},
        {"id": 4, "pid": 99},
    ]
    assert app.beneath(windows, own_pid=99) == 2
    assert app.beneath([{"id": 4, "pid": 99}], own_pid=99) is None


def test_dry_run_is_passed_to_the_session():
    app = _app()
    assert "dry-run" in app.command([], True) and "dry-run" not in app.command([], False)
    assert app.command(["--seconds", "9"], False)[-3:] == [str(PATH.parent / "freefall-ptt"), "--seconds", "9"]


def test_every_tile_is_a_built_in_command():
    from freefall.live.ptt import COMMANDS, NO, YES

    said = [c.say for c in COMMANDS] + ["tìm trên trang"]
    for _, tiles in _app().GROUPS:
        for label, _, phrase in tiles:
            if not phrase.endswith(" "):  # the rest is typed by the user
                assert phrase in YES | NO or any(phrase in say for say in said), label


def test_todays_spend_comes_from_the_brains_file(tmp_path):
    app = _app()
    path = tmp_path / "spend.json"
    assert app.today_spend(path, "2026-01-02") == 0.0
    path.write_text('{"2026-01-01": 1.5, "2026-01-02": 0.25}')
    assert app.today_spend(path, "2026-01-02") == 0.25
    path.write_text("not json")
    assert app.today_spend(path, "2026-01-02") == 0.0


def test_a_warning_is_shown_apart_from_the_reply():
    app = _app()
    assert app.parts("⚡ cuộn xuống ⚠ màn hình không đổi") == [
        ("machine", "⚡ cuộn xuống"),
        ("warn", "⚠ màn hình không đổi"),
    ]
    assert app.parts("⚠ màn hình không đổi") == [("warn", "⚠ màn hình không đổi")]
    assert app.parts("Dạ.") == [("machine", "Dạ.")]


def test_votes_are_kept_for_their_owner_only(tmp_path):
    app = _app()
    path = tmp_path / "state/feedback.jsonl"
    app.record(path, {"vote": "down", "said": "mở chess"})
    app.record(path, {"vote": "up", "said": "cuộn"})
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["vote"] for r in rows] == ["down", "up"] and rows[0]["said"] == "mở chess"
    assert path.stat().st_mode & 0o777 == 0o600
