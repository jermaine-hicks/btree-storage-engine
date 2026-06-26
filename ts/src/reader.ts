/**
 * Read-only reader for btreedb database files.
 *
 * Opens a file produced by the Python engine, parses the meta page, and walks
 * the B+-tree to support:
 *   - point lookups (`get`)
 *   - full ordered iteration (`entries`, via the leaf next-pointer chain)
 *   - ordered range scans (`range`)
 *
 * The reader never mutates the file. It reads the whole file into memory on
 * open (these are training-scale databases); a production reader would page in
 * on demand, but the parsing logic would be identical.
 */

import { closeSync, openSync, readSync, statSync } from "node:fs";

import * as fmt from "./format.js";

export interface Meta {
  pageSize: number;
  rootPage: number;
  pageCount: number;
  freeListHead: number;
  keyCount: number;
  treeHeight: number;
}

export type Entry = [Buffer, Buffer];

function compareBytes(a: Buffer, b: Buffer): number {
  return Buffer.compare(a, b);
}

export class BTreeReader {
  private readonly buf: Buffer;
  readonly meta: Meta;

  private constructor(buf: Buffer, meta: Meta) {
    this.buf = buf;
    this.meta = meta;
  }

  /** Open a database file and parse its meta page. */
  static open(path: string): BTreeReader {
    const fd = openSync(path, "r");
    try {
      const size = statSync(path).size;
      const buf = Buffer.allocUnsafe(size);
      let read = 0;
      while (read < size) {
        const n = readSync(fd, buf, read, size - read, read);
        if (n === 0) break;
        read += n;
      }
      const meta = BTreeReader.parseMeta(buf);
      return new BTreeReader(buf, meta);
    } finally {
      closeSync(fd);
    }
  }

  private static parseMeta(buf: Buffer): Meta {
    const magic = buf.subarray(0, fmt.MAGIC.length);
    if (!magic.equals(fmt.MAGIC)) {
      throw new Error("not a btreedb file: bad magic");
    }
    return {
      pageSize: fmt.readU16(buf, fmt.META_PAGE_SIZE_OFF),
      rootPage: fmt.readU32(buf, fmt.META_ROOT_OFF),
      pageCount: fmt.readU32(buf, fmt.META_PAGE_COUNT_OFF),
      freeListHead: fmt.readU32(buf, fmt.META_FREE_HEAD_OFF),
      keyCount: fmt.readU32(buf, fmt.META_KEY_COUNT_OFF),
      treeHeight: fmt.readU8(buf, fmt.META_HEIGHT_OFF),
    };
  }

  private page(index: number): Buffer {
    const start = index * this.meta.pageSize;
    return this.buf.subarray(start, start + this.meta.pageSize);
  }

  private pageType(index: number): number {
    return fmt.readU8(this.page(index), fmt.PH_TYPE_OFF);
  }

  // ------------------------------------------------------------ leaf access

  private leafCellCount(page: Buffer): number {
    return fmt.readU16(page, fmt.PH_CELL_COUNT_OFF);
  }

  private leafNext(page: Buffer): number {
    return fmt.readU32(page, fmt.PH_NEXT_LEAF_OFF);
  }

  private leafSlotOffset(page: Buffer, i: number): number {
    return fmt.readU16(page, fmt.PAGE_HEADER_SIZE + i * fmt.SLOT_SIZE);
  }

  private leafCell(page: Buffer, slotIndex: number): Entry {
    const off = this.leafSlotOffset(page, slotIndex);
    const klen = fmt.readU16(page, off);
    const vlen = fmt.readU16(page, off + 2);
    const kstart = off + 4;
    const key = Buffer.from(page.subarray(kstart, kstart + klen));
    const value = Buffer.from(page.subarray(kstart + klen, kstart + klen + vlen));
    return [key, value];
  }

  private leafKey(page: Buffer, slotIndex: number): Buffer {
    const off = this.leafSlotOffset(page, slotIndex);
    const klen = fmt.readU16(page, off);
    const kstart = off + 4;
    return page.subarray(kstart, kstart + klen);
  }

  // -------------------------------------------------------- internal access

  private internalCellCount(page: Buffer): number {
    return fmt.readU16(page, fmt.PH_CELL_COUNT_OFF);
  }

  private internalFirstChild(page: Buffer): number {
    return fmt.readU32(page, fmt.INTERNAL_FIRST_CHILD_OFF);
  }

  private internalSlotOffset(page: Buffer, i: number): number {
    return fmt.readU16(page, fmt.INTERNAL_SLOTS_OFF + i * fmt.SLOT_SIZE);
  }

  private internalKey(page: Buffer, i: number): Buffer {
    const off = this.internalSlotOffset(page, i);
    const klen = fmt.readU16(page, off);
    return page.subarray(off + 6, off + 6 + klen);
  }

  private internalChild(page: Buffer, i: number): number {
    // child i in [0, cellCount]; 0 == first child.
    if (i === 0) return this.internalFirstChild(page);
    const off = this.internalSlotOffset(page, i - 1);
    return fmt.readU32(page, off + 2);
  }

