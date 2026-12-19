"""Shared fakes: an in-memory store instead of DynamoDB and a recorder instead of Telegram."""

import copy
import json
from datetime import date

import pytest

import dates
import db
import telegram
import webhook_handler
from planner import core as planner_core
from planner import repo as planner_repo
from vocab import repo as vocab_repo

OWNER = 111
SECRET = "s" * 40
TODAY = date(2026, 11, 26)


class FakeStore:
    """Everything the bot keeps in DynamoDB, as plain dicts."""

    def __init__(self):
        self.data = {"habits": [], "tasks": [], "goals": [], "minimums": {}, "days": {}, "state": {}}
        self.words = {}

    # shared STATE
    def get_state(self, chat_id):
        return copy.deepcopy(self.data["state"])

    def set_state(self, chat_id, **fields):
        self.data["state"].update(copy.deepcopy(fields))

    # planner
    def load(self, chat_id):
        return copy.deepcopy(self.data)

    def _day(self, k):
        return self.data["days"].setdefault(k, {"done": [], "note": None})

    def save_day_done(self, chat_id, k, done):
        self._day(k)["done"] = list(done)

    def save_note(self, chat_id, k, note):
        self._day(k)["note"] = note

    def add_task(self, chat_id, task):
        self.data["tasks"].append(task)

    def replace_plan(self, chat_id, plan):
        for k in ("habits", "tasks", "goals", "minimums"):
            self.data[k] = copy.deepcopy(plan[k])

    # vocab
    def list_words(self, chat_id):
        return copy.deepcopy(list(self.words.values()))

    def get_word(self, chat_id, word_id):
        return copy.deepcopy(self.words.get(word_id))

    def put_word(self, chat_id, word):
        self.words[word["id"]] = copy.deepcopy(word)

    def delete_word(self, chat_id, word_id):
        self.words.pop(word_id, None)


class FakeTelegram:
    def __init__(self):
        self.sent, self.edited, self.answered, self.documents = [], [], [], []
        self.answer_texts, self.actions = [], []
        self.files = {}

    def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text, reply_markup))

    def edit_message(self, chat_id, message_id, text, reply_markup=None):
        self.edited.append((message_id, text, reply_markup))

    def answer_callback(self, cq_id, text=None):
        self.answered.append(cq_id)
        self.answer_texts.append(text)

    def send_chat_action(self, chat_id, action="typing"):
        self.actions.append(action)

    def send_document(self, chat_id, filename, content, caption=None):
        self.documents.append((filename, content))

    def get_file(self, file_id):
        return self.files[file_id]

    @property
    def last_text(self):
        return self.sent[-1][1]


@pytest.fixture
def make_env(monkeypatch):
    """make_env("vocab,planner") -> (store, telegram) with those modules switched on."""

    def make(modules_env="vocab"):
        monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
        monkeypatch.setenv("OWNER_CHAT_ID", str(OWNER))
        monkeypatch.setenv("MODULES", modules_env)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # Gemini off unless a test turns it on
        store, tg = FakeStore(), FakeTelegram()
        monkeypatch.setattr(db, "get_state", store.get_state)
        monkeypatch.setattr(db, "set_state", store.set_state)
        for name in ("load", "save_day_done", "save_note", "set_state", "add_task", "replace_plan"):
            monkeypatch.setattr(planner_repo, name, getattr(store, name))
        for name in ("list_words", "get_word", "put_word", "delete_word"):
            monkeypatch.setattr(vocab_repo, name, getattr(store, name))
        for name in ("send_message", "edit_message", "answer_callback", "send_document", "get_file", "send_chat_action"):
            monkeypatch.setattr(telegram, name, getattr(tg, name))
        monkeypatch.setattr(planner_core, "today_kyiv", lambda now=None: TODAY)
        monkeypatch.setattr(dates, "today_kyiv", lambda now=None: TODAY)
        return store, tg

    return make


def http_event(path, method="POST", secret=SECRET, body=""):
    """Minimal Lambda Function URL event (payload format 2.0)."""
    return {
        "rawPath": path,
        "requestContext": {"http": {"method": method, "path": path}},
        "headers": {"X-Telegram-Bot-Api-Secret-Token": secret},
        "body": body,
        "isBase64Encoded": False,
    }


def call(update, secret=SECRET):
    return webhook_handler.lambda_handler(http_event("/webhook", secret=secret, body=json.dumps(update)), None)


def msg(text=None, chat=OWNER, **extra):
    m = {"message_id": 1, "chat": {"id": chat}, "from": {"id": chat}, **extra}
    if text is not None:
        m["text"] = text
    return {"update_id": 1, "message": m}


def tap(data, chat=OWNER, message_id=77):
    return {"update_id": 2, "callback_query": {
        "id": "cb", "from": {"id": chat}, "data": data, "message": {"message_id": message_id, "chat": {"id": chat}},
    }}
