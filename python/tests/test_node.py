from btreedb import format as fmt
from btreedb.node import InternalNode, LeafNode


def make_leaf(size=512):
    page = bytearray(size)
    LeafNode.init(page)
    return LeafNode(page, size)


def make_internal(size=512):
    page = bytearray(size)
    InternalNode.init(page)
    return InternalNode(page, size)


def test_leaf_insert_sorted_and_get():
    leaf = make_leaf()
    for k in [b"d", b"a", b"c", b"b"]:
        leaf.insert(k, b"v-" + k)
    keys = [k for k, _ in leaf.items()]
    assert keys == [b"a", b"b", b"c", b"d"]
    assert leaf.get(b"c") == b"v-c"
    assert leaf.get(b"z") is None


def test_leaf_overwrite():
    leaf = make_leaf()
    leaf.insert(b"k", b"1")
    leaf.insert(b"k", b"2")
    assert leaf.get(b"k") == b"2"
    assert leaf.cell_count == 1


def test_leaf_delete():
    leaf = make_leaf()
    for k in [b"a", b"b", b"c"]:
        leaf.insert(k, b"x")
    assert leaf.delete(b"b") is True
    assert leaf.delete(b"zzz") is False
    assert [k for k, _ in leaf.items()] == [b"a", b"c"]


def test_leaf_fits_and_free_space():
    leaf = make_leaf(size=256)
    assert leaf.fits(b"key", b"value")
    big = b"x" * 300
    assert not leaf.fits(b"k", big)


def test_leaf_next_pointer_preserved_on_rewrite():
    leaf = make_leaf()
    leaf.next_leaf = 42
    leaf.insert(b"a", b"1")
    assert leaf.next_leaf == 42


def test_internal_children_and_keys():
    node = make_internal()
    node.set(10, [(b"m", 20), (b"t", 30)])
    assert node.keys() == [b"m", b"t"]
    assert node.children() == [10, 20, 30]
    assert node.child_at(0) == 10
    assert node.child_at(2) == 30


def test_internal_child_index_for():
    node = make_internal()
    node.set(10, [(b"m", 20), (b"t", 30)])
    assert node.child_index_for(b"a") == 0      # < m
    assert node.child_index_for(b"m") == 1      # == m goes right
    assert node.child_index_for(b"p") == 1      # m <= p < t
    assert node.child_index_for(b"t") == 2
    assert node.child_index_for(b"z") == 2


def test_internal_insert_separator():
    node = make_internal()
    node.set(10, [(b"m", 30)])
    node.insert_separator(b"g", 20)
    assert node.keys() == [b"g", b"m"]
    assert node.children() == [10, 20, 30]
