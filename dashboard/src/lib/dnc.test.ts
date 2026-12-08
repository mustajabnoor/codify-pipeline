import { describe, expect, it } from "vitest";

import { matchFilter, normalizeDomain, parseEntry } from "./dnc";

describe("parseEntry", () => {
  it.each([
    ["Jane@Acme.com", { email: "jane@acme.com" }],
    ["  mailto:jane@acme.com ", { email: "jane@acme.com" }],
    ["acme.com", { domain: "acme.com" }],
    ["WWW.Acme.com", { domain: "acme.com" }],
    ["https://www.acme.com/about?x=1", { domain: "acme.com" }],
    ["http://shop.acme.co.uk:8080/", { domain: "shop.acme.co.uk" }],
    ["acme.myshopify.com", { domain: "acme.myshopify.com" }],
  ])("%s", (input, target) => {
    expect(parseEntry(input)).toEqual({ ok: true, target });
  });

  it.each([
    ["", "Enter an email address or a domain."],
    ["jane@", "isn't a valid email address"],
    ["Jane Doe <jane@acme.com>", "isn't a valid email address"],
    ["acme", "isn't a valid domain"],
    ["not a domain.com", "isn't a valid domain"],
    ["gmail.com", "is an email provider"],
    ["https://www.outlook.com", "is an email provider"],
  ])("refuses %j", (input, error) => {
    const parsed = parseEntry(input);
    expect(parsed.ok).toBe(false);
    if (!parsed.ok) expect(parsed.error).toContain(error);
  });

  it("allows an address at an email provider", () => {
    expect(parseEntry("someone@gmail.com")).toEqual({ ok: true, target: { email: "someone@gmail.com" } });
  });
});

describe("normalizeDomain", () => {
  it("matches the table's check (lowercase, no www., no path, port or spaces)", () => {
    expect(normalizeDomain("HTTPS://WWW.Example.ORG./x")).toBe("example.org");
    expect(normalizeDomain("ftp://")).toBeNull();
  });
});

describe("matchFilter", () => {
  it("checks each address, its domain and each domain", () => {
    expect(matchFilter(["Jane@Acme.com", "jane@acme.com"], ["acme.com", "beta.io"])).toBe(
      "email.eq.jane@acme.com,domain.eq.acme.com,domain.eq.beta.io",
    );
  });

  it("leaves out values with a meaning in a PostgREST filter", () => {
    expect(matchFilter(["a,b@x.com", "x)@y.com"], ["evil.com,email.neq.x", "(x)"])).toBeNull();
    expect(matchFilter([], [])).toBeNull();
  });
});
