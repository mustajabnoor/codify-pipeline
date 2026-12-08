import "server-only";

/**
 * Sending email through the Gmail API with a stored OAuth refresh token
 * (setup in dashboard/README.md, "Sending with Gmail"). Used only by the Send
 * button's Server Action: nothing here runs on a schedule.
 *
 * The settings are server-only env vars (never NEXT_PUBLIC_), and error
 * messages never include a token or the client secret: they are shown in the
 * dashboard and written to the lead's timeline.
 */

export type GmailConfig = {
  clientId: string;
  clientSecret: string;
  refreshToken: string;
  sender: string; // the mailbox the refresh token belongs to, e.g. hello@codifylabs.org
  senderName: string;
};

export type SentMessage = { id: string; threadId: string };

const TOKEN_URL = "https://oauth2.googleapis.com/token";
const SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send";
const TIMEOUT_MS = 10_000;

/** The Gmail settings, or null when any is missing (the Send button is then off). */
export function gmailConfig(env: Record<string, string | undefined> = process.env): GmailConfig | null {
  const config = {
    clientId: env.GMAIL_CLIENT_ID?.trim(),
    clientSecret: env.GMAIL_CLIENT_SECRET?.trim(),
    refreshToken: env.GMAIL_REFRESH_TOKEN?.trim(),
    sender: env.GMAIL_SENDER?.trim().toLowerCase(),
    senderName: env.GMAIL_SENDER_NAME?.trim(),
  };
  return Object.values(config).every(Boolean) ? (config as GmailConfig) : null;
}

/** `maybeSent`: Gmail may have sent the email even though no answer came back
 * (timeout, lost connection or server error on the send call itself). */
export class GmailError extends Error {
  constructor(
    message: string,
    readonly maybeSent = false,
  ) {
    super(message);
  }
}

function headerValue(name: string, value: string): string {
  if (/[\r\n]/.test(value)) throw new GmailError(`The ${name} can't contain line breaks.`);
  return value;
}

/** RFC 2047 encoded-word for non-ASCII header text; plain ASCII stays as is. */
function encodeWord(text: string): string {
  return /^[\x20-\x7e]*$/.test(text) ? text : `=?UTF-8?B?${Buffer.from(text, "utf8").toString("base64")}?=`;
}

/** A display name, quoted when it holds characters with a meaning in addresses. */
function displayName(name: string): string {
  if (!/^[\x20-\x7e]*$/.test(name)) return encodeWord(name);
  return /[()<>@,;:\\".[\]]/.test(name) ? `"${name.replace(/(["\\])/g, "\\$1")}"` : name;
}

// Strict on purpose: the address also goes into a PostgREST filter.
const EMAIL = /^[\w.!#$%&'*+/=?^`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$/i;

/**
 * A plain-text email as Gmail's `raw` field: RFC 2822, base64url-encoded.
 * The body is sent as given (it already ends with the sign-off and opt-out
 * line); a List-Unsubscribe header points at the sender's mailbox as well.
 */
export function buildMessage(message: {
  fromName: string;
  from: string;
  to: string;
  subject: string;
  body: string;
}): string {
  const from = headerValue("sender", message.from.trim());
  const to = headerValue("recipient", message.to.trim());
  if (!EMAIL.test(from)) throw new GmailError("The sender address isn't valid.");
  if (!EMAIL.test(to)) throw new GmailError("The recipient address isn't valid.");
  const subject = headerValue("subject", message.subject.trim());
  if (!subject) throw new GmailError("The email needs a subject.");
  const fromName = headerValue("sender name", message.fromName.trim());

  const body = message.body.replace(/\r?\n/g, "\r\n");
  const lines = [
    `From: ${fromName ? `${displayName(fromName)} <${from}>` : from}`,
    `To: ${to}`,
    `Subject: ${encodeWord(subject)}`,
    `List-Unsubscribe: <mailto:${from}?subject=unsubscribe>`,
    "MIME-Version: 1.0",
    "Content-Type: text/plain; charset=UTF-8",
    "Content-Transfer-Encoding: base64",
    "",
    // 76-character lines, as MIME asks for base64 bodies.
    ...(Buffer.from(body, "utf8").toString("base64").match(/.{1,76}/g) ?? []),
  ];
  return Buffer.from(lines.join("\r\n"), "utf8").toString("base64url");
}

async function post(
  url: string,
  init: RequestInit,
  sending = false,
): Promise<{ status: number; body: Record<string, unknown> }> {
  let response: Response;
  try {
    response = await fetch(url, { ...init, method: "POST", signal: AbortSignal.timeout(TIMEOUT_MS), cache: "no-store" });
  } catch (error) {
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    throw new GmailError(timedOut ? "Gmail didn't answer in time." : "Couldn't reach Gmail.", sending);
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // Not JSON: handled by the status below.
  }
  return { status: response.status, body: body && typeof body === "object" ? (body as Record<string, unknown>) : {} };
}

async function accessToken(config: GmailConfig): Promise<string> {
  const { status, body } = await post(TOKEN_URL, {
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: config.clientId,
      client_secret: config.clientSecret,
      refresh_token: config.refreshToken,
      grant_type: "refresh_token",
    }),
  });
  if (status === 200 && typeof body.access_token === "string") return body.access_token;
  if (body.error === "invalid_grant") {
    throw new GmailError("Gmail access expired or was revoked: create a new refresh token (dashboard/README.md).");
  }
  if (body.error === "invalid_client" || body.error === "unauthorized_client") {
    throw new GmailError("Google rejected the Gmail OAuth client: check GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET.");
  }
  throw new GmailError(`Google sign-in for Gmail failed (HTTP ${status}${typeof body.error === "string" ? `: ${body.error}` : ""}).`);
}

/**
 * Send one message. Not retried: a retry after a lost answer could send the
 * email twice, so a failure is reported and the person decides.
 */
export async function sendGmail(config: GmailConfig, raw: string): Promise<SentMessage> {
  const token = await accessToken(config);
  const { status, body } = await post(SEND_URL, {
    headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
    body: JSON.stringify({ raw }),
  }, true);
  if (status === 200 && typeof body.id === "string" && typeof body.threadId === "string") {
    return { id: body.id, threadId: body.threadId };
  }
  const error = body.error && typeof body.error === "object" ? (body.error as Record<string, unknown>) : {};
  const detail = typeof error.message === "string" ? `: ${error.message}` : "";
  if (status === 401 || status === 403) {
    throw new GmailError(`Gmail refused to send (HTTP ${status}${detail}). Check the token's scopes and the sender mailbox.`);
  }
  if (status === 429) throw new GmailError("Gmail's sending limit was reached: try again later.");
  // A 5xx may come after the message went out; 4xx means it was refused.
  throw new GmailError(`Gmail couldn't send the email (HTTP ${status}${detail}).`, status >= 500 || status === 200);
}
