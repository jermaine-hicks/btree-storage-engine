"""btreedb — an on-disk B+-tree storage engine.

Public API::

    from btreedb import KVStore

    with KVStore.open("data.db") as db:
        db.put("alpha", "1")
        db.get("alpha")          # b"1"
        list(db.range("a", "z")) # ordered scan
"""

from .btree import BTree
from .pager import Pager
from .store import KVStore

__all__ = ["KVStore", "BTree", "Pager"]
__version__ = "1.0.0"
