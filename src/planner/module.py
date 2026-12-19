"""Planner module: habits, plan tasks, goals, streak, note of the day.

Off by default; switch it on with MODULES=vocab,planner.
If PLANNER_VOCAB_HABIT is set to a habit id (from plan.json), finishing a
vocab review session ticks that habit for today.
"""

import json
import os
import time
from datetime import timedelta
from html import escape

import modules
import telegram
from planner import core, repo, views


# ---------- commands ----------

def cmd_today(chat_id, args):
    today = core.today_kyiv()
    telegram.send_message(chat_id, *views.day_view(repo.load(chat_id), today, today))


def cmd_yesterday(chat_id, args):
    today = core.today_kyiv()
    telegram.send_message(chat_id, *views.day_view(repo.load(chat_id), today - timedelta(days=1), today))


def cmd_week(chat_id, args):
    telegram.send_message(chat_id, *views.week_view(repo.load(chat_id), core.today_kyiv()))


def cmd_streak(chat_id, args):
    telegram.send_message(chat_id, *views.streak_view(repo.load(chat_id), core.today_kyiv()))


def cmd_goals(chat_id, args):
    telegram.send_message(chat_id, *views.goals_view(repo.load(chat_id)))


def cmd_add(chat_id, args):
    date_arg, _, title = args.partition(" ")
    title = title.strip()
    d = core.parse_add_date(date_arg, core.today_kyiv()) if date_arg else None
    if not d or not title:
        telegram.send_message(
            chat_id,
            "Формат: /add &lt;дата&gt; &lt;назва&gt;\nДата: today, tomorrow або YYYY-MM-DD.\n"
            "Приклад: /add tomorrow Прочитати статтю",
        )
        return
    task = {
        "id": f"a{int(time.time() * 1000):x}",  # short, unique enough for one user
        "date": core.key(d),
        "title": title[:200],
        "area": core.DEFAULT_AREA,
        "goal": "",
        "xp": 0,
        "min": 0,
        "milestone": False,
    }
    repo.add_task(chat_id, task)
    telegram.send_message(chat_id, f"➕ Додав: {escape(task['title'])} — {core.fmt_day(d)}")


def cmd_import(chat_id, args):
    repo.set_state(chat_id, awaiting_import=True)
    telegram.send_message(chat_id, views.IMPORT_WAITING)


# ---------- scheduler jobs ----------

def _today_empty(data, today):
    return not core.is_active(data["days"].get(core.key(today)))


def job_morning(chat_id):
    telegram.send_message(chat_id, *views.morning_view(repo.load(chat_id), core.today_kyiv()))
    return 1


def job_evening(chat_id):
    data, today = repo.load(chat_id), core.today_kyiv()
    sent = 0
    if _today_empty(data, today):
        telegram.send_message(chat_id, *views.evening_empty_view(data, today))
        sent += 1
    repo.set_state(chat_id, awaiting_note_for=core.key(today))
    telegram.send_message(chat_id, views.NOTE_QUESTION)
    return sent + 1


def job_late(chat_id):
    data, today = repo.load(chat_id), core.today_kyiv()
    if _today_empty(data, today) and core.missed(data["days"], today - timedelta(days=1)):
        telegram.send_message(chat_id, *views.late_view(data, today))
        return 1
    return 0


def job_weekly(chat_id):
    telegram.send_message(chat_id, *views.weekly_report_view(repo.load(chat_id), core.today_kyiv()))
    return 1


# ---------- the module ----------

class PlannerModule(modules.Module):
    name = "planner"
    help = views.HELP
    callback_prefix = "x"
    commands = {
        "/today": (cmd_today, "План на сьогодні"),
        "/yesterday": (cmd_yesterday, "Відмітити вчорашнє"),
        "/week": (cmd_week, "Підсумок тижня"),
        "/streak": (cmd_streak, "Серія і карта активності"),
        "/goals": (cmd_goals, "Цілі і прогрес"),
        "/add": (cmd_add, "Додати задачу: /add tomorrow Назва"),
        "/import": (cmd_import, "Завантажити plan.json"),
    }
    jobs = {
        "morning": job_morning,
        "evening": job_evening,
        "late": job_late,
        "weekly": job_weekly,
    }

    def handle_callback(self, chat_id, cq):
        """Button "x:<YYYY-MM-DD>:<t|h>:<id>": toggle the item and redraw the same message."""
        try:
            prefix, day_key, kind, item_id = cq.get("data", "").split(":", 3)
            d = core.parse_date(day_key)
            if prefix != "x" or kind not in ("t", "h"):
                raise ValueError
        except ValueError:
            telegram.answer_callback(cq["id"])
            return

        data = repo.toggle_item(chat_id, core.key(d), kind, item_id)
        if data is None:
            telegram.answer_callback(cq["id"], "Цього пункту вже немає в плані")
            return

        text, keyboard = views.day_view(data, d, core.today_kyiv())
        message = cq.get("message")
        if message:
            telegram.edit_message(chat_id, message["message_id"], text, keyboard)
        telegram.answer_callback(cq["id"])

    def handle_pending_text(self, chat_id, text, state):
        """The note of the day, asked by the evening reminder."""
        if not state.get("awaiting_note_for"):
            return False
        if repo.save_pending_note(chat_id, text):
            telegram.send_message(chat_id, views.NOTE_SAVED)
            return True
        return False

    def handle_document(self, chat_id, message, state):
        caption = (message.get("caption") or "").strip().lower()
        if not state.get("awaiting_import") and not caption.startswith("/import"):
            telegram.send_message(chat_id, "Щоб імпортувати план, спершу надішли /import.")
            return True

        raw = telegram.get_file(message["document"]["file_id"])
        try:
            plan = core.validate_plan(json.loads(raw.decode("utf-8-sig")))
        except UnicodeDecodeError:
            telegram.send_message(chat_id, "❌ Файл має бути JSON у кодуванні UTF-8.")
            return True
        except json.JSONDecodeError as e:
            telegram.send_message(chat_id, f"❌ Некоректний JSON: рядок {e.lineno}, позиція {e.colno}.")
            return True
        except ValueError as e:
            telegram.send_message(chat_id, f"❌ {escape(str(e))}")
            return True

        repo.replace_plan(chat_id, plan)
        repo.set_state(chat_id, awaiting_import=False)
        telegram.send_message(
            chat_id,
            f"✅ Імпортовано: звичок {len(plan['habits'])}, задач {len(plan['tasks'])}, "
            f"цілей {len(plan['goals'])}, мінімумів {len(plan['minimums'])}.\n/today — подивитися план",
        )
        return True

    def export(self, chat_id):
        data = repo.load(chat_id)
        return {k: data[k] for k in ("habits", "goals", "tasks", "minimums", "days")}

    def on_event(self, chat_id, name, payload):
        """A finished vocab session ticks the habit set in PLANNER_VOCAB_HABIT (once a day)."""
        habit_id = os.environ.get("PLANNER_VOCAB_HABIT")
        if name != "vocab.session_done" or not habit_id:
            return
        data, today = repo.load(chat_id), core.today_kyiv()
        if core.item_exists(data, "h", habit_id) and not core.is_item_done(data["days"], today, "h", habit_id):
            repo.toggle_item(chat_id, core.key(today), "h", habit_id)


MODULE = PlannerModule()
