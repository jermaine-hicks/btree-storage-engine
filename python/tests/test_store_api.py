from btreedb.store import KVStore


def test_put_many_and_get_many(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        pairs = [(f"k{i:03d}", f"v{i}") for i in range(120)]
        assert db.put_many(pairs) == 120
        got = db.get_many([f"k{i:03d}" for i in range(0, 120, 10)])
        assert got[b"k000"] == b"v0"
        assert got[b"k110"] == b"v110"
        assert db.get_many(["nope"]) == {b"nope": None}


def test_delete_many(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.put_many([(f"k{i:03d}", "x") for i in range(50)])
        removed = db.delete_many([f"k{i:03d}" for i in range(0, 50, 2)] + ["absent"])
        assert removed == 25
        assert len(db) == 25
        assert db.verify().ok


def test_keys_values_iterators(tmp_path):
    with KVStore.open(str(tmp_path / "b.db"), page_size=256) as db:
        db.put_many([(f"k{i:02d}", f"v{i}") for i in range(20)])
        keys = list(db.keys())
        values = list(db.values())
        assert keys == sorted(keys)
        assert len(keys) == 20 == len(values)
        assert keys[0] == b"k00"


def test_context_manager_flushes(tmp_path):
    path = str(tmp_path / "b.db")
    with KVStore.open(path, page_size=256) as db:
        db.put_many([(f"k{i:03d}", f"v{i}") for i in range(200)])
    with KVStore.open(path) as db:
        assert len(db) == 200
        assert db.verify().ok
