import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import type { EmailStatus } from "./labels";
import {
  draftBody,
  emailDomain,
  isSendableAddress,
  pickRecipient,
  sendCheck,
  sendConfirmed,
  SIGN_OFF,
  withSignOff,
  wordCount,
} from "./outreach";

describe("sign-off", () => {
  it("matches the agent's SIGN_OFF", () => {
    const models = readFileSync(fileURLToPath(new URL("../../../agent/core/models.py", import.meta.url)), "utf8");
    const python = models.match(/^SIGN_OFF = "(.*)"$/m)?.[1];
    expect(python?.replace(/\\n/g, "\n")).toBe(SIGN_OFF);
  });

  it("splits it off a stored draft and puts it back", () => {
    const stored = `Hi Dana,\n\nWorth a quick look?\n\n${SIGN_OFF}`;
    expect(draftBody(stored)).toBe("Hi Dana,\n\nWorth a quick look?");
    expect(withSignOff(draftBody(stored))).toBe(stored);
    expect(withSignOff("  edited text \r\n")).toBe(`edited text\n\n${SIGN_OFF}`);
  });

  it("leaves a draft without the sign-off alone", () => {
    expect(draftBody("Just text\n")).toBe("Just text");
    expect(draftBody(null)).toBe("");
  });
});

it("counts words", () => {
  expect(wordCount("  Hi Dana,\n\nworth a   look? ")).toBe(5);
  expect(wordCount("")).toBe(0);
});

describe("sending", () => {
  const contact = (id: string, email: string | null, is_primary = false) => ({
    id,
    full_name: null,
    email,
    email_status: "valid" as const,
    is_primary,
  });

  it("picks the draft's contact, then the primary, then any with an email", () => {
    const contacts = [contact("a", "a@x.com", true), contact("b", "b@x.com"), contact("c", null)];
    expect(pickRecipient(contacts, "b")?.id).toBe("b");
    expect(pickRecipient(contacts, "c")?.id).toBe("a");
    expect(pickRecipient(contacts, null)?.id).toBe("a");
    expect(pickRecipient([contact("a", "  "), contact("b", "b@x.com")], null)?.id).toBe("b");
    expect(pickRecipient([contact("c", null, true)], "c")).toBeNull();
  });

  it("checks the email status", () => {
    const to = (email_status: EmailStatus) => ({ email: "dana@acme.com", email_status });
    expect(sendCheck(to("valid"))).toBeNull();
    expect(sendCheck(to("catch_all"))).toBeNull();
    expect(sendCheck(to("risky"))?.kind).toBe("confirm");
    expect(sendCheck(to("unverified"))?.kind).toBe("confirm");
    expect(sendCheck(to("risky"), true)).toBeNull();
    expect(sendCheck(to("unverified"), true)).toBeNull();
    expect(sendCheck(to("invalid"))?.kind).toBe("blocked");
    expect(sendCheck(to("invalid"), true)?.kind).toBe("blocked");
    expect(sendCheck(null, true)?.kind).toBe("blocked");
    expect(sendCheck({ email: null, email_status: "valid" })?.kind).toBe("blocked");
  });

  it("takes the domain of an address", () => {
    expect(emailDomain(" Dana@Acme.COM ")).toBe("acme.com");
  });
});

it("knows when a provider confirmed a send", () => {
  const row = (sent_via: string | null, message: string | null, contact: string | null) => ({
    sent_via,
    provider_message_id: message,
    provider_contact_id: contact,
  });
  expect(sendConfirmed(row("gmail", "m1", null))).toBe(true);
  expect(sendConfirmed(row("gmail", null, null))).toBe(false);
  expect(sendConfirmed(row("apollo", null, "c1"))).toBe(true);
  expect(sendConfirmed(row("apollo", null, null))).toBe(false);
  expect(sendConfirmed(row(null, null, null))).toBe(true);
});

it("accepts only plain addresses", () => {
  expect(isSendableAddress("dana.o'neil+x@acme.co.uk")).toBe(true);
  for (const bad of ["Dana <dana@acme.com>", "a@b.com,c@d.com", "a b@c.com", "a@b", "a@b.com)"]) {
    expect(isSendableAddress(bad)).toBe(false);
  }
});
