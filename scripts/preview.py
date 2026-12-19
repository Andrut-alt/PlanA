"""Print every bot message, without AWS or Telegram: vocab cards and planner screens.

    python scripts/preview.py [plan.json] [YYYY-MM-DD]

Some fake history is generated so streaks, the heatmap and the word list are not empty.
"""

import json
import sys
from datetime import timedelta

import _env  # noqa: F401  (puts src/ on sys.path)

import texts
from planner import core, views
from vocab import core as vcore
from vocab import views as vviews


def vocab_screens(today):
    words = []
    for i, text in enumerate([
        "ephemeral — тимчасовий #docs\nLambda gives you ephemeral storage in /tmp",
        "wanderlust — жага мандрів #song",
        "give up — здаватися\nNever gonna give up",
        "serendipity",
    ]):
        entry = vcore.parse_entry(text)
        words.append({"id": f"w{i}", **entry, "created": core.key(today), "f": vcore.new_card(today), "r": None})
    words[1].update(transcription="ˈwɒndəlʌst", part_of_speech="ім.", ai_translation=True,
                    examples=["Her wanderlust took her to Asia.", "I have a bad case of wanderlust."])
    eph = vcore.apply_review(words[0], "f", vcore.GOOD, today - timedelta(days=1), 0)
    eph["f"]["due"] = core.key(today)
    st = vcore.stats(words, today)
    return {
        "vocab: added": vviews.added_view(words[0]),
        "vocab: added by Gemini": vviews.added_view(words[1]),
        "vocab: ask translation (Gemini failed)": vviews.ask_translation_view(words[3], ai_failed=True),
        "vocab: words from a line": vviews.candidates_view([
            {"word": "wander", "translation": "блукати"}, {"word": "restless", "translation": "неспокійний"},
        ]),
        "vocab: card back (Gemini word)": vviews.card_back(words[1], "f", 2),
        "vocab: card front (en -> ua)": vviews.card_front(words[0], "f", 3),
        "vocab: card back": vviews.card_back(words[0], "f", 3),
        "vocab: card front (ua -> en, cloze)": vviews.card_front(eph, "r", 2),
        "vocab: done": vviews.done_view(5, st),
        "vocab: reminder": vviews.reminder_view(st),
        "vocab: /words": vviews.words_view(words, st),
    }


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else str(_env.ROOT / "plan.example.json")
    today = core.parse_date(sys.argv[2]) if len(sys.argv) > 2 else core.today_kyiv()
    with open(path, encoding="utf-8") as f:
        plan = core.validate_plan(json.load(f))

    # Fake history: habits on most days since start, a note now and then.
    days = {}
    d = core.START_DATE
    i = 0
    while d < today:
        if i % 4 != 2:
            done = [f"h:{h['id']}" for h in plan["habits"][: 1 + i % 3]]
            days[core.key(d)] = {"done": done, "note": "Тестова нотатка" if i % 3 == 0 else None}
        d += timedelta(days=1)
        i += 1
    if plan["tasks"]:
        days.setdefault(plan["tasks"][0]["date"], {"done": [], "note": None})["done"].append(
            f"t:{plan['tasks'][0]['id']}"
        )

    data = {**plan, "days": days, "state": {}}
    yesterday = today - timedelta(days=1)
    screens = {
        "/start": (texts.help_text(), None),
        **vocab_screens(today),
        "/today": views.day_view(data, today, today),
        "/yesterday": views.day_view(data, yesterday, today),
        "/week": views.week_view(data, today),
        "/streak": views.streak_view(data, today),
        "/goals": views.goals_view(data),
        "morning": views.morning_view(data, today),
        "evening (empty day)": views.evening_empty_view(data, today),
        "late": views.late_view(data, today),
        "weekly": views.weekly_report_view(data, today),
    }
    for name, (text, keyboard) in screens.items():
        print(f"===== {name} =====")
        print(text)
        if keyboard:
            for row in keyboard["inline_keyboard"]:
                for b in row:
                    print(f"  [{b['text']}]  ({b['callback_data']})")
        print()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
