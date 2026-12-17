import ast
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
LIB = ROOT / "scripts" / "lib" / "common.sh"
EXAMPLE = ROOT / "watchdog.local.env.example"
KEYS = [
    "WATCHDOG_HOST",
    "WATCHDOG_SCREEN",
    "WATCHDOG_DISPLAY_CONNECTOR",
    "WATCHDOG_DISPLAY_MODE",
    "WATCHDOG_DISPLAY_ROTATE",
    "WATCHDOG_CONSOLE_FONTFACE",
    "WATCHDOG_CONSOLE_FONTSIZE",
]
DEFAULTS = {
    "WATCHDOG_HOST": "watchdog.lan",
    "WATCHDOG_SCREEN": "yes",
    "WATCHDOG_DISPLAY_CONNECTOR": "HDMI-A-1",
    "WATCHDOG_DISPLAY_MODE": "1280x720@60",
    "WATCHDOG_DISPLAY_ROTATE": "180",
    "WATCHDOG_CONSOLE_FONTFACE": "TerminusBold",
    "WATCHDOG_CONSOLE_FONTSIZE": "16x32",
}


def bash(script, env=None, cwd=None):
    # Run under the system bash (3.2 on macOS) with strict options, like the real scripts.
    full = f"set -euo pipefail\nsource {LIB}\n{script}"
    return subprocess.run(
        ["/bin/bash", "-c", full],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", **(env or {})},
        cwd=cwd,
    )


def dump(keys=KEYS):
    return "; ".join(f'echo "{k}=${{{k}:-}}"' for k in keys)


def parse(stdout):
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


