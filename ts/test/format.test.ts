import { describe, expect, it } from "vitest";

import * as fmt from "../src/format.js";

describe("format constants mirror the Python side", () => {
  it("magic is BTRDB1 (6 bytes)", () => {
    expect(fmt.MAGIC.toString("ascii")).toBe("BTRDB1");
    expect(fmt.MAGIC.length).toBe(6);
  });

  it("header layout offsets are stable", () => {
    expect(fmt.PAGE_HEADER_SIZE).toBe(8);
    expect(fmt.INTERNAL_FIRST_CHILD_OFF).toBe(8);
    expect(fmt.INTERNAL_SLOTS_OFF).toBe(12);
    expect(fmt.NO_PAGE).toBe(0xffffffff);
  });

  it("little-endian readers decode correctly", () => {
    const buf = Buffer.from([0x01, 0x00, 0x40, 0x9c, 0x00, 0x00]);
    expect(fmt.readU16(buf, 0)).toBe(1);
    expect(fmt.readU32(buf, 2)).toBe(0x00009c40);
    expect(fmt.readU8(buf, 0)).toBe(1);
  });
});
