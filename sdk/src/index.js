export class NephthysError extends Error {
  constructor(status, code) {
    super(`Nephthys answered ${status}: ${code}`);
    this.status = status;
    this.code = code;
  }
}

/** Server-side client. Never ship the API key to a browser: use createHandler for that. */
export class Nephthys {
  constructor({ url, apiKey, hcaToken, fetch = globalThis.fetch }) {
    if (!url) throw new TypeError("Nephthys needs the instance url, e.g. https://stardance.nephthys.hackclub.com");
    this.url = url.replace(/\/+$/, "");
    this.apiKey = apiKey;
    this.hcaToken = hcaToken;
    this.fetch = fetch;
  }

  /** The same client, acting for the visitor whose Hack Club Auth access token this is. */
  as(hcaToken) {
    return new Nephthys({ url: this.url, apiKey: this.apiKey, hcaToken, fetch: this.fetch });
  }

  async #call(path, { method = "GET", body } = {}) {
    const res = await this.fetch(this.url + path, {
      method,
      headers: {
        ...(this.apiKey && { Authorization: `Bearer ${this.apiKey}` }),
        ...(this.hcaToken && { "X-Hack-Club-Auth": this.hcaToken }),
        ...(body && { "Content-Type": "application/json" }),
      },
      body: body && JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new NephthysError(res.status, data.error ?? res.statusText);
    return data;
  }

  /** Posts the question to the help channel. Returns { ts }: the ticket's handle from here on. */
  createTicket({ text, name }) {
    return this.#call("/api/tickets", { method: "POST", body: { text, name } });
  }

  /** The ticket, or null while Nephthys is still making it (a few seconds after createTicket). */
  async getTicket(ts) {
    try {
      return await this.#call(`/api/ticket?ts=${encodeURIComponent(ts)}`);
    } catch (err) {
      if (err.status === 404) return null;
      throw err;
    }
  }

  /** Every ticket raised with this API key. */
  listMyTickets({ status } = {}) {
    const q = new URLSearchParams({ mine: "true", ...(status && { status }) });
    return this.#call(`/api/tickets?${q}`);
  }

  /** The Slack thread: the question first, then every reply. */
  getMessages(ts) {
    return this.#call(`/api/ticket/messages?ts=${encodeURIComponent(ts)}`);
  }

  reply(ts, { text, name }) {
    return this.#call(`/api/ticket/messages?ts=${encodeURIComponent(ts)}`, {
      method: "POST",
      body: { text, name },
    });
  }

  stats() {
    return this.#call("/api/stats_v2");
  }
}

const enc = new TextEncoder();
const b64url = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64url = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function hmacKey(secret) {
  return crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

/** A visitor's proof they raised ticket ts: "<ts>.<signature>". */
export async function signTicket(ts, secret) {
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(secret), enc.encode(ts));
  return `${ts}.${b64url(sig)}`;
}

/** The ts inside a token, or null if the token is forged or mangled. */
export async function openTicket(token, secret) {
  const cut = token.lastIndexOf(".");
  if (cut < 1) return null;
  const ts = token.slice(0, cut);
  try {
    const ok = await crypto.subtle.verify("HMAC", await hmacKey(secret), unb64url(token.slice(cut + 1)), enc.encode(ts));
    return ok ? ts : null;
  } catch {
    return null; // not base64 at all
  }
}

/**
 * A fetch-style handler ((Request) => Promise<Response>) that the browser widget talks to.
 * Mount it on any path; it answers the routes ending in:
 *   POST /tickets                     { text, name? }  -> { token, sent_as }
 *   GET  /tickets/:token                               -> { ticket, messages }
 *   POST /tickets/:token/messages     { text, name? }  -> { ts, sent_as }
 *
 * Visitors only ever hold signed tokens, so they can see the tickets they raised and nothing else.
 * Every ticket lands in a real Hack Club help channel: use `allow` to keep bots and spammers out.
 * Give `hcaToken` (the visitor's Hack Club Auth access token, with the slack_id scope) and tickets
 * and replies go out under their own Slack name and picture, and Slack notifies them of replies.
 */
export function createHandler({ url, apiKey, secret = apiKey, allow = () => true, hcaToken = () => undefined, fetch }) {
  if (!apiKey) throw new TypeError("createHandler needs an apiKey");
  const site = new Nephthys({ url, apiKey, fetch });
  const json = (data, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });

  return async function handle(req) {
    const route = new URL(req.url).pathname.match(/\/tickets(?:\/([^/]+))?(\/messages)?\/?$/);
    if (!route) return json({ error: "not_found" }, 404);
    if (!(await allow(req))) return json({ error: "forbidden" }, 403);
    const [, token, messages] = route;
    const visitorToken = await hcaToken(req);
    const neph = visitorToken ? site.as(visitorToken) : site;

    try {
      if (!token) {
        if (req.method !== "POST") return json({ error: "method_not_allowed" }, 405);
        const { ts, sent_as } = await neph.createTicket(await readBody(req));
        return json({ token: await signTicket(ts, secret), sent_as }, 201);
      }

      const ts = await openTicket(decodeURIComponent(token), secret);
      if (!ts) return json({ error: "ticket_not_found" }, 404);

      if (messages && req.method === "POST") return json(await neph.reply(ts, await readBody(req)), 201);
      if (messages || req.method !== "GET") return json({ error: "method_not_allowed" }, 405);

      const ticket = await neph.getTicket(ts);
      return json({ ticket, messages: ticket ? await neph.getMessages(ts) : [] });
    } catch (err) {
      if (err instanceof NephthysError) return json({ error: err.code }, err.status >= 500 ? 502 : err.status);
      throw err;
    }
  };
}

async function readBody(req) {
  const body = await req.json().catch(() => ({}));
  return { text: body?.text, name: body?.name };
}
