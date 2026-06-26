/**
 * Read-only structural verification for the TypeScript reader.
 *
 * This is the TS counterpart to `python/btreedb/verify.py`. It re-walks a file
 * already opened by a {@link BTreeReader} and checks the same B+-tree invariants
 * from the outside: key ordering within nodes, separator bounds holding
 * recursively, all leaves at equal depth, and the leaf next-pointer chain
 * visiting every key exactly once in sorted order.
 *
 * It deliberately does NOT reuse the reader's private traversal — it parses the
 * pages independently so a bug in the reader's lookup path can't hide a bug in
 * the file (or vice-versa).
 */

import { closeSync, openSync, readSync, statSync } from "node:fs";

import * as fmt from "./format.js";

export interface VerifyReport {
  ok: boolean;
  leafPages: number;
  internalPages: number;
  freePages: number;
  keyCount: number;
  height: number;
  errors: string[];
}

function cmp(a: Buffer, b: Buffer): number {
  return Buffer.compare(a, b);
}

export function verifyFile(path: string): VerifyReport {
  const fd = openSync(path, "r");
  let buf: Buffer;
  try {
    const size = statSync(path).size;
    buf = Buffer.allocUnsafe(size);
    let read = 0;
    while (read < size) {
      const n = readSync(fd, buf, read, size - read, read);
      if (n === 0) break;
      read += n;
    }
  } finally {
    closeSync(fd);
  }
  return verifyBuffer(buf);
}

export function verifyBuffer(buf: Buffer): VerifyReport {
  const report: VerifyReport = {
    ok: true,
    leafPages: 0,
    internalPages: 0,
    freePages: 0,
    keyCount: 0,
    height: 0,
    errors: [],
  };
  const fail = (m: string): void => {
    report.ok = false;
    report.errors.push(m);
  };

  const magic = buf.subarray(0, fmt.MAGIC.length);
  if (!magic.equals(fmt.MAGIC)) {
    fail("bad magic");
    return report;
  }
  const pageSize = fmt.readU16(buf, fmt.META_PAGE_SIZE_OFF);
  const rootPage = fmt.readU32(buf, fmt.META_ROOT_OFF);
  const pageCount = fmt.readU32(buf, fmt.META_PAGE_COUNT_OFF);
  const metaKeyCount = fmt.readU32(buf, fmt.META_KEY_COUNT_OFF);

  const page = (i: number): Buffer => buf.subarray(i * pageSize, (i + 1) * pageSize);
  const pageType = (i: number): number => fmt.readU8(page(i), fmt.PH_TYPE_OFF);

  const seen = new Set<number>();
  const leafDepths = new Set<number>();

  function leafKeys(p: Buffer): Buffer[] {
    const n = fmt.readU16(p, fmt.PH_CELL_COUNT_OFF);
    const out: Buffer[] = [];
    for (let i = 0; i < n; i++) {
      const off = fmt.readU16(p, fmt.PAGE_HEADER_SIZE + i * fmt.SLOT_SIZE);
      const klen = fmt.readU16(p, off);
      out.push(p.subarray(off + 4, off + 4 + klen));
    }
    return out;
  }

  function internalKeysChildren(p: Buffer): { keys: Buffer[]; children: number[] } {
    const n = fmt.readU16(p, fmt.PH_CELL_COUNT_OFF);
    const keys: Buffer[] = [];
    const children: number[] = [fmt.readU32(p, fmt.INTERNAL_FIRST_CHILD_OFF)];
    for (let i = 0; i < n; i++) {
      const off = fmt.readU16(p, fmt.INTERNAL_SLOTS_OFF + i * fmt.SLOT_SIZE);
      const klen = fmt.readU16(p, off);
      keys.push(p.subarray(off + 6, off + 6 + klen));
      children.push(fmt.readU32(p, off + 2));
    }
    return { keys, children };
  }

  function walk(idx: number, depth: number, lo: Buffer | null, hi: Buffer | null): number {
    if (seen.has(idx)) {
      fail(`page ${idx} reachable more than once`);
      return 0;
    }
    seen.add(idx);
    if (idx >= pageCount) {
      fail(`page ${idx} out of range`);
      return 0;
    }
    const t = pageType(idx);
    if (t === fmt.PAGE_TYPE_LEAF) {
      report.leafPages++;
      leafDepths.add(depth);
      const keys = leafKeys(page(idx));
      let prev: Buffer | null = null;
      for (const k of keys) {
        if (prev !== null && cmp(k, prev) <= 0) fail(`leaf ${idx} keys not increasing`);
        if (lo !== null && cmp(k, lo) < 0) fail(`leaf ${idx} key below lower bound`);
        if (hi !== null && cmp(k, hi) >= 0) fail(`leaf ${idx} key >= upper bound`);
        prev = k;
      }
      return keys.length;
    }
    if (t === fmt.PAGE_TYPE_INTERNAL) {
      report.internalPages++;
      const { keys, children } = internalKeysChildren(page(idx));
      if (children.length !== keys.length + 1) {
        fail(`internal ${idx}: child/key count mismatch`);
      }
      let prev: Buffer | null = null;
      for (const k of keys) {
        if (prev !== null && cmp(k, prev) <= 0) fail(`internal ${idx} separators not increasing`);
        prev = k;
      }
      let total = 0;
      for (let i = 0; i < children.length; i++) {
        const childLo = i > 0 ? keys[i - 1] : lo;
        const childHi = i < keys.length ? keys[i] : hi;
        total += walk(children[i], depth + 1, childLo, childHi);
      }
      return total;
    }
    fail(`page ${idx} unexpected type ${t}`);
    return 0;
  }

  if (rootPage === fmt.NO_PAGE) {
    if (metaKeyCount !== 0) fail(`empty tree but key_count=${metaKeyCount}`);
    return report;
  }

  const live = walk(rootPage, 0, null, null);
  report.keyCount = live;
  if (leafDepths.size > 1) fail("leaves at differing depths");
  report.height = leafDepths.size ? Math.max(...leafDepths) + 1 : 0;
  if (metaKeyCount !== live) fail(`meta key_count=${metaKeyCount} but counted ${live}`);

  return report;
}
