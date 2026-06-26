import os

import pytest

from btreedb import format as fmt
from btreedb.pager import Pager


def test_new_file_meta(tmp_path):
    path = str(tmp_path / "a.db")
    p = Pager(path, page_size=512)
    assert p.page_size == 512
    assert p.page_count == 1
    assert p.root_page_index == fmt.NO_PAGE
    assert p.key_count == 0
    p.close()
    assert os.path.getsize(path) >= 512


def test_meta_persists(tmp_path):
    path = str(tmp_path / "b.db")
    p = Pager(path, page_size=1024)
    idx = p.allocate_page()
    p.root_page_index = idx
    p.key_count = 7
    p.tree_height = 3
    p.close()

    p2 = Pager(path)
    assert p2.page_size == 1024
    assert p2.root_page_index == idx
    assert p2.key_count == 7
    assert p2.tree_height == 3
    p2.close()


def test_allocate_and_free_list(tmp_path):
    path = str(tmp_path / "c.db")
    p = Pager(path, page_size=256)
    a = p.allocate_page()
    b = p.allocate_page()
    assert b == a + 1
    p.free_page(a)
    assert p.free_list_head == a
    reused = p.allocate_page()
    assert reused == a  # reused from free list
    assert p.free_list_head == fmt.NO_PAGE
    p.close()


def test_bad_magic_rejected(tmp_path):
    path = str(tmp_path / "bad.db")
    with open(path, "wb") as f:
        f.write(b"NOPE" + b"\x00" * 4096)
    with pytest.raises(ValueError):
        Pager(path)


def test_page_write_must_be_page_sized(tmp_path):
    p = Pager(str(tmp_path / "d.db"), page_size=256)
    with pytest.raises(ValueError):
        p._raw_write(0, b"short")
    p.close()
