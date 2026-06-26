import random

import pytest

from btreedb import format as fmt
from btreedb.store import KVStore
from btreedb.verify import IntegrityError, assert_valid, verify


def kv(i):
    return f"key{i:05d}".encode(), f"value-{i}".encode()


def test_empty_tree_valid(tmp_path):
    with KVStore.open(str(tmp_path / "e.db"), page_size=256) as db:
        rep = db.verify()
        assert rep.ok
        assert rep.key_count == 0


def test_valid_after_many_inserts(tmp_path):
    with KVStore.open(str(tmp_path / "v.db"), page_size=256) as db:
        for i in range(500):
            k, v = kv(i)
            db.put(k, v)
        rep = db.verify()
        assert rep.ok, rep.errors
        assert rep.key_count == 500
        assert rep.internal_pages >= 1
        assert rep.height >= 2


def test_valid_after_deletes(tmp_path):
    with KVStore.open(str(tmp_path / "vd.db"), page_size=256) as db:
        for i in range(400):
            k, v = kv(i)
            db.put(k, v)
        for i in range(400):
            if i % 2 == 0:
                db.delete(kv(i)[0])
        rep = db.verify()
        assert rep.ok, rep.errors
        assert rep.key_count == 200


def test_verify_holds_through_random_ops(tmp_path):
    rng = random.Random(7)
    with KVStore.open(str(tmp_path / "vr.db"), page_size=256) as db:
        model = {}
        for step in range(2000):
            k = f"k{rng.randint(0, 300):04d}".encode()
            if rng.random() < 0.6:
                v = str(rng.randint(0, 99999)).encode()
                db.put(k, v)
                model[k] = v
            else:
                db.delete(k)
                model.pop(k, None)
            if step % 200 == 0:
                rep = db.verify()
                assert rep.ok, (step, rep.errors)
        assert db.verify().ok
        assert dict(db.items()) == model


def test_assert_valid_raises_on_corruption(tmp_path):
    path = str(tmp_path / "corrupt.db")
    with KVStore.open(path, page_size=256) as db:
        for i in range(100):
            k, v = kv(i)
            db.put(k, v)
        # Corrupt a leaf: scribble a wrong key ordering by swapping two slot
        # pointers in the leftmost leaf so keys go out of order.
        leftmost = db.tree._leftmost_leaf()
        page = db.pager.get_page(leftmost)
        s0 = fmt.PAGE_HEADER_SIZE
        s1 = fmt.PAGE_HEADER_SIZE + fmt.SLOT_SIZE
        a = bytes(page[s0 : s0 + 2])
        b = bytes(page[s1 : s1 + 2])
        page[s0 : s0 + 2] = b
        page[s1 : s1 + 2] = a
        db.pager.mark_dirty(leftmost)
        rep = verify(db.pager)
        assert not rep.ok
        with pytest.raises(IntegrityError):
            assert_valid(db.pager)
