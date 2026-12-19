"""Vocab module through the real webhook / scheduler handlers, with in-memory fakes."""

import json
from datetime import date

import pytest

import dates
import scheduler_handler
import texts
from conftest import call, msg, tap
from vocab import views


@pytest.fixture
def env(make_env):
    return make_env("vocab")


def only_word(store):
    assert len(store.words) == 1
    return next(iter(store.words.values()))


def buttons(markup):
    return [b for row in markup["inline_keyboard"] for b in row]


# ---------- adding ----------

def test_start_shows_vocab_help_only(env):
    store, tg = env
    call(msg("/start"))
    assert "/quiz" in tg.last_text and "/export" in tg.last_text
    assert "/today" not in tg.last_text


def test_add_word_with_everything(env):
    store, tg = env
    call(msg("ephemeral — тимчасовий #docs\nLambda gives you ephemeral storage"))
    w = only_word(store)
    assert (w["word"], w["translation"], w["source"]) == ("ephemeral", "тимчасовий", "docs")
    assert w["context"] == "Lambda gives you ephemeral storage"
    assert w["created"] == "2026-11-26" and w["f"]["due"] == "2026-11-26" and w["r"] is None
    assert "Записав" in tg.last_text and "<b>ephemeral</b>" in tg.last_text
    assert buttons(tg.sent[-1][2])[0]["callback_data"] == f"v:d:{w['id']}"


def test_html_is_escaped(env):
    store, tg = env
    call(msg("<b>x</b> — <i>y</i>"))
    assert "&lt;b&gt;x&lt;/b&gt;" in tg.last_text


def test_word_alone_then_translation(env):
    store, tg = env
    call(msg("wanderlust"))
    w = only_word(store)
    assert w["translation"] == "" and store.data["state"]["vocab_pending"] == w["id"]
    assert "Який переклад" in tg.last_text

    call(msg("жага мандрів"))
    assert only_word(store)["translation"] == "жага мандрів"
    assert store.data["state"]["vocab_pending"] is None
    assert "Записав" in tg.last_text


def test_pending_then_full_entry_is_a_new_word(env):
    store, tg = env
    call(msg("wanderlust"))
    call(msg("serendipity — щасливий випадок"))
    assert {w["word"] for w in store.words.values()} == {"wanderlust", "serendipity"}
    assert store.data["state"]["vocab_pending"] is None


def test_skip(env):
    store, tg = env
    call(msg("wanderlust"))
    call(msg("/skip"))
    assert tg.last_text == views.ASK_SKIPPED
    call(msg("ще одне"))  # now a new word, not a translation
    assert len(store.words) == 2


def test_same_word_updates_instead_of_duplicating(env):
    store, tg = env
    call(msg("Give up — здаватися"))
    call(msg("give up — кидати\nDon't give up on me #song"))
    w = only_word(store)
    assert w["translation"] == "кидати" and w["source"] == "song" and w["word"] == "Give up"
    assert "Оновив" in tg.last_text


def test_sentence_gets_a_hint(env):
    store, tg = env
    call(msg("I have been thinking about this for a very long time now"))
    assert store.words == {} and tg.last_text == views.FORMAT_HINT


def test_delete_button_and_command(env):
    store, tg = env
    call(msg("one — один"))
    w = only_word(store)
    call(tap(f"v:d:{w['id']}"))
    assert store.words == {} and "Видалив" in tg.edited[-1][1]

    call(msg("two — два"))
    call(msg("/del TWO"))
    assert store.words == {} and "Видалив" in tg.last_text
    call(msg("/del nope"))
    assert "немає" in tg.last_text
    call(msg("/del"))
    assert "Формат" in tg.last_text


def test_delete_pending_word_clears_state(env):
    store, tg = env
    call(msg("wanderlust"))
    call(tap(f"v:d:{only_word(store)['id']}"))
    assert store.data["state"]["vocab_pending"] is None


# ---------- review ----------

def test_quiz_flow(env):
    store, tg = env
    call(msg("ephemeral — тимчасовий\nLambda gives you ephemeral storage"))
    w = only_word(store)

    call(msg("/quiz"))
    text, kb = tg.sent[-1][1], tg.sent[-1][2]
    assert "🇬🇧 <b>ephemeral</b>" in text and "1 картка на сьогодні" in text
    assert buttons(kb)[0]["callback_data"] == f"v:s:{w['id']}:f"

    call(tap(f"v:s:{w['id']}:f"))
    text, kb = tg.edited[-1][1], tg.edited[-1][2]
    assert "тимчасовий" in text
    labels = [b["text"] for b in buttons(kb)]
    assert labels == ["😵 Знову", "😓 Важко · 1 д", "🙂 Добре · 1 д", "😎 Легко · 4 д"]
    good = buttons(kb)[2]["callback_data"]
    assert good == f"v:g:{w['id']}:f:2:0" and len(good.encode()) <= 64

    call(tap(good))
    w = only_word(store)
    assert w["f"]["due"] == "2026-11-27" and w["r"]["due"] == "2026-11-27"
    assert "На сьогодні все" in tg.edited[-1][1] and "Сьогодні повторено: 1 картка" in tg.edited[-1][1]
    assert store.data["state"]["vocab_reviewed"] == 1


