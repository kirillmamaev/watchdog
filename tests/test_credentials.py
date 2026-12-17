import io
import shutil
import stat
from pathlib import Path

from mamaev_watchdog import credentials
from mamaev_watchdog.credentials import credentials_set, main
from mamaev_watchdog.settings_file import read_value

EXAMPLE = Path(__file__).parent.parent / "deploy" / "watchdog.env.example"
TOKEN = "123456789:" + "A" * 35
USER_ID = "987654321"


def make_file(tmp_path):
    path = tmp_path / "watchdog.env"
    shutil.copy(EXAMPLE, path)
    return path


def run(monkeypatch, path, stdin_text, *extra):
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin_text))
    return main(["--path", str(path), *extra])


def test_check_fails_on_the_example_file(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    assert credentials_set(path) is False
    assert run(monkeypatch, path, "", "--check") == 1
    assert capsys.readouterr().out == ""


def test_check_fails_when_the_file_is_missing(tmp_path, monkeypatch):
    path = tmp_path / "missing.env"
    assert credentials_set(path) is False
    assert run(monkeypatch, path, "", "--check") == 1


def test_writes_token_and_id_and_keeps_other_lines(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text().splitlines()
    assert run(monkeypatch, path, f"{USER_ID}\n{TOKEN}\n") == 0
    assert read_value(path, "WATCHDOG_BOT_TOKEN") == TOKEN
    assert read_value(path, "WATCHDOG_ALLOWED_USER_ID") == USER_ID
    changed = [line for line in path.read_text().splitlines() if line not in before]
    assert len(changed) == 2
    out = capsys.readouterr()
    assert out.out.strip() == "Saved the bot token and user ID."
    assert TOKEN not in out.out + out.err
    assert credentials_set(path) is True
    assert run(monkeypatch, path, "", "--check") == 0
    assert capsys.readouterr().out == ""


def test_accepts_crlf_line_endings(tmp_path, monkeypatch):
    path = make_file(tmp_path)
    assert run(monkeypatch, path, f"{USER_ID}\r\n{TOKEN}\r\n") == 0
    assert read_value(path, "WATCHDOG_BOT_TOKEN") == TOKEN


def test_rejects_a_bad_token_without_echoing_it(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text()
    assert run(monkeypatch, path, f"{USER_ID}\n12345:short\n") == 2
    out = capsys.readouterr()
    assert "12345:short" not in out.out + out.err
    assert "token" in out.err
    assert path.read_text() == before


def test_rejects_a_token_with_internal_whitespace(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text()
    bad = TOKEN[:20] + " " + TOKEN[20:]
    assert run(monkeypatch, path, f"{USER_ID}\n{bad}\n") == 2
    out = capsys.readouterr()
    assert bad not in out.out + out.err
    assert path.read_text() == before


def test_rejects_the_placeholder_token(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text()
    placeholder = "123456789:" + credentials.TOKEN_PLACEHOLDER
    assert run(monkeypatch, path, f"{USER_ID}\n{placeholder}\n") == 2
    assert path.read_text() == before


def test_rejects_a_non_numeric_user_id(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text()
    assert run(monkeypatch, path, f"abc\n{TOKEN}\n") == 2
    out = capsys.readouterr()
    assert "user ID" in out.err
    assert TOKEN not in out.out + out.err
    assert path.read_text() == before


def test_rejects_a_zero_or_negative_user_id(tmp_path, monkeypatch):
    path = make_file(tmp_path)
    before = path.read_text()
    assert run(monkeypatch, path, f"0\n{TOKEN}\n") == 2
    assert run(monkeypatch, path, f"-5\n{TOKEN}\n") == 2
    assert path.read_text() == before


def test_short_stdin_exits_2_naming_what_is_missing(tmp_path, monkeypatch, capsys):
    path = make_file(tmp_path)
    before = path.read_text()
    assert run(monkeypatch, path, f"{USER_ID}\n") == 2
    assert "token" in capsys.readouterr().err
    assert run(monkeypatch, path, "") == 2
    assert "user ID" in capsys.readouterr().err
    assert path.read_text() == before


def test_file_stays_private(tmp_path, monkeypatch):
    path = make_file(tmp_path)
    path.chmod(0o644)
    assert run(monkeypatch, path, f"{USER_ID}\n{TOKEN}\n") == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
