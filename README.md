# Nephthys Plus

Nephthys Plus is the bot powering many support channels in the Hack Club Slack such as #help and #hackclub-ai-help! Below is a guide to set her up for developing and here's a list of some of her features :)

## Nephthys Sharp (optional upgrade)

Nephthys Sharp (Nephthys #) adds a [knowledge base](#knowledge-base) of questions and answers that any bot can use, with review in Slack and a web dashboard. It is off by default. Turn it on with `SHARP=true` and the knowledge base settings; see [docs/deployment.md](docs/deployment.md#optional-upgrade-nephthys-sharp).

## Features

### Category tags

Category tags are used to classify tickets into broader categories such as "Fulfillment", "Identity", or "Platform Issues". When a new ticket is created, AI analyzes the message content and automatically assigns the most relevant category tag.

Helpers can reassign these tags in the private tickets channel if the AI suggestion is incorrect. Set `AI_CATEGORY_TAGGING=false` to turn off the automatic AI tagging and only tag tickets by hand.

### Team tags

Team tags let you tag tickets that are the responsibility of a specific group of people (or perhaps just one person). E.g. you could have tags for Fufillment, Hack Club Auth, Onboarding flow, etc.

You can add team tags to tickets in the private tickets channel or with the macro `?tag <tag_name>`. This will DM the people who are specialised in responding to those issues and have it show up in their assigned tickets.
You can assign yourself to get notified for specific tags on the app home

### FAQ links

If a program's transcript sets `faq_canvas_id` (the `F...` ID of its FAQ canvas), Nephthys reads the canvas on startup and every 15 minutes. When a new ticket comes in, AI picks the FAQ question that answers it (if any) and replies in the thread with a direct link to it. Each top-level bullet in the canvas is treated as a question, with the bullets nested under it as the answer. Needs `AI_API_KEY` and the `files:read` scope.

With the knowledge base on (below), the canvas is also synced into it as a source every 15 minutes, and the nudge searches the knowledge base instead: the AI chooses between the closest public entries, so organisers' entries and approved answers from resolved tickets can nudge too, not just the canvas. Canvas entries still link to their section; entries with no link are quoted in the reply (the `kb_answer_suggestion` text). If the knowledge base is down or empty, the nudge uses the canvas as before. The local classifier (when the decision backend isn't Jev) only knows the canvas's questions, so it keeps using the canvas. Syncing needs the `ingest` grant.

If the transcript also sets `faq_events_question` (the canvas question whose answer lists each event followed by its help channel), AI can tell when a question is about one specific event and replies with "hey, is this *event*? if so then ask in *channel*" (the `event_channel_suggestion` text), instead of the generic events link. Programs that don't set it never get this.

### Macros

Sometimes it’s nice to be able to do things quickly... Here’s where macros come in! Send one of the following messages in an open thread and something will happen

- `?resolve` - the ticket gets closed. Equivalent of hitting the resolve button
- `?reopen` - reopen a closed ticket
- `?identity` - redirect to #identity-help
- `?faq` - redirect to the FAQ
- `?hii` - silly message :3
- `?fraud` - redirect to Fraud Squad
- `?forward` - forward the thread to another channel
- `?threadrip <reason>` - delete the whole thread (original post and every reply)
- `?deleteop` - delete only the original post
- `?stale` - close a stale ticket with a polite message
- `?tag <tag_name>` - add a team tag to the ticket
- `?thread` - remove the reaction and all Nephthys replies to unclutter duplicates
- `?wrong [reason]` - helpers can remove the latest saved AI answer in a ticket thread, optionally explaining what was wrong. Works on open and closed tickets without changing their status. Run again to remove an earlier answer.
- `?shipwrights` - redirect to #ask-the-shipwrights
- `?hackatime` - redirect to #hackatime-help
- more to come?? feel free to PR your own into hackclub/nephthys-plus or tell me what you want

Program-specific macros can be added from the App Home (see below) without touching code.

Ask AI answers and automatic FAQ/event-channel suggestions are saved in `ai_response`. `?wrong` records the helper, optional reason, and rejection and removal times alongside the original question, answer, model, program, and Slack message identifiers. These records survive ticket deletion for future feedback review; they are not automatically used for training. If no saved answer remains, the macro can recover an untracked event-channel suggestion only when it belongs to this bot, is recorded for this ticket and channel, and matches the complete configured redirect template. The original model is marked unknown for recovered suggestions. Human replies, helper macro replies with metadata, other bots, and other unidentifiable messages are left alone. Feedback is saved before deletion; if Slack deletion fails, it stays saved and the macro can be retried.

Helpers and admins can review that feedback from the **AI Feedback** tab on the bot's App Home — no database access needed. It lists reported answers (newest first, with a switch to browse every saved answer), showing the helper's reason, the model and program, and the question; each entry can be opened in Slack or expanded into a modal with the full question and answer.

