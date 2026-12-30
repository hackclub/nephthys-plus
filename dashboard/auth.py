# Signing in with Hack Club Auth, sessions and CSRF tokens.
#
# The session cookie holds the person's Slack ID, which Hack Club Auth
# verified. Everything else (their spaces and roles) comes from the knowledge
# base on each request, so a role change takes effect at once.
import logging
import re
import secrets
from hmac import compare_digest

from authlib.integrations.starlette_client import OAuth
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import RedirectResponse
from starlette.responses import Response

from dashboard import config

SLACK_ID = re.compile(r"^[UW][A-Z0-9]{2,20}$")

oauth = OAuth()
if config.HCA_CLIENT_ID and config.HCA_CLIENT_SECRET:
    oauth.register(
        name="hca",
        client_id=config.HCA_CLIENT_ID,
        client_secret=config.HCA_CLIENT_SECRET,
        authorize_url=f"{config.HCA_BASE_URL}/oauth/authorize",
        access_token_url=f"{config.HCA_BASE_URL}/oauth/token",
        api_base_url=f"{config.HCA_BASE_URL}/api/v1/",
        client_kwargs={"scope": "slack_id"},
    )


class LoginRequired(Exception):
    pass


def slack_id(req: Request) -> str:
    value = req.session.get("slack_id")
    if not value:
        raise LoginRequired()
    return value


def csrf_token(req: Request) -> str:
    token = req.session.get("csrf")
    if not token:
        token = req.session["csrf"] = secrets.token_urlsafe(32)
    return token


class CsrfError(Exception):
    pass


MAX_FORM_BYTES = 4 * 1024 * 1024


class UploadError(Exception):
    """An uploaded file that can't be used; `fields` has the rest of the form."""

    def __init__(self, message: str, fields: dict[str, str]):
        super().__init__(message)
        self.fields = fields


async def form(req: Request, files: tuple[str, ...] = ()) -> dict[str, str]:
    """The posted form, after checking its CSRF token. Uploaded text files
    named in `files` are read in as text."""
    data = await req.form(max_part_size=MAX_FORM_BYTES)
    sent = data.get("csrf")
    expected = req.session.get("csrf")
    if not isinstance(sent, str) or not expected or not compare_digest(sent, expected):
        raise CsrfError()
    out = {k: v for k, v in data.items() if isinstance(v, str)}
    for name in files:
        upload = data.get(name)
        if not isinstance(upload, UploadFile) or not upload.filename:
            continue
        raw = await upload.read(MAX_FORM_BYTES + 1)
        if len(raw) > MAX_FORM_BYTES:
            raise UploadError("That file is too big (4 MB at most).", out)
        try:
            out[name] = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UploadError(
                "That file isn't text. Upload a Markdown (.md) or text (.txt) file.",
                out,
            )
    return out


def _sign_in(req: Request, slack: str, hca_id: str | None) -> None:
    req.session.clear()
    req.session["slack_id"] = slack
    if hca_id:
        req.session["hca_id"] = hca_id
    csrf_token(req)


async def log_in(req: Request) -> Response:
    if config.DEV_LOGIN and not (config.HCA_CLIENT_ID and config.HCA_CLIENT_SECRET):
        return RedirectResponse("/dev-login", status_code=303)
    hca = oauth.create_client("hca")
    if hca is None:
        return Response("Hack Club Auth isn't set up", status_code=500)
    return await hca.authorize_redirect(req, config.BASE_URL + "/oauth/callback")


async def callback(req: Request) -> Response:
    hca = oauth.create_client("hca")
    if hca is None:
        return Response("Hack Club Auth isn't set up", status_code=500)
    token = await hca.authorize_access_token(req)
    res = await hca.get("me", token=token)
    res.raise_for_status()
    identity: dict = res.json()["identity"]
    slack = identity.get("slack_id")
    if not slack or not SLACK_ID.match(slack):
        logging.info(f"Sign-in without a Slack account hca_id={identity.get('id')}")
        return Response(
            "You need a Hack Club Slack account to use the knowledge base.",
            status_code=403,
        )
    _sign_in(req, slack, identity.get("id"))
    logging.info(f"Signed in slack_id={slack}")
    return RedirectResponse("/", status_code=303)


async def dev_log_in(req: Request) -> Response:
    """Development only: sign in as any Slack ID."""
    if not config.DEV_LOGIN:
        return Response(status_code=404)
    who = (req.query_params.get("as") or "").strip()
    if not SLACK_ID.match(who):
        return Response(
            '<form><label>Sign in as Slack ID <input name="as" autofocus></label>'
            "<button>Sign in</button></form>",
            media_type="text/html",
        )
    _sign_in(req, who, None)
    return RedirectResponse("/", status_code=303)


async def log_out(req: Request) -> Response:
    req.session.clear()
    return RedirectResponse("/", status_code=303)
