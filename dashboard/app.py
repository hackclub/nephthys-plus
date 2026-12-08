# The dashboard's pages. Every page asks the knowledge base, as the
# signed-in person, what they may see and do; the knowledge base enforces it
# again on every change, so nothing here is trusted for permissions.
import contextlib
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.responses import RedirectResponse
from starlette.responses import Response
from starlette.routing import Mount
from starlette.routing import Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from dashboard import auth
from dashboard import config
from dashboard import kb
from dashboard.kb import KBError

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
# Starlette only autoescapes .html by default; everything here shows text
# people wrote, so escape every template
templates.env.autoescape = True
templates.env.filters["web_url"] = lambda url: (
    url if isinstance(url, str) and re.match(r"^https?://", url) else None
)
templates.env.filters["urlpath"] = lambda ref: quote(ref, safe="/")
templates.env.globals["csrf"] = auth.csrf_token

KIND_LABELS = {
    "create": "add an entry",
    "update": "change an entry",
    "archive": "remove an entry",
}
ERRORS = {
    "forbidden": "You can't do that in this space. Ask one of its admins.",
    "unknown_person": "You don't have access to the knowledge base yet. Ask an admin to add you.",
    "proposal_closed": "Someone already handled this proposal.",
    "proposal_not_found": "That proposal doesn't exist, or isn't yours to see.",
    "entry_not_found": "That entry doesn't exist.",
    "space_not_found": "You don't have access to that space.",
    "managed_by_source": "This entry comes from a synced document (like the FAQ canvas). Change it there.",
    "entry_archived": "That entry has already been removed.",
    "duplicate": "There's already an entry asking nearly the same question.",
    "duplicate_proposal": "Someone has already proposed nearly the same question.",
    "unreachable": "The knowledge base isn't responding right now. Try again in a bit.",
    "invalid_body": "Something in the form isn't right.",
    "source_not_found": "That document doesn't exist, or has been removed.",
    "too_many_entries": "That document has too many questions (2000 at most). Split it up.",
    "entry_too_long": "One of the questions or answers is too long.",
}
PAGE_SIZE = 50


def error_text(e: KBError) -> str:
    text = ERRORS.get(e.error) or f"That didn't work ({e.error})."
    if e.error == "entry_too_long" and isinstance(e.detail, str):
        text += f" {e.detail}"
    return text


def flash(req: Request, text: str, kind: str = "ok") -> None:
    req.session.setdefault("flash", []).append({"text": text, "kind": kind})


def take_flash(req: Request) -> list[dict]:
    return req.session.pop("flash", [])


def render(req: Request, name: str, http_status: int = 200, **context: Any) -> Response:
    return templates.TemplateResponse(
        req,
        name,
        {
            "slack_id": req.session.get("slack_id"),
            "flashes": take_flash(req),
            "kind_labels": KIND_LABELS,
            **context,
        },
        status_code=http_status,
    )


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


async def me(req: Request) -> dict[str, Any]:
    return await kb.call(auth.slack_id(req), "GET", "/v1/me")


async def space_access(req: Request, slug: str) -> dict[str, Any]:
    """The space as the person sees it: role and permissions. 404 if they
    have no access."""
    for space in (await me(req))["spaces"]:
        if space["slug"] == slug:
            return space
    raise KBError(404, "space_not_found")


def can(space: dict[str, Any], permission: str) -> bool:
    return permission in space["permissions"]


def sp(slug: str) -> str:
    return "/v1/spaces/" + quote(slug, safe="")


def form_fields(data: dict[str, str]) -> dict[str, Any]:
    """Entry fields from a form, with empty ones left out."""
    out: dict[str, Any] = {}
    for name in ("question", "answer", "url", "visibility"):
        value = (data.get(name) or "").strip()
        if value:
            out[name] = value
    return out


# --- pages --------------------------------------------------------------------


