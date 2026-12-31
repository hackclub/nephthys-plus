# Testing the knowledge base in a Slack dev workspace

Runs Nephthys and the knowledge base on your machine against a Slack
workspace you own, using socket mode, so nothing needs a public URL.

## 1. Make the dev app (once)

1. Use a Slack workspace you can install apps into (a free one is fine).
   Don't use the real Hack Club workspace.
2. At <https://api.slack.com/apps>, **Create New App → From a manifest**, pick
   the workspace and paste [`manifest.dev.json`](../manifest.dev.json).
3. **Basic Information → App-Level Tokens → Generate**, with the
   `connections:write` scope. That's `SLACK_APP_TOKEN` (`xapp-…`).
4. **Install to Workspace**. Then **OAuth & Permissions** has the bot token
   (`xoxb-…`) and the optional user token (`xoxp-…`). The signing secret is under
   **Basic Information**. For testing without the user token, see
   [Slack tokens and scopes](configuration.md#slack-tokens-and-scopes), including
   the bot `files:read` scope needed for FAQ and attachment access.
5. Make two channels, say `#help` and `#bts`, and invite the app to both
   (`/invite @nephthys plus dev`). Join `#bts` yourself: being in it is what
   makes you a helper.
6. Set `SHARP=true` in `.env`, and fill in the empty values at the top of it (channel IDs are under the
   channel name → About; your user ID is in your profile → ⋯ → Copy member
   ID).

## 2. Run it

```bash
KB_DATABASE_URL=postgresql://localhost/kb_dev KB_PORT=3100 uv run --extra local-classifier knowledge serve
```

```bash
uv run nephthys
```

Make yourself a knowledge base admin:

```bash
KB_DATABASE_URL=postgresql://localhost/kb_dev uv run knowledge person admin slack:<your user ID>
```

## 3. Click through

**App Home → Knowledge**
- [ ] The tab shows the `dev` space and your role.
- [ ] **Search** opens a modal; searching an empty space says nothing found.
- [ ] **Propose an entry** opens the form; submitting it posts to `#bts`.
- [ ] **Manage access** adds a second person (or a test account) as helper.

**#bts review message**
- [ ] Shows the question and answer, with Approve / Edit and approve / Reject.
- [ ] **Edit and approve**: change the answer, submit; the message updates to
      Approved by you, without buttons.
- [ ] Propose another, **Reject** with a reason; the message shows it.
- [ ] Click Approve on an already handled one: a private "already handled".
- [ ] As a helper (not admin), clicking Approve says you can't.

**Message shortcut**
- [ ] Post a question in `#help` (a ticket opens), reply in the thread, then
      ⋯ on your reply → **Add to knowledge base**. The form has the ticket's
      question and your reply filled in.

**Search and suggest**
- [ ] Search finds the approved entry; its menu has suggest a change /
      suggest removing, which open the form.
- [ ] Your proposals list in App Home shows pending ones with **Withdraw**.

**With `AI_API_KEY` set**
- [ ] Ask something in `#help` that an approved entry answers: the thread
      gets a nudge quoting the answer.
- [ ] Get a helper to answer a fresh question in `#help` and resolve it: a
      proposal from the bot ("from an answered question", linking the thread)
      appears in `#bts`.

Anything odd: note what you clicked and what you saw.
