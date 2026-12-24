import { test } from "node:test";
import assert from "node:assert/strict";
import { Nephthys, createHandler, signTicket, openTicket } from "../src/index.js";

const URL_ = "https://neph.example";

// A pretend Nephthys: records calls, answers like the real routes do
function fakeNephthys({ ticket = { id: 1, status: "OPEN" } } = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    const { pathname, searchParams } = new URL(url);
    calls.push({ hca: init.headers["X-Hack-Club-Auth"], path: pathname, query: Object.fromEntries(searchParams), method: init.method, auth: init.headers.Authorization, body: init.body && JSON.parse(init.body) });
    const reply = (data, status = 200) => new Response(JSON.stringify(data), { status });
    if (pathname === "/api/tickets" && init.method === "POST") return reply({ ts: "100.000001", sent_as: "user" }, 201);
    if (pathname === "/api/ticket") return ticket ? reply(ticket) : reply({ error: "ticket_not_found" }, 404);
    if (pathname === "/api/ticket/messages" && init.method === "POST") return reply({ ts: "100.000009" }, 201);
    if (pathname === "/api/ticket/messages") return reply([{ ts: "100.000001", text: "halp", from_author: true }]);
    return reply({ error: "nope" }, 500);
  };
  return { fetch, calls };
}

test("tokens round-trip and forgeries bounce", async () => {
  const token = await signTicket("100.000001", "s3cret");
  assert.equal(await openTicket(token, "s3cret"), "100.000001");
  assert.equal(await openTicket(token, "other"), null);
  assert.equal(await openTicket(token.replace("100.000001", "100.000002"), "s3cret"), null);
  assert.equal(await openTicket("100.000001.!!!", "s3cret"), null);
  assert.equal(await openTicket("garbage", "s3cret"), null);
});

test("client sends the key and treats a missing ticket as not made yet", async () => {
  const { fetch, calls } = fakeNephthys({ ticket: null });
  const neph = new Nephthys({ url: URL_ + "/", apiKey: "sk_neph_x", fetch });
  assert.deepEqual(await neph.createTicket({ text: "halp" }), { ts: "100.000001", sent_as: "user" });
  assert.equal(await neph.getTicket("100.000001"), null);
  assert.equal(calls[0].auth, "Bearer sk_neph_x");
  assert.deepEqual(calls[1].query, { ts: "100.000001" });
});

test("visitor raises a ticket, reads it, replies, all through the handler", async () => {
  const { fetch, calls } = fakeNephthys();
  const handle = createHandler({ url: URL_, apiKey: "sk_neph_x", fetch });
  const post = (path, body) => handle(new Request("https://site.example/api/support" + path, { method: "POST", body: JSON.stringify(body) }));

  const created = await post("/tickets", { text: "halp", name: "Orpheus" });
  assert.equal(created.status, 201);
  const { token, sent_as } = await created.json();
  assert.ok(!token.includes("sk_neph_x"));
  assert.equal(sent_as, "user");

  const view = await (await handle(new Request(`https://site.example/api/support/tickets/${encodeURIComponent(token)}`))).json();
  assert.equal(view.ticket.status, "OPEN");
  assert.equal(view.messages[0].text, "halp");

  assert.equal((await post(`/tickets/${encodeURIComponent(token)}/messages`, { text: "still broken" })).status, 201);
  assert.deepEqual(calls.at(-1).body, { text: "still broken" });
});

test("a made-up token sees nothing and never reaches Nephthys", async () => {
  const { fetch, calls } = fakeNephthys();
  const handle = createHandler({ url: URL_, apiKey: "sk_neph_x", fetch });
  const res = await handle(new Request("https://site.example/x/tickets/100.000001.AAAA"));
  assert.equal(res.status, 404);
  assert.equal(calls.length, 0);
});

test("allow() can turn visitors away", async () => {
  const { fetch, calls } = fakeNephthys();
  const handle = createHandler({ url: URL_, apiKey: "sk_neph_x", fetch, allow: () => false });
  const res = await handle(new Request("https://site.example/tickets", { method: "POST", body: "{}" }));
  assert.equal(res.status, 403);
  assert.equal(calls.length, 0);
});

test("Nephthys outages come back as 502, not a crash", async () => {
  const handle = createHandler({ url: URL_, apiKey: "k", fetch: async () => new Response("{}", { status: 503 }) });
  const res = await handle(new Request("https://site.example/tickets", { method: "POST", body: '{"text":"hi"}' }));
  assert.equal(res.status, 502);
});

test("signed-in visitors' HCA token rides along on every call", async () => {
  const { fetch, calls } = fakeNephthys();
  const handle = createHandler({ url: URL_, apiKey: "sk_neph_x", fetch, hcaToken: (req) => req.headers.get("cookie")?.split("=")[1] });
  const res = await handle(new Request("https://site.example/tickets", { method: "POST", body: '{"text":"hi"}', headers: { cookie: "hca=tok_orpheus" } }));
  const { token } = await res.json();
  await handle(new Request(`https://site.example/tickets/${encodeURIComponent(token)}`, { headers: { cookie: "hca=tok_orpheus" } }));
  assert.deepEqual(calls.map((c) => c.hca), ["tok_orpheus", "tok_orpheus", "tok_orpheus"]);

  await handle(new Request("https://site.example/tickets", { method: "POST", body: '{"text":"hi"}' }));
  assert.equal(calls.at(-1).hca, undefined);
});
