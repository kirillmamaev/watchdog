import json
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from mamaev_watchdog.link import (
    Event,
    EyesReceiver,
    EyesSender,
    Status,
    decode,
    default_socket_path,
    encode,
)


@pytest.fixture
def short_dir():
    # Unix socket paths are limited to about 104 bytes, so avoid pytest's long tmp_path.
    path = Path(tempfile.mkdtemp(dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_encode_decode_round_trip():
    for message in (Event("status"), Event("stranger"), Status(True), Status(False)):
        assert decode(encode(message)) == message


def test_wire_format_matches_spec():
    assert json.loads(encode(Event("help"))) == {"type": "event", "name": "help"}
    assert json.loads(encode(Status(False))) == {
        "type": "status",
        "telegram": "down",
        "guarding": False,
    }


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"nope",
        b"[]",
        b'{"type":"event","name":"dance"}',
        b'{"type":"look","x":1}',
        b'{"type":"status","telegram":"maybe"}',
        b"\xff\xfe",
        b"{" * 600,
    ],
)
def test_decode_rejects_garbage(data):
    assert decode(data) is None


def test_sender_to_receiver(short_dir):
    path = short_dir / "sock" / "eyes.sock"
    with EyesReceiver(path) as rx:
        tx = EyesSender(path)
        tx.send(Event("status"))
        tx.send(Status(True))
        assert rx.receive_all() == [Event("status"), Status(True)]
        assert rx.receive_all() == []


def test_receiver_skips_garbage(short_dir):
    path = short_dir / "eyes.sock"
    with EyesReceiver(path) as rx:
        import socket

        raw = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        raw.sendto(b"junk", str(path))
        EyesSender(path).send(Event("help"))
        assert rx.receive_all() == [Event("help")]


def test_receiver_replaces_stale_socket_file(short_dir):
    path = short_dir / "eyes.sock"
    path.write_text("stale")
    with EyesReceiver(path):
        assert path.is_socket()
    assert not path.exists()


def test_sender_ignores_missing_socket(short_dir):
    EyesSender(short_dir / "missing.sock").send(Event("status"))


def test_sender_ignores_socket_without_listener(short_dir):
    path = short_dir / "eyes.sock"
    rx = EyesReceiver(path)
    rx.open()
    rx._sock.close()  # the file stays, but nobody is listening
    start = time.monotonic()
    EyesSender(path).send(Event("status"))
    assert time.monotonic() - start < 0.1


def test_default_socket_path_uses_runtime_dir(monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    assert default_socket_path() == Path("/run/user/1000/mamaev-watchdog/eyes.sock")


def test_default_socket_path_falls_back_to_private_home_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr("os.getuid", lambda: 987654321)  # no /run/user/987654321
    monkeypatch.setenv("HOME", str(tmp_path))
    # never a shared folder like /tmp, where another user could plant the socket
    assert default_socket_path() == tmp_path / ".cache" / "mamaev-watchdog" / "eyes.sock"


def test_motion_event_round_trip():
    m = Event("motion", x=0.25, y=0.75, burst=True)
    assert decode(encode(m)) == m
    assert json.loads(encode(m)) == {
        "type": "event",
        "name": "motion",
        "x": 0.25,
        "y": 0.75,
        "burst": True,
    }


def test_plain_events_keep_old_wire_format():
    assert json.loads(encode(Event("guard"))) == {"type": "event", "name": "guard"}
    for name in ("guard", "rest", "ignore"):
        assert decode(encode(Event(name))) == Event(name)


def test_status_carries_guarding():
    assert json.loads(encode(Status(True, guarding=True))) == {
        "type": "status",
        "telegram": "ok",
        "guarding": True,
    }
    assert decode(b'{"type":"status","telegram":"ok"}') == Status(True, guarding=False)
    assert decode(encode(Status(False, guarding=True))) == Status(False, guarding=True)


@pytest.mark.parametrize(
    "data",
    [
        b'{"type":"event","name":"motion"}',
        b'{"type":"event","name":"motion","x":2,"y":0.5}',
        b'{"type":"event","name":"motion","x":"a","y":0.5}',
        b'{"type":"event","name":"motion","x":true,"y":0.5}',
        b'{"type":"event","name":"motion","x":0.5,"y":0.5,"burst":"yes"}',
        b'{"type":"status","telegram":"ok","guarding":"yes"}',
    ],
)
def test_decode_rejects_bad_motion_and_status(data):
    assert decode(data) is None


def test_status_carries_light():
    m = Status(True, guarding=True, light=251.5)
    assert decode(encode(m)) == m
    assert json.loads(encode(m))["lux"] == 251.5
    assert "lux" not in json.loads(encode(Status(True)))
    assert decode(encode(Status(True))).light is None


@pytest.mark.parametrize("value", [b"-1", b'"bright"', b"true"])
def test_decode_rejects_bad_light(value):
    assert decode(b'{"type":"status","telegram":"ok","lux":' + value + b"}") is None


def test_status_blind_round_trip():
    message = Status(True, guarding=True, blind=True)
    assert decode(encode(message)) == message


def test_status_without_blind_decodes_false():
    assert decode(b'{"type":"status","telegram":"ok","guarding":true}').blind is False


def test_status_bad_blind_rejected():
    assert decode(b'{"type":"status","telegram":"ok","blind":"yes"}') is None


def test_status_event_round_trips_and_photo_is_gone():
    assert decode(encode(Event("status"))) == Event("status")
    assert decode(b'{"type":"event","name":"photo"}') is None
