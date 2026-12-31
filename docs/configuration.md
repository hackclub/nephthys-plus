# Nephthys configuration options

Nephthys is configured using environment variables, which can be set
e.g. as Orchard template parameters or in a Docker compose file, or loaded from a `.env` file.

For development, copying and editing the [`.env.sample`](../.env.sample)
file is the easiest way to get started, but for production there are some
more options and features that you may wish to configure.

## Core environment variables

These should always be configured.

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `ENVIRONMENT` | Required | Set to `production` for production or staging deployments | `development` |
| `PORT` | Optional | HTTP server port | `3000` |
| `SLACK_USER_TOKEN` | Optional | Slack user token. FAQ canvas access, attachment downloads, ask-ai reads and queued thread cleanup prefer it when present, otherwise use `SLACK_BOT_TOKEN`. Workspace-admin features and button-based Slack search are unavailable without it | _Unset_ |
| `SLACK_BOT_TOKEN` | Required | Slack bot bot token | _N/A_ |
| `SLACK_SIGNING_SECRET` | Required | Slack bot signing secret | _N/A_ |
| `SLACK_MAINTAINER_ID` | Required | Slack user ID to ping on certain exceptions | _N/A_ |
| `SLACK_HEARTBEAT_CHANNEL` | Optional | Channel where "heartbeat" (debug) messages are set | _Unset_ (no heartbeat messages) |
| `SLACK_TICKET_CHANNEL` | Optional | Channel where unresolved threads will be kept. If unset, no ticket messages are posted and helpers work from the question threads | _Unset_ (no ticket messages) |
| `SLACK_BTS_CHANNEL` | Required | Support team channel, used for permission checks | _N/A_ |
| `SLACK_HELP_CHANNEL` | Required | Public channel where questions are asked | _N/A_ |
| `DATABASE_URL` | Required | PostgreSQL database connection URL | _N/A_ |
| `PROGRAM` | Required | Name of a transcript (see `transcripts/` folder) the bot will use for its strings. A name that matches no transcript uses the default strings, which you can customise with the [text variables](#custom-program-text) below | _N/A_ |
| `APP_TITLE` | Required | A title to be shown to helpers at the top of the App Home, and in the Lobby | _N/A_ |
| `BASE_URL` | Required | Public HTTPS URL that the bot's web server is accessible from | _N/A_ |
| `HELPER_OAUTH_CLIENT_ID` | Optional | Slack app client ID. With `HELPER_OAUTH_CLIENT_SECRET` and `TOKEN_ENCRYPTION_KEY`, enables helper OAuth: helpers connect from the App Home dashboard or on joining the bts channel so macros can delete their own trigger messages. Add `BASE_URL/slack/oauth/callback` as a redirect URL in the Slack app | _N/A_ |
| `HELPER_OAUTH_CLIENT_SECRET` | Optional | Slack app client secret | _N/A_ |
| `TOKEN_ENCRYPTION_KEY` | Optional | Fernet key used to encrypt stored helper tokens | _N/A_ |
| `SLACK_KB_CHANNEL` | Optional | Channel ID where [knowledge base](knowledge.md) proposals are posted for approval. Invite the bot to it | `SLACK_BTS_CHANNEL` |
| `SHARP` | Optional | `true` turns on the optional Nephthys Sharp upgrade, which adds the [knowledge base](knowledge.md). `false` behaves like Nephthys Plus and ignores the `KB_*` settings | `false` |
| `KB_URL` | Optional | URL of a separately run [knowledge base](knowledge.md) service. Leave it unset to run the knowledge base inside the bot (served at `/knowledge`). With `SHARP=true`, `KB_API_KEY` turns on the BTS review messages and the "Add to knowledge base" shortcut. The Knowledge tab shows whenever `SHARP=true`, and says the knowledge base isn't set up until `KB_API_KEY` is set | _Unset_ (runs inside the bot) |
| `KB_API_KEY` | Optional | This bot's knowledge base API key (`knowledge client create <name>`) | _Unset_ |
| `KB_SPACE` | Optional | The knowledge base space proposals go to by default, e.g. `summer-of-making` | _Unset_ (the first space you can use) |
| `KB_DISTILL` | Optional | Propose what resolved tickets taught to the knowledge base, for helpers to review. Needs the `ingest` grant and an AI key | `true` |
| `KB_SUGGEST` | Optional | Match new tickets against the knowledge base. `false` matches against the FAQ canvas only, while the knowledge base keeps running for other clients | `true` |
| `AI_DISTILL_MODEL` | Optional | The model that turns a resolved thread into a question and answer | `anthropic/claude-haiku-5.5` |

### Slack tokens and scopes

For a deployment without `SLACK_USER_TOKEN`, add **`files:read` to the bot scopes** in Slack's app settings and reinstall the app to grant it. The checked-in `manifest.yml` currently has `files:read` only under user scopes; its scopes are not changed automatically. The bot needs access to the FAQ canvas and attached files, including membership in the channels where they are shared. A scope alone does not grant access to private content. Failed FAQ refreshes keep the last successful copy; inaccessible attachments are skipped.

For ask-ai's bot fallback, also add bot **`bookmarks:read`** for its bookmark tool. Its other reads use the existing bot `channels:read`, `channels:history` and `users:read` scopes, plus `files:read` for canvases. Private channels and canvases remain excluded from ask-ai tool results even if the selected token can access them. An app-level `xapp-` token does not replace these bot permissions.

Button-based Slack message search still requires the user token. Bot `search:read.public` alone cannot enable it: Slack also requires an `action_token` from an eligible message event, which the current button flow does not supply. Without a user token, the search tool returns an explicit unavailable result, and ask-ai can use the ticket, FAQ, web pages and other accessible resources. No bot search scope is required for this fallback.

With Prometheus already configured, no moderation setup changes or new moderation scopes are needed. The queued cleanup utility's bot fallback can delete only messages posted by that bot. Slack permission failures are logged and are not retried as though more bot scopes could grant permission to delete other people's messages. Ticket resolution already uses bot-only root-message cleanup instead of queued whole-thread cleanup when no workspace-admin user token is available.

The remaining deployment user-token consumers determine which user scopes to keep:

| User scope | Keep when |
| ---------- | --------- |
| `files:read` | Keeping a user token for FAQ canvas access, attachment downloads or ask-ai canvases. A configured user token takes precedence over the bot token, so it still needs this scope even after adding bot `files:read` |
| `bookmarks:read` | Keeping a user token for ask-ai's channel bookmark tool |
| `search:read.public` | Keeping ask-ai's public Slack search (`assistant.search.context`) |
| `chat:write` | Keeping user-token queued cleanup or the workspace-admin moderation fallback. Prometheus does not use this scope |
| `channels:read` | Keeping a user token for ask-ai's public-channel checks |
| `channels:history` | Keeping a user token for ask-ai's public-thread reads or queued cleanup in a public ticket channel |
| `groups:history` | Keeping user-token queued cleanup in a private ticket channel |

The first four user scopes are in the current manifest. The last three are conditional additions for the optional user-token features above, not requirements for bot-only FAQ and attachment access. User `users:read` is not needed by these consumers: user lookups, including the workspace-admin check, use the bot token and its existing `users:read` scope.

If removing the deployment user token, the main app's `bookmarks:read`, `chat:write`, `files:read` and `search:read.public` user scopes can be removed, subject to helper OAuth's grant below. Ask-ai can stay enabled with bot reads, but loses workspace-wide Slack message search. No other bot scope removal is required for this change. Set `AI_HELP_MIN_TICKETS=-1` only if you no longer want to offer ask-ai at all. This does not change helper OAuth: retain its separate `chat:write` grant, including on the same Slack app if it also serves helper OAuth.

See Slack's [`files.info`](https://docs.slack.dev/reference/methods/files.info/), [`chat.delete`](https://docs.slack.dev/reference/methods/chat.delete/), [`conversations.replies`](https://docs.slack.dev/reference/methods/conversations.replies/) and [`assistant.search.context`](https://docs.slack.dev/reference/methods/assistant.search.context/) permission requirements. A user token can delete only messages that its user is allowed to delete in Slack; a bot token cannot delete other people's messages.

## Custom program text

When `PROGRAM` doesn't match a transcript in the `transcripts/` folder, the channels and maintainer come from the `SLACK_*` variables above, and you can set the bot's messages with the variables below instead of adding a transcript. They are ignored when `PROGRAM` matches a transcript. Use a literal `\n` for line breaks. Macro replies (`?faq`, `?fraud` and so on) always use their defaults.

<!-- prettier-ignore -->
| Variable | Description |
| -------- | ----------- |
| `FAQ_LINK` | Link to your FAQ, used in welcome messages and the FAQ macro |
| `FAQ_CANVAS_ID` | File ID of the FAQ canvas. Lets the bot link the exact FAQ entry that answers a ticket |
| `FAQ_EVENTS_QUESTION` | The FAQ canvas question whose answer lists each event with its help channel |
| `FAQ_SUGGESTION` | Reply when a FAQ entry matches. `{url}` and `{question}` are filled in |
| `EVENT_CHANNEL_SUGGESTION` | Reply pointing to an event's help channel. `{program}` and `{channel}` are filled in |
| `FIRST_TICKET_CREATE` | Welcome message for a first-time asker. `(user)` is replaced by their name |
| `TICKET_CREATE` | Welcome message for everyone else |
| `TICKET_RESOLVE` | Message when a ticket is resolved. `{user_id}` is the resolver |
| `TICKET_RESOLVE_STALE` | Message when a ticket is closed as stale |
| `TICKET_REOPEN` | Message when a ticket is reopened. `{helper_slack_id}` is the helper |
| `WAIT_TIME_ESTIMATE` | Line under the welcome message. `{wait}` is the typical wait. Empty turns it off |
| `RESOLVE_TICKET_BUTTON` | Text on the resolve button |
| `THREAD_BROADCAST_DELETE` | Message when someone posts outside the thread |
| `TICKET_FEEDBACK_TEXT` | Prompt shown for ticket feedback |

## AI provider

It is highly recommended to configure an AI provider, which is used to generate ticket titles and categories using an LLM.

Any OpenAI-compatible API works. The default is [Hack Club AI](https://ai.hackclub.com/), which is free for Hack Clubbers ([create an API key](https://ai.hackclub.com/keys)). If you're over 18, point `AI_BASE_URL` at a different provider.

If you don't wish to use AI features, you can skip this section.

| Variable      | Required? | Description                    | Default                            |
| ------------- | --------- | ------------------------------ | ---------------------------------- |
| `AI_API_KEY`  | Required  | API key for the provider       | _N/A_                              |
| `AI_BASE_URL` | Optional  | Any OpenAI-compatible base URL | `https://ai.hackclub.com/proxy/v1` |

The old `HACK_CLUB_AI_API_KEY` and `HACK_CLUB_AI_BASE_URL` names are still read as fallbacks.

> [!NOTE]
> Nephthys feeds Slack messages to LLMs, so to comply with the [Slack Scraping Policy](https://news.hackclub.com/news/scraping-use-policy/), you must use an API provider that does **not** use your prompts to train models.

### Category tags (Jev)

If you've created category tags, a decision model ([Jev](https://docs.typesafe.ai/)) automatically assigns each new ticket to one, using the tag descriptions. Nephthys calls it at `<AI_BASE_URL>/jev/systemone`, which Hack Club AI provides (Jev access is currently in closed beta on Hack Club AI, so ask for access). Providers without that endpoint will skip categorisation and log an error.

### AI models

You can configure which models are used for different AI tasks.

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `AI_TITLE_MODEL` | Optional | Model for generating ticket titles | `anthropic/claude-haiku-5.5` |
| `DECISION_BACKEND` | Optional | `local` uses the self-hosted classifiers (`LOCAL_CATEGORY_MODEL_PATH`, `FAQ_MODEL_PATH`); `jev` uses Jev for categories, team tags, FAQ matching, credit and stale closing, falling back to `AI_FALLBACK_MODEL` (Haiku 5.5) if Jev fails | `jev` |
| `AI_CATEGORY_MODEL` | Optional | Jev model for categorising tickets | `jev-latest` |
| `AI_HELP_MODEL` | Optional | Model for the "BETA ask ai" button | `anthropic/claude-haiku-5.5` |

### Attached files

When a question has images, PDFs or text files attached, they are sent to `AI_TITLE_MODEL` along with the message when it writes the ticket title, so that model must accept file input. All of them are sent: images up to 5 MB each, PDFs up to 10 MB each and text files, up to 20 MB in total per message. Other file types are ignored. Category tagging and FAQ matching only see the message text. Files are downloaded with `SLACK_USER_TOKEN` when present, otherwise `SLACK_BOT_TOKEN`; the selected token needs `files:read` and access to the file. As with other AI features, the files are sent to your AI provider, so it must not train on your prompts.

### Identity verification (IDV) and FAQ matching

When picking an FAQ entry, the bot looks up the asker on Flaron (`FLARON_URL`, default `https://flaron.halceon.dev`). If they haven't been identity verified, the model is told that and nothing else: the Flaron data itself is never sent to it. If the lookup fails or the status is unclear, matching just proceeds without the hint.

### Wait time estimate

The welcome message in a new question's thread ends with a line like "typical wait right now: about 25 minutes". It's the average time to a first reply (from anyone but the poster) over the last 7 days, without the fastest and slowest 7%. Tickets still waiting count up to now, and tickets closed without a reply are ignored. Nothing is shown until there are at least 5 tickets in that window. Edit or empty the transcript's `wait_time_estimate` to change or remove it.

### "BETA ask ai" button

By default new tickets from users with at least 4 past tickets get this button. With `SHARP=true` it is off by default, since FAQ suggestions from the [knowledge base](knowledge.md) replace it. When it is on, new tickets from users with at least that many past tickets then get a **BETA ask ai** button. Clicking it lets the bot use the ticket, FAQ, channel bookmarks, canvases and web pages, then reply in the thread with a cited answer and a "may be inaccurate" disclaimer. Reads and canvas download headers prefer `SLACK_USER_TOKEN` when present, otherwise `SLACK_BOT_TOKEN`, subject to the selected token's access. With a user token, it can also search public Slack messages using `search:read.public`. Without one, button-based Slack search is unavailable; adding bot search scopes alone does not enable it. See [Slack tokens and scopes](#slack-tokens-and-scopes) for required permissions. User lookups use the bot's `users:read`. Helpers still follow up as normal.

| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `AI_HELP_MIN_TICKETS` | Optional | Show the button to users with _at least_ this many past tickets. `-1` disables it | `4`, or `-1` with `SHARP=true` |

## Logging

You can customise logging. I'd recommend setting `LOG_LEVEL` to `INFO` in production to aid in troubleshooting issues with e.g. tickets failing to resolve or be created.

Log level definitions are roughly as follows:

- `INFO` - Normal operations of the bot
- `WARNING` - Things that may suggest an issue, but don't immediately cause any problems
- `ERROR` - Something happened that shouldn't have; a function or event handler may have failed

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `LOG_LEVEL` | Optional | Set the default log level | `WARNING` |
| `LOG_LEVEL_STDERR` | Optional | Override the log level for console output | Value of LOG_LEVEL |

Warnings and errors are also posted to `SLACK_HEARTBEAT_CHANNEL`, and errors ping `SLACK_MAINTAINER_ID`. Logs that come from the same place with the same exception type, and differ only in ids or numbers, count as one error. Each error is posted once per window with a count, then its repeats are only counted for a cooldown and reported as "N more since last time".

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `SLACK_LOG_FLUSH_SECONDS` | Optional | Collect logs for this long and post them as one message | `60` |
| `SLACK_LOG_COOLDOWN_SECONDS` | Optional | After an error is posted, only count its repeats for this long | `1800` |
| `SLACK_LOG_MAX_PINGS` | Optional | How many times one error pings the maintainer per reset window. Later posts of it in that window don't ping. `0` means no limit | `3` |
| `SLACK_LOG_PING_RESET_SECONDS` | Optional | An error's ping count starts over this long after its first ping. `0` means only when the bot restarts | `86400` (a day) |
| `SLACK_LOG_SUMMARY` | Optional | When a cooldown ends with repeats held back, post their count on its own. If `false`, the count only shows the next time the error is posted | `true` |

## Ticket feedback

Enabling this feature prompts the asker of a question to give feedback after their ticket is resolved. Feedback is stored in the database.

This feature is recommended.

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `ENABLE_FEEDBACK` | Required | Enable the feedback prompt | `false` |

## HCA integration (for Nephthys Lobby and API keys)

Configuring Hack Club Auth (HCA) integration allows Hack Clubbers to log into the Lobby and create API keys for privileged API access.

If this is not configured, the Lobby will be unavailable (although API keys in the database will continue to work). It is recommended to configure HCA to provide a way for API users to access to privileged data (message contents).

To set this up, you'll need to create a [new HCA Oauth app](https://auth.hackclub.com/developer/apps/new) (you must have developer mode enabled on HCA) with the `slack_id` scope. The redirect URI should be your Nephthys base URL + `/oauth/callback`.

The `SESSION_SECRET` is a secret key used to sign session cookies. If someone gains access to it, they can impersonate any user. Generate one securely with a command like `openssl rand -base64 32`

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `HCA_CLIENT_ID` | Required | Client ID from your HCA OAuth App | _N/A_ |
| `HCA_CLIENT_SECRET` | Required | Client secret from your HCA OAuth App | _N/A_ |
| `SESSION_SECRET` | Required | Secure, randomly-generated secret key for signing sessions | _N/A_ |
| `HCA_BASE_URL` | Optional | The base URL for HCA | `https://auth.hackclub.com` |

## OpenTelemetry log drain

For observability nerds, logs can be optionally sent to an OpenTelemetry-compatible endpoint.

If you don't want to configure this, or don't know what OpenTelemetry is, skip this section.

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` | Required | Export logs to an OpenTelemetry endpoint | _Unset_ (feature disabled) |
| `OTEL_EXPORTER_OTLP_LOGS_BASIC_AUTH` | Optional | If HTTP Basic Authentication is required for the OTLP endpoint, specify it here | _Unset_ |
| `OTEL_SERVICE_NAME` | Optional | You can change the OTel service name if you want, but you don't have to | `nephthys` |
| `LOG_LEVEL_OTEL` | Optional | Override the log level for OpenTelemetry output | Value of LOG_LEVEL |

## Stale ticket auto-close

Using this feature is **not recommended** for most help channels, as tickets being automatically close after X days is frustrating for question askers and hides the real number of unanswered questions.

<!-- prettier-ignore -->
| Variable | Required? | Description | Default |
| -------- | --------- | ----------- | ------- |
| `STALE_TICKET_DAYS` | Required | Enable stale ticket auto-close; tickets inactive for this many days will be automatically closed, but only if Jev (when AI is configured) agrees; leave unset to disable | _Unset_ (disabled) |

## Other feature flags

You may wish to disable the daily summary for every low-traffic support channels.

<!-- prettier-ignore -->
| Variable | Description | Default |
| -------- | ----------- | ------- |
| `DAILY_SUMMARY` | Set this to false to disable daily summary messages in the BTS channel | `true` |
| `DELETE_SLACKBOT_RESPONSES` | Set this to false to keep top-level Slackbot auto-responses in the help channel. When on, Nephthys deletes them (replies in threads are left alone) as they're posted, which needs a Prometheus API key or a workspace admin `SLACK_USER_TOKEN`; without either it leaves them alone | `true` |
| `CREDIT_NON_HELPERS` | Set this to false to only credit helpers for resolved tickets (non-helpers are never credited) | `true` |
| `ANCHOR_APPROVALS_REQUIRED` | How many distinct helpers (the proposer counts as one) must approve a change to the channel anchor before it goes live | `3` |
| `ANCHOR_PROPOSAL_EXPIRY_DAYS` | How many days a pending anchor change waits for approvals before it's discarded; set to `0` to never expire | `21` |
| `DAILY_SUMMARY_MAX_TICKETS` | Maximum number of not-yet-closed tickets listed in the daily summary | `50` |
| `FAQ_MODEL_THRESHOLD` | How confident the local FAQ model must be before it suggests an entry | `0.45` |
| `LOCAL_MODEL_URL` | Private `https://` URL the container downloads `faq_model.pkl` and `category_model.pkl` from at startup. Without it the local classifiers are off | none |
| `FAQ_MODEL_SHA256`, `CATEGORY_MODEL_SHA256` | SHA-256 of each model file (`sha256sum faq_model.pkl`). A model without one, or that doesn't match, isn't loaded, since loading a pickle runs code | none |
