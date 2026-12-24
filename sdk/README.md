# nephthys-sdk

Let people ask for help on your website and see the replies there. Questions go to a
[Nephthys Plus](https://github.com/hackclub/nephthys-plus) help channel on the Hack Club Slack, helpers answer in the
thread like they always do, and the replies show up on your site.

Your Nephthys instance needs to be on a version with the web ticket routes
(see [docs/api.md](../docs/api.md#raising-tickets-from-your-own-website)). On older ones only `stats()`
and the read-only routes work.

## How it fits together

```
browser widget ──> your server (createHandler, holds the API key) ──> Nephthys API ──> Slack help channel
```

The API key never reaches the browser. Visitors get a signed token for each ticket they raise, so
they can follow their own tickets and nobody else's. Tokens live in `localStorage`, so clearing site
data loses them.

## 1. Get an API key

Sign in at `https://<instance>.nephthys.hackclub.com/lobby` with Hack Club Auth and create one. Each
key posts one of two ways, picked when you make it:

- **the bot, tagging @you**: the bot posts with your Slack name and picture and @-mentions you, so
  Slack notifies you of replies. Works for everyone.
- **send as me**: posts from your own Slack account. Hit "connect Slack" in the Lobby first. If your
  token stops working or you're not in the help channel, Nephthys quietly uses the bot instead.

Every post comes back with `sent_as: "user"` or `"bot"` so you can tell which one happened.

## 2. Mount the handler

`createHandler` returns a `(Request) => Promise<Response>`, so it works anywhere with web `Request`s:
Next.js, Remix, Hono, Bun, Deno, Cloudflare Workers.

```js
// app/api/support/[...path]/route.js (Next.js)
import { createHandler } from "nephthys-sdk";

const handler = createHandler({
  url: "https://stardance.nephthys.hackclub.com",
  apiKey: process.env.NEPHTHYS_API_KEY,
  // every ticket lands in a real help channel: keep spam out
  allow: async (req) => Boolean(await getSession(req)),
});

export { handler as GET, handler as POST };
```

Express doesn't speak `Request`; use the client below in your own routes instead.

### Signed in with Hack Club Auth?

Hand the handler the visitor's HCA access token (your HCA app needs the `slack_id` scope):

```js
createHandler({
  url, apiKey,
  hcaToken: async (req) => (await getSession(req))?.hcaAccessToken,
});
```

Then tickets and replies are theirs: the ticket is opened by them, and Slack notifies them of
replies, so they can carry on in Slack too. Nephthys checks the token with HCA itself, so a site
can't post as anyone it likes. The widget's name box is ignored for these visitors.

If your key is set to *send as me* and the visitor has connected Slack in the Lobby, messages come
from their own account. Otherwise the bot posts with their name and picture and @-mentions them.

## 3. Add the widget

```html
<script type="module" src="/node_modules/nephthys-sdk/src/widget.js" data-endpoint="/api/support"></script>
```

or from your bundle:

```js
import { mountHelp } from "nephthys-sdk/widget";
const help = mountHelp({ endpoint: "/api/support", title: "Need help?" });
// help.open(), help.close(), help.destroy()
```

It's a floating button that opens a panel: ask a question, see your past questions, read replies
(refreshed every 15 seconds while open) and reply. Styles live in a shadow root, so they won't fight
with yours.

## Using the client directly

For your own UI, server-side only:

```js
import { Nephthys } from "nephthys-sdk";

const neph = new Nephthys({ url: "https://stardance.nephthys.hackclub.com", apiKey: process.env.NEPHTHYS_API_KEY });

const { ts } = await neph.createTicket({ text: "My project won't deploy", name: "Orpheus" });
await neph.getTicket(ts);        // null for a few seconds while Nephthys makes the ticket
await neph.getMessages(ts);      // the Slack thread, question first
await neph.reply(ts, { text: "Here's the log: ..." });
await neph.listMyTickets({ status: "open" });
await neph.stats();

// for a signed-in visitor: their name, their tickets
await neph.as(hcaAccessToken).createTicket({ text: "halp" });
```

Failed calls throw `NephthysError` with `status` and `code` (e.g. `ticket_not_found`).

## Rules that come with the data

Thread messages are Slack content, covered by the
[Slack scraping policy](https://news.hackclub.com/news/scraping-use-policy/): show a visitor their own
ticket, don't publish threads on the open web, and don't train models on them.

## Tests

```sh
npm test
```
