"""db.py and the repos against a tiny fake DynamoDB table (no AWS)."""

from datetime import date
from decimal import Decimal

import pytest

import db
from planner import repo as planner_repo
from vocab import core
from vocab import repo as vocab_repo


class FakeTable:
    """Just enough of boto3's Table for our repos; checks that floats never reach DynamoDB."""

    def __init__(self):
        self.items = {}

    @staticmethod
    def _check(value):
        if isinstance(value, float):
            raise TypeError("Float types are not supported. Use Decimal types instead.")
        if isinstance(value, dict):
            for v in value.values():
                FakeTable._check(v)
        if isinstance(value, list):
            for v in value:
                FakeTable._check(v)

    def query(self, KeyConditionExpression, ExpressionAttributeValues, **kwargs):
        pk = ExpressionAttributeValues[":pk"]
        prefix = ExpressionAttributeValues.get(":prefix", "")
        assert ("begins_with" in KeyConditionExpression) == bool(prefix)
        items = [dict(v) for (p, s), v in sorted(self.items.items()) if p == pk and s.startswith(prefix)]
        return {"Items": items}

    def get_item(self, Key):
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item):
        self._check(Item)
        self.items[(Item["PK"], Item["SK"])] = dict(Item)

    def delete_item(self, Key):
        self.items.pop((Key["PK"], Key["SK"]), None)

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ExpressionAttributeNames=None):
        self._check(ExpressionAttributeValues)
        names = ExpressionAttributeNames or {}
        item = self.items.setdefault((Key["PK"], Key["SK"]), dict(Key))
        for part in UpdateExpression.removeprefix("SET ").split(", "):
            name, value = (x.strip() for x in part.split("="))
            item[names.get(name, name)] = ExpressionAttributeValues[value]


@pytest.fixture
def table(monkeypatch):
    t = FakeTable()
    monkeypatch.setattr(db, "_table", t)
    return t


def test_state_roundtrip(table):
    assert db.get_state(1) == {}
    db.set_state(1, vocab_pending="abc", vocab_reviewed=3)
    db.set_state(1, vocab_pending=None)
    assert db.get_state(1) == {"vocab_pending": None, "vocab_reviewed": 3}


def test_word_roundtrip_with_decimals(table):
    word = {
        "id": "w1", "word": "ephemeral", "translation": "тимчасовий", "context": "", "source": "docs",
        "created": "2026-11-26", "f": core.new_card(date(2026, 11, 26)), "r": None,
    }
    word["f"]["ease"] = 2.35  # a float: must be stored as Decimal
    vocab_repo.put_word(1, word)
    assert isinstance(table.items[("USER#1", "WORD#w1")]["f"]["ease"], Decimal)

    back = vocab_repo.get_word(1, "w1")
    assert back == word and isinstance(back["f"]["ease"], float)
    assert vocab_repo.list_words(1) == [word]
    assert vocab_repo.list_words(2) == []

    vocab_repo.delete_word(1, "w1")
    assert vocab_repo.get_word(1, "w1") is None


def test_words_and_planner_share_the_table(table):
    vocab_repo.put_word(1, {"id": "w1", "word": "a", "translation": "а", "f": core.new_card(date(2026, 11, 26))})
    table.put_item({"PK": "USER#1", "SK": "HABIT#h1", "title": "Зарядка"})
    db.set_state(1, awaiting_note_for="2026-11-26")

    data = planner_repo.load(1)
    assert [h["id"] for h in data["habits"]] == ["h1"]
    assert data["state"]["awaiting_note_for"] == "2026-11-26"
    assert [w["id"] for w in vocab_repo.list_words(1)] == ["w1"]  # only WORD# records
