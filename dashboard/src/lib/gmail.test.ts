import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import { buildMessage, type GmailConfig, gmailConfig, GmailError, sendGmail } from "./gmail";
import { SIGN_OFF, withSignOff } from "./outreach";

const CONFIG: GmailConfig = {
  clientId: "client-id",
  clientSecret: "SECRET-abc",
  refreshToken: "REFRESH-xyz",
  sender: "hello@codifylabs.org",
  senderName: "Mustajab Noor",
};

/** Headers and decoded body of a raw message. */
function decode(raw: string) {
  const text = Buffer.from(raw, "base64url").toString("utf8");
  const [head, body] = text.split("\r\n\r\n");
  const headers = Object.fromEntries(
    head.split("\r\n").map((line) => [line.slice(0, line.indexOf(":")), line.slice(line.indexOf(":") + 2)]),
  );
  return { text, headers, body: Buffer.from(body.replace(/\r\n/g, ""), "base64").toString("utf8") };
}

const message = {
  fromName: "Mustajab Noor",
  from: "hello@codifylabs.org",
  to: "dana@acme.com",
  subject: "Your Bubble app",
  body: withSignOff("Hi Dana,\n\nSaw the post about Stripe checkout. Worth a quick look?"),
};

describe("buildMessage", () => {
  it("builds a plain-text email with an unsubscribe header", () => {
    const { text, headers, body } = decode(buildMessage(message));
    expect(headers).toMatchObject({
      From: "Mustajab Noor <hello@codifylabs.org>",
      To: "dana@acme.com",
      Subject: "Your Bubble app",
      "List-Unsubscribe": "<mailto:hello@codifylabs.org?subject=unsubscribe>",
      "Content-Type": "text/plain; charset=UTF-8",
      "Content-Transfer-Encoding": "base64",
    });
    expect(body).toBe(message.body.replace(/\n/g, "\r\n"));
    expect(body.endsWith(SIGN_OFF.replace(/\n/g, "\r\n"))).toBe(true);
    expect(text.split("\r\n").every((line) => line.length <= 998)).toBe(true);
  });

  it("encodes non-ASCII subjects and names", () => {
    const { headers } = decode(buildMessage({ ...message, fromName: "Mustajab — Codify", subject: "Café app — quick look?" }));
    expect(headers.Subject).toMatch(/^=\?UTF-8\?B\?.+\?=$/);
    expect(Buffer.from(headers.Subject.slice(10, -2), "base64").toString("utf8")).toBe("Café app — quick look?");
    expect(headers.From).toMatch(/^=\?UTF-8\?B\?.+\?= <hello@codifylabs.org>$/);
  });

  it("quotes names with address characters", () => {
    expect(decode(buildMessage({ ...message, fromName: "Codify Labs, Inc." })).headers.From).toBe(
      '"Codify Labs, Inc." <hello@codifylabs.org>',
    );
  });

  it("rejects header injection and bad addresses", () => {
    expect(() => buildMessage({ ...message, subject: "Hi\r\nBcc: x@evil.com" })).toThrow(GmailError);
    expect(() => buildMessage({ ...message, to: "dana@acme.com\nBcc: x@evil.com" })).toThrow(GmailError);
    expect(() => buildMessage({ ...message, to: "dana@acme.com,x@evil.com" })).toThrow(/recipient/);
    expect(() => buildMessage({ ...message, to: "Dana <dana@acme.com>" })).toThrow(/recipient/);
    expect(() => buildMessage({ ...message, subject: "  " })).toThrow(/subject/);
  });
});

describe("gmailConfig", () => {
  const env = {
    GMAIL_CLIENT_ID: "id",
    GMAIL_CLIENT_SECRET: "secret",
    GMAIL_REFRESH_TOKEN: "token",
    GMAIL_SENDER: " Hello@CodifyLabs.org ",
    GMAIL_SENDER_NAME: "Mustajab Noor",
  };

  it("reads every setting", () => {
    expect(gmailConfig(env)).toEqual({
      clientId: "id",
      clientSecret: "secret",
      refreshToken: "token",
      sender: "hello@codifylabs.org",
      senderName: "Mustajab Noor",
    });
  });

  it("is null when any is missing", () => {
    expect(gmailConfig({ ...env, GMAIL_REFRESH_TOKEN: "" })).toBeNull();
    expect(gmailConfig({})).toBeNull();
  });
});

describe("sendGmail", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(...answers: (Response | Error)[]) {
    const fetch = vi.fn();
    for (const answer of answers) {
      if (answer instanceof Error) fetch.mockRejectedValueOnce(answer);
      else fetch.mockResolvedValueOnce(answer);
    }
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }
  const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
  const token = () => json(200, { access_token: "ya29.access", expires_in: 3599 });

  async function failure(promise: Promise<unknown>): Promise<GmailError> {
    const error = await promise.then(
      () => null,
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(GmailError);
    const message = (error as GmailError).message;
    expect(message).not.toContain(CONFIG.refreshToken);
    expect(message).not.toContain(CONFIG.clientSecret);
    expect(message).not.toContain("ya29");
    return error as GmailError;
  }

  it("exchanges the refresh token, then sends", async () => {
    const fetch = stubFetch(token(), json(200, { id: "m1", threadId: "t1", labelIds: ["SENT"] }));
    expect(await sendGmail(CONFIG, "cmF3")).toEqual({ id: "m1", threadId: "t1" });

    const [tokenUrl, tokenInit] = fetch.mock.calls[0];
    expect(tokenUrl).toBe("https://oauth2.googleapis.com/token");
    expect(Object.fromEntries(tokenInit.body as URLSearchParams)).toEqual({
      client_id: "client-id",
      client_secret: "SECRET-abc",
      refresh_token: "REFRESH-xyz",
      grant_type: "refresh_token",
    });
    const [sendUrl, sendInit] = fetch.mock.calls[1];
    expect(sendUrl).toBe("https://gmail.googleapis.com/gmail/v1/users/me/messages/send");
    expect(sendInit.headers).toMatchObject({ authorization: "Bearer ya29.access" });
    expect(JSON.parse(sendInit.body as string)).toEqual({ raw: "cmF3" });
  });

  it("explains an expired or revoked refresh token", async () => {
    stubFetch(json(400, { error: "invalid_grant", error_description: "Token has been expired or revoked." }));
    const error = await failure(sendGmail(CONFIG, "cmF3"));
    expect(error.message).toMatch(/new refresh token/);
    expect(error.maybeSent).toBe(false);
  });

  it("reports a refused send as not sent", async () => {
    stubFetch(token(), json(403, { error: { code: 403, message: "Insufficient Permission" } }));
    const error = await failure(sendGmail(CONFIG, "cmF3"));
    expect(error.message).toMatch(/Insufficient Permission/);
    expect(error.maybeSent).toBe(false);
  });

  it("treats a lost answer or a server error on send as maybe sent", async () => {
    const timeout = Object.assign(new Error("timed out"), { name: "TimeoutError" });
    stubFetch(token(), timeout);
    expect((await failure(sendGmail(CONFIG, "cmF3"))).maybeSent).toBe(true);

    stubFetch(token(), json(503, { error: { message: "Backend Error" } }));
    expect((await failure(sendGmail(CONFIG, "cmF3"))).maybeSent).toBe(true);
  });

  it("never counts a failed token exchange as sent", async () => {
    stubFetch(new TypeError("fetch failed"));
    const error = await failure(sendGmail(CONFIG, "cmF3"));
    expect(error.message).toBe("Couldn't reach Gmail.");
    expect(error.maybeSent).toBe(false);
  });
});