def test_sourcing_has_no_side_effects(tmp_path):
    result = bash("true", cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout == "" and result.stderr == ""


def test_read_local_env_never_runs_code(tmp_path):
    env_file = tmp_path / "x.local.env"
    env_file.write_text("WATCHDOG_HOST=$(touch PWNED)\nWATCHDOG_SCREEN=`touch PWNED2`\n")
    result = bash(f"read_local_env {env_file}; {dump()}", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    values = parse(result.stdout)
    assert values["WATCHDOG_HOST"] == "$(touch PWNED)"
    assert values["WATCHDOG_SCREEN"] == "`touch PWNED2`"
    assert not (tmp_path / "PWNED").exists()
    assert not (tmp_path / "PWNED2").exists()


def test_read_local_env_handles_quotes_crlf_and_comments(tmp_path):
    env_file = tmp_path / "x.local.env"
    env_file.write_bytes(
        b"# a comment\r\n"
        b'WATCHDOG_HOST="pi.example"\r\n'
        b"  WATCHDOG_SCREEN = 'no' \r\n"
        b"UNKNOWN_KEY=nope\r\n"
        b"WATCHDOG_DISPLAY_ROTATE=90   \r\n"
        b"\r\n"
        b"not a setting line\r\n"
    )
    result = bash(f'read_local_env {env_file}; {dump()}; echo "U=${{UNKNOWN_KEY:-}}"')
    assert result.returncode == 0, result.stderr
    values = parse(result.stdout)
    assert values["WATCHDOG_HOST"] == "pi.example"
    assert values["WATCHDOG_SCREEN"] == "no"
    assert values["WATCHDOG_DISPLAY_ROTATE"] == "90"
    assert values["WATCHDOG_DISPLAY_MODE"] == ""
    assert values["U"] == ""
    assert result.stdout.count("\n") == len(KEYS) + 1


def test_read_local_env_missing_file_is_fine(tmp_path):
    result = bash(f"read_local_env {tmp_path}/nope.env; {dump()}")
    assert result.returncode == 0
    assert parse(result.stdout)["WATCHDOG_HOST"] == ""


def test_environment_wins_over_the_file(tmp_path):
    env_file = tmp_path / "x.local.env"
    env_file.write_text("WATCHDOG_HOST=from-file\nWATCHDOG_SCREEN=no\n")
    result = bash(f"read_local_env {env_file}; {dump()}", env={"WATCHDOG_HOST": "from-env"})
    values = parse(result.stdout)
    assert values["WATCHDOG_HOST"] == "from-env"
    assert values["WATCHDOG_SCREEN"] == "no"


def test_defaults_fill_missing_keys(tmp_path):
    result = bash(f"read_local_env {tmp_path}/nope.env; apply_local_defaults; {dump()}")
    assert result.returncode == 0, result.stderr
    assert parse(result.stdout) == DEFAULTS


def test_defaults_keep_values_already_set(tmp_path):
    result = bash(f"apply_local_defaults; {dump()}", env={"WATCHDOG_HOST": "pi.example"})
    values = parse(result.stdout)
    assert values["WATCHDOG_HOST"] == "pi.example"
    assert values["WATCHDOG_SCREEN"] == "yes"


def fit(mode, rotate, font):
    result = bash(f"eyes_fit {mode} {rotate} {font}")
    return result.returncode, result.stdout.strip()


def test_eyes_fit_owner_screen():
    assert fit("1280x720@60", 180, "16x32") == (0, "80x22")


def test_eyes_fit_without_refresh_rate():
    assert fit("1280x720", 0, "16x32") == (0, "80x22")


def test_eyes_fit_too_small():
    assert fit("640x480", 0, "16x32") == (1, "40x15")


def test_eyes_fit_swaps_for_portrait():
    assert fit("720x1280", 90, "8x16") == (0, "160x45")
    assert fit("720x1280", 0, "8x16") == (0, "90x80")
    assert fit("1280x720", 90, "16x32") == (1, "45x40")
    assert fit("720x1280", 270, "8x16") == (0, "160x45")


def test_eyes_fit_rejects_malformed_input():
    for args in (
        ("abc", 0, "16x32"),
        ("1280x720", 0, "0x32"),
        ("1280x720", 0, "16x0"),
        ("1280x720@abc", 0, "16x32"),
        ("1280x720@", 0, "16x32"),
        ("1280x720@60x", 0, "16x32"),
    ):
        result = bash(f"eyes_fit {args[0]} {args[1]} {args[2]}")
        assert result.returncode == 2
        assert result.stderr.strip() != ""
        assert result.stdout == ""


def test_write_then_read_round_trips(tmp_path):
    target = tmp_path / "watchdog.local.env"
    script = (
        "WATCHDOG_HOST=pi.example WATCHDOG_SCREEN=no WATCHDOG_DISPLAY_CONNECTOR=HDMI-A-2\n"
        "WATCHDOG_DISPLAY_MODE=800x600 WATCHDOG_DISPLAY_ROTATE=90\n"
        "WATCHDOG_CONSOLE_FONTFACE=Fixed WATCHDOG_CONSOLE_FONTSIZE=8x16\n"
        f"write_local_env {target}\n"
        "unset WATCHDOG_HOST WATCHDOG_SCREEN WATCHDOG_DISPLAY_CONNECTOR WATCHDOG_DISPLAY_MODE\n"
        "unset WATCHDOG_DISPLAY_ROTATE WATCHDOG_CONSOLE_FONTFACE WATCHDOG_CONSOLE_FONTSIZE\n"
        f"read_local_env {target}\n{dump()}"
    )
    result = bash(script)
    assert result.returncode == 0, result.stderr
    assert parse(result.stdout) == {
        "WATCHDOG_HOST": "pi.example",
        "WATCHDOG_SCREEN": "no",
        "WATCHDOG_DISPLAY_CONNECTOR": "HDMI-A-2",
        "WATCHDOG_DISPLAY_MODE": "800x600",
        "WATCHDOG_DISPLAY_ROTATE": "90",
        "WATCHDOG_CONSOLE_FONTFACE": "Fixed",
        "WATCHDOG_CONSOLE_FONTSIZE": "8x16",
    }
    assert [p.name for p in tmp_path.iterdir()] == ["watchdog.local.env"]
    lines = target.read_text().splitlines()
    assert lines[0].startswith("#")
    assert [ln.split("=")[0] for ln in lines if ln and not ln.startswith("#")] == KEYS


def test_write_local_env_prints_nothing(tmp_path):
    result = bash(f"apply_local_defaults; write_local_env {tmp_path}/a.local.env")
    assert result.stdout == "" and result.stderr == ""


def test_example_file_matches_the_defaults():
    text = EXAMPLE.read_text()
    assert "no secrets" in text and "git-ignored" in text
    pairs = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            pairs[key] = value
    assert pairs == DEFAULTS


SETUP_PI = ROOT / "scripts" / "setup-pi.sh"
DEPLOY = ROOT / "scripts" / "deploy.sh"
SETUP_DEFAULTS = {
    "SCREEN": "yes",
    "DISPLAY_CONNECTOR": "HDMI-A-1",
    "DISPLAY_MODE": "1280x720@60",
    "DISPLAY_ROTATE": "180",
    "CONSOLE_FONTFACE": "TerminusBold",
    "CONSOLE_FONTSIZE": "16x32",
}


def test_setup_pi_defaults_match_todays_values():
    text = SETUP_PI.read_text()
    found = {}
    for key in SETUP_DEFAULTS:
        match = re.search(rf'^{key}="\${{{key}:-([^}}]*)}}"$', text, re.MULTILINE)
        assert match, f"{key} has no ${{{key}:-default}} line"
        found[key] = match.group(1)
    assert found == SETUP_DEFAULTS


def test_scripts_parse():
    scripts = [SETUP_PI, DEPLOY, LIB, ROOT / "scripts" / "setup.sh"]
    for path in scripts:
        if path.exists():
            result = subprocess.run(["/bin/bash", "-n", str(path)], capture_output=True, text=True)
            assert result.returncode == 0, f"{path.name}: {result.stderr}"


def test_deploy_never_copies_local_env():
    text = DEPLOY.read_text()
    assert "--exclude '*.env'" in text


def test_deploy_uses_the_library_and_the_local_file():
    text = DEPLOY.read_text()
    assert "lib/common.sh" in text
    assert "read_local_env" in text and "apply_local_defaults" in text
    assert "watchdog.local.env" in text
    assert "${WATCHDOG_HOST}" in text


def test_deploy_rejects_a_bad_screen_value_before_connecting(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in ("deploy.sh", "lib/common.sh"):
        target = tmp_path / "scripts" / name
        target.parent.mkdir(exist_ok=True)
        target.write_text((ROOT / "scripts" / name).read_text())
    # Fake rsync and ssh that fail loudly if reached.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("rsync", "ssh"):
        fake = bin_dir / tool
        fake.write_text("#!/bin/sh\necho reached >&2\nexit 99\n")
        fake.chmod(0o755)
    result = subprocess.run(
        ["/bin/bash", str(tmp_path / "scripts" / "deploy.sh")],
        capture_output=True,
        text=True,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "WATCHDOG_SCREEN": "maybe; rm -rf x"},
    )
    assert result.returncode == 1
    assert "WATCHDOG_SCREEN" in result.stderr
    assert "reached" not in result.stderr


def _run_deploy_with_fakes(tmp_path, rsync_code, ssh_code):
    (tmp_path / "scripts" / "lib").mkdir(parents=True)
    for name in ("deploy.sh", "lib/common.sh"):
        (tmp_path / "scripts" / name).write_text((ROOT / "scripts" / name).read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool, code in (("rsync", rsync_code), ("ssh", ssh_code)):
        fake = bin_dir / tool
        fake.write_text(f"#!/bin/sh\ncat >/dev/null\nexit {code}\n")
        fake.chmod(0o755)
    return subprocess.run(
        ["/bin/bash", str(tmp_path / "scripts" / "deploy.sh")],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )


def test_deploy_copy_failure_never_looks_like_a_first_install(tmp_path):
    result = _run_deploy_with_fakes(tmp_path, rsync_code=3, ssh_code=0)
    assert result.returncode == 1
    assert "exit 3" in result.stderr


def test_deploy_passes_the_first_install_code_through(tmp_path):
    assert _run_deploy_with_fakes(tmp_path, rsync_code=0, ssh_code=3).returncode == 3


def test_deploy_remote_failures_never_exit_3():
    text = DEPLOY.read_text()
    assert "trap 'echo \"Failed on the Pi (exit \\$?)\" >&2; exit 1' ERR" in text


def _profile_block():
    # The remote ~/.profile steps, un-escaped for a local shell (the heredoc is unquoted).
    lines = DEPLOY.read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("PROFILE=~/.profile"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith('mv "\\${PROFILE}.tmp"'))
    return "\n".join(lines[start : end + 1]).replace("\\$", "$")


def _run_profile_block(tmp_path, screen, profile_text):
    app = tmp_path / "app"
    (app / "deploy").mkdir(parents=True, exist_ok=True)
    (app / "deploy" / "eyes-profile.sh").write_text(
        "# >>> mamaev-watchdog eyes >>>\nrun eyes\n# <<< mamaev-watchdog eyes <<<\n"
    )
    (tmp_path / ".profile").write_text(profile_text)
    script = f"set -euo pipefail\nHOME={tmp_path}\nAPP={app}\nSCREEN={screen}\n"
    script += _profile_block() + '\necho "FOUND=$EYES_BLOCK_FOUND"\n'
    result = subprocess.run(
        ["/bin/bash", "-c", script], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}
    )
    assert result.returncode == 0, result.stderr
    return (tmp_path / ".profile").read_text(), result.stdout


BLOCK = "# >>> mamaev-watchdog eyes >>>\nrun eyes\n# <<< mamaev-watchdog eyes <<<\n"


def test_deploy_screen_off_removes_the_eyes_block_without_appending(tmp_path):
    text, out = _run_profile_block(tmp_path, "no", f"before\n{BLOCK}after\n")
    assert text == "before\nafter\n"
    assert "FOUND=yes" in out


def test_deploy_screen_off_without_a_block_adds_nothing(tmp_path):
    text, out = _run_profile_block(tmp_path, "no", "before\nafter\n")
    assert text == "before\nafter\n"
    assert "FOUND=no" in out


def test_deploy_screen_on_replaces_the_block_and_keeps_the_rest(tmp_path):
    old = "# >>> mamaev-watchdog eyes >>>\nold\n# <<< mamaev-watchdog eyes <<<\n"
    text, _ = _run_profile_block(tmp_path, "yes", f"before\n{old}after\n")
    assert text == f"before\nafter\n{BLOCK}"
    text, _ = _run_profile_block(tmp_path, "yes", "before\n")
    assert text == f"before\n{BLOCK}"


def _first_install_block():
    # The remote "no settings file yet" step, un-escaped for a local shell.
    lines = DEPLOY.read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith('if [ ! -f "\\${CONF}" ]'))
    end = next(i for i in range(start, len(lines)) if lines[i] == "fi")
    return "\n".join(lines[start : end + 1]).replace("\\$", "$")


def _run_first_install(tmp_path, from_setup):
    app = tmp_path / "app"
    (app / "deploy").mkdir(parents=True)
    (app / "deploy" / "watchdog.env.example").write_text("WATCHDOG_BOT_TOKEN=x\n")
    script = f"set -euo pipefail\nHOME={tmp_path}\nAPP={app}\nFROM_SETUP={from_setup}\n"
    script += f"CONF_DIR={tmp_path}/conf\nCONF=$CONF_DIR/watchdog.env\n"
    script += _first_install_block() + "\necho after\n"
    return subprocess.run(
        ["/bin/bash", "-c", script], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}
    )


