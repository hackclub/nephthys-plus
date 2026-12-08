import json
import logging

from starlette.requests import Request
from starlette.responses import JSONResponse

from nephthys.actions.knowledge import handle_event
from nephthys.utils import knowledge as kb
from nephthys.utils.kb_signature import verify_signature


async def kb_webhook(req: Request):
    """Deliveries from the knowledge base. Anything but a 2xx makes it retry,
    so a Slack hiccup here isn't lost."""
    # A webhook registered while the knowledge base was on may still deliver
    if not kb.enabled():
        return JSONResponse({"error": "not_found"}, status_code=404)
    body = await req.body()
    secret = await kb.webhook_secret()
    if not secret or not verify_signature(
        secret, req.headers.get("kb-signature"), body
    ):
        return JSONResponse({"error": "invalid_signature"}, status_code=401)
    try:
        payload = json.loads(body)
    except ValueError:
        return JSONResponse({"error": "invalid_body"}, status_code=400)
    try:
        await handle_event(payload)
    except Exception:
        logging.exception(
            f"Failed to handle knowledge base event {payload.get('type')}"
        )
        return JSONResponse({"error": "failed"}, status_code=500)
    return JSONResponse({"ok": True})