  /** Index of the child pointer to descend into for `key`. */
  private childIndexFor(page: Buffer, key: Buffer): number {
    const n = this.internalCellCount(page);
    let lo = 0;
    let hi = n;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (compareBytes(this.internalKey(page, mid), key) <= 0) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    return lo;
  }

  // ------------------------------------------------------------- public API

  /** Point lookup. Returns the value buffer or null. */
  get(key: Buffer | string): Buffer | null {
    const k = typeof key === "string" ? Buffer.from(key, "utf-8") : key;
    if (this.meta.rootPage === fmt.NO_PAGE) return null;
    let idx = this.meta.rootPage;
    while (this.pageType(idx) === fmt.PAGE_TYPE_INTERNAL) {
      const page = this.page(idx);
      idx = this.internalChild(page, this.childIndexFor(page, k));
    }
    const leaf = this.page(idx);
    return this.leafGet(leaf, k);
  }

  private leafGet(page: Buffer, key: Buffer): Buffer | null {
    let lo = 0;
    let hi = this.leafCellCount(page);
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      const cmp = compareBytes(this.leafKey(page, mid), key);
      if (cmp < 0) lo = mid + 1;
      else if (cmp > 0) hi = mid;
      else return this.leafCell(page, mid)[1];
    }
    return null;
  }

  private leftmostLeaf(): number {
    let idx = this.meta.rootPage;
    while (this.pageType(idx) === fmt.PAGE_TYPE_INTERNAL) {
      idx = this.internalFirstChild(this.page(idx));
    }
    return idx;
  }

  /** Full ordered iteration over every (key, value) pair. */
  *entries(): IterableIterator<Entry> {
    if (this.meta.rootPage === fmt.NO_PAGE || this.meta.keyCount === 0) return;
    let idx = this.leftmostLeaf();
    while (idx !== fmt.NO_PAGE) {
      const page = this.page(idx);
      const n = this.leafCellCount(page);
      for (let i = 0; i < n; i++) {
        yield this.leafCell(page, i);
      }
      idx = this.leafNext(page);
    }
  }

  /** Ordered scan of keys in [start, end). Pass null for an unbounded side. */
  *range(
    start: Buffer | string | null = null,
    end: Buffer | string | null = null,
  ): IterableIterator<Entry> {
    if (this.meta.rootPage === fmt.NO_PAGE || this.meta.keyCount === 0) return;
    const s = start == null ? null : typeof start === "string" ? Buffer.from(start, "utf-8") : start;
    const e = end == null ? null : typeof end === "string" ? Buffer.from(end, "utf-8") : end;

    let idx: number;
    if (s === null) {
      idx = this.leftmostLeaf();
    } else {
      idx = this.meta.rootPage;
      while (this.pageType(idx) === fmt.PAGE_TYPE_INTERNAL) {
        const page = this.page(idx);
        idx = this.internalChild(page, this.childIndexFor(page, s));
      }
    }

    while (idx !== fmt.NO_PAGE) {
      const page = this.page(idx);
      const n = this.leafCellCount(page);
      for (let i = 0; i < n; i++) {
        const [k, v] = this.leafCell(page, i);
        if (s !== null && compareBytes(k, s) < 0) continue;
        if (e !== null && compareBytes(k, e) >= 0) return;
        yield [k, v];
      }
      idx = this.leafNext(page);
    }
  }

  /** Convenience: collect all entries as decoded UTF-8 string pairs. */
  toStringEntries(): Array<[string, string]> {
    const out: Array<[string, string]> = [];
    for (const [k, v] of this.entries()) {
      out.push([k.toString("utf-8"), v.toString("utf-8")]);
    }
    return out;
  }

  // ----------------------------------------------------------- introspection

  /** Walk every page and return a structural summary (used by the CLI dump). */
  describePages(): string[] {
    const lines: string[] = [];
    for (let idx = 0; idx < this.meta.pageCount; idx++) {
      if (idx === 0) {
        lines.push(`[page 0] META`);
        continue;
      }
      const page = this.page(idx);
      const t = fmt.readU8(page, fmt.PH_TYPE_OFF);
      if (t === fmt.PAGE_TYPE_LEAF) {
        const n = this.leafCellCount(page);
        const keys: string[] = [];
        for (let i = 0; i < n; i++) keys.push(this.leafKey(page, i).toString("utf-8"));
        lines.push(`[page ${idx}] LEAF cells=${n} next=${this.leafNext(page)} keys=[${keys.join(", ")}]`);
      } else if (t === fmt.PAGE_TYPE_INTERNAL) {
        const n = this.internalCellCount(page);
        const keys: string[] = [];
        for (let i = 0; i < n; i++) keys.push(this.internalKey(page, i).toString("utf-8"));
        const children: number[] = [];
        for (let i = 0; i <= n; i++) children.push(this.internalChild(page, i));
        lines.push(`[page ${idx}] INTERNAL keys=[${keys.join(", ")}] children=[${children.join(", ")}]`);
      } else if (t === fmt.PAGE_TYPE_FREE) {
        lines.push(`[page ${idx}] FREE`);
      } else {
        lines.push(`[page ${idx}] UNKNOWN type=${t}`);
      }
    }
    return lines;
  }
}
