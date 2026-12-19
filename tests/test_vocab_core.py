from datetime import date, timedelta

import pytest

from vocab import core
from vocab.core import AGAIN, EASY, GOOD, HARD

TODAY = date(2026, 11, 26)
D = timedelta(days=1)


# ---------- parsing ----------

@pytest.mark.parametrize("text,word,translation", [
    ("ephemeral — тимчасовий", "ephemeral", "тимчасовий"),
    ("ephemeral – тимчасовий", "ephemeral", "тимчасовий"),
    ("ephemeral—тимчасовий", "ephemeral", "тимчасовий"),
    ("ephemeral = тимчасовий", "ephemeral", "тимчасовий"),
    ("ephemeral - тимчасовий", "ephemeral", "тимчасовий"),
    ("well-known - відомий", "well-known", "відомий"),
    ("well-known", "well-known", ""),
    ("  give up  —  здаватися  ", "give up", "здаватися"),
    ("a — b — c", "a", "b — c"),
])
def test_parse_word_and_translation(text, word, translation):
    e = core.parse_entry(text)
    assert (e["word"], e["translation"]) == (word, translation)


def test_parse_context_and_source():
    e = core.parse_entry("ephemeral — тимчасовий #docs\nLambda gives you ephemeral storage\nin /tmp")
    assert e == {
        "word": "ephemeral",
        "translation": "тимчасовий",
        "context": "Lambda gives you ephemeral storage in /tmp",
        "source": "docs",
    }


def test_parse_tag_on_its_own_line_and_case():
    e = core.parse_entry("wanderlust\n#Song")
    assert e["source"] == "song" and e["context"] == "" and e["translation"] == ""


def test_parse_empty():
    assert core.parse_entry("") is None
    assert core.parse_entry("   \n  ") is None
    assert core.parse_entry("#tag") is None
    assert core.parse_entry("— переклад") is None


def test_parse_limits_length():
    e = core.parse_entry("w" * 500 + " — " + "т" * 500)
    assert len(e["word"]) == core.MAX_WORD and len(e["translation"]) == core.MAX_TRANSLATION


def test_has_separator_and_sentence():
    assert core.has_separator("go — йти")
    assert not core.has_separator("йти")
    assert not core.has_separator("")
    assert core.looks_like_sentence("I have been thinking about this for a very long time")
    assert not core.looks_like_sentence("give up on something")


def test_norm_and_find_word():
    words = [{"id": "1", "word": "Give  Up"}]
    assert core.find_word(words, "give up")["id"] == "1"
    assert core.find_word(words, "give") is None


# ---------- spaced repetition ----------

def test_new_card_intervals():
    card = core.new_card(TODAY)
    assert core.next_intervals(card) == {AGAIN: 0, HARD: 1, GOOD: 1, EASY: 4}


def test_intervals_grow_and_stay_ordered():
    card = core.new_card(TODAY)
    day = TODAY
    seen = []
    for _ in range(6):
        iv = core.next_intervals(card)
        assert iv[HARD] <= iv[GOOD] < iv[EASY]
        card = core.review(card, GOOD, day, 0)
        seen.append(card["ivl"])
        day = day + D * card["ivl"]
    assert seen == sorted(seen) and seen[0] == 1 and seen[-1] > 30
    assert card["reps"] == 6 and card["seen"] == 6


def test_good_schedule_matches_sm2():
    card = core.review(core.new_card(TODAY), GOOD, TODAY, 0)
    assert card["due"] == "2026-11-27" and card["ivl"] == 1
    card = core.review(card, GOOD, TODAY + D, 0)
    assert card["ivl"] == 3  # 1 * 2.5 rounded up, at least hard + 1
    card = core.review(card, GOOD, TODAY + 4 * D, 0)
    assert card["ivl"] == 8  # 3 * 2.5 = 7.5 -> 8


def test_again_resets_and_lowers_ease():
    card = core.review(core.new_card(TODAY), EASY, TODAY, 0)
    card = core.review(card, AGAIN, TODAY + 4 * D, 123)
    assert card["reps"] == 0 and card["lapses"] == 1 and card["ivl"] == 0
    assert card["due"] == "2026-11-30"  # due again the same day
    assert card["ease"] == pytest.approx(2.45) and card["last"] == 123


def test_ease_is_clamped():
    card = core.new_card(TODAY)
    for _ in range(20):
        card = core.review(card, AGAIN, TODAY, 0)
    assert card["ease"] == core.MIN_EASE
    for _ in range(20):
        card = core.review(card, EASY, TODAY, 0)
    assert card["ease"] == core.MAX_EASE
    assert card["ivl"] <= core.MAX_INTERVAL


def test_bad_grade():
    with pytest.raises(ValueError):
        core.review(core.new_card(TODAY), 7, TODAY, 0)


def test_reverse_card_opens_after_first_good():
    word = {"id": "1", "word": "w", "translation": "т", "f": core.new_card(TODAY), "r": None}
    w = core.apply_review(word, "f", HARD, TODAY, 0)
    assert w["r"] is None
    w = core.apply_review(w, "f", GOOD, TODAY, 0)
    assert w["r"]["due"] == "2026-11-27"
    assert word["r"] is None  # the original is not changed


# ---------- picking cards ----------

def make_word(i, due=TODAY, translation="т", last=0, r=None):
    card = {**core.new_card(due), "last": last}
    return {"id": str(i), "word": f"w{i}", "translation": translation, "created": "2026-11-01", "f": card, "r": r}


def test_due_cards_order_and_filter():
    words = [
        make_word(1, due=TODAY),
        make_word(2, due=TODAY - 3 * D),
        make_word(3, due=TODAY + D),            # not yet
        make_word(4, due=TODAY, translation=""),  # nothing to check
        make_word(5, due=TODAY, last=999),        # answered "again" just now -> last
    ]
    assert [(w["id"], d) for w, d in core.due_cards(words, TODAY)] == [("2", "f"), ("1", "f"), ("5", "f")]


def test_due_cards_include_reverse():
    w = make_word(1, due=TODAY + 5 * D, r=core.new_card(TODAY))
    assert [(x["id"], d) for x, d in core.due_cards([w], TODAY)] == [("1", "r")]


def test_stats():
    learned = make_word(1, due=TODAY + 30 * D)
    learned["f"].update(ivl=30, seen=5)
    words = [learned, make_word(2), make_word(3, due=TODAY + D), make_word(4, translation="")]
    st = core.stats(words, TODAY)
    assert st == {"total": 4, "due": 1, "due_tomorrow": 1, "new": 2, "learned": 1, "untranslated": 1}


# ---------- text helpers ----------

def test_cloze():
    assert core.cloze("Lambda gives you Ephemeral storage", "ephemeral") == "Lambda gives you ____ storage"
    assert core.cloze("She keeps running away", "run") == "She keeps ____ away"
    assert core.cloze("nothing here", "run") is None
    assert core.cloze("", "run") is None
    assert core.cloze("price is $5 (c++)", "c++") == "price is $5 (____)"


@pytest.mark.parametrize("days,text", [(0, "сьогодні"), (1, "1 д"), (29, "29 д"), (45, "2 міс"), (365, "1 р")])
def test_fmt_interval(days, text):
    assert core.fmt_interval(days) == text
