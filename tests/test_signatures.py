import json
import mmap
import random
import time

import pytest

from stereopatch.signatures import (
    SignatureError, Signature, find_matches, load_signatures, parse_hex_pattern,
)


def sig_dict(**over):
    d = {"id": "s1", "feature": "stereo", "pattern": "48 8B ?? E8", "patch": "?? ?? ?? 90",
         "expect_matches": 1, "status": "unverified", "builds": ["1.0.9274"], "module_sha256": []}
    d.update(over)
    return d


# ------------------------------------------------------------------ parsing / validation
def test_parse_tokens():
    assert parse_hex_pattern("48 8b ?? E8") == [0x48, 0x8B, None, 0xE8]


@pytest.mark.parametrize("bad", ["", "   ", "4", "ZZ", "48 ? E8", "0x48", "488B", "48 8B 100"])
def test_parse_rejects_bad_tokens(bad):
    with pytest.raises(SignatureError):
        parse_hex_pattern(bad)


def test_valid_signature_roundtrip():
    sig = Signature.from_dict(sig_dict())
    assert sig.length == 4
    assert sig.patched_pattern == "48 8B ?? 90"
    assert sig.builds == ("1.0.9274",)


@pytest.mark.parametrize("over", [
    {"patch": "?? ?? 90"},                      # unequal token counts
    {"feature": "volume"},                      # unknown feature
    {"status": "maybe"},                        # unknown status
    {"expect_matches": 0},
    {"expect_matches": "1"},
    {"pattern": "?? ?? ?? ??"},                 # nothing literal to anchor on
    {"patch": "?? ?? ?? ??"},                   # patch changes nothing
    {"patch": "48 8B ?? E8"},                   # patch equals pattern: no-op
    {"pattern": "48 XX ?? E8"},
    {"id": ""},
    {"builds": 5},
])
def test_invalid_signature_rejected(over):
    with pytest.raises(SignatureError):
        Signature.from_dict(sig_dict(**over))


@pytest.mark.parametrize("missing", ["id", "feature", "pattern", "patch"])
def test_missing_required_field(missing):
    d = sig_dict()
    del d[missing]
    with pytest.raises(SignatureError, match=missing):
        Signature.from_dict(d)


def test_features_all_accepted():
    for feat in ("stereo", "highpass", "bitrate", "gain"):
        Signature.from_dict(sig_dict(feature=feat))


# ------------------------------------------------------------------ loading
def test_load_signatures_dir(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(sig_dict(id="a")))
    (tmp_path / "b.json").write_text(json.dumps([sig_dict(id="b"), sig_dict(id="c")]))
    (tmp_path / "notes.txt").write_text("ignored")
    assert [s.id for s in load_signatures(tmp_path)] == ["a", "b", "c"]


def test_load_missing_dir_is_empty(tmp_path):
    assert load_signatures(tmp_path / "nope") == []


def test_load_duplicate_id(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(sig_dict(id="dup")))
    (tmp_path / "b.json").write_text(json.dumps(sig_dict(id="dup")))
    with pytest.raises(SignatureError, match="duplicate"):
        load_signatures(tmp_path)


def test_load_error_names_the_file(tmp_path):
    (tmp_path / "broken.json").write_text("{not json")
    with pytest.raises(SignatureError, match="broken.json"):
        load_signatures(tmp_path)
    (tmp_path / "broken.json").write_text(json.dumps(sig_dict(feature="nope")))
    with pytest.raises(SignatureError, match="broken.json"):
        load_signatures(tmp_path)


def test_packaged_signatures_are_all_valid():
    # whatever the recon branches have added must load and be unique
    sigs = load_signatures()
    assert len({s.id for s in sigs}) == len(sigs)


# ------------------------------------------------------------------ matching
def test_exact_and_wildcard_match():
    data = b"\x00\x48\x8b\x11\xe8\x00\x48\x8b\x22\xe8\xff"
    assert find_matches(data, "48 8B ?? E8") == [1, 6]
    assert find_matches(data, "48 8B 22 E8") == [6]
    assert find_matches(data, "AA BB") == []


def test_overlapping_matches_are_all_reported():
    assert find_matches(b"\xaa\xaa\xaa", "AA AA") == [0, 1]


def test_matches_at_buffer_edges():
    data = b"\x48\x8b\x00\xe8"
    assert find_matches(data, "48 8B ?? E8") == [0]
    assert find_matches(data, "?? ?? 00 E8") == [0]       # leading wildcards
    assert find_matches(b"\x01" + data, "?? 48 8B") == [0]
    assert find_matches(data, "E8 ??") == []               # would run past the end
    assert find_matches(data, "?? 48") == []               # would start before the start


def test_pattern_longer_than_data():
    assert find_matches(b"\x48", "48 8B 00") == []


def test_all_wildcard_pattern_rejected():
    with pytest.raises(SignatureError):
        find_matches(b"abc", "?? ??")


def test_bytearray_and_mmap_inputs(tmp_path):
    raw = bytes(range(256)) * 4
    assert find_matches(bytearray(raw), "10 11 ?? 13") == [16, 272, 528, 784]
    p = tmp_path / "f.bin"
    p.write_bytes(raw)
    with open(p, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        assert find_matches(mm, "10 11 ?? 13") == [16, 272, 528, 784]


def test_matches_across_many_candidates_is_correct():
    rng = random.Random(7)
    data = bytearray(rng.randbytes(200_000))
    plant = bytes.fromhex("C6805A0100000100")
    for off in (1000, 77_777, 199_990):
        data[off:off + len(plant)] = plant
    assert find_matches(bytes(data), "C6 80 ?? 01 00 00 01 ??") == [1000, 77_777, 199_990]


def test_speed_on_22mb_module():
    rng = random.Random(1)
    data = bytearray(rng.randbytes(22 * 1024 * 1024))
    plant = bytes.fromhex("488B4FE811223344 83F80174".replace(" ", ""))
    data[15_000_000:15_000_000 + len(plant)] = plant
    data = bytes(data)

    t0 = time.perf_counter()
    hits = [
        find_matches(data, "48 8B ?? E8 ?? ?? ?? ?? 83 F8 01 74"),
        find_matches(data, "?? ?? ?? E8 11 22 33 ?? 83 F8 01 74"),     # leading wildcards
        find_matches(data, "48 ?? 4F ?? ?? ?? ?? ?? ?? F8 ?? 74"),    # short literal runs
        find_matches(data, "48 8B"),                                    # very common 2-byte run
    ]
    elapsed = time.perf_counter() - t0
    assert hits[0] == [15_000_000]
    assert hits[1] == [15_000_000]
    assert hits[2] == [15_000_000]
    assert 15_000_000 in hits[3]
    assert elapsed < 3.0, f"4 scans of 22 MB took {elapsed:.2f}s"