def test_deploy_first_install_exits_3_and_tells_you_to_fill_in_the_file(tmp_path):
    result = _run_first_install(tmp_path, "no")
    assert result.returncode == 3
    assert "Fill in" in result.stdout and "run deploy again" in result.stdout
    assert "after" not in result.stdout
    assert (tmp_path / "conf" / "watchdog.env").read_text() == "WATCHDOG_BOT_TOKEN=x\n"


def test_deploy_first_install_from_setup_says_setup_asks_next(tmp_path):
    result = _run_first_install(tmp_path, "yes")
    assert result.returncode == 3
    assert "Fill in" not in result.stdout and "run deploy again" not in result.stdout
    assert "Setup asks for the bot token and user ID next." in result.stdout


def test_deploy_documents_exit_3_and_reads_from_setup():
    text = DEPLOY.read_text()
    assert "3 first install" in text
    assert 'FROM_SETUP="${FROM_SETUP}"' in text
    assert "WATCHDOG_FROM_SETUP" in text


def test_deploy_screen_off_message_tells_the_truth():
    text = DEPLOY.read_text()
    assert "Eyes: off after the next reboot (no screen)" in text
    assert 'echo "Eyes: off (no screen)"' in text
    assert "pkill" in text and text.count("pkill") == 1
    assert "192.168.1.50" in text


