import { describe, expect, it } from "vitest";

import { secretMatches } from "./send-queue-auth";

const secret = "a".repeat(64);

describe("secretMatches", () => {
  it("accepts the configured secret", () => {
    expect(secretMatches(secret, secret)).toBe(true);
  });

  it.each([
    ["wrong secret", secret, "b".repeat(64)],
    ["no header", secret, null],
    ["empty header", secret, ""],
    ["not configured", undefined, secret],
    ["too short", "short", "short"],
  ])("refuses: %s", (_, expected, given) => {
    expect(secretMatches(expected, given)).toBe(false);
  });
});
