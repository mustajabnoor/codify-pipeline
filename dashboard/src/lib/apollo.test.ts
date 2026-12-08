import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import {
  addToSequence,
  ApolloError,
  apolloKey,
  ensureFields,
  listEmailAccounts,
  listSequences,
  splitName,
  upsertContact,
} from "./apollo";
import { SendError } from "./sending";

const KEY = "APOLLO-SECRET-KEY";
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

function stubFetch(...answers: (Response | Error)[]) {
  const fetch = vi.fn();
  for (const answer of answers) {
    if (answer instanceof Error) fetch.mockRejectedValueOnce(answer);
    else fetch.mockResolvedValueOnce(answer);
  }
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function failure(promise: Promise<unknown>): Promise<ApolloError> {
  const error = await promise.then(
    () => null,
    (e: unknown) => e,
  );
  expect(error).toBeInstanceOf(ApolloError);
  expect(error).toBeInstanceOf(SendError);
  expect((error as Error).message).not.toContain(KEY);
  return error as ApolloError;
}

afterEach(() => vi.unstubAllGlobals());

it("reads the key from the environment", () => {
  expect(apolloKey({ APOLLO_API_KEY: " k " })).toBe("k");
  expect(apolloKey({})).toBeNull();
});

it("splits names", () => {
  expect(splitName("Dana van Rijn")).toEqual({ first_name: "Dana", last_name: "van Rijn" });
  expect(splitName("Dana")).toEqual({ first_name: "Dana" });
  expect(splitName(null)).toEqual({});
});

describe("listing", () => {
  it("lists sequences that aren't archived, active first", async () => {
    const fetch = stubFetch(
      json(200, {
        emailer_campaigns: [
          { id: "s1", name: "Zeta", active: true, archived: false, num_steps: 3 },
          { id: "s2", name: "Alpha", active: false, archived: false, num_steps: 1 },
          { id: "s3", name: "Old", active: false, archived: true, num_steps: 2 },
        ],
      }),
    );
    expect(await listSequences(KEY)).toEqual([
      { id: "s1", name: "Zeta", active: true, steps: 3 },
      { id: "s2", name: "Alpha", active: false, steps: 1 },
    ]);
    const [url, init] = fetch.mock.calls[0];
    expect(String(url)).toBe("https://api.apollo.io/api/v1/emailer_campaigns/search?per_page=100&page=1");
    expect(init.method).toBe("POST");
    expect(init.headers["x-api-key"]).toBe(KEY);
  });

  it("lists active mailboxes", async () => {
    stubFetch(
      json(200, {
        email_accounts: [
          { id: "a1", email: "Hello@CodifyLabs.org", active: true },
          { id: "a2", email: "old@codifylabs.org", active: false },
        ],
      }),
    );
    expect(await listEmailAccounts(KEY)).toEqual([{ id: "a1", email: "hello@codifylabs.org" }]);
  });
});

describe("ensureFields", () => {
  const existing = json(200, {
    fields: [
      { id: "f1", label: "Codify subject", modality: "contact", source: "custom" },
      { id: "f2", label: "codify body", modality: "contact", source: "custom" },
      { id: "f3", label: "Codify body", modality: "account", source: "custom" },
    ],
  });

  it("finds both fields", async () => {
    const fetch = stubFetch(existing);
    expect(await ensureFields(KEY)).toEqual({ subjectId: "f1", bodyId: "f2" });
    expect(String(fetch.mock.calls[0][0])).toBe("https://api.apollo.io/api/v1/fields?source=custom");
  });

  it("creates the missing ones", async () => {
    const fetch = stubFetch(
      json(200, { fields: [{ id: "f1", label: "Codify subject", modality: "contact" }] }),
      json(200, { typed_custom_fields: [{ id: "f9", name: "Codify body", modality: "contact" }] }),
    );
    expect(await ensureFields(KEY)).toEqual({ subjectId: "f1", bodyId: "f9" });
    const [url, init] = fetch.mock.calls[1];
    expect(String(url)).toBe("https://api.apollo.io/api/v1/fields");
    expect(JSON.parse(init.body)).toEqual({
      label: "Codify body",
      modality: "contact",
      type: "textarea",
      meta: { max_length: 5000 },
    });
  });

  it("only looks when asked not to create", async () => {
    const fetch = stubFetch(json(200, { fields: [] }));
    expect(await ensureFields(KEY, false)).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("upsertContact", () => {
  const input = {
    email: "dana@acme.com",
    fullName: "Dana van Rijn",
    title: "CEO",
    company: "Acme",
    website: "https://acme.com",
    subject: "Your Bubble app",
    body: "Hi Dana,\n\nWorth a quick look?",
  };

  it("creates or updates the contact with the draft in the custom fields", async () => {
    const fetch = stubFetch(json(200, { contact: { id: "c1", custom_field_errors: {} } }));
    expect(await upsertContact(KEY, { subjectId: "f1", bodyId: "f2" }, input)).toBe("c1");
    const [url, init] = fetch.mock.calls[0];
    expect(String(url)).toBe("https://api.apollo.io/api/v1/contacts");
    expect(JSON.parse(init.body)).toEqual({
      email: "dana@acme.com",
      first_name: "Dana",
      last_name: "van Rijn",
      title: "CEO",
      organization_name: "Acme",
      website_url: "https://acme.com",
      typed_custom_fields: { f1: "Your Bubble app", f2: "Hi Dana,\n\nWorth a quick look?" },
      run_dedupe: true,
    });
  });

  it("fails when Apollo doesn't store the fields", async () => {
    stubFetch(json(200, { contact: { id: "c1", custom_field_errors: { f2: "too long" } } }));
    const error = await failure(upsertContact(KEY, { subjectId: "f1", bodyId: "f2" }, input));
    expect(error.maybeSent).toBe(false);
  });

  it("refuses an over-long body before calling Apollo", async () => {
    const fetch = stubFetch();
    await failure(upsertContact(KEY, { subjectId: "f1", bodyId: "f2" }, { ...input, body: "x".repeat(5001) }));
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("addToSequence", () => {
  it("enrolls the contact from the chosen mailbox", async () => {
    const fetch = stubFetch(json(200, { contacts: [{ id: "c1" }], skipped_contact_ids: {} }));
    await addToSequence(KEY, "s1", "c1", "a1");
    const [url, init] = fetch.mock.calls[0];
    const parsed = new URL(String(url));
    expect(parsed.pathname).toBe("/api/v1/emailer_campaigns/s1/add_contact_ids");
    expect([...parsed.searchParams]).toEqual([
      ["emailer_campaign_id", "s1"],
      ["contact_ids[]", "c1"],
      ["send_email_from_email_account_id", "a1"],
      ["sequence_unverified_email", "true"],
    ]);
    expect(init.method).toBe("POST");
  });

  it("explains a skipped contact as a definite failure", async () => {
    stubFetch(json(200, { contacts: [], skipped_contact_ids: { c1: "contacts_active_in_other_campaigns" } }));
    const error = await failure(addToSequence(KEY, "s1", "c1", "a1"));
    expect(error.message).toBe("Not added: the contact is active in another Apollo sequence.");
    expect(error.maybeSent).toBe(false);
  });

  it("treats a lost answer, a server error or a silent answer as maybe enrolled", async () => {
    stubFetch(Object.assign(new Error("timed out"), { name: "TimeoutError" }));
    expect((await failure(addToSequence(KEY, "s1", "c1", "a1"))).maybeSent).toBe(true);
    stubFetch(json(502, { error: "Bad gateway" }));
    expect((await failure(addToSequence(KEY, "s1", "c1", "a1"))).maybeSent).toBe(true);
    stubFetch(json(200, {}));
    expect((await failure(addToSequence(KEY, "s1", "c1", "a1"))).maybeSent).toBe(true);
  });

  it("names the problem for rejected keys, missing scopes and rate limits", async () => {
    stubFetch(
      json(401, {
        error_details: { code: "AUTH.AUTHENTICATION.API_KEY_INVALID", message: "This API key is not valid." },
      }),
    );
    expect((await failure(addToSequence(KEY, "s1", "c1", "a1"))).message).toMatch(/rejected the API key/);
    stubFetch(json(403, { error_details: { code: "AUTH.AUTHORIZATION.ENDPOINT_ACCESS_DENIED" } }));
    const scope = await failure(addToSequence(KEY, "s1", "c1", "a1"));
    expect(scope.message).toMatch(/can't add contacts to sequences/);
    expect(scope.maybeSent).toBe(false);
    stubFetch(json(429, { error_details: { code: "USAGE.RATE_LIMIT.API_RATE_LIMIT_EXCEEDED" } }));
    expect((await failure(addToSequence(KEY, "s1", "c1", "a1"))).message).toMatch(/rate limit/);
  });
});
