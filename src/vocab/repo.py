"""Vocab module storage: one WORD#<id> record per word (shapes in vocab/core.py).

A word is small, so every change simply rewrites the whole record.
"""

import db


def _word_from_item(raw):
    item = db.from_dynamo(raw)
    word_id = item.pop("SK").partition("#")[2]
    item.pop("PK", None)
    return {"id": word_id, **item}


def list_words(chat_id):
    return [_word_from_item(raw) for raw in db.query_all(chat_id, prefix="WORD#")]


def get_word(chat_id, word_id):
    resp = db.table().get_item(Key={"PK": db.pk(chat_id), "SK": f"WORD#{word_id}"})
    return _word_from_item(resp["Item"]) if "Item" in resp else None


def put_word(chat_id, word):
    fields = {k: v for k, v in word.items() if k != "id"}
    db.table().put_item(Item=db.to_dynamo({"PK": db.pk(chat_id), "SK": f"WORD#{word['id']}", **fields}))


def delete_word(chat_id, word_id):
    db.table().delete_item(Key={"PK": db.pk(chat_id), "SK": f"WORD#{word_id}"})
