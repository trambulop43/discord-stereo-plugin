"""`license` subcommand, tested against a plain argparse parser (core's cli.py is not on this branch)."""

from __future__ import annotations

import argparse
import base64
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from stereopatch import _pubkey, cli_license, license as lic

MACHINE = "3F9A-01BC-77D2-E4A0-95C1"
OTHER_MACHINE = "AAAA-BBBB-CCCC-DDDD-EEEE"


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_token(key: Ed25519PrivateKey, **overrides) -> str:
    payload = {"v": 1, "id": "cli1", "sub": "Bob", "mid": MACHINE, "exp": 0, "feat": ["stereo", "gain"]}
    payload.update(overrides)
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return f"{_b64u(data)}.{_b64u(key.sign(data))}"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv(lic.ENV_HOME, str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture()
def key(monkeypatch) -> Ed25519PrivateKey:
    private = Ed25519PrivateKey.generate()
    raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(_pubkey, "PUBLIC_KEY_B64", base64.b64encode(raw).decode())
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)
    return private


@pytest.fixture()
def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="stereopatch")
    top.add_argument("--json", action="store_true")  # mimics core's global flag
    sub = top.add_subparsers(dest="command", required=True)
    cli_license.register(sub)
    return top


def run(parser: argparse.ArgumentParser, *argv: str) -> int:
    args = parser.parse_args(argv)
    return args.func(args)


def test_register_adds_license_actions(parser):
    for action in ("machine-id", "status", "remove"):
        assert callable(parser.parse_args(["license", action]).func)
    assert callable(parser.parse_args(["license", "install", "tok"]).func)
    with pytest.raises(SystemExit):
        parser.parse_args(["license"])  # action is required
    with pytest.raises(SystemExit):
        parser.parse_args(["license", "install"])  # token is required


def test_machine_id_prints_id(parser, key, capsys):
    assert run(parser, "license", "machine-id") == 0
    assert capsys.readouterr().out.strip() == MACHINE


def test_machine_id_json_via_global_or_local_flag(parser, key, capsys):
    assert run(parser, "--json", "license", "machine-id") == 0
    assert json.loads(capsys.readouterr().out) == {"machine_id": MACHINE}
    assert run(parser, "license", "machine-id", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"machine_id": MACHINE}


def test_status_without_license_is_exit_3(parser, key, capsys):
    assert run(parser, "license", "status") == 3
    out = capsys.readouterr().out
    assert MACHINE in out and "NOT LICENSED" in out


def test_install_valid_then_status_ok(parser, key, capsys, home):
    token = make_token(key)
    assert run(parser, "license", "install", token) == 0
    assert "Bob" in capsys.readouterr().out
    assert lic.load_token() == token
    assert (home / "license.key").exists()

    assert run(parser, "license", "status") == 0
    out = capsys.readouterr().out
    assert "VALID" in out and "Bob" in out and "stereo" in out and "never expires" in out


def test_status_json(parser, key, capsys):
    run(parser, "license", "install", make_token(key))
    capsys.readouterr()
    assert run(parser, "--json", "license", "status") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["valid"] is True and data["licensee"] == "Bob"
    assert data["features"] == ["stereo", "gain"] and data["machine_id"] == MACHINE


@pytest.mark.parametrize(
    "bad",
    ["garbage", "a.b", "", "A" * 6000],
)
def test_install_rejects_garbage_and_saves_nothing(parser, key, capsys, home, bad):
    assert run(parser, "license", "install", bad) == 3
    assert "rejected" in capsys.readouterr().err
    assert not (home / "license.key").exists()


def test_install_rejects_wrong_machine_expired_and_foreign_signature(parser, key, capsys, home):
    for token in (
        make_token(key, mid=OTHER_MACHINE),
        make_token(key, exp=1),
        make_token(Ed25519PrivateKey.generate()),
    ):
        assert run(parser, "license", "install", token) == 3
    assert not (home / "license.key").exists()
    capsys.readouterr()


def test_failed_install_keeps_existing_license(parser, key, capsys):
    good = make_token(key)
    assert run(parser, "license", "install", good) == 0
    assert run(parser, "license", "install", "garbage") == 3
    assert lic.load_token() == good


def test_install_bulk_key(parser, key, monkeypatch, capsys):
    monkeypatch.setattr(lic, "machine_id", lambda: OTHER_MACHINE)
    assert run(parser, "license", "install", make_token(key, mid="*")) == 0
    assert run(parser, "license", "status") == 0


def test_remove(parser, key, capsys, home):
    assert run(parser, "license", "remove") == 0  # nothing installed: still fine
    assert "No license" in capsys.readouterr().out
    run(parser, "license", "install", make_token(key))
    assert run(parser, "license", "remove") == 0
    assert not (home / "license.key").exists()
    assert run(parser, "license", "status") == 3


def test_install_json_output(parser, key, capsys):
    assert run(parser, "--json", "license", "install", "garbage") == 3
    assert json.loads(capsys.readouterr().out)["installed"] is False
    assert run(parser, "--json", "license", "install", make_token(key)) == 0
    assert json.loads(capsys.readouterr().out)["installed"] is True
