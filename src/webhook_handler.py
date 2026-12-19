"""Entry point for the Lambda Function URL.

Routing by path: POST /webhook handles Telegram updates. /api/* is reserved
for a future Mini App API and returns 404 for now, as does any other path.

This file is only the shell: security, parsing and routing. Features live in
modules (see modules.py), which get commands, buttons, text and files.

Security:
- the request must carry X-Telegram-Bot-Api-Secret-Token == WEBHOOK_SECRET, else 403;
- only updates from OWNER_CHAT_ID are processed, everything else is silently ignored.

Telegram always gets 200 for authenticated requests, even on errors, so it
does not retry the same broken update forever.
"""

import base64
import hmac
import json
import logging
import os

import dates
import db
import modules
import telegram
import texts

logger = logging.getLogger()
logger.setLevel(logging.INFO)

OK = {"statusCode": 200, "body": ""}
FORBIDDEN = {"statusCode": 403, "body": ""}
NOT_FOUND = {"statusCode": 404, "body": ""}


def lambda_handler(event, context):
    """Route by path: POST /webhook -> Telegram; /api/* is reserved for a future Mini App."""
    path = event.get("rawPath") or "/"
    method = (event.get("requestContext") or {}).get("http", {}).get("method", "POST")
    if path == "/webhook" and method == "POST":
        return handle_webhook(event)
    return NOT_FOUND


def handle_webhook(event):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    got = headers.get("x-telegram-bot-api-secret-token", "").encode()
    if not hmac.compare_digest(got, os.environ["WEBHOOK_SECRET"].encode()):
        return FORBIDDEN

    try:
        body = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body)
        update = json.loads(body)
    except (ValueError, TypeError):
        logger.warning("Bad request body")
        return OK

    owner = int(os.environ["OWNER_CHAT_ID"])
    try:
        handle_update(update, owner)
    except Exception:
        logger.exception("Failed to handle update %s", update.get("update_id"))
        if _sender_id(update) == owner:
            try:
                telegram.send_message(owner, texts.ERROR)
            except Exception:
                logger.exception("Failed to send error message")
    return OK


def _sender_id(update):
    if "message" in update:
        return update["message"].get("chat", {}).get("id")
    if "callback_query" in update:
        return update["callback_query"].get("from", {}).get("id")
    return None


def handle_update(update, owner):
    if _sender_id(update) != owner:
        return  # not the owner: ignore silently
    if "callback_query" in update:
        handle_callback(update["callback_query"], owner)
    elif "message" in update:
        handle_message(update["message"], owner)


def handle_callback(cq, chat_id):
    prefix = (cq.get("data") or "").split(":", 1)[0]
    module = modules.find_callback_module(prefix)
    if module is None:
        telegram.answer_callback(cq["id"])  # old button of a module that is off, or garbage
        return
    module.handle_callback(chat_id, cq)


def handle_message(message, chat_id):
    if "document" in message:
        state = db.get_state(chat_id)
        if not any(m.handle_document(chat_id, message, state) for m in modules.enabled()):
            telegram.send_message(chat_id, texts.UNKNOWN_FILE)
        return

    text = (message.get("text") or "").strip()
    if not text:
        return

    if text.startswith("/"):
        command, _, args = text.partition(" ")
        command = command.split("@")[0].lower()
        handler = BUILTIN_COMMANDS.get(command) or modules.find_command(command)
        if handler:
            handler(chat_id, args.strip())
        else:
            telegram.send_message(chat_id, texts.UNKNOWN)
        return

    # Plain text: first a module that is waiting for an answer, then any module that takes free text.
    state = db.get_state(chat_id)
    enabled = modules.enabled()
    if any(m.handle_pending_text(chat_id, text, state) for m in enabled):
        return
    if any(m.handle_text(chat_id, text, state) for m in enabled):
        return
    telegram.send_message(chat_id, texts.UNKNOWN)


def cmd_start(chat_id, args):
    telegram.send_message(chat_id, texts.help_text())


def cmd_export(chat_id, args):
    export = {"version": 2}
    for m in modules.enabled():
        part = m.export(chat_id)
        if part is not None:
            export[m.name] = part
    content = json.dumps(export, ensure_ascii=False, indent=2).encode()
    filename = f"planabot-{dates.key(dates.today_kyiv())}.json"
    telegram.send_document(chat_id, filename, content, caption="Бекап PlanA 💾")


BUILTIN_COMMANDS = {
    "/start": cmd_start,
    "/help": cmd_start,
    "/export": cmd_export,
}