async def home(req: Request) -> Response:
    if not req.session.get("slack_id"):
        return render(req, "login.jinja", dev_login=config.DEV_LOGIN)
    try:
        spaces = (await kb.call(auth.slack_id(req), "GET", "/v1/spaces"))["spaces"]
    except KBError as e:
        if e.error == "unknown_person":
            return render(req, "no_access.jinja", http_status=403)
        raise
    if not spaces:
        return render(req, "no_access.jinja", http_status=403)
    return render(req, "spaces.jinja", spaces=spaces)


async def space_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    who = auth.slack_id(req)
    query = (req.query_params.get("q") or "").strip()[:1000]
    status = req.query_params.get("status", "approved")
    if status not in ("approved", "archived"):
        status = "approved"
    results = None
    entries: list[dict] = []
    next_after = None
    if query:
        results = (
            await kb.call(
                who, "GET", sp(slug) + "/search", params={"q": query, "k": 15}
            )
        )["results"]
    else:
        after = req.query_params.get("after", "0")
        data = await kb.call(
            who,
            "GET",
            sp(slug) + "/entries",
            params={
                "status": status,
                "limit": PAGE_SIZE,
                "after": after if after.isdigit() else "0",
            },
        )
        entries, next_after = data["entries"], data["next"]
    pending = None
    if can(space, "propose"):
        pending = len(
            (
                await kb.call(
                    who,
                    "GET",
                    sp(slug) + "/proposals",
                    params={"status": "pending", "limit": 200},
                )
            )["proposals"]
        )
    return render(
        req,
        "space.jinja",
        space=space,
        query=query,
        results=results,
        entries=entries,
        status=status,
        next_after=next_after,
        pending=pending,
    )


async def entry_page(req: Request) -> Response:
    slug, entry_id = req.path_params["space"], req.path_params["id"]
    space = await space_access(req, slug)
    entry = await kb.call(auth.slack_id(req), "GET", f"{sp(slug)}/entries/{entry_id}")
    return render(
        req,
        "entry.jinja",
        space=space,
        entry=entry,
        editing=req.query_params.get("edit") == "1",
    )


async def entry_edit(req: Request) -> Response:
    slug, entry_id = req.path_params["space"], req.path_params["id"]
    data = await auth.form(req)
    changes = form_fields(data)
    if "url" not in changes:
        changes["url"] = None
    await kb.call(
        auth.slack_id(req), "PATCH", f"{sp(slug)}/entries/{entry_id}", json=changes
    )
    flash(req, "Saved.")
    return back(f"/s/{slug}/e/{entry_id}")


async def entry_archive(req: Request) -> Response:
    slug, entry_id = req.path_params["space"], req.path_params["id"]
    await auth.form(req)
    await kb.call(auth.slack_id(req), "DELETE", f"{sp(slug)}/entries/{entry_id}")
    flash(req, "Removed.")
    return back(f"/s/{slug}")


async def propose_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    kind = req.query_params.get("kind", "create")
    if kind not in KIND_LABELS:
        kind = "create"
    entry = None
    if kind != "create":
        entry_id = req.query_params.get("entry", "")
        if not entry_id.isdigit():
            raise KBError(404, "entry_not_found")
        entry = await kb.call(
            auth.slack_id(req), "GET", f"{sp(slug)}/entries/{entry_id}"
        )
    return render(req, "propose.jinja", space=space, kind=kind, entry=entry)