def test_double_tap_grades_once(env):
    store, tg = env
    call(msg("a — а"))
    w = only_word(store)
    call(tap(f"v:g:{w['id']}:f:3:0"))
    call(tap(f"v:g:{w['id']}:f:3:0"))
    assert only_word(store)["f"]["seen"] == 1
    assert store.data["state"]["vocab_reviewed"] == 1


def test_again_keeps_card_in_queue(env):
    store, tg = env
    call(msg("a — а"))
    call(msg("b — б"))
    first = next(iter(store.words.values()))
    call(tap(f"v:g:{first['id']}:f:0:0"))
    # the other word comes first now, the forgotten one is at the end of the queue
    assert "2 картки на сьогодні" in tg.edited[-1][1]
    assert f"<b>{first['word']}</b>" not in tg.edited[-1][1]


def test_reverse_card_uses_cloze(env, monkeypatch):
    store, tg = env
    call(msg("ephemeral — тимчасовий\nLambda gives you ephemeral storage"))
    w = only_word(store)
    call(tap(f"v:g:{w['id']}:f:2:0"))
    # next day both cards are due; answer the forward one, then the reverse one is shown
    monkeypatch.setattr(dates, "today_kyiv", lambda now=None: date(2026, 11, 27))
    call(msg("/quiz"))
    call(tap(f"v:g:{w['id']}:f:2:1"))
    text = tg.edited[-1][1]
    assert "🇺🇦 <b>тимчасовий</b>" in text and "Lambda gives you ____ storage" in text


def test_quiz_when_nothing_due(env):
    store, tg = env
    call(msg("/quiz"))
    assert "порожній" in tg.last_text
    call(msg("wanderlust"))
    call(msg("/skip"))
    call(msg("/quiz"))
    assert "нічого" in tg.last_text and "Без перекладу: 1 слово" in tg.last_text


def test_stale_and_garbage_buttons(env):
    store, tg = env
    for data in ("v:s:gone:f", "v:g:gone:f:2:0", "v:d:gone", "v:x", "v", "v:g:1:z:2:0", "v:g:1:f:two:0"):
        call(tap(data))
    assert len(tg.answered) == 7
    assert not any(t == texts.ERROR for _, t, _ in tg.sent)


def test_old_planner_button_when_planner_is_off(env):
    store, tg = env
    call(tap("x:2026-11-26:h:h1"))
    assert tg.answered == ["cb"] and tg.edited == []


def test_words_list(env):
    store, tg = env
    call(msg("/words"))
    assert "порожній" in tg.last_text
    call(msg("one — один #song"))
    call(msg("two"))
    call(msg("/skip"))
    call(msg("/words"))
    text, kb = tg.sent[-1][1], tg.sent[-1][2]
    assert "Усього: 2 слова" in text and "<b>one</b> — один #song" in text and "без перекладу" in text
    assert buttons(kb)[0]["callback_data"] == "v:q"


def test_start_button_turns_reminder_into_a_card(env):
    store, tg = env
    call(msg("one — один"))
    call(tap("v:q", message_id=55))
    assert tg.edited[-1][0] == 55 and "🇬🇧 <b>one</b>" in tg.edited[-1][1]


# ---------- reminder, export ----------

def test_reminder_only_when_due(env):
    store, tg = env
    assert scheduler_handler.lambda_handler({"kind": "vocab.reminder"}, None) == {
        "ok": True, "kind": "vocab.reminder", "sent": 0,
    }
    call(msg("one — один"))
    tg.sent.clear()
    assert scheduler_handler.lambda_handler({"kind": "vocab.reminder"}, None)["sent"] == 1
    assert "1 картка" in tg.last_text and buttons(tg.sent[-1][2])[0]["callback_data"] == "v:q"


def test_planner_jobs_are_skipped_when_planner_is_off(env):
    store, tg = env
    for kind in ("morning", "planner.evening", "late", "weekly"):
        assert scheduler_handler.lambda_handler({"kind": kind}, None) == {"ok": True, "kind": kind, "sent": 0}
    assert tg.sent == []
    assert scheduler_handler.lambda_handler({"kind": "vocab.nope"}, None)["ok"] is False
    assert scheduler_handler.lambda_handler({"kind": "nope.reminder"}, None)["ok"] is False


def test_export(env):
    store, tg = env
    call(msg("one — один"))
    call(msg("/export"))
    exported = json.loads(tg.documents[-1][1])
    assert exported["version"] == 2 and exported["vocab"]["words"][0]["word"] == "one"
    assert "planner" not in exported


def test_document_when_no_module_takes_it(env):
    store, tg = env
    call(msg(document={"file_id": "f1"}))
    assert tg.last_text == texts.UNKNOWN_FILE
