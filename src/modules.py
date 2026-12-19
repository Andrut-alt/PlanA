"""Feature modules and the registry that wires them into the bot.

The bot is a thin shell (webhook_handler, scheduler_handler) around feature
modules. Each module is a package with a `module.py` that exposes `MODULE`,
an instance of `Module`. Which modules are on is set by the MODULES env var
(comma separated, order matters), e.g. MODULES=vocab or MODULES=vocab,planner.

Adding a feature = a new package + one line in AVAILABLE. Nothing in the
shell needs to change:

    commands         "/quiz" -> (handler(chat_id, args), "menu text" or None)
    callback_prefix  buttons whose callback_data starts with "<prefix>:"
    jobs             scheduler jobs: {"kind": "<module>.<job>"} -> job(chat_id) -> messages sent
    help             this module's section of /start
    text handlers    handle_pending_text: text the module asked for (wins first);
                     handle_text: any other plain text (first module that takes it wins)
    export           this module's part of the /export backup
    on_event         reactions to other modules' events (see emit()), e.g. the
                     planner ticks the "English" habit after a vocab session.
"""

import importlib
import logging
import os

logger = logging.getLogger()

# name -> python module that defines MODULE
AVAILABLE = {
    "vocab": "vocab.module",
    "planner": "planner.module",
}
DEFAULT_MODULES = "vocab"


class Module:
    name = ""
    help = ""
    commands = {}
    callback_prefix = None
    jobs = {}

    def handle_pending_text(self, chat_id, text, state):
        """Text this module explicitly asked for (a note, a translation). True = handled."""
        return False

    def handle_text(self, chat_id, text, state):
        """Any other plain text. True = handled."""
        return False

    def handle_document(self, chat_id, message, state):
        """A file sent to the bot. True = handled."""
        return False

    def handle_callback(self, chat_id, cq):
        """A button press with this module's prefix. Must answer the callback query."""

    def export(self, chat_id):
        """This module's data for /export (JSON-serialisable)."""
        return None

    def on_event(self, chat_id, name, payload):
        """Called for every emit(); ignore events you do not care about."""


def enabled_names():
    raw = os.environ.get("MODULES") or DEFAULT_MODULES
    names = []
    for name in (n.strip().lower() for n in raw.split(",")):
        if not name:
            continue
        if name not in AVAILABLE:
            logger.warning("Unknown module in MODULES: %s", name)
        elif name not in names:
            names.append(name)
    return names


def enabled():
    return [importlib.import_module(AVAILABLE[name]).MODULE for name in enabled_names()]


def get(name):
    """The enabled module called `name`, or None."""
    return next((m for m in enabled() if m.name == name), None)


def find_command(command):
    for m in enabled():
        if command in m.commands:
            return m.commands[command][0]
    return None


def find_callback_module(prefix):
    return next((m for m in enabled() if m.callback_prefix == prefix), None)


def menu():
    """(command, description) pairs for Telegram's command menu."""
    items = []
    for m in enabled():
        items += [(cmd.lstrip("/"), desc) for cmd, (_, desc) in m.commands.items() if desc]
    return items


def emit(chat_id, name, payload=None):
    """Tell every enabled module that something happened. A failing listener never breaks the caller."""
    for m in enabled():
        try:
            m.on_event(chat_id, name, payload or {})
        except Exception:
            logger.exception("Module %s failed on event %s", m.name, name)