async def propose_submit(req: Request) -> Response:
    slug = req.path_params["space"]
    data = await auth.form(req)
    kind = data.get("kind", "create")
    body: dict[str, Any] = {"kind": kind}
    note = (data.get("note") or "").strip()
    if note:
        body["note"] = note
    if kind == "create":
        body.update(form_fields(data))
    else:
        entry_id = data.get("entry_id", "")
        if not entry_id.isdigit():
            raise KBError(404, "entry_not_found")
        body["entry_id"] = int(entry_id)
        if kind == "update":
            entry = await kb.call(
                auth.slack_id(req), "GET", f"{sp(slug)}/entries/{entry_id}"
            )
            body.update(
                {k: v for k, v in form_fields(data).items() if v != entry.get(k)}
            )
    try:
        proposal = await kb.call(
            auth.slack_id(req),
            "POST",
            sp(slug) + "/proposals",
            json=body,
            params={"allow_duplicate": "true"} if data.get("allow_duplicate") else None,
        )
    except KBError as e:
        if e.error in ("duplicate", "duplicate_proposal"):
            space = await space_access(req, slug)
            flash(req, f"{error_text(e)} {e.detail or ''}", "warn")
            return render(
                req,
                "propose.jinja",
                http_status=409,
                space=space,
                kind=kind,
                entry=None,
                values=data,
                offer_duplicate=True,
            )
        raise
    flash(req, "Proposed. An admin of the space will review it.")
    return back(f"/s/{slug}/p/{proposal['id']}")


async def proposals_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    status = req.query_params.get("status", "pending")
    if status not in ("pending", "approved", "rejected", "withdrawn"):
        status = "pending"
    mine = req.query_params.get("mine") == "true" or not can(space, "review")
    data = await kb.call(
        auth.slack_id(req),
        "GET",
        sp(slug) + "/proposals",
        params={"status": status, "mine": str(mine).lower(), "limit": 100},
    )
    return render(
        req,
        "proposals.jinja",
        space=space,
        proposals=data["proposals"],
        status=status,
        mine=mine,
    )


async def proposal_page(req: Request) -> Response:
    slug, pid = req.path_params["space"], req.path_params["id"]
    space = await space_access(req, slug)
    proposal = await kb.call(auth.slack_id(req), "GET", f"{sp(slug)}/proposals/{pid}")
    return render(
        req,
        "proposal.jinja",
        space=space,
        p=proposal,
        mine=f"slack:{auth.slack_id(req)}"
        in ((proposal.get("proposed_by") or {}).get("identities") or []),
    )


async def proposal_action(req: Request) -> Response:
    slug, pid, action = (
        req.path_params["space"],
        req.path_params["id"],
        req.path_params["action"],
    )
    if action not in ("approve", "reject", "withdraw"):
        raise HTTPException(404)
    data = await auth.form(req)
    body: dict[str, Any] = {}
    note = (data.get("note") or "").strip()
    if note and action != "withdraw":
        body["note"] = note
    if action == "approve" and data.get("edited") == "1":
        body.update(form_fields(data))
        body.setdefault("url", None)  # emptied: no link
    await kb.call(
        auth.slack_id(req), "POST", f"{sp(slug)}/proposals/{pid}/{action}", json=body
    )
    flash(
        req,
        {"approve": "Approved.", "reject": "Rejected.", "withdraw": "Withdrawn."}[
            action
        ],
    )
    return back(f"/s/{slug}/p/{pid}")


async def members_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    members = (await kb.call(auth.slack_id(req), "GET", sp(slug) + "/members"))[
        "members"
    ]
    for m in members:
        m["slack"] = next(
            (i.split(":", 1)[1] for i in m["identities"] if i.startswith("slack:")),
            None,
        )
    return render(req, "members.jinja", space=space, members=members)


async def members_submit(req: Request) -> Response:
    slug = req.path_params["space"]
    data = await auth.form(req)
    who = (data.get("slack_id") or "").strip().upper()
    if not auth.SLACK_ID.match(who):
        flash(req, "That doesn't look like a Slack user ID (U…).", "warn")
        return back(f"/s/{slug}/members")
    if who == auth.slack_id(req):
        flash(req, "Ask another admin to change your own access.", "warn")
        return back(f"/s/{slug}/members")
    role = data.get("role")
    path = f"{sp(slug)}/members/slack:{who}"
    if role == "none":
        await kb.call(auth.slack_id(req), "DELETE", path)
        flash(req, f"Removed {who}.")
    elif role in ("helper", "admin"):
        name = (data.get("name") or "").strip() or None
        await kb.call(
            auth.slack_id(req), "PUT", path, json={"role": role, "name": name}
        )
        flash(req, f"{who} is now {'an admin' if role == 'admin' else 'a helper'}.")
    return back(f"/s/{slug}/members")


