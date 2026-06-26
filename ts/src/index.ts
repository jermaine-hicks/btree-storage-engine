/**
 * btreedb-reader: a read-only TypeScript reader for the btreedb on-disk format.
 */

export { BTreeReader } from "./reader.js";
export type { Entry, Meta } from "./reader.js";
export { verifyFile, verifyBuffer } from "./verify.js";
export type { VerifyReport } from "./verify.js";
export * as format from "./format.js";
