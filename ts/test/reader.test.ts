import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { describe, expect, it } from "vitest";

import { BTreeReader } from "../src/reader.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const FIXTURES = join(__dirname, "..", "..", "fixtures");

interface ManifestEntry {
  file: string;
  page_size: number;
  count: number;
  entries: [string, string][];
}

const manifest: ManifestEntry[] = JSON.parse(
  readFileSync(join(FIXTURES, "manifest.json"), "utf-8"),
);

describe("manifest fixtures", () => {
  it("loaded a manifest with multiple fixtures", () => {
    expect(manifest.length).toBeGreaterThanOrEqual(3);
  });

  for (const fx of manifest) {
    describe(fx.file, () => {
      const path = join(FIXTURES, fx.file);

      it("meta matches manifest", () => {
        const r = BTreeReader.open(path);
        expect(r.meta.pageSize).toBe(fx.page_size);
        expect(r.meta.keyCount).toBe(fx.count);
      });

      it("ordered entries match the Python-written contents exactly", () => {
        const r = BTreeReader.open(path);
        const got = r.toStringEntries();
        expect(got).toEqual(fx.entries);
      });

      it("entries come out in sorted key order", () => {
        const r = BTreeReader.open(path);
        const keys = [...r.entries()].map(([k]) => k.toString("utf-8"));
        const sorted = [...keys].sort();
        expect(keys).toEqual(sorted);
      });

      it("point lookups return identical values for every key", () => {
        const r = BTreeReader.open(path);
        for (const [k, v] of fx.entries) {
          const got = r.get(k);
          expect(got).not.toBeNull();
          expect(got!.toString("utf-8")).toBe(v);
        }
      });

      it("lookups for absent keys return null", () => {
        const r = BTreeReader.open(path);
        expect(r.get("__definitely_absent_key__")).toBeNull();
      });
    });
  }
});

describe("range scans", () => {
  it("returns the half-open interval [start, end)", () => {
    const r = BTreeReader.open(join(FIXTURES, "multilevel.db"));
    const got = [...r.range("key00010", "key00020")].map(([k]) => k.toString("utf-8"));
    const expected = [];
    for (let i = 10; i < 20; i++) expected.push(`key${String(i).padStart(5, "0")}`);
    expect(got).toEqual(expected);
  });

  it("unbounded start scans from the beginning", () => {
    const r = BTreeReader.open(join(FIXTURES, "multilevel.db"));
    const got = [...r.range(null, "key00005")].map(([k]) => k.toString("utf-8"));
    expect(got).toEqual(["key00000", "key00001", "key00002", "key00003", "key00004"]);
  });

  it("unbounded end scans to the end", () => {
    const r = BTreeReader.open(join(FIXTURES, "multilevel.db"));
    const got = [...r.range("key00495", null)].map(([k]) => k.toString("utf-8"));
    expect(got).toEqual([
      "key00495",
      "key00496",
      "key00497",
      "key00498",
      "key00499",
    ]);
  });

  it("range total equals full count when fully unbounded", () => {
    const r = BTreeReader.open(join(FIXTURES, "multilevel.db"));
    const count = [...r.range()].length;
    expect(count).toBe(r.meta.keyCount);
  });
});

describe("withdeletes fixture", () => {
  it("does not return deleted keys", () => {
    const r = BTreeReader.open(join(FIXTURES, "withdeletes.db"));
    // even-indexed keys were deleted in the generator.
    expect(r.get("k0000")).toBeNull();
    expect(r.get("k0002")).toBeNull();
    expect(r.get("k0001")).not.toBeNull();
    expect(r.get("k0003")).not.toBeNull();
  });
});

describe("error handling", () => {
  it("rejects a file with bad magic", () => {
    expect(() => BTreeReader.open(join(FIXTURES, "manifest.json"))).toThrow(/magic/);
  });
});

describe("describePages", () => {
  it("produces a structural dump with a META page", () => {
    const r = BTreeReader.open(join(FIXTURES, "small.db"));
    const lines = r.describePages();
    expect(lines[0]).toContain("META");
    expect(lines.some((l) => l.includes("LEAF"))).toBe(true);
  });

  it("multilevel db has internal pages", () => {
    const r = BTreeReader.open(join(FIXTURES, "multilevel.db"));
    const lines = r.describePages();
    expect(lines.some((l) => l.includes("INTERNAL"))).toBe(true);
  });
});
