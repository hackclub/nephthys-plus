# Knowledge base

Part of Nephthys Sharp, the optional upgrade to Nephthys Plus (`SHARP=true`).

A support knowledge base that any bot can read from and write to over HTTP. It
lives in this repo (`knowledge/`) and runs inside Nephthys or as its own
service, with its own tables, and knows nothing about Slack or Nephthys: Nephthys is just one client.

## Concepts

- **Space**: a collection of entries, usually one program (`summer-of-making`).
  A space can have a parent (`hack-club`), and searches include parents by
  default, so general answers are shared.
- **Entry**: one question and its answer. It comes from one of:
  - `manual`: written directly through the API (organiser tools, admin bots)
  - `doc`: split out of a source document a client keeps in sync
  - `conversation`: distilled from a resolved support thread by a bot, which
    proposes it for a helper to review
- **Source**: a document a client keeps in sync, such as an FAQ canvas or a
  docs page, under a name the client picks (`slack-canvas/F0123`). Every `PUT`
  replaces its entries: new questions are added, changed ones updated, missing
  ones archived. Sending the same content again changes nothing.
- **Client**: a bot or tool with its own API key: Nephthys, a Discord bot, the
  web dashboard. Grants give it scopes per space: `read` (public entries),
  `read_internal`, `write` (manual entries) and `ingest` (sources). A client
  can't see spaces it has no grant on, and they return 404.
- **Person**: a helper or admin, known by one or more identities written
  `provider:id` (`slack:U0123`, `hca:abc`, `discord:42`). People aren't tied to
  a bot: the same person keeps the same roles in Slack, Discord or the
  dashboard.
- **Roles**, per space:
  - `helper`: sees the space, internal entries included, proposes changes,
    and approves or rejects proposals
  - `admin`: everything in the space, including editing entries directly and
    adding or removing members
  - global admin (`is_admin`): admin of every space, creates spaces and
    manages people
- **Visibility**: an entry is `public` (bots may show it to anyone asking) or
  `internal` (only people with a role in the space, and clients with
  `read_internal`, ever see it). Writing an internal entry, or changing or
  archiving one, also needs `read_internal`.
- **Proposal**: a change a helper asks for (create, update or archive an
  entry). A helper or admin approves it, optionally editing the text first, or
  rejects it with a note. The helper can withdraw it while it's pending.

Every write is recorded in `kb_audit` with the client and the person behind it.

## People, bots and the dashboard

The knowledge base doesn't know about Slack channels, App Homes or web pages.
Each of those is a client that **acts for a person**:

1. An operator lets the client act for one identity provider:
   `knowledge client act-as nephthys-help slack`. A Discord bot would get
   `discord`, the dashboard `hca` (or `slack`, if it logs in with Slack IDs).
   A client can never act for a provider it wasn't given.
2. When a person does something, the client sends their identity along:
   `KB-Acting-As: slack:U0123`. The person's role decides what's allowed, not
   the client's grants. Someone with no role gets 403 `unknown_person`.
3. The client hears about changes through **webhooks** instead of polling, and
   updates its own UI.

So the three places people use it all go through the same API:

| Where | Client | How |
|---|---|---|
| BTS channel | Nephthys | Subscribes to `proposal.created`; posts each one with Approve / Edit / Reject buttons; a click calls `.../approve` or `.../reject` acting as whoever clicked. On `proposal.approved`/`rejected` it updates the message and tells the proposer. |
| App Home | Nephthys | A Knowledge tab built from `GET /v1/me` (which spaces, which role), search, and "my proposals"; a modal posts a proposal. Admins also see the pending queue. |
| Web dashboard | its own client (`dashboard/`) | Logs people in with Hack Club Auth, then calls the API acting as their verified Slack ID (`slack:U…`), so they have the same role as in Slack. See [The web dashboard](#the-web-dashboard). |

A different bot on a different platform gets the same features by doing the
same three steps.

### Nephthys's helpers

Everyone in `SLACK_BTS_CHANNEL` gets the `helper` role in each space Nephthys
has `ingest` on, and loses it when they leave the channel. Nephthys needs
act-as `slack` for this.

### Backfill

After turning Sharp on, a space admin can press **Backfill from past tickets**
on the Knowledge tab. It reads recent resolved tickets, or all of them, and proposes
the reusable answers, then DMs the admin a count. Unlike proposals from newly
resolved tickets, these aren't posted to `SLACK_KB_CHANNEL`, since a big run
would flood it: they wait under **Waiting for review** on the Knowledge tab
(and on the dashboard). It needs `AI_API_KEY` and the `ingest` grant.

### Getting started with people

```bash
knowledge client act-as nephthys-help slack
knowledge person admin slack:U0123 --name "Ada"   # the first admin
```

After that, admins manage everything over the API (acting as themselves):
spaces (`POST /v1/spaces`), members (`PUT /v1/spaces/{space}/members/{identity}`),
other admins (`PUT /v1/people/{identity}`).

## Running it

It uses the same image and dependencies as Nephthys.

| Variable | Default | |
|---|---|---|
| `KB_DATABASE_URL` | `DATABASE_URL` | Postgres for the knowledge base. Tables are prefixed `kb_`, so sharing Nephthys's database also works |
| `KB_PORT` | 3100 (3000 in Docker) | |
| `KB_EMBEDDINGS` | `true` | `false` turns semantic search off and uses full-text search only |
| `AI_API_KEY`, `AI_BASE_URL` | Hack Club AI | Where embeddings come from. Without a key, search is full-text only |
| `KB_EMBED_MODEL` | `qwen/qwen3-embedding-8b` | Entries are re-embedded in the background after a change |
| `KB_EMBED_TIMEOUT` | 30 | Seconds to wait for one embedding request |
| `KB_DUPLICATE_SIMILARITY` | 0.92 | A new entry or proposal whose question is at least this similar to an existing entry's question is refused (answers aren't compared, so a reworded question with a different answer still counts) |