# --- documents ----------------------------------------------------------------

# Documents added here are named dashboard/<title>, so they can't collide
# with the ones bots keep in sync (faq-canvas/F0123 and so on)
SOURCE_PREFIX = "dashboard/"
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def source_ref(title: str) -> str:
    return SOURCE_PREFIX + (
        _NOT_SLUG.sub("-", title.lower()).strip("-")[:80] or "document"
    )


def source_api(slug: str, ref: str) -> str:
    return sp(slug) + "/sources/" + quote(ref, safe="/")


def source_page_path(slug: str, ref: str) -> str:
    return f"/s/{slug}/source/" + quote(ref, safe="/")


def sync_summary(result: dict[str, Any]) -> str:
    if result["unchanged"]:
        return "Saved. None of its questions changed."
    parts = [
        f"{result[key]} {label}"
        for key, label in (
            ("created", "added"),
            ("updated", "changed"),
            ("archived", "removed"),
        )
        if result[key]
    ]
    return "Saved. " + (
        ", ".join(parts) + "." if parts else "Only the title or link changed."
    )


async def sources_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    sources = (await kb.call(auth.slack_id(req), "GET", sp(slug) + "/sources"))[
        "sources"
    ]
    return render(req, "sources.jinja", space=space, sources=sources)


async def source_page(req: Request) -> Response:
    slug, ref = req.path_params["space"], req.path_params["ref"]
    space = await space_access(req, slug)
    source = await kb.call(auth.slack_id(req), "GET", source_api(slug, ref))
    editing = (
        req.query_params.get("edit") == "1"
        and source["editable"]
        and can(space, "ingest")
    )
    return render(
        req,
        "source.jinja",
        space=space,
        source=source,
        editing=editing,
        values={
            "title": source["title"],
            "url": source["url"],
            "content": source["content"],
        },
    )


async def source_new_page(req: Request) -> Response:
    slug = req.path_params["space"]
    space = await space_access(req, slug)
    if not can(space, "ingest"):
        raise KBError(403, "forbidden")
    return render(req, "source_new.jinja", space=space, values={})


async def source_new_submit(req: Request) -> Response:
    return await save_source(req, None)


async def source_submit(req: Request) -> Response:
    return await save_source(req, req.path_params["ref"])


async def save_source(req: Request, ref: str | None) -> Response:
    """Preview, save or delete a document. `ref` is None for a new one."""
    slug = req.path_params["space"]
    who = auth.slack_id(req)
    try:
        data = await auth.form(req, files=("file",))
        upload_error = None
    except auth.UploadError as e:
        data, upload_error = e.fields, str(e)
    action = data.get("action", "save")
    if ref is not None and action == "delete":
        result = await kb.call(who, "DELETE", source_api(slug, ref))
        n = result["archived"]
        flash(
            req, f"Removed the document and its {n} {'entry' if n == 1 else 'entries'}."
        )
        return back(f"/s/{slug}/sources")

    space = await space_access(req, slug)
    is_new = ref is None
    values = {
        "title": (data.get("title") or "").strip(),
        "url": (data.get("url") or "").strip(),
        "content": (data.get("file") or data.get("content") or "").replace(
            "\r\n", "\n"
        ),
    }

    def again(http_status: int, preview: dict | None = None) -> Response:
        if is_new:
            return render(
                req,
                "source_new.jinja",
                http_status=http_status,
                space=space,
                values=values,
                preview=preview,
            )
        return render(
            req,
            "source.jinja",
            http_status=http_status,
            space=space,
            source={"ref": ref, "title": values["title"], "editable": True},
            editing=True,
            values=values,
            preview=preview,
        )

    if upload_error:
        flash(req, upload_error, "warn")
        return again(422)
    if not values["title"]:
        flash(req, "Give the document a title.", "warn")
        return again(422)
    if not values["content"].strip():
        flash(req, "Paste the document, or upload it as a file.", "warn")
        return again(422)
    if ref is None:
        ref = source_ref(values["title"])
        try:
            await kb.call(who, "GET", source_api(slug, ref))
        except KBError as e:
            if e.error != "source_not_found":
                raise
        else:
            flash(
                req,
                "There's already a document with that title. Pick another, or edit that one.",
                "warn",
            )
            return again(409)

    body = {
        "format": "markdown",
        "title": values["title"],
        "url": values["url"] or None,
        "content": values["content"],
    }
    path = source_api(slug, ref)
    try:
        preview = await kb.call(who, "PUT", path, json=body, params={"dry_run": "true"})
        if preview["entries"] == 0:
            flash(
                req,
                "No questions found. Check the layout described under the text box.",
                "warn",
            )
            return again(422)
        if action == "preview":
            return again(200, preview)
        result = await kb.call(who, "PUT", path, json=body)
    except KBError as e:
        if e.status in (400, 413, 422):
            flash(req, error_text(e), "warn")
            return again(422)
        raise
    flash(req, sync_summary(result))
    return back(source_page_path(slug, ref))


