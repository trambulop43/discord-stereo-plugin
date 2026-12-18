"""License verification, machine id, token storage and gate. Uses throwaway keys only."""

from __future__ import annotations

import base64
import json
import re

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from stereopatch import _pubkey, gate, license as lic

MACHINE = "3F9A-01BC-77D2-E4A0-95C1"
OTHER_MACHINE = "AAAA-BBBB-CCCC-DDDD-EEEE"
NOW = 1_800_000_000
ALL = ["stereo", "highpass", "bitrate", "gain"]


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def pub_b64(key: Ed25519PrivateKey) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def make_token(key: Ed25519PrivateKey, **overrides) -> str:
    payload = {"v": 1, "id": "abc123", "sub": "Alice", "mid": MACHINE, "exp": 0, "feat": ALL}
    payload.update(overrides)
    payload = {k: v for k, v in payload.items() if v is not ...}  # `field=...` drops the field
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return f"{b64u(data)}.{b64u(key.sign(data))}"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Never touch the real %APPDATA%: every test gets its own STEREOPATCH_HOME."""
    monkeypatch.setenv(lic.ENV_HOME, str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture()
def key(monkeypatch) -> Ed25519PrivateKey:
    """Throwaway signing key whose public half replaces the embedded constant."""
    private = Ed25519PrivateKey.generate()
    monkeypatch.setattr(_pubkey, "PUBLIC_KEY_B64", pub_b64(private))
    return private


# ----------------------------------------------------------------------------- embedded key

def test_committed_pubkey_is_valid_ed25519_public_key():
    raw = base64.b64decode(_pubkey.PUBLIC_KEY_B64, validate=True)
    assert len(raw) == 32
    assert isinstance(Ed25519PublicKey.from_public_bytes(raw), Ed25519PublicKey)
    assert lic._load_public_key() is not None


def test_committed_pubkey_is_not_a_private_key_pem():
    assert "PRIVATE" not in _pubkey.PUBLIC_KEY_B64.upper()
    assert len(_pubkey.PUBLIC_KEY_B64) == 44


def test_broken_embedded_key_fails_closed(monkeypatch, key):
    token = make_token(key)
    for bad in ("", "PLACEHOLDER", base64.b64encode(b"short").decode(), None):
        monkeypatch.setattr(_pubkey, "PUBLIC_KEY_B64", bad)
        result = lic.verify_token(token, MACHINE, now=NOW)
        assert not result.valid and "public key" in result.reason


# ----------------------------------------------------------------------------- verification

def test_valid_token_machine_bound(key):
    result = lic.verify_token(make_token(key), MACHINE, now=NOW)
    assert result.valid, result.reason
    assert result.licensee == "Alice"
    assert result.features == tuple(ALL)
    assert result.expires == 0
    assert result.token_id == "abc123"
    assert "Alice" in result.reason


def test_machine_comparison_ignores_case_and_dashes(key):
    token = make_token(key)
    assert lic.verify_token(token, MACHINE.lower().replace("-", ""), now=NOW).valid
    assert lic.verify_token(token, f" {MACHINE} ", now=NOW).valid


def test_machine_defaults_to_this_machine(key, monkeypatch):
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)
    assert lic.verify_token(make_token(key), now=NOW).valid
    monkeypatch.setattr(lic, "machine_id", lambda: OTHER_MACHINE)
    assert not lic.verify_token(make_token(key), now=NOW).valid


def test_wrong_machine_rejected(key):
    result = lic.verify_token(make_token(key), OTHER_MACHINE, now=NOW)
    assert not result.valid
    assert "different machine" in result.reason
    assert result.licensee == "Alice"  # authenticated details are still reported


def test_bulk_key_works_on_any_machine(key):
    token = make_token(key, mid="*", sub="Acme LAN")
    for machine in (MACHINE, OTHER_MACHINE, "0000-0000-0000-0000-0000"):
        result = lic.verify_token(token, machine, now=NOW)
        assert result.valid, result.reason
    assert "any machine" in result.reason


def test_expired_rejected_and_boundary(key):
    token = make_token(key, exp=NOW)
    assert lic.verify_token(token, MACHINE, now=NOW - 1).valid
    expired = lic.verify_token(token, MACHINE, now=NOW)
    assert not expired.valid and "expired" in expired.reason.lower()
    assert expired.expires == NOW
    assert not lic.verify_token(token, MACHINE, now=NOW + 10**6).valid


def test_exp_zero_never_expires(key):
    assert lic.verify_token(make_token(key, exp=0), MACHINE, now=4_000_000_000).valid


def test_default_now_uses_the_clock(key):
    assert not lic.verify_token(make_token(key, exp=1), MACHINE).valid          # long past
    assert lic.verify_token(make_token(key, exp=4_000_000_000), MACHINE).valid  # year 2096


def test_feature_not_licensed(key):
    token = make_token(key, feat=["stereo"])
    assert lic.verify_token(token, MACHINE, now=NOW, feature="stereo").valid
    missing = lic.verify_token(token, MACHINE, now=NOW, feature="bitrate")
    assert not missing.valid and "bitrate" in missing.reason
    assert lic.verify_token(token, MACHINE, now=NOW).valid  # no feature asked for


def test_wildcard_feature_covers_everything(key):
    token = make_token(key, feat=["*"])
    assert lic.verify_token(token, MACHINE, now=NOW, feature="anything").valid


def test_tampered_payload_rejected(key):
    payload_part, sig_part = make_token(key).split(".")
    forged = json.loads(b64u_decode(payload_part))
    forged.update(sub="Mallory", mid="*", exp=0, feat=["*"])
    new_payload = b64u(json.dumps(forged, separators=(",", ":"), sort_keys=True).encode())
    result = lic.verify_token(f"{new_payload}.{sig_part}", OTHER_MACHINE, now=NOW)
    assert not result.valid and "signature" in result.reason.lower()
    assert result.licensee is None  # unauthenticated data is never echoed


def test_tampered_signature_rejected(key):
    payload_part, sig_part = make_token(key).split(".")
    sig = bytearray(b64u_decode(sig_part))
    sig[0] ^= 0x01
    result = lic.verify_token(f"{payload_part}.{b64u(bytes(sig))}", MACHINE, now=NOW)
    assert not result.valid and "signature" in result.reason.lower()


def test_token_signed_by_another_key_rejected(key):
    attacker = Ed25519PrivateKey.generate()
    result = lic.verify_token(make_token(attacker), MACHINE, now=NOW)
    assert not result.valid and "signature" in result.reason.lower()


def test_unsupported_version_rejected(key):
    for version in (2, 0, "1", 1.0, True, None):
        result = lic.verify_token(make_token(key, v=version), MACHINE, now=NOW)
        assert not result.valid, version
        assert "version" in result.reason.lower()
    assert "version" in lic.verify_token(make_token(key, v=...), MACHINE, now=NOW).reason.lower()


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": ...}, {"sub": ...}, {"mid": ...}, {"exp": ...}, {"feat": ...},
        {"id": ""}, {"sub": ""}, {"mid": ""}, {"sub": 5}, {"exp": -1}, {"exp": "0"},
        {"exp": True}, {"exp": 1.5}, {"feat": "stereo"}, {"feat": [1, 2]}, {"feat": None},
    ],
)
def test_malformed_signed_payload_rejected(key, overrides):
    result = lic.verify_token(make_token(key, **overrides), MACHINE, now=NOW)
    assert not result.valid and "malformed" in result.reason.lower()


def test_signed_non_object_and_non_json_payloads_rejected(key):
    for raw in (b"[1,2,3]", b'"text"', b"123", b"not json", b"\xff\xfe\x00"):
        token = f"{b64u(raw)}.{b64u(key.sign(raw))}"
        result = lic.verify_token(token, MACHINE, now=NOW)
        assert not result.valid


GARBAGE = [
    "", "   ", "\n", ".", "..", "a.b.c", "abc", "abc.", ".abc", "!!!.???", "abc def.ghi",
    "A" * 5000, "A" * 100 + "." + "B" * 100, "====.====", "e30.e30",  # e30 = "{}"
    "\x00\x00", "ünïcode.tøken", "e30=.e30=", "-" * 86 + "." + "-" * 86,
]


@pytest.mark.parametrize("junk", GARBAGE)
def test_garbage_input_returns_invalid_never_raises(key, junk):
    result = lic.verify_token(junk, MACHINE, now=NOW)
    assert isinstance(result, lic.LicenseResult)
    assert not result.valid
    assert result.reason


@pytest.mark.parametrize("junk", [None, 123, 4.5, b"bytes.token", ["a.b"], {"a": 1}, object()])
def test_non_string_input_returns_invalid_never_raises(key, junk):
    assert not lic.verify_token(junk, MACHINE, now=NOW).valid  # type: ignore[arg-type]


def test_standard_base64_alphabet_is_rejected(key):
    payload_part, sig_part = make_token(key).split(".")
    # '+' and '/' are not part of base64url
    assert not lic.verify_token(f"{payload_part}+.{sig_part}", MACHINE, now=NOW).valid
    assert not lic.verify_token(f"{payload_part}/.{sig_part}", MACHINE, now=NOW).valid


def test_whitespace_wrapped_token_is_accepted(key):
    token = make_token(key)
    wrapped = "  " + token[:40] + "\r\n" + token[40:] + "\n"
    assert lic.verify_token(wrapped, MACHINE, now=NOW).valid


def test_foreign_key_token_fails_against_committed_pubkey():
    # A token made with some random key must not verify against the real embedded key.
    attacker = Ed25519PrivateKey.generate()
    assert not lic.verify_token(make_token(attacker), MACHINE, now=NOW).valid


# ----------------------------------------------------------------------------- machine id

def test_machine_id_format_and_stability():
    mid = lic.machine_id()
    assert re.fullmatch(r"[0-9A-F]{4}(-[0-9A-F]{4}){4}", mid)
    assert lic.machine_id() == mid


def test_machine_id_is_hash_of_guid_not_the_guid(monkeypatch):
    guid = "12345678-90ab-cdef-1234-567890abcdef"
    monkeypatch.setattr(lic, "_read_machine_guid", lambda: guid)
    a = lic.machine_id()
    assert guid.replace("-", "")[:20].upper() not in a.replace("-", "")
    monkeypatch.setattr(lic, "_read_machine_guid", lambda: guid.upper())  # registry casing must not matter
    assert lic.machine_id() == a
    monkeypatch.setattr(lic, "_read_machine_guid", lambda: "ffffffff-90ab-cdef-1234-567890abcdef")
    assert lic.machine_id() != a


def test_machine_id_fallback_without_registry(monkeypatch):
    monkeypatch.setattr(lic, "_read_machine_guid", lambda: None)
    monkeypatch.setattr(lic, "_fallback_identity", lambda: "host:box|user:bob")
    a = lic.machine_id()
    assert re.fullmatch(r"[0-9A-F]{4}(-[0-9A-F]{4}){4}", a)
    monkeypatch.setattr(lic, "_fallback_identity", lambda: "host:box|user:alice")
    assert lic.machine_id() != a


def test_machine_id_has_no_env_override(monkeypatch):
    before = lic.machine_id()
    for name in ("STEREOPATCH_MACHINE_ID", "STEREOPATCH_MID", "MACHINE_ID"):
        monkeypatch.setenv(name, "DEAD-BEEF-DEAD-BEEF-DEAD")
    assert lic.machine_id() == before


# ----------------------------------------------------------------------------- storage

def test_license_path_honors_env_override(home):
    assert lic.license_path() == home / "license.key"


def test_license_path_default_is_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv(lic.ENV_HOME)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert lic.license_path() == tmp_path / "Roaming" / "StereoPatch" / "license.key"


def test_save_load_round_trip(key, home):
    token = make_token(key)
    assert lic.load_token() is None
    lic.save_token(token)
    assert (home / "license.key").exists()
    assert lic.load_token() == token
    assert sorted(p.name for p in home.iterdir()) == ["license.key"]  # no stray temp files
    lic.save_token(token + "\n")  # overwrite is fine
    assert lic.load_token() == token


def test_save_only_writes_inside_home(key, home, tmp_path):
    lic.save_token(make_token(key))
    written = {p for p in tmp_path.rglob("*") if p.is_file()}
    assert written == {home / "license.key"}


def test_save_rejects_empty(home):
    for empty in ("", "   \n", None):
        with pytest.raises(ValueError):
            lic.save_token(empty)  # type: ignore[arg-type]
    assert not (home / "license.key").exists()


def test_load_handles_bom_whitespace_and_garbage_bytes(key, home):
    home.mkdir(parents=True)
    token = make_token(key)
    (home / "license.key").write_bytes(b"\xef\xbb\xbf" + token.encode() + b"\r\n")
    assert lic.load_token() == token
    (home / "license.key").write_bytes(b"   \n")
    assert lic.load_token() is None
    (home / "license.key").write_bytes(b"\xff\xfe\xfd")
    assert lic.load_token() is None


def test_remove_token(key, home):
    assert lic.remove_token() is False
    lic.save_token(make_token(key))
    assert lic.remove_token() is True
    assert lic.load_token() is None


def test_current_license_without_token(key):
    result = lic.current_license()
    assert not result.valid
    assert "machine-id" in result.reason and "install" in result.reason


def test_current_license_with_stored_token(key, monkeypatch):
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)
    lic.save_token(make_token(key, exp=4_000_000_000))
    result = lic.current_license()
    assert result.valid, result.reason
    assert result.licensee == "Alice"
    monkeypatch.setattr(lic, "machine_id", lambda: OTHER_MACHINE)
    assert not lic.current_license().valid


def test_current_license_with_corrupt_token_file(key, home):
    home.mkdir(parents=True)
    (home / "license.key").write_text("this is not a license")
    assert not lic.current_license().valid


# ----------------------------------------------------------------------------- gate

def test_gate_raises_without_license(key):
    with pytest.raises(gate.LicenseError) as info:
        gate.require_license()
    assert info.value.reason and info.value.reason == str(info.value)
    assert info.value.result is not None and not info.value.result.valid


def test_gate_passes_with_valid_license(key, monkeypatch):
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)
    lic.save_token(make_token(key))
    result = gate.require_license()
    assert result.valid and result.licensee == "Alice"
    assert gate.require_license("stereo").valid


def test_gate_feature_not_licensed(key, monkeypatch):
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)
    lic.save_token(make_token(key, feat=["stereo"]))
    assert gate.require_license("stereo").valid
    with pytest.raises(gate.LicenseError, match="bitrate"):
        gate.require_license("bitrate")


def test_gate_bulk_key_and_expiry(key, monkeypatch):
    monkeypatch.setattr(lic, "machine_id", lambda: OTHER_MACHINE)
    lic.save_token(make_token(key, mid="*"))
    assert gate.require_license().valid
    lic.save_token(make_token(key, mid="*", exp=1))
    with pytest.raises(gate.LicenseError, match="expired"):
        gate.require_license()


def test_license_error_is_an_exception_with_reason():
    err = gate.LicenseError("nope")
    assert isinstance(err, Exception) and err.reason == "nope" and err.result is None
