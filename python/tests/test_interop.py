"""Cross-language interop test: the Python engine writes a file, the TypeScript
reader CLI reads it, and we assert they agree.

Skipped automatically if Node or the built TS CLI (`ts/dist/cli.js`) is not
available, so the Python suite stays runnable on its own. Build the TS side
first (`cd ts && npm install && npm run build`) to exercise this test.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from btreedb.store import KVStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TS_CLI = os.path.join(ROOT, "ts", "dist", "cli.js")

node = shutil.which("node")
pytestmark = pytest.mark.skipif(
    node is None or not os.path.exists(TS_CLI),
    reason="node and built ts/dist/cli.js required for interop test",
)


def _run_cli(*args):
    out = subprocess.run(
        [node, TS_CLI, *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    return out


def test_ts_reader_matches_python_writer(tmp_path):
    path = str(tmp_path / "interop.db")
    pairs = [(f"item{i:05d}", f"payload-{i}") for i in range(600)]
    with KVStore.open(path, page_size=256) as db:
        for k, v in pairs:
            db.put(k, v)

    # 1) stats agree on key_count
    res = _run_cli("stats", path)
    assert res.returncode == 0, res.stderr
    assert "key_count:   600" in res.stdout

    # 2) a point lookup agrees
    res = _run_cli("get", path, "item00321")
    assert res.returncode == 0
    assert res.stdout.strip() == "payload-321"

    # 3) a full scan agrees with the Python engine's own scan
    res = _run_cli("scan", path)
    ts_lines = [ln for ln in res.stdout.splitlines() if ln]
    ts_pairs = [tuple(ln.split("\t")) for ln in ts_lines]
    with KVStore.open(path) as db:
        py_pairs = [(k.decode(), v.decode()) for k, v in db.items()]
    assert ts_pairs == py_pairs

    # 4) the TS verifier accepts the file
    res = _run_cli("verify", path)
    assert res.returncode == 0
    assert "ok:        true" in res.stdout


def test_ts_reader_matches_bulk_loaded(tmp_path):
    path = str(tmp_path / "interop_bulk.db")
    pairs = sorted((f"r{i:06d}".encode(), f"v{i}".encode()) for i in range(1500))
    with KVStore.open(path, page_size=512) as db:
        db.bulk_load(pairs)

    res = _run_cli("verify", path)
    assert res.returncode == 0, res.stderr
    assert "ok:        true" in res.stdout

    res = _run_cli("get", path, "r000750")
    assert res.stdout.strip() == "v750"
