/**
 * On-disk format constants and primitive readers for the btreedb file format.
 *
 * This is the TypeScript mirror of `python/btreedb/format.py`. Every constant
 * and offset here MUST match the Python side exactly — the whole point of the
 * reader is cross-language compatibility against files the Python engine wrote.
 *
 * All multi-byte integers are little-endian.
 */

export const MAGIC = Buffer.from("BTRDB1", "ascii"); // 6 bytes
export const DEFAULT_PAGE_SIZE = 4096;

// Meta page (page 0) offsets.
export const META_PAGE_SIZE_OFF = 6;
export const META_ROOT_OFF = 8;
export const META_PAGE_COUNT_OFF = 12;
export const META_FREE_HEAD_OFF = 16;
export const META_KEY_COUNT_OFF = 20;
export const META_HEIGHT_OFF = 24;

// Common page header.
export const PAGE_HEADER_SIZE = 8;
export const PH_TYPE_OFF = 0;
export const PH_FLAGS_OFF = 1;
export const PH_CELL_COUNT_OFF = 2;
export const PH_NEXT_LEAF_OFF = 4;

// Page types.
export const PAGE_TYPE_LEAF = 1;
export const PAGE_TYPE_INTERNAL = 2;
export const PAGE_TYPE_FREE = 3;

export const NO_PAGE = 0xffffffff;

export const SLOT_SIZE = 2;
export const INTERNAL_FIRST_CHILD_OFF = PAGE_HEADER_SIZE; // 8
export const INTERNAL_SLOTS_OFF = PAGE_HEADER_SIZE + 4; // 12

export function readU8(buf: Buffer, off: number): number {
  return buf.readUInt8(off);
}

export function readU16(buf: Buffer, off: number): number {
  return buf.readUInt16LE(off);
}

export function readU32(buf: Buffer, off: number): number {
  return buf.readUInt32LE(off);
}