def test_setup_pi_validates_before_changing_anything():
    text = SETUP_PI.read_text()
    assert text.index("bad value") < text.index("# 1. Packages")
    assert "A-Za-z0-9@x._-" in text
    assert "do_boot_behaviour B1" in text
    assert text.count('skip "no screen"') == 2
    assert "~/setup-pi.sh" in text and "/tmp" not in text


# --- scripts/setup.sh, run against fakes only: fake ssh/scp on PATH and a fake deploy.sh ---

SETUP = ROOT / "scripts" / "setup.sh"
SAVED = (
    "# Watchdog setup choices for deploy.sh and setup.sh. No secrets here.\n"
    "# This file is git-ignored.\n"
    "WATCHDOG_HOST=pi.example\n"
    "WATCHDOG_SCREEN=yes\n"
    "WATCHDOG_DISPLAY_CONNECTOR=HDMI-A-2\n"
    "WATCHDOG_DISPLAY_MODE=1920x1080@60\n"
    "WATCHDOG_DISPLAY_ROTATE=0\n"
    "WATCHDOG_CONSOLE_FONTFACE=Terminus\n"
    "WATCHDOG_CONSOLE_FONTSIZE=12x24\n"
)
FAKE_SSH = """#!{python}
import os, sys
log = os.environ["FAKE_LOG"]
args = sys.argv[1:]
with open(os.path.join(log, "argv"), "a") as f:
    f.write(repr([os.path.basename(sys.argv[0])] + args) + "\\n")
command = args[-1]
def next_code(name, default):
    path = os.path.join(log, name)
    if not os.path.exists(path):
        return default
    codes = open(path).read().split()
    if not codes:
        return default
    open(path, "w").write(" ".join(codes[1:]))
    return int(codes[0])
if os.path.basename(sys.argv[0]) == "scp":
    sys.exit(next_code("scp_codes", 0))
if command == "true":
    sys.exit(next_code("conn_codes", 0))
if "credentials --check" in command:
    sys.exit(next_code("check_codes", 0))
if "setup-pi.sh" in command:
    sys.exit(next_code("setup_pi_codes", 0))
if "mamaev_watchdog.credentials" in command:
    with open(os.path.join(log, "stdin"), "a") as f:
        f.write(sys.stdin.read())
    code = next_code("save_codes", 0)
    print("error: rejected" if code else "Saved the bot token and user ID.", file=sys.stderr)
    sys.exit(code)
sys.exit(0)
"""
FAKE_DEPLOY = """#!/bin/sh
echo deploy >> "$FAKE_LOG/deploy"
echo "${WATCHDOG_FROM_SETUP:-unset}" >> "$FAKE_LOG/from_setup"
codes=$(cat "$FAKE_LOG/deploy_codes" 2>/dev/null || true)
set -- $codes
code=${1:-0}
[ $# -gt 0 ] && shift
echo "$@" > "$FAKE_LOG/deploy_codes"
exit "$code"
"""