Locally:

```bash
PICCOLO_CONF=knowledge.piccolo_conf uv run piccolo migrations forwards knowledge
uv run knowledge serve
```

In Docker, run the image with `SERVICE=knowledge`. The entrypoint runs the
knowledge base migrations and starts it on port 3000.

Or skip the separate service: with `SHARP=true` and no `KB_URL`, Nephthys runs
the knowledge base inside itself. It's served at `/knowledge` on Nephthys's
domain (point the dashboard's `KB_URL` there), Nephthys calls it in-process,
and the entrypoint runs its migrations. If the knowledge base fails to start,
so does the bot.

### The web dashboard

`dashboard/` is a private submodule ([how to fetch and deploy it](#getting-the-dashboard)), a small web app for helpers and admins, and another client of
the API like Nephthys. People sign in with Hack Club Auth (they need a Hack
Club Slack account) and then:

- everyone with a role sees their spaces, searches, and reads entries
  (internal ones included)
- helpers propose new entries, suggest changes and removals, follow or
  withdraw their proposals, and review proposals (approve, edit then
  approve, reject with a note)
- admins also edit or remove entries directly, and add, promote or remove
  members
- everyone can see a space's **Documents**: each source, what keeps it up
  to date, and the entries it made. Admins add documents by pasting Markdown
  or uploading a `.md`/`.txt` file, preview which questions saving would add,
  change or remove, edit them later, and remove them (which archives their
  entries). Documents added there are named `dashboard/<title>`

Entries from a document can only be changed by changing the document. A
document a bot keeps in sync (like the FAQ canvas) can't be edited in the
dashboard, only removed, and it comes back the next time the bot syncs it. Every page asks the API what the person may do, and the
API checks again on every change.

Its client needs no grants, only permission to act for Slack users:

```bash
knowledge client create dashboard
knowledge client act-as dashboard slack
```

| Variable | | |
|---|---|---|
| `KB_URL`, `KB_API_KEY` | Required | The knowledge base, and the dashboard client's key |
| `HCA_CLIENT_ID`, `HCA_CLIENT_SECRET` | Required | A Hack Club Auth app with the `slack_id` scope; its redirect URL is `<DASHBOARD_BASE_URL>/oauth/callback` |
| `SESSION_SECRET` | Required in production | Signs the session cookie |
| `DASHBOARD_BASE_URL` | `http://localhost:<port>` | Where it's served |
| `DASHBOARD_PORT` | 3200 (3000 in Docker) | |
| `HCA_BASE_URL` | `https://auth.hackclub.com` | |
| `DASHBOARD_DEV_LOGIN` | off | `true` adds `/dev-login`, which signs in as any Slack ID. Ignored in production |

#### Getting the dashboard

The code is in the private `nephthys-dashboard` repository. Clones and builds
skip it. With access to that repository, fetch it and run it with:

```bash
git submodule update --init --checkout dashboard
```

```bash
uv run python -m dashboard
```

To deploy it, build the `Dockerfile` in that repository.

### Spaces, clients and grants

These are managed from the command line, not the API:

```bash
knowledge space create hack-club "Hack Club" --description "General answers"
knowledge space create summer-of-making "Summer of Making" --parent hack-club
knowledge client create nephthys-help        # prints the API key once
knowledge grant nephthys-help summer-of-making read,ingest
knowledge grant nephthys-help hack-club read
knowledge client rotate nephthys-help        # new key, old one stops working
knowledge client disable nephthys-help
knowledge list
```

## API

All routes are under `/v1`, need `Authorization: Bearer <key>`, and return
JSON. Add `KB-Acting-As: <provider>:<id>` to act for a person. Errors look like
`{"error": "space_not_found", "detail": "..."}`.

In the tables below, the last column is the permission needed. Helpers have
`read`, `read_internal`, `propose`, `review`; admins have all of them.

### `GET /v1/me`

The client, the person it acts for (if any), and their role and permissions
in each space. Use it to decide which buttons to show.

### Spaces

| Route | Needs | |
|---|---|---|
| `GET /v1/spaces` | | Spaces the caller can see, with role, permissions, entry count, and pending proposals for reviewers |
| `POST /v1/spaces` | global admin | `{slug, name, description?, parent?}` |
| `PATCH /v1/spaces/{space}` | manage | `{name?, description?}` |

### `GET /v1/spaces/{space}/search?q=...&k=5&include_parents=true` (read)

The best approved, unexpired entries for a question. It combines semantic
similarity and full-text search with reciprocal rank fusion.

```json
{
  "query": "how long does shipping take",
  "semantic": true,
  "results": [
    {
      "id": 42,
      "space": "summer-of-making",
      "question": "How long does shipping take?",
      "answer": "About two weeks, longer outside the US.",
      "url": "https://example.slack.com/docs/T0/F0123#how-long",
      "origin": "doc",
      "source": "slack-canvas/F0123",
      "score": 0.0328,
      "similarity": 0.8312,
      "matched_by": ["semantic", "text"]
    }
  ]
}
```

`score` only orders results. To decide whether a hit is good enough to show,
use `similarity` (cosine, 0 to 1, `null` when it only matched on text). A
threshold around 0.75 is a reasonable start; tune it on real questions.

Internal entries only appear when the caller may see them in that space.

### Entries

| Route | Scope | |
|---|---|---|
| `GET /v1/spaces/{space}/entries?status=approved&limit=50&after=<id>` | read | Paged by id; `next` is the `after` for the next page |
| `GET /v1/spaces/{space}/entries/{id}` | read | |
| `POST /v1/spaces/{space}/entries` | write | `{question, answer, url?, visibility?, valid_until?}`. Returns 409 `duplicate` if a near-identical entry exists, unless `?allow_duplicate=true` |
| `PATCH /v1/spaces/{space}/entries/{id}` | write or review | Any of `question, answer, url, visibility, valid_until` |
| `DELETE /v1/spaces/{space}/entries/{id}` | write or review | Archives it |
| `POST /v1/spaces/{space}/entries/{id}/feedback` | read | `{helpful: bool}`, after a bot showed the entry to someone |

Entries that came from a source can't be edited or deleted here (409
`managed_by_source`); change the source instead.

### Sources

| Route | Scope | |
|---|---|---|
| `PUT /v1/spaces/{space}/sources/{ref}` | ingest | Create or replace a source. `?dry_run=true` changes nothing and says what would change |
| `GET /v1/spaces/{space}/sources` | read | Each source's `ref`, `title`, `url`, `entries` (live count), `editable`, `kept_by` and timestamps |
| `GET /v1/spaces/{space}/sources/{ref}` | read | The same, plus `content` and the live `entries` (`id`, `question`, `visibility`) the caller may see |
| `DELETE /v1/spaces/{space}/sources/{ref}` | ingest | Removes it and archives its entries |

`ref` is any name the client chooses, slashes allowed. The body is one of:

```json
{"format": "markdown", "title": "SoM FAQ", "url": "https://...", "content": "# Question?\nAnswer..."}
```

```json
{"format": "qa", "title": "SoM FAQ", "entries": [
  {"question": "How long does shipping take?", "answer": "About two weeks", "anchor": "temp:C:abc123", "url": "https://..."}
]}
```

Markdown is split the same way Nephthys reads FAQ canvases: a top-level bullet
with nested bullets is a question and its answer, otherwise a heading and the
text under it. With `qa`, give each entry a stable `anchor` (such as the canvas
section id) so edits to a question update the entry instead of replacing it.

The response says what changed:
`{"source": "...", "entries": 31, "unchanged": false, "created": 2, "updated": 1, "archived": 0}`.
With `?dry_run=true` the counts are what would happen, and `preview` lists the
questions: `{"created": ["..."], "updated": ["..."], "archived": ["..."]}`.

A markdown source's text is kept as `content`, so people can edit it later
(`editable` is true). A `qa` source has no text to edit: whoever sent it
(`kept_by`, the client's name) keeps it up to date.

### Proposals

All of these need `KB-Acting-As`, except one: a bot with `ingest` on the
space may propose a new entry on its own, without acting for anyone. That's
for answers a bot finds in conversations, like a resolved support thread.

| Route | Needs | |
|---|---|---|
| `POST /v1/spaces/{space}/proposals` | propose | `{kind: "create", question, answer, url?, visibility?, note?}`, or `{kind: "update", entry_id, ...fields to change, note?}`, or `{kind: "archive", entry_id, note?}` |
| `GET /v1/spaces/{space}/proposals?status=pending&mine=true` | propose | Everyone with `review` (helpers and admins) sees everyone's; `mine=true` shows only your own |
| `GET /v1/spaces/{space}/proposals/{id}` | propose | |
| `POST /v1/spaces/{space}/proposals/{id}/approve` | review | `{question?, answer?, url?, visibility?, note?}`: anything sent replaces what was proposed |
| `POST /v1/spaces/{space}/proposals/{id}/reject` | review | `{note?}` |
| `POST /v1/spaces/{space}/proposals/{id}/withdraw` | the proposer | |

A proposal includes the entry as it is now (`current`) for updates and
archives, so a reviewer can see the difference. Approving or rejecting
something that was already handled returns 409 `proposal_closed`.

A new-entry proposal may also carry `origin` (`manual`, the default, or
`conversation`) and `reference`, where it came from: a thread link or a
ticket id, up to 500 characters. A bot gets one proposal per reference per
space, so it can safely send the same one again (409 `already_proposed`).
Approving a `conversation` proposal makes an entry with that origin. Bot
proposals have `proposed_by: null`; `proposed_via` names the bot.

A new-entry proposal is refused with 409 `duplicate` when its question is
close to an approved entry's, and 409 `duplicate_proposal` when it's close to
a pending proposal's (`KB_DUPLICATE_SIMILARITY`). Send `?allow_duplicate=true`
to propose it anyway.

### Members and people

| Route | Needs | |
|---|---|---|
| `GET /v1/spaces/{space}/members` | manage | |
| `PUT /v1/spaces/{space}/members/{identity}` | manage | `{role: "helper" \| "admin", name?}`. Creates the person if they're new |
| `DELETE /v1/spaces/{space}/members/{identity}` | manage | |
| `PUT /v1/spaces/{space}/helpers/{identity}` | a client itself, with `ingest` and act-as for that provider | `{name?}`. Adds a helper; never changes an existing role |
| `DELETE /v1/spaces/{space}/helpers/{identity}` | same | Removes them if their role is `helper` |
| `GET /v1/people` | global admin | Everyone, with identities and roles |
| `PUT /v1/people/{identity}` | global admin | `{name?, is_admin?}` |
| `POST /v1/people/{identity}/identities` | global admin | `{identity: "discord:42"}` links another account to the same person |

### Webhooks

Webhooks belong to the client, so its own grants decide, even when it sends
`KB-Acting-As`.

| Route | |
|---|---|
| `POST /v1/webhooks` | `{url, events: [...], spaces: [...]}`. Returns the signing `secret` once |
| `GET /v1/webhooks` | With counts of pending and failed deliveries |
| `DELETE /v1/webhooks/{id}` | |

Events: `entry.created`, `entry.updated`, `entry.archived`, `source.synced`,
`proposal.created`, `proposal.approved`, `proposal.rejected`,
`proposal.withdrawn`. A client only gets events for spaces it has a grant on;
proposal events and events about internal entries also need `read_internal`
there, or permission to act for people.

Each delivery is a POST:

```json
{
  "id": 981,
  "type": "proposal.created",
  "data": {"proposal": {"id": 7, "space": "summer-of-making", "kind": "create", "question": "...", "proposed_by": {"name": "Ada", "identities": ["slack:U0123"]}}},
  "actor": {"client": "nephthys-help", "person": {"id": 3, "name": "Ada", "identities": ["slack:U0123"]}},
  "created_at": "2026-12-07T18:00:00+00:00"
}
```

with headers `KB-Event`, `KB-Delivery` and
`KB-Signature: t=<unix time>,v1=<hex>`, where `v1` is HMAC-SHA256 of
`"<t>.<raw body>"` using the secret. Check the signature and reject old
timestamps. Anything other than a 2xx is retried with backoff (10 s doubling,
up to an hour) for 12 attempts.
