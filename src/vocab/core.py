"""Vocab module, pure logic: parsing what the user typed, spaced repetition, picking cards.

No AWS, no Telegram, no I/O here.

A word record:
    {"id", "word", "translation", "context", "source", "created": "YYYY-MM-DD",
     "f": card,          # forward card: English -> Ukrainian
     "r": card | None}   # reverse card: Ukrainian -> English, opens after the first good answer on "f"

A card (simplified SM-2, whole days):
    {"due": "YYYY-MM-DD", "ivl": days, "ease": 1.3..3.0, "reps": successful reviews in a row,
     "lapses": times forgotten, "seen": total answers (guards against double taps), "last": unix time}
"""

import re
from datetime import timedelta

from dates import key, parse_date

DIRECTIONS = ("f", "r")
AGAIN, HARD, GOOD, EASY = range(4)
GRADES = (AGAIN, HARD, GOOD, EASY)

START_EASE = 2.5
MIN_EASE = 1.3
MAX_EASE = 3.0
MAX_INTERVAL = 365
MATURE_INTERVAL = 21  # a card with an interval this long counts as "learned"

MAX_WORD = 80
MAX_TRANSLATION = 200
MAX_CONTEXT = 500

# "word — translation", "word – translation", "word = translation", "word - translation".
# A plain hyphen needs spaces around it, so "well-known" stays one word.
SEPARATOR_RE = re.compile(r"\s*[—–=]\s*|\s+-\s+")
TAG_RE = re.compile(r"(?<!\w)#([\w-]+)")


# ---------- parsing ----------

def norm(word):
    """Key for duplicate detection: lower case, single spaces."""
    return " ".join(word.lower().split())


def has_separator(text):
    first_line = text.strip().splitlines()[0] if text.strip() else ""
    return bool(SEPARATOR_RE.search(first_line))


def parse_entry(text):
    """What the user typed -> {"word", "translation", "context", "source"} or None.

        ephemeral — тимчасовий
        Lambda gives you ephemeral storage in /tmp     <- context (optional)
        #docs                                          <- source tag, anywhere (optional)

    translation is "" when the user sent only the word.
    """
    tags = TAG_RE.findall(text)
    text = TAG_RE.sub("", text)
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return None

    parts = SEPARATOR_RE.split(lines[0], maxsplit=1)
    word = parts[0].strip()
    translation = parts[1].strip() if len(parts) > 1 else ""
    if not word:
        return None
    return {
        "word": word[:MAX_WORD],
        "translation": translation[:MAX_TRANSLATION],
        "context": " ".join(lines[1:])[:MAX_CONTEXT],
        "source": tags[0].lower() if tags else "",
    }


def looks_like_sentence(word):
    """Too long to be a word or a short phrase: probably the user forgot the format."""
    return len(word) > 60 or len(word.split()) > 6


# ---------- spaced repetition ----------

def new_card(due):
    return {"due": key(due), "ivl": 0, "ease": START_EASE, "reps": 0, "lapses": 0, "seen": 0, "last": 0}


def _round(x):
    return int(x + 0.5)


def next_intervals(card):
    """Days until the next review for each grade: {AGAIN: 0, HARD: .., GOOD: .., EASY: ..}.

    Always HARD <= GOOD < EASY, so the buttons never lie about what they do.
    """
    if card["reps"] == 0:
        hard, good, easy = 1, 1, 4
    else:
        ivl = max(card["ivl"], 1)
        hard = max(ivl + 1, _round(ivl * 1.2))
        good = max(hard + 1, _round(ivl * card["ease"]))
        easy = max(good + 1, _round(ivl * card["ease"] * 1.3))
    return {AGAIN: 0, HARD: min(hard, MAX_INTERVAL), GOOD: min(good, MAX_INTERVAL), EASY: min(easy, MAX_INTERVAL)}


def review(card, grade, today, now):
    """New card state after an answer. `now` is unix time (orders cards within a day)."""
    if grade not in GRADES:
        raise ValueError(f"Bad grade: {grade!r}")
    card = dict(card)
    ivl = next_intervals(card)[grade]
    ease_change = {AGAIN: -0.2, HARD: -0.15, GOOD: 0.0, EASY: 0.15}[grade]
    card["ease"] = round(min(MAX_EASE, max(MIN_EASE, card["ease"] + ease_change)), 2)
    if grade == AGAIN:
        card["reps"] = 0
        card["lapses"] += 1
    else:
        card["reps"] += 1
    card["ivl"] = ivl
    card["due"] = key(today + timedelta(days=ivl))
    card["seen"] = card.get("seen", 0) + 1
    card["last"] = int(now)
    return card


def apply_review(word, direction, grade, today, now):
    """Answer one card of a word. Returns the updated word (a copy).

    The reverse card opens the day after the first GOOD/EASY on the forward
    card, so a brand-new word is not asked both ways on the same day.
    """
    word = dict(word)
    word[direction] = review(word[direction], grade, today, now)
    if direction == "f" and grade >= GOOD and not word.get("r"):
        word["r"] = new_card(today + timedelta(days=1))
    return word


# ---------- picking cards ----------

def due_cards(words, today):
    """[(word, direction)] due today or earlier, most overdue first.

    Cards answered "again" are due today too; their fresh `last` puts them
    at the end of the queue, so the same card does not come back right away.
    Words without a translation are skipped: there is nothing to check.
    """
    today_key = key(today)
    cards = []
    for w in words:
        if not w.get("translation"):
            continue
        for d in DIRECTIONS:
            card = w.get(d)
            if card and card["due"] <= today_key:
                cards.append((w, d))
    cards.sort(key=lambda wd: (wd[0][wd[1]]["due"], wd[0][wd[1]].get("last", 0), wd[0].get("created", ""), wd[0]["id"]))
    return cards


def next_card(words, today):
    cards = due_cards(words, today)
    return cards[0] if cards else None


def stats(words, today):
    translated = [w for w in words if w.get("translation")]
    due_now = len(due_cards(words, today))
    due_by_tomorrow = len(due_cards(words, today + timedelta(days=1)))
    return {
        "total": len(words),
        "due": due_now,
        "due_tomorrow": due_by_tomorrow - due_now,  # what becomes due tomorrow if today is done
        "new": sum(1 for w in translated if w["f"]["seen"] == 0),
        "learned": sum(1 for w in translated if w["f"]["ivl"] >= MATURE_INTERVAL),
        "untranslated": len(words) - len(translated),
    }


def find_word(words, text):
    target = norm(text)
    return next((w for w in words if norm(w["word"]) == target), None)


# ---------- text helpers for cards ----------

def word_pattern(word):
    """Regex for the word in a sentence, with simple endings: run -> running, runs."""
    return re.compile(r"(?<!\w)" + re.escape(word) + r"\w*", re.IGNORECASE)


def cloze(context, word):
    """The context with the word blanked out, or None if the word is not in it."""
    if not context:
        return None
    blanked, n = word_pattern(word).subn("____", context)
    return blanked if n else None


def fmt_interval(days):
    if days <= 0:
        return "сьогодні"
    if days < 30:
        return f"{days} д"
    if days < 365:
        return f"{_round(days / 30)} міс"
    return "1 р"


def days_until(card, today):
    return (parse_date(card["due"]) - today).days