def setup_repo(tmp_path, saved=SAVED, **codes):
    repo = tmp_path / "repo"
    (repo / "scripts" / "lib").mkdir(parents=True)
    for name in ("setup.sh", "setup-pi.sh", "lib/common.sh"):
        (repo / "scripts" / name).write_text((ROOT / "scripts" / name).read_text())
    (repo / "scripts" / "deploy.sh").write_text(FAKE_DEPLOY)
    (repo / "scripts" / "deploy.sh").chmod(0o755)
    if saved is not None:
        (repo / "watchdog.local.env").write_text(saved)
    log = tmp_path / "log"
    log.mkdir()
    for name, value in codes.items():
        (log / name).write_text(value)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("ssh", "scp"):
        (bin_dir / tool).write_text(FAKE_SSH.format(python=sys.executable))
        (bin_dir / tool).chmod(0o755)
    return repo, log, bin_dir


def run_setup(tmp_path, answers, saved=SAVED, **codes):
    repo, log, bin_dir = setup_repo(tmp_path, saved, **codes)
    result = subprocess.run(
        ["/bin/bash", str(repo / "scripts" / "setup.sh")],
        input="".join(line + "\n" for line in answers),
        capture_output=True,
        text=True,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_LOG": str(log)},
        timeout=30,
    )
    calls = (
        [ast.literal_eval(line) for line in (log / "argv").read_text().splitlines()]
        if (log / "argv").exists()
        else []
    )
    return result, repo, log, calls


def ssh_commands(calls):
    return [call[-1] for call in calls if call[0] == "ssh"]


# Host, screen, connector, mode, rotation, font face, font size.
ENTER_TO_SETTINGS = [""] * 7


def test_setup_shows_saved_answers_as_defaults(tmp_path):
    result, repo, log, calls = run_setup(tmp_path, ENTER_TO_SETTINGS + ["y"])
    assert result.returncode == 0, result.stderr
    out = result.stdout
    for shown in (
        "[pi.example]",
        "[Y/n]",
        "[HDMI-A-2]",
        "[1920x1080@60]",
        "[0]",
        "[Terminus]",
        "[12x24]",
    ):
        assert shown in out
    assert (repo / "watchdog.local.env").read_text() == SAVED
    assert calls[0] == [
        "ssh",
        "-n",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "pi.example",
        "true",
    ]
    scp = [c for c in calls if c[0] == "scp"]
    assert scp and scp[0][-1] == "pi.example:setup-pi.sh"
    setup_pi = next(c for c in calls if c[0] == "ssh" and "setup-pi.sh" in c[-1])
    assert setup_pi[1:3] == ["-t", "pi.example"]
    assert setup_pi[-1].startswith(
        "sudo env SCREEN=yes DISPLAY_CONNECTOR=HDMI-A-2 DISPLAY_MODE=1920x1080@60 "
        "DISPLAY_ROTATE=0 CONSOLE_FONTFACE=Terminus CONSOLE_FONTSIZE=12x24 bash ~/setup-pi.sh"
    )
    assert "rm -f ~/setup-pi.sh" in setup_pi[-1]
    assert (log / "deploy").read_text() == "deploy\n"
    assert (log / "from_setup").read_text() == "1\n"
    assert not (log / "stdin").exists()
    camera = [c for c in calls if c[0] == "ssh" and "camera_setup" in c[-1]]
    assert camera and camera[0][1:3] == ["-t", "pi.example"]
    assert "Send /status to your bot in Telegram" in out


def test_setup_without_a_saved_file_uses_the_defaults(tmp_path):
    result, repo, _, calls = run_setup(tmp_path, ENTER_TO_SETTINGS + ["n"], saved=None)
    assert result.returncode == 0, result.stderr
    assert "[watchdog.lan]" in result.stdout and "[1280x720@60]" in result.stdout
    text = (repo / "watchdog.local.env").read_text()
    for key, value in DEFAULTS.items():
        assert f"{key}={value}\n" in text
    setup_pi = next(c for c in ssh_commands(calls) if "setup-pi.sh" in c)
    assert "DISPLAY_ROTATE=180" in setup_pi and "CONSOLE_FONTSIZE=16x32" in setup_pi
    assert not any("camera_setup" in c for c in ssh_commands(calls))


