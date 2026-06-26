import pytest

from btreedb.bulk import BulkLoadError
from btreedb.store import KVStore


def sorted_pairs(n):
    return [(f"key{i:06d}".encode(), f"value-{i}".encode()) for i in range(n)]


def test_bulk_load_small(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.bulk_load(sorted_pairs(10))
        assert len(db) == 10
        assert db.get(b"key000005") == b"value-5"
        assert db.verify().ok


def test_bulk_load_multilevel(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.bulk_load(sorted_pairs(2000))
        rep = db.verify()
        assert rep.ok, rep.errors
        assert rep.key_count == 2000
        assert rep.height >= 2
        for i in range(0, 2000, 137):
            assert db.get(f"key{i:06d}".encode()) == f"value-{i}".encode()
        # ordered iteration round-trips
        got = [k for k, _ in db.items()]
        assert got == sorted(got)
        assert len(got) == 2000


def test_bulk_load_packs_fuller_than_inserts(tmp_path):
    # A bulk-loaded tree should use no more leaves than insertion order.
    n = 1500
    with KVStore.open(str(tmp_path / "bulk.db"), page_size=256) as bdb:
        bdb.bulk_load(sorted_pairs(n))
        bulk_leaves = bdb.verify().leaf_pages
    import random
    keys = list(range(n))
    random.Random(3).shuffle(keys)
    with KVStore.open(str(tmp_path / "ins.db"), page_size=256) as idb:
        for i in keys:
            k, v = f"key{i:06d}".encode(), f"value-{i}".encode()
            idb.put(k, v)
        insert_leaves = idb.verify().leaf_pages
    assert bulk_leaves <= insert_leaves


def test_bulk_load_persists_and_reopens(tmp_path):
    path = str(tmp_path / "b.db")
    with KVStore.open(path, page_size=256) as db:
        db.bulk_load(sorted_pairs(800))
    with KVStore.open(path) as db:
        assert len(db) == 800
        assert db.verify().ok
        assert db.get(b"key000400") == b"value-400"


def test_bulk_load_then_mutate(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.bulk_load(sorted_pairs(500))
        db.put("zzz_new", "x")
        db.delete(b"key000010")
        assert db.get("zzz_new") == b"x"
        assert db.get(b"key000010") is None
        assert db.verify().ok
        assert len(db) == 500  # +1 new, -1 deleted


def test_bulk_load_rejects_unsorted(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        with pytest.raises(BulkLoadError):
            db.bulk_load([(b"b", b"1"), (b"a", b"2")])


def test_bulk_load_rejects_nonempty(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.put("x", "1")
        with pytest.raises(BulkLoadError):
            db.bulk_load(sorted_pairs(5))


def test_bulk_load_empty_input(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.bulk_load([])
        assert len(db) == 0
        assert list(db.items()) == []
        assert db.verify().ok
