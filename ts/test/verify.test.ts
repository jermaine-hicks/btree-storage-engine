import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { describe, expect, it } from "vitest";

import { verifyBuffer, verifyFile } from "../src/verify.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const FIXTURES = join(__dirname, "..", "..", "fixtures");

const FILES = ["small.db", "multilevel.db", "withdeletes.db"];

describe("verifyFile", () => {
  for (const f of FILES) {
    it(`${f} passes all structural invariants`, () => {
      const r = verifyFile(join(FIXTURES, f));
      expect(r.errors).toEqual([]);
      expect(r.ok).toBe(true);
    });
  }

  it("multilevel.db is height-balanced with internal nodes", () => {
    const r = verifyFile(join(FIXTURES, "multilevel.db"));
    expect(r.internalPages).toBeGreaterThan(0);
    expect(r.height).toBeGreaterThanOrEqual(2);
    expect(r.keyCount).toBe(500);
  });
});

describe("verifyBuffer detects corruption", () => {
  it("flags a leaf with swapped (out-of-order) slots", () => {
    const buf = readFileSync(join(FIXTURES, "multilevel.db"));
    const copy = Buffer.from(buf);
    const pageSize = copy.readUInt16LE(6);
    // The leftmost leaf is reached by following first-child pointers; but for a
    // corruption smoke-test it's enough to scribble a clearly invalid key
    // length into some leaf page so a bound/ordering check trips. We corrupt
    // page 1's first slot's key bytes region by zeroing its key length's
    // ordering guarantee: simplest is to swap two slot offsets on a leaf page.
    // Find a leaf page (type 1).
    let leafIdx = -1;
    const pageCount = copy.readUInt32LE(12);
    for (let i = 1; i < pageCount; i++) {
      if (copy.readUInt8(i * pageSize) === 1 && copy.readUInt16LE(i * pageSize + 2) >= 2) {
        leafIdx = i;
        break;
      }
    }
    expect(leafIdx).toBeGreaterThan(0);
    const base = leafIdx * pageSize + 8; // PAGE_HEADER_SIZE
    const s0 = copy.readUInt16LE(base);
    const s1 = copy.readUInt16LE(base + 2);
    copy.writeUInt16LE(s1, base);
    copy.writeUInt16LE(s0, base + 2);
    const r = verifyBuffer(copy);
    expect(r.ok).toBe(false);
    expect(r.errors.length).toBeGreaterThan(0);
  });

  it("rejects bad magic", () => {
    const bad = Buffer.alloc(4096);
    bad.write("NOPE!!", 0, "ascii");
    const r = verifyBuffer(bad);
    expect(r.ok).toBe(false);
    expect(r.errors).toContain("bad magic");
  });
});