async def health(req: Request) -> Response:
    # The shape the image's HEALTHCHECK looks for
    return JSONResponse({"healthy": True})


# --- errors -------------------------------------------------------------------


async def on_kb_error(req: Request, exc: Exception) -> Response:
    assert isinstance(exc, KBError)
    if exc.error == "unknown_person":
        return render(req, "no_access.jinja", http_status=403)
    status = exc.status if exc.status in (400, 403, 404, 409, 422) else 502
    return render(req, "error.jinja", http_status=status, message=error_text(exc))


async def on_login_required(req: Request, exc: Exception) -> Response:
    if req.method == "GET":
        return back("/")
    return Response(status_code=401)


async def on_csrf(req: Request, exc: Exception) -> Response:
    return render(
        req,
        "error.jinja",
        http_status=403,
        message="That form expired. Go back, reload and try again.",
    )


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    config.check()
    yield
    await kb.close()


SPACE = "/s/{space:str}"
app = Starlette(
    debug=not config.PRODUCTION,
    routes=[
        Route("/", home),
        Route("/health", health),
        Route("/login", auth.log_in),
        Route("/oauth/callback", auth.callback),
        Route("/dev-login", auth.dev_log_in),
        Route("/logout", auth.log_out, methods=["POST"]),
        Route(SPACE, space_page),
        Route(SPACE + "/e/{id:int}", entry_page),
        Route(SPACE + "/e/{id:int}", entry_edit, methods=["POST"]),
        Route(SPACE + "/e/{id:int}/archive", entry_archive, methods=["POST"]),
        Route(SPACE + "/propose", propose_page),
        Route(SPACE + "/propose", propose_submit, methods=["POST"]),
        Route(SPACE + "/proposals", proposals_page),
        Route(SPACE + "/p/{id:int}", proposal_page),
        Route(SPACE + "/p/{id:int}/{action:str}", proposal_action, methods=["POST"]),
        Route(SPACE + "/members", members_page),
        Route(SPACE + "/members", members_submit, methods=["POST"]),
        Route(SPACE + "/sources", sources_page),
        Route(SPACE + "/sources/new", source_new_page),
        Route(SPACE + "/sources/new", source_new_submit, methods=["POST"]),
        Route(SPACE + "/source/{ref:path}", source_page),
        Route(SPACE + "/source/{ref:path}", source_submit, methods=["POST"]),
        Mount("/static", StaticFiles(directory=HERE / "static"), name="static"),
    ],
    middleware=[
        Middleware(
            SessionMiddleware,
            secret_key=config.SESSION_SECRET,
            session_cookie="kb_dashboard",
            https_only=config.PRODUCTION,
            same_site="lax",
            max_age=30 * 86400,
        )
    ],
    exception_handlers={
        KBError: on_kb_error,
        auth.LoginRequired: on_login_required,
        auth.CsrfError: on_csrf,
    },
    lifespan=lifespan,
)
