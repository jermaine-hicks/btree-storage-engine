import random

import pytest

from btreedb.store import KVStore


def kv(i):
    return f"key{i:05d}".encode(), f"value-{i}".encode()


def test_basic_put_get(tmp_path):
    with KVStore.open(str(tmp_path / "t.db"), page_size=512) as db:
        db.put("a", "1")
        db.put("b", "2")
        assert db.get("a") == b"1"
        assert db.get("b") == b"2"
        assert db.get("missing") is None
        assert len(db) == 2


def test_overwrite_keeps_count(tmp_path):
    with KVStore.open(str(tmp_path / "t.db"), page_size=512) as db:
        db.put("a", "1")
        db.put("a", "2")
        assert db.get("a") == b"2"
        assert len(db) == 1


def test_split_creates_height(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(200):
            k, v = kv(i)
            db.put(k, v)
        assert db.pager.tree_height >= 2
        for i in range(200):
            k, v = kv(i)
            assert db.get(k) == v
        assert len(db) == 200


def test_ordered_iteration(tmp_path):
    path = str(tmp_path / "t.db")
    keys = list(range(300))
    random.Random(1).shuffle(keys)
    with KVStore.open(path, page_size=256) as db:
        for i in keys:
            k, v = kv(i)
            db.put(k, v)
        got = [k for k, _ in db.items()]
    assert got == sorted(got)
    assert len(got) == 300


def test_range_scan(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(100):
            db.put(f"k{i:03d}".encode(), str(i).encode())
        got = [k.decode() for k, _ in db.range("k010", "k020")]
    assert got == [f"k{i:03d}" for i in range(10, 20)]


def test_range_unbounded(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(50):
            db.put(f"k{i:03d}".encode(), b"x")
        assert len(list(db.range(start="k025"))) == 25
        assert len(list(db.range(end="k025"))) == 25


def test_delete_simple(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=512) as db:
        db.put("a", "1")
        db.put("b", "2")
        assert db.delete("a") is True
        assert db.get("a") is None
        assert db.delete("a") is False
        assert len(db) == 1


def test_delete_with_merges(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(300):
            k, v = kv(i)
            db.put(k, v)
        # delete most keys, forcing merges and tree shrink
        for i in range(0, 300, 1):
            if i % 3 != 0:
                k, _ = kv(i)
                db.delete(k)
        remaining = sorted(i for i in range(300) if i % 3 == 0)
        for i in remaining:
            k, v = kv(i)
            assert db.get(k) == v, f"missing {i}"
        got = [k for k, _ in db.items()]
        assert got == sorted(got)
        assert len(db) == len(remaining)


def test_delete_all_then_reuse(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(150):
            k, v = kv(i)
            db.put(k, v)
        for i in range(150):
            k, _ = kv(i)
            assert db.delete(k)
        assert len(db) == 0
        assert list(db.items()) == []
        # tree should be usable again
        db.put("fresh", "ok")
        assert db.get("fresh") == b"ok"


def test_persistence_across_reopen(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(250):
            k, v = kv(i)
            db.put(k, v)
    # reopen
    with KVStore.open(path) as db:
        assert len(db) == 250
        for i in range(250):
            k, v = kv(i)
            assert db.get(k) == v
        got = [k for k, _ in db.items()]
        assert got == sorted(got)


def test_randomized_against_dict(tmp_path):
    path = str(tmp_path / "t.db")
    rng = random.Random(42)
    model = {}
    with KVStore.open(path, page_size=256) as db:
        for _ in range(3000):
            op = rng.random()
            k = f"k{rng.randint(0, 400):04d}".encode()
            if op < 0.6:
                v = f"v{rng.randint(0, 9999)}".encode()
                db.put(k, v)
                model[k] = v
            elif op < 0.85:
                db.delete(k)
                model.pop(k, None)
            else:
                assert db.get(k) == model.get(k)
        # final full check
        assert dict(db.items()) == model
        assert len(db) == len(model)
        assert db.verify().ok


def test_binary_keys_and_values(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=512) as db:
        db.put(b"\x00\x01", b"\xff\xfe")
        db.put(b"\x00\x02", b"\x00")
        assert db.get(b"\x00\x01") == b"\xff\xfe"
        assert db.get(b"\x00\x02") == b"\x00"


def test_dict_sugar(tmp_path):
    path = str(tmp_path / "t.db")
    with KVStore.open(path, page_size=512) as db:
        db["x"] = "1"
        assert db["x"] == b"1"
        assert "x" in db
        del db["x"]
        assert "x" not in db
        with pytest.raises(KeyError):
            _ = db["x"]
