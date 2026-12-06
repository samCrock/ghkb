import json

from ghkb.fsio import sha16, write_json_atomic


def test_atomic_write_keeps_unicode_and_leaves_no_temp_file(tmp_path):
    p = tmp_path / "a.json"
    write_json_atomic(p, {"t": "perché"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"t": "perché"}
    assert [x.name for x in tmp_path.iterdir()] == ["a.json"]


def test_atomic_write_replaces_existing_file(tmp_path):
    p = tmp_path / "a.json"
    write_json_atomic(p, {"v": 1})
    write_json_atomic(p, {"v": 2})
    assert json.loads(p.read_text(encoding="utf-8")) == {"v": 2}


def test_sha16_changes_with_content(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"a")
    first = sha16(p)
    p.write_bytes(b"b")
    assert len(first) == 16 and first != sha16(p)
