"""Shared DynamoDB access: one table, PK = "USER#<chat_id>", SK = "<KIND>#<id>".

Every module keeps its own record kinds (planner: HABIT/TASK/GOAL/MIN/DAY,
vocab: WORD) in the same table and partition. The shared STATE record holds
small per-user flags; each module prefixes its fields (vocab_*, ...) except
the planner's original ones (awaiting_note_for, awaiting_import).

boto3 is imported lazily: it is always present in Lambda, but tests and
local scripts do not need it.
"""

import os
from decimal import Decimal

_table = None


def table():
    global _table
    if _table is None:
        import boto3

        _table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _table


def pk(chat_id):
    return f"USER#{chat_id}"


def from_dynamo(value):
    """Decimal -> int/float, recursively."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    return value


def to_dynamo(value):
    """float -> Decimal, recursively (boto3 rejects floats)."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, list):
        return [to_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: to_dynamo(v) for k, v in value.items()}
    return value


def query_all(chat_id, prefix=None, **extra):
    """All raw items of one user, optionally only SKs starting with `prefix`."""
    condition = "PK = :pk"
    values = {":pk": pk(chat_id)}
    if prefix:
        condition += " AND begins_with(SK, :prefix)"
        values[":prefix"] = prefix
    kwargs = {"KeyConditionExpression": condition, "ExpressionAttributeValues": values, **extra}
    items = []
    while True:
        resp = table().query(**kwargs)
        items += resp["Items"]
        if "LastEvaluatedKey" not in resp:
            return items
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def get_state(chat_id):
    resp = table().get_item(Key={"PK": pk(chat_id), "SK": "STATE"})
    item = from_dynamo(resp.get("Item") or {})
    item.pop("PK", None)
    item.pop("SK", None)
    return item


def set_state(chat_id, **fields):
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": to_dynamo(v) for k, v in fields.items()}
    table().update_item(
        Key={"PK": pk(chat_id), "SK": "STATE"},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )
