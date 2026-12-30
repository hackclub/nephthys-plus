import os
import secrets

ENVIRONMENT = os.environ.get("DASHBOARD_ENVIRONMENT") or os.environ.get(
    "ENVIRONMENT", "development"
)
PRODUCTION = ENVIRONMENT == "production"
PORT = int(os.environ.get("DASHBOARD_PORT", "3200"))
BASE_URL = (os.environ.get("DASHBOARD_BASE_URL") or f"http://localhost:{PORT}").rstrip(
    "/"
)

# The knowledge base, and this dashboard's own API key for it. The key needs
# no grants, only permission to act for Slack users:
#   knowledge client act-as <client> slack
KB_URL = (os.environ.get("KB_URL") or "").rstrip("/")
KB_API_KEY = os.environ.get("KB_API_KEY") or ""

HCA_CLIENT_ID = os.environ.get("HCA_CLIENT_ID") or ""
HCA_CLIENT_SECRET = os.environ.get("HCA_CLIENT_SECRET") or ""
HCA_BASE_URL = os.environ.get("HCA_BASE_URL", "https://auth.hackclub.com").rstrip("/")

SESSION_SECRET = os.environ.get("SESSION_SECRET") or ""
if not SESSION_SECRET:
    if PRODUCTION:
        raise SystemExit("SESSION_SECRET must be set in production")
    SESSION_SECRET = secrets.token_urlsafe(32)

# Development only: sign in as any Slack ID at /dev-login, without Hack Club
# Auth. Refused in production.
DEV_LOGIN = not PRODUCTION and os.environ.get("DASHBOARD_DEV_LOGIN") == "true"


def check() -> None:
    missing = [n for n, v in (("KB_URL", KB_URL), ("KB_API_KEY", KB_API_KEY)) if not v]
    if not (HCA_CLIENT_ID and HCA_CLIENT_SECRET) and not DEV_LOGIN:
        missing.append("HCA_CLIENT_ID and HCA_CLIENT_SECRET")
    if missing:
        raise SystemExit(f"The dashboard needs {', '.join(missing)}")