#### Custom Program Macros

Helpers and admins can add, edit, and delete custom program macros from the **Macros** tab on the bot's App Home. Each macro can optionally be set to keep the ticket open (instead of resolving it) or to run on closed tickets.

### Channel anchor

The anchor is a message Nephthys keeps pinned at the bottom of the help channel (modeled on slack-extra's `/se anchor`) — it's the first thing many thousands of people see, so it lists the current programs and where to ask. Whenever a new message buries it, Nephthys reposts it at the bottom (rate limited to once a minute), posting, pinning and deleting it with the bot token. Replies people post in the anchor's thread are removed via Prometheus, since the bot can't delete other people's messages.

Because the anchor is so visible, changing it goes through a helper approval gate rather than letting any one helper edit it directly. From the **Anchor** tab on the bot's App Home, a helper proposes new anchor text (or proposes turning the anchor on/off); the change only goes live once `ANCHOR_APPROVALS_REQUIRED` distinct helpers (default 3, the proposer counts as one) have approved it, and each proposal and approval is announced in the team channel. Any helper can reject a pending proposal, a new proposal replaces the old one, and a proposal left unapproved for `ANCHOR_PROPOSAL_EXPIRY_DAYS` (default 21) is discarded. Turning the anchor off also removes the pinned message.

### Website SDK

[`sdk/`](sdk) lets other websites raise tickets and show the replies, with a drop-in help widget. It talks to the routes in [docs/api.md](docs/api.md#raising-tickets-from-your-own-website).

### Knowledge base

Part of the optional Nephthys Sharp upgrade.

`knowledge/` is a service in this repo, run inside Nephthys or on its own: a knowledge base of questions and answers, built from FAQ documents and entries organisers write, that any bot can search and update over an HTTP API with its own scoped API keys. See [docs/knowledge.md](docs/knowledge.md).

Nephthys is one of its clients. It is off unless `SHARP=true`; without that the bot behaves like Nephthys Plus. With `SHARP=true` and `KB_API_KEY` set (leave `KB_URL` unset to run the knowledge base inside the bot; `KB_SPACE` is optional, without it Nephthys uses the first space it can):

- **BTS channel**: every proposal is posted with Approve, Edit and approve, and Reject buttons. Helpers and admins of that space can use them; the message updates with the outcome, and the proposer gets a DM.
- **App Home → Knowledge**: search, propose an entry, your pending proposals (with Withdraw), the review queue, and Manage access for admins to make people helpers or admins.
- **Add to knowledge base**: a message shortcut. On a helper's reply in a help thread it proposes the ticket's question with that reply as the answer.
- **Learning from resolved tickets**: when a ticket is resolved, the AI (`AI_DISTILL_MODEL`) reads the thread and, if helpers gave an answer other people could use, writes it up as a general question and answer. Nephthys proposes it for review in the BTS channel (or `SLACK_KB_CHANNEL`), with a link to the thread. Messages containing `##` are never shown to the AI for this, and a question containing it keeps its whole ticket out. Answers that only applied to that person, threads nobody answered, and questions the knowledge base already has (or has pending) are skipped. Needs the `ingest` grant: `knowledge grant <client> <space> read,ingest`. Turn it off with `KB_DISTILL=false`.

There's also a web dashboard (`dashboard/`, a [private submodule](docs/knowledge.md#getting-the-dashboard)) where helpers and admins sign in with Hack Club Auth to search, propose, review proposals, manage members and add FAQ documents (pasted or uploaded Markdown), which are split into entries. See [docs/knowledge.md](docs/knowledge.md#the-web-dashboard).

Nephthys registers its own webhook with the knowledge base on startup (and checks every 30 minutes), so it hears about new proposals in every space it has access to. It needs `read` on those spaces and permission to act for Slack users: `knowledge grant <client> <space> read` and `knowledge client act-as <client> slack`.

### Leaderboard

At midnight UK time each day, you get to see the stats for the day in the team channel, as well as a summary of open tickets that are over 10 days old or haven't had a message in 3 days.

Helpers can see more detailed stats at any time on the app home for the bot!

### Assigned Tickets

When you send a message in a help thread, that thread is assigned to you and it is up to you to resolve it. You can see a list of threads waiting for you on the app home - just select the Open Tickets tab at the top (it shows who each one is assigned to)

## Prerequisites

- Python (3.13 or later)
- uv
- A Slack workspace where you have permissions to install apps
- A tunneling tool, unless you run the bot in socket mode (see below)
- A PostgreSQL database (you can run one in Docker using the command below)

```bash
docker run --name hh-postgres -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres
```

For production, see [docs/deployment.md](docs/deployment.md) (Orchard).

## Setting up the Slack App

1. Go to [https://api.slack.com/apps](https://api.slack.com/apps) and click "Create New App".
2. Choose "From an app manifest" and select your workspace.
3. Paste a manifest:
   - `manifest.yml` for the production-style app, which receives events over HTTP at a public URL.
   - `manifest.dev.json` for local development. It uses socket mode, so no tunnel is needed.
4. Review and create the app.
5. In the "Basic Information" section, note down the `App Id`, `Client Id`, `Client Secret`, `Signing Secret`. For socket mode, also create an app-level token with the `connections:write` scope; it goes in `SLACK_APP_TOKEN`.
6. Go to "OAuth & Permissions" and install the app to your workspace. Note down the "Bot User OAuth Token".

[docs/slack-dev-test.md](docs/slack-dev-test.md) walks through setting up a dev workspace and checking each feature by hand.

## Setting up the Project

1. Clone the repository:

   ```sh
   git clone https://github.com/hackclub/nephthys-plus
   cd nephthys-plus
   ```

2. Install dependencies:

   ```sh
   uv sync
   source .venv/bin/activate # for bash/zsh
   source .venv/bin/activate.fish # for fish
   source .venv/bin/activate.csh # for csh
   source .venv/bin/activate.ps1 # for powershell
   ```

3. Copy the `.env.sample` file to `.env`:

   ```sh
   cp .env.sample .env
   ```

4. Edit the `.env` file and fill in the values. [docs/configuration.md](docs/configuration.md) lists every setting.

## Running the Application

1. If you aren't using socket mode (`SLACK_APP_TOKEN` unset), start your tunneling tool, expose the local server and note the HTTPS URL. Then, in your Slack app's settings:

   - In "Event Subscriptions" and "Interactivity & Shortcuts", set the request URL to your HTTPS URL followed by `/slack/events`.
   - In "OAuth & Permissions", set `Redirect URLs` to your HTTPS URL followed by `/slack/oauth_redirect`.

2. Install pre-commit hooks:

   ```sh
   uv run pre-commit install
   ```

3. Start your database and update the database schema (`DATABASE_URL` comes from `.env`):

   ```sh
   uv run piccolo migrations forwards all
   ```

4. Start the application:

   ```sh
   uv run nephthys
   ```

Your Slack app should now be running and connected to your Slack workspace!

### Running the knowledge base and dashboard

The knowledge base is part of the optional Nephthys Sharp upgrade. To run it next to the bot:

1. Create its schema. It uses `KB_DATABASE_URL`, or `DATABASE_URL` if that's unset:

   ```sh
   PICCOLO_CONF=knowledge.piccolo_conf uv run piccolo migrations forwards knowledge
   ```

2. Create a space and a client for Nephthys, and make yourself an admin:

   ```sh
   uv run knowledge space create dev "Dev"
   uv run knowledge client create nephthys-dev   # prints the API key once
   uv run knowledge grant nephthys-dev dev read,ingest
   uv run knowledge client act-as nephthys-dev slack
   uv run knowledge person admin slack:<your Slack ID>
   ```

3. Set `SHARP=true`, `KB_API_KEY` (the key from step 2) and `KB_SPACE=dev` in `.env` and restart Nephthys. It runs the knowledge base inside itself, at `http://localhost:3000/knowledge`.

   To run it as its own service instead, start it with `uv run --extra local-classifier knowledge serve` (port 3100) and also set `KB_URL=http://localhost:3100`.

The web dashboard needs its own client (`knowledge client create dashboard` and `knowledge client act-as dashboard slack`) and a Hack Club Auth app. [Fetch the private submodule](docs/knowledge.md#getting-the-dashboard), then start it with `uv run python -m dashboard` (port 3200); `DASHBOARD_DEV_LOGIN=true` lets you sign in as any Slack ID locally. All its settings are in [docs/knowledge.md](docs/knowledge.md#the-web-dashboard).

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

A work-in progress document with some codebase conventions can be found at [docs/contributing.md](docs/contributing.md).

The [#nephthys+-dev](https://hackclub.enterprise.slack.com/archives/C09QR2BH3GE) channel in the Slack is available for technical discussion or questions.

### Scripts

The codebase contains some scripts in the `nephthys/scripts/` directory to help with development and testing. They are documented below.

#### Adding Dummy Data

`add_dummy_data.py` is a script that adds a bunch of dummy (i.e. fake) support ticket records to the database, for stress-testing/performance testing.

Usage: `uv run nephthys/scripts/add_dummy_data.py <num_records>`

- Ensure you run it after `nephthys` has been run at least once (and once the DB has been initialized)
- It takes a while to run (adding 20k records takes ~50 seconds on my machine)
- Don't run this in production, obviously

## License

This project is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0-or-later). See [LICENSE](LICENSE).

Code contributed before the relicensing was released under the MIT License; its original notice is preserved in [LICENSE-MIT](LICENSE-MIT).