TOKEN = "123456789:AA$HOME`id`\"q'x\\n;rm -rf x"


def test_token_never_in_any_command_line_or_output(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", TOKEN, "n"]
    result, repo, log, calls = run_setup(tmp_path, answers, check_codes="1")
    assert result.returncode == 0, result.stderr
    assert (log / "stdin").read_text() == f"42\n{TOKEN}\n"
    for call in calls:
        assert all("AA$HOME" not in arg for arg in call)
    assert "AA$HOME" not in result.stdout and "AA$HOME" not in result.stderr
    assert "AA$HOME" not in (repo / "watchdog.local.env").read_text()
    assert (log / "deploy").read_text() == "deploy\ndeploy\n"


def test_blank_token_is_asked_again(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", "", "", TOKEN, "n"]
    result, _, log, _ = run_setup(tmp_path, answers, check_codes="1")
    assert result.returncode == 0, result.stderr
    assert (log / "stdin").read_text() == f"42\n{TOKEN}\n"
    assert result.stdout.count("can't be blank") == 2


def test_bad_user_id_is_asked_again(tmp_path):
    answers = ENTER_TO_SETTINGS + ["abc", "-5", "42", TOKEN, "n"]
    result, _, log, _ = run_setup(tmp_path, answers, check_codes="1")
    assert result.returncode == 0, result.stderr
    assert (log / "stdin").read_text() == f"42\n{TOKEN}\n"


def test_rejected_credentials_are_asked_again(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", "bad", "42", TOKEN, "n"]
    result, _, log, _ = run_setup(tmp_path, answers, check_codes="1", save_codes="2 0")
    assert result.returncode == 0, result.stderr
    assert (log / "stdin").read_text() == f"42\nbad\n42\n{TOKEN}\n"
    assert "error: rejected" in result.stderr


def test_three_rejections_stop_setup(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", "bad"] * 3 + ["n"]
    result, _, log, _ = run_setup(tmp_path, answers, check_codes="1", save_codes="2 2 2")
    assert result.returncode == 1
    assert (log / "stdin").read_text().count("bad") == 3
    assert (log / "deploy").read_text() == "deploy\n"


def test_bad_host_is_asked_again_and_never_reaches_ssh(tmp_path):
    answers = ["-oProxyCommand=touch PWNED", "pi;rm", "pi.example"] + [""] * 6 + ["n"]
    result, _, _, calls = run_setup(tmp_path, answers)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("not a valid") == 2
    assert all("ProxyCommand" not in arg for call in calls for arg in call)
    assert calls[0][-2] == "pi.example"


def test_unreachable_pi_stops_before_saving(tmp_path):
    result, repo, log, calls = run_setup(tmp_path, [""], saved=None, conn_codes="255")
    assert result.returncode == 1
    assert "README" in result.stderr
    assert not (repo / "watchdog.local.env").exists()
    assert len(calls) == 1
    assert not (log / "deploy").exists()


def test_bad_screen_answers_are_asked_again(tmp_path):
    answers = ["", "maybe", "", "HDMI A", "", "", "45", "", "", "16 x 32", "", "n"]
    result, repo, _, _ = run_setup(tmp_path, answers)
    assert result.returncode == 0, result.stderr
    assert (repo / "watchdog.local.env").read_text() == SAVED


def test_eyes_that_dont_fit_ask_again(tmp_path):
    # 640x480 with 16x32 gives 40x15; the second round uses 8x16 on 1280x720.
    answers = ["", "", "", "640x480", "", "", "16x32", "", "1280x720@60", "", "", "8x16", "n"]
    result, repo, _, _ = run_setup(tmp_path, answers)
    assert result.returncode == 0, result.stderr
    assert "40x15" in result.stdout
    text = (repo / "watchdog.local.env").read_text()
    assert "WATCHDOG_DISPLAY_MODE=1280x720@60\n" in text
    assert "WATCHDOG_CONSOLE_FONTSIZE=8x16\n" in text


def test_a_malformed_mode_is_asked_again(tmp_path):
    answers = ["", "", "", "big", "", "", "", "", "n"]
    result, repo, _, _ = run_setup(tmp_path, answers)
    assert result.returncode == 0, result.stderr
    assert (repo / "watchdog.local.env").read_text() == SAVED


def test_a_mode_with_junk_after_the_at_is_asked_again(tmp_path):
    answers = ["", "", "", "1280x720@abc", "1280x720@50", "", "", "", "n"]
    result, repo, _, _ = run_setup(tmp_path, answers)
    assert result.returncode == 0, result.stderr
    assert "'1280x720@abc' is not a valid answer" in result.stdout
    assert "WATCHDOG_DISPLAY_MODE=1280x720@50\n" in (repo / "watchdog.local.env").read_text()


def test_no_screen_skips_the_screen_questions(tmp_path):
    result, repo, _, calls = run_setup(tmp_path, ["", "n", "n"])
    assert result.returncode == 0, result.stderr
    assert "WATCHDOG_SCREEN=no\n" in (repo / "watchdog.local.env").read_text()
    assert "[HDMI-A-2]" not in result.stdout
    setup_pi = next(c for c in ssh_commands(calls) if "setup-pi.sh" in c)
    assert setup_pi.startswith("sudo env SCREEN=no ")


def test_first_deploy_exit_3_asks_for_credentials_without_checking(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", TOKEN, "n"]
    result, _, log, calls = run_setup(tmp_path, answers, deploy_codes="3 0")
    assert result.returncode == 0, result.stderr
    assert (log / "deploy").read_text() == "deploy\ndeploy\n"
    assert (log / "from_setup").read_text() == "1\n1\n"
    assert (log / "stdin").read_text() == f"42\n{TOKEN}\n"
    assert not any("credentials --check" in c for c in ssh_commands(calls))


@pytest.mark.parametrize("code", ["1", "2", "4", "255"])
def test_other_deploy_failures_stop_without_asking(tmp_path, code):
    result, _, log, calls = run_setup(tmp_path, ENTER_TO_SETTINGS + ["n"], deploy_codes=code)
    assert result.returncode == 1
    assert f"Deploy failed (exit {code})" in result.stderr
    assert not any("credentials" in c for c in ssh_commands(calls))
    assert not (log / "stdin").exists()


def test_first_install_offers_the_camera_tool_with_default_yes(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", TOKEN, ""]
    result, _, _, calls = run_setup(tmp_path, answers, deploy_codes="3 0")
    assert result.returncode == 0, result.stderr
    assert "Set up the camera now? [Y/n]" in result.stdout
    assert any("camera_setup" in c for c in ssh_commands(calls))


def test_missing_credentials_after_a_good_deploy_offer_the_camera_with_default_yes(tmp_path):
    answers = ENTER_TO_SETTINGS + ["42", TOKEN, ""]
    result, _, _, calls = run_setup(tmp_path, answers, check_codes="1")
    assert result.returncode == 0, result.stderr
    assert "Set up the camera now? [Y/n]" in result.stdout
    assert any("camera_setup" in c for c in ssh_commands(calls))


def test_rerun_with_credentials_set_offers_the_camera_with_default_no(tmp_path):
    result, _, log, calls = run_setup(tmp_path, ENTER_TO_SETTINGS + [""])
    assert result.returncode == 0, result.stderr
    assert "Set up the camera now? [y/N]" in result.stdout
    assert not any("camera_setup" in c for c in ssh_commands(calls))
    assert not (log / "stdin").exists()


def test_end_of_input_stops_cleanly(tmp_path):
    result, repo, _, calls = run_setup(tmp_path, [], saved=None)
    assert result.returncode == 1
    assert calls == []
    assert not (repo / "watchdog.local.env").exists()


def test_setup_never_turns_on_tracing():
    text = SETUP.read_text()
    assert "set -euo pipefail" in text
    assert "set -x" not in text and "xtrace" not in text
    assert "read -rs" in text


def test_valid_host_rejects_option_like_and_unsafe_names():
    for good in ("watchdog.lan", "192.168.1.50", "pi@watchdog.lan", "pi-3_b.local"):
        assert bash(f"valid_host '{good}'").returncode == 0, good
    bad_hosts = ("", "-oProxyCommand=x", ".lan", "pi;rm", "pi host", "pi$(x)", "fe80::1", "a:b")
    for bad in bad_hosts:
        assert bash(f"valid_host '{bad}'").returncode == 1, bad


def test_valid_setting_value_allows_only_safe_characters():
    for good in ("HDMI-A-1", "1280x720@60", "TerminusBold", "16x32"):
        assert bash(f"valid_setting_value '{good}'").returncode == 0, good
    for bad in ("", "HDMI A", "a;b", "a/b", "a'b"):
        assert bash(f'valid_setting_value "{bad}"').returncode == 1, bad


def test_ctrl_c_at_the_token_prompt_stops_cleanly(tmp_path):
    repo, log, bin_dir = setup_repo(tmp_path, check_codes="1")
    proc = subprocess.Popen(
        ["/bin/bash", str(repo / "scripts" / "setup.sh")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_LOG": str(log)},
    )
    proc.stdin.write(("\n" * 7 + "42\n").encode())
    proc.stdin.flush()
    seen = b""
    deadline = time.monotonic() + 20
    while b"(hidden)" not in seen and time.monotonic() < deadline:
        seen += os.read(proc.stdout.fileno(), 4096)
    assert b"(hidden)" in seen
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=10)
    assert proc.returncode == 130
    assert err.decode().strip() == "Setup stopped."
    assert not (log / "stdin").exists()


def test_deploy_exit_1_with_credentials_set_is_a_failure(tmp_path):
    result, _, _, calls = run_setup(tmp_path, ENTER_TO_SETTINGS + [""], deploy_codes="1")
    assert result.returncode == 1
    assert "Deploy failed" in result.stderr
    assert "Done" not in result.stdout
    assert not any("camera_setup" in c for c in ssh_commands(calls))


@pytest.mark.parametrize("second", ["1", "3"])
def test_second_deploy_must_succeed(tmp_path, second):
    answers = ENTER_TO_SETTINGS + ["42", TOKEN, ""]
    result, _, log, calls = run_setup(tmp_path, answers, deploy_codes=f"3 {second}")
    assert result.returncode == 1
    assert "Deploy failed" in result.stderr
    assert (log / "deploy").read_text() == "deploy\ndeploy\n"
    assert not any("camera_setup" in c for c in ssh_commands(calls))


def test_a_bad_saved_screen_answer_is_asked_again(tmp_path):
    saved = SAVED.replace("WATCHDOG_SCREEN=yes", "WATCHDOG_SCREEN=maybe")
    result, repo, _, calls = run_setup(tmp_path, ["", "", "n", "n"], saved=saved)
    assert result.returncode == 0, result.stderr
    assert "[y/n]" in result.stdout
    assert "WATCHDOG_SCREEN=no\n" in (repo / "watchdog.local.env").read_text()
    setup_pi = next(c for c in ssh_commands(calls) if "setup-pi.sh" in c)
    assert setup_pi.startswith("sudo env SCREEN=no ")


def test_no_screen_resets_bad_saved_display_values_to_defaults(tmp_path):
    saved = SAVED.replace("WATCHDOG_SCREEN=yes", "WATCHDOG_SCREEN=no")
    saved = saved.replace("HDMI-A-2", "HDMI A;x").replace("ROTATE=0", "ROTATE=45")
    result, repo, _, calls = run_setup(tmp_path, ["", "", "n"], saved=saved)
    assert result.returncode == 0, result.stderr
    assert "WATCHDOG_DISPLAY_CONNECTOR" in result.stdout
    assert "WATCHDOG_DISPLAY_ROTATE" in result.stdout
    text = (repo / "watchdog.local.env").read_text()
    assert "WATCHDOG_DISPLAY_CONNECTOR=HDMI-A-1\n" in text
    assert "WATCHDOG_DISPLAY_ROTATE=180\n" in text
    assert "WATCHDOG_DISPLAY_MODE=1920x1080@60\n" in text
    setup_pi = next(c for c in ssh_commands(calls) if "setup-pi.sh" in c)
    assert "DISPLAY_CONNECTOR=HDMI-A-1 " in setup_pi and ";x" not in setup_pi


def test_a_failed_copy_names_the_step_and_keeps_the_exit_code(tmp_path):
    result, _, log, _ = run_setup(tmp_path, ENTER_TO_SETTINGS, scp_codes="7")
    assert result.returncode == 7
    assert "copy setup-pi.sh" in result.stderr
    assert not (log / "deploy").exists()


def test_a_failed_setup_pi_names_the_step_and_keeps_the_exit_code(tmp_path):
    result, _, log, _ = run_setup(tmp_path, ENTER_TO_SETTINGS, setup_pi_codes="5")
    assert result.returncode == 5
    assert "setup-pi.sh failed" in result.stderr
    assert not (log / "deploy").exists()


def test_term_at_the_token_prompt_exits(tmp_path):
    repo, log, bin_dir = setup_repo(tmp_path, check_codes="1")
    proc = subprocess.Popen(
        ["/bin/bash", str(repo / "scripts" / "setup.sh")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_LOG": str(log)},
    )
    proc.stdin.write(("\n" * 7 + "42\n").encode())
    proc.stdin.flush()
    seen = b""
    deadline = time.monotonic() + 20
    while b"(hidden)" not in seen and time.monotonic() < deadline:
        seen += os.read(proc.stdout.fileno(), 4096)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=10)
    assert proc.returncode == 143
    assert err.decode().strip() == "Setup stopped."
    assert not (log / "stdin").exists()


def test_setup_restores_echo_on_exit():
    text = SETUP.read_text()
    assert "trap restore_echo EXIT" in text
