import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { cleanKeyValue, KEY_NAMES, KEY_SECTIONS } from "./integrations";

const MIGRATIONS = fileURLToPath(new URL("../../../supabase/migrations", import.meta.url));

/** Keys seeded into public.integration_keys by the migrations. */
function migrationKeys(): string[] {
  const keys: string[] = [];
  for (const file of readdirSync(MIGRATIONS).sort()) {
    const sql = readFileSync(join(MIGRATIONS, file), "utf8");
    for (const block of sql.matchAll(/insert into public\.integration_keys \(key\) values([^;]+);/g)) {
      keys.push(...[...block[1].matchAll(/\('([a-z0-9_]+)'\)/g)].map((m) => m[1]));
    }
  }
  return keys;
}

describe("KEY_SECTIONS", () => {
  it("lists exactly the keys the migrations create", () => {
    expect([...KEY_NAMES].sort()).toEqual(migrationKeys().sort());
  });
  it("lists each key once", () => {
    const all = KEY_SECTIONS.flatMap((s) => s.fields.map((f) => f.key));
    expect(all.length).toBe(KEY_NAMES.size);
  });
});

describe("cleanKeyValue", () => {
  it("trims and accepts a key", () => {
    expect(cleanKeyValue("  abc123  ")).toEqual({ value: "abc123" });
  });
  it("refuses blank, overlong and multi-line values", () => {
    expect(cleanKeyValue("   ")).toHaveProperty("error");
    expect(cleanKeyValue(42)).toHaveProperty("error");
    expect(cleanKeyValue("x".repeat(4097))).toHaveProperty("error");
    expect(cleanKeyValue("abc\ndef")).toHaveProperty("error");
  });
});
