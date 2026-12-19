"""The module registry and how vocab and planner work together."""

import json

import modules
import scheduler_handler
from conftest import call, msg, tap


def test_default_is_vocab_only(monkeypatch):
    monkeypatch.delenv("MODULES", raising=False)
    assert modules.enabled_names() == ["vocab"]


def test_parsing_modules_env(monkeypatch):
    monkeypatch.setenv("MODULES", " Planner , vocab,unknown,vocab ,")
    assert modules.enabled_names() == ["planner", "vocab"]
    assert [m.name for m in modules.enabled()] == ["planner", "vocab"]


def test_menu_follows_enabled_modules(monkeypatch):
    monkeypatch.setenv("MODULES", "vocab")
    names = [c for c, _ in modules.menu()]
    assert "quiz" in names and "today" not in names and "skip" not in names
    monkeypatch.setenv("MODULES", "vocab,planner")
    assert "today" in [c for c, _ in modules.menu()]


def test_failing_listener_does_not_break_emit(monkeypatch):
    calls = []

    class Boom(modules.Module):
        name = "boom"

        def on_event(self, chat_id, name, payload):
            raise RuntimeError

    class Ok(modules.Module):
        name = "ok"

        def on_event(self, chat_id, name, payload):
            calls.append(name)

    monkeypatch.setattr(modules, "enabled", lambda: [Boom(), Ok()])
    modules.emit(1, "hello")
    assert calls == ["hello"]


# ---------- both modules on ----------

PLAN = {
    "habits": [{"id": "eng", "title": "15 хв англійської"}, {"id": "gym", "title": "Зарядка"}],
    "goals": [],
    "tasks": [],
    "minimums": {},
}


def test_help_has_both_sections(make_env):
    store, tg = make_env("vocab,planner")
    call(msg("/start"))
    assert "/quiz" in tg.last_text and "/today" in tg.last_text


def test_evening_note_wins_over_new_word(make_env):
    store, tg = make_env("vocab,planner")
    scheduler_handler.lambda_handler({"kind": "planner.evening"}, None)
    call(msg("Зрозумів, що кеш — це компроміс"))
    assert store.data["days"]["2026-11-26"]["note"] == "Зрозумів, що кеш — це компроміс"
    assert store.words == {}
    call(msg("cache — кеш"))  # the note is saved, now text is a word again
    assert len(store.words) == 1


def test_vocab_session_ticks_english_habit(make_env, monkeypatch):
    store, tg = make_env("vocab,planner")
    monkeypatch.setenv("PLANNER_VOCAB_HABIT", "eng")
    store.replace_plan(111, PLAN)
    call(msg("one — один"))
    w = next(iter(store.words.values()))
    call(tap(f"v:g:{w['id']}:f:2:0"))
    assert store.data["days"]["2026-11-26"]["done"] == ["h:eng"]

    # a second session the same day does not untick it
    call(msg("two — два"))
    w2 = next(x for x in store.words.values() if x["word"] == "two")
    call(tap(f"v:g:{w2['id']}:f:2:0"))
    assert store.data["days"]["2026-11-26"]["done"] == ["h:eng"]


def test_no_habit_configured_means_no_tick(make_env, monkeypatch):
    store, tg = make_env("vocab,planner")
    monkeypatch.delenv("PLANNER_VOCAB_HABIT", raising=False)
    store.replace_plan(111, PLAN)
    call(msg("one — один"))
    w = next(iter(store.words.values()))
    call(tap(f"v:g:{w['id']}:f:2:0"))
    assert "2026-11-26" not in store.data["days"]


def test_export_has_both(make_env):
    store, tg = make_env("vocab,planner")
    call(msg("/export"))
    exported = json.loads(tg.documents[-1][1])
    assert set(exported) == {"version", "vocab", "planner"}
