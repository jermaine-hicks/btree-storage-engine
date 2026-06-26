#!/usr/bin/env node
/**
 * btreedb-inspect: a read-only CLI to inspect a btreedb database file.
 *
 * Usage:
 *   btreedb-inspect stats <file.db>
 *   btreedb-inspect get   <file.db> <key>
 *   btreedb-inspect scan  <file.db> [--start S] [--end E]
 *   btreedb-inspect dump   <file.db>
 *   btreedb-inspect verify <file.db>
 */

import { BTreeReader } from "./reader.js";
import { verifyFile } from "./verify.js";

function parseFlags(args: string[]): { positional: string[]; flags: Record<string, string> } {
  const positional: string[] = [];
  const flags: Record<string, string> = {};
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a.startsWith("--")) {
      flags[a.slice(2)] = args[++i] ?? "";
    } else {
      positional.push(a);
    }
  }
  return { positional, flags };
}

function cmdStats(file: string): number {
  const r = BTreeReader.open(file);
  const m = r.meta;
  process.stdout.write(
    [
      `path:        ${file}`,
      `page_size:   ${m.pageSize}`,
      `page_count:  ${m.pageCount}`,
      `root_page:   ${m.rootPage}`,
      `tree_height: ${m.treeHeight}`,
      `key_count:   ${m.keyCount}`,
      `free_head:   ${m.freeListHead}`,
    ].join("\n") + "\n",
  );
  return 0;
}

function cmdGet(file: string, key: string): number {
  const r = BTreeReader.open(file);
  const v = r.get(key);
  if (v === null) {
    process.stderr.write("(not found)\n");
    return 1;
  }
  process.stdout.write(v.toString("utf-8") + "\n");
  return 0;
}

function cmdScan(file: string, start: string | null, end: string | null): number {
  const r = BTreeReader.open(file);
  for (const [k, v] of r.range(start, end)) {
    process.stdout.write(`${k.toString("utf-8")}\t${v.toString("utf-8")}\n`);
  }
  return 0;
}

function cmdDump(file: string): number {
  const r = BTreeReader.open(file);
  const m = r.meta;
  process.stdout.write(
    `== ${file} | page_size=${m.pageSize} root=${m.rootPage} height=${m.treeHeight} keys=${m.keyCount} ==\n`,
  );
  for (const line of r.describePages()) process.stdout.write(line + "\n");
  return 0;
}

function cmdVerify(file: string): number {
  const r = verifyFile(file);
  process.stdout.write(
    [
      `ok:        ${r.ok}`,
      `leaves:    ${r.leafPages}`,
      `internals: ${r.internalPages}`,
      `height:    ${r.height}`,
      `keys:      ${r.keyCount}`,
    ].join("\n") + "\n",
  );
  for (const e of r.errors) process.stderr.write(`  ERROR: ${e}\n`);
  return r.ok ? 0 : 1;
}

function main(argv: string[]): number {
  const [cmd, ...rest] = argv;
  const { positional, flags } = parseFlags(rest);
  const file = positional[0];
  if (!cmd || !file) {
    process.stderr.write("usage: btreedb-inspect <stats|get|scan|dump> <file.db> [...]\n");
    return 2;
  }
  switch (cmd) {
    case "stats":
      return cmdStats(file);
    case "get":
      return cmdGet(file, positional[1] ?? "");
    case "scan":
      return cmdScan(file, flags.start ?? null, flags.end ?? null);
    case "dump":
      return cmdDump(file);
    case "verify":
      return cmdVerify(file);
    default:
      process.stderr.write(`unknown command: ${cmd}\n`);
      return 2;
  }
}

process.exit(main(process.argv.slice(2)));
