# Nephthys dashboard

The web dashboard for the Nephthys knowledge base. Helpers and admins sign in
with Hack Club Auth to search, propose, review proposals, manage members and add
FAQ documents. It only talks to the knowledge base over its HTTP API.

It lives in `dashboard/` of nephthys-plus; `docs/knowledge.md` describes what
it does.

## Running it

From the repository root:

```bash
uv run python -m dashboard
```

To deploy it, build `dashboard/Dockerfile` with `dashboard/` as the build context. It listens on port 3000.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `KB_URL`, `KB_API_KEY` | required | The knowledge base, and the dashboard client's key |
| `HCA_CLIENT_ID`, `HCA_CLIENT_SECRET` | required | A Hack Club Auth app with the `slack_id` scope; its redirect URL is `<DASHBOARD_BASE_URL>/oauth/callback` |
| `SESSION_SECRET` | required in production | Signs the session cookie |
| `ENVIRONMENT` | `development` | Set to `production` when deployed |
| `DASHBOARD_BASE_URL` | `http://localhost:<port>` | Where it's served |
| `DASHBOARD_PORT` | 3200 (3000 in Docker) | |
| `HCA_BASE_URL` | `https://auth.hackclub.com` | |
| `DASHBOARD_DEV_LOGIN` | off | `true` adds `/dev-login`, which signs in as any Slack ID. Ignored in production |
