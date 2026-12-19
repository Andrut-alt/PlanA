"""Vocab module: save words from anywhere, review them as flashcards, daily reminder.

- Any plain text is a new word ("word — translation", context on the next line, #source).
- With Gemini (GEMINI_API_KEY): a word alone gets a translation, transcription and
  examples automatically; a whole line (a song, docs) gets "words worth learning"
  buttons. Without Gemini, or when it fails, the bot asks for the translation and
  the next message is the answer.
- /quiz: one message that flips between question and answer; grades schedule the
  next review (vocab/core.py). When the queue is empty, "vocab.session_done" is
  emitted for other modules (the planner can tick an "English" habit).
- Job "reminder": one message a day, only when something is due.

State fields (shared STATE record): vocab_pending (word id waiting for a
translation), vocab_day + vocab_reviewed (answers given today),
vocab_candidates (the last "words worth learning" offer).
"""

import logging
import secrets
import time

import dates
import db
import modules
import telegram
from vocab import ai, core, repo, views

logger = logging.getLogger()


def _new_id():
    return f"{int(time.time() * 1000):x}{secrets.token_hex(2)}"  # short and unique for one user


# ---------- adding words ----------

def add_or_update(chat_id, entry):
    """Save a parsed entry. An existing word (same spelling) is updated instead of duplicated.

    Returns (word, updated).
    """
    words = repo.list_words(chat_id)
    existing = core.find_word(words, entry["word"])
    if existing:
        word = dict(existing)
        for field in ("translation", "context", "source"):
            if entry[field]:
                word[field] = entry[field]
        if entry["translation"]:
            word["ai_translation"] = False
        repo.put_word(chat_id, word)
        return word, True

    today = dates.today_kyiv()
    word = {
        "id": _new_id(),
        **entry,
        "created": dates.key(today),
        "f": core.new_card(today),
        "r": None,
    }
    repo.put_word(chat_id, word)
    return word, False


def _needs_ai(word):
    return not word.get("translation") or not word.get("transcription")


def enrich(chat_id, word):
    """Let Gemini fill in what is missing: translation (if none), transcription, part of speech, examples.

    The user's own translation is never replaced. Returns (word, ok); on any
    Gemini problem the word is returned unchanged and ok is False.
    """
    if not ai.enabled() or not _needs_ai(word):
        return word, False
    telegram.send_chat_action(chat_id)
    try:
        info = ai.describe_word(word["word"], word.get("context", ""), word.get("translation", ""))
    except ai.AiError as e:
        logger.warning("Gemini could not describe a word: %s", e)
        return word, False
    word = dict(word)
    if not word.get("translation"):
        word["translation"] = info["translation"]
        word["ai_translation"] = True
    for field in ("transcription", "part_of_speech", "examples"):
        if info[field] and not word.get(field):
            word[field] = info[field]
    repo.put_word(chat_id, word)
    return word, True


def _reply_saved(chat_id, word, updated, ai_failed=False):
    if word.get("translation"):
        db.set_state(chat_id, vocab_pending=None)
        telegram.send_message(chat_id, *views.added_view(word, updated))
    else:
        db.set_state(chat_id, vocab_pending=word["id"])
        telegram.send_message(chat_id, *views.ask_translation_view(word, ai_failed))


def offer_candidates(chat_id, entry):
    """A whole line was sent: ask Gemini which words in it are worth learning and offer them as buttons."""
    line = " ".join(x for x in (entry["word"], entry["context"]) if x)[: core.MAX_CONTEXT]
    telegram.send_chat_action(chat_id)
    try:
        items = ai.pick_words(line)
    except ai.AiError as e:
        logger.warning("Gemini could not pick words: %s", e)
        telegram.send_message(chat_id, views.AI_FAILED + "\n\n" + views.FORMAT_HINT)
        return
    if not items:
        telegram.send_message(chat_id, views.NO_CANDIDATES)
        return
    db.set_state(chat_id, vocab_candidates={"context": line, "source": entry["source"], "items": items})
    telegram.send_message(chat_id, *views.candidates_view(items))


def add_candidate(chat_id, cq, index):
    offer = db.get_state(chat_id).get("vocab_candidates") or {}
    items = offer.get("items") or []
    if not 0 <= index < len(items):
        telegram.answer_callback(cq["id"], "Ці варіанти вже застаріли")
        return
    item = items[index]
    if core.find_word(repo.list_words(chat_id), item["word"]):
        telegram.answer_callback(cq["id"], f"«{item['word']}» уже є в словнику")
        return
    entry = {"word": item["word"], "translation": item["translation"],
             "context": offer.get("context", ""), "source": offer.get("source", "")}
    word, _ = add_or_update(chat_id, entry)
    word["ai_translation"] = True
    repo.put_word(chat_id, word)
    telegram.answer_callback(cq["id"], f"Додав: {item['word']}")
    word, _ = enrich(chat_id, word)
    telegram.send_message(chat_id, *views.added_view(word))


def ask_own_translation(chat_id, cq, word_id):
    word = repo.get_word(chat_id, word_id)
    if not word:
        telegram.answer_callback(cq["id"], "Цього слова вже немає")
        return
    db.set_state(chat_id, vocab_pending=word_id)
    telegram.answer_callback(cq["id"])
    telegram.send_message(chat_id, views.own_translation_prompt(word))


# ---------- review ----------

def _reviewed_today(state, today):
    return state.get("vocab_reviewed", 0) if state.get("vocab_day") == dates.key(today) else 0


def _show_next(chat_id, message_id, words, today):
    """Put the next due card into the message, or the "all done" screen. Returns True if a card was shown."""
    cards = core.due_cards(words, today)
    if cards:
        word, direction = cards[0]
        text, kb = views.card_front(word, direction, len(cards))
    else:
        state = db.get_state(chat_id)
        text, kb = views.done_view(_reviewed_today(state, today), core.stats(words, today))
    if message_id:
        telegram.edit_message(chat_id, message_id, text, kb)
    else:
        telegram.send_message(chat_id, text, kb)
    return bool(cards)


def start_quiz(chat_id, message_id=None):
    words, today = repo.list_words(chat_id), dates.today_kyiv()
    if not core.due_cards(words, today):
        text, kb = views.nothing_due_view(core.stats(words, today))
        if message_id:
            telegram.edit_message(chat_id, message_id, text, kb)
        else:
            telegram.send_message(chat_id, text, kb)
        return
    _show_next(chat_id, message_id, words, today)


def show_answer(chat_id, cq, word_id, direction):
    word = repo.get_word(chat_id, word_id)
    message_id = (cq.get("message") or {}).get("message_id")
    if not word or not word.get(direction):
        telegram.answer_callback(cq["id"], "Цього слова вже немає")
        start_quiz(chat_id, message_id)
        return
    left = len(core.due_cards(repo.list_words(chat_id), dates.today_kyiv())) or 1
    telegram.edit_message(chat_id, message_id, *views.card_back(word, direction, left))
    telegram.answer_callback(cq["id"])


def grade_card(chat_id, cq, word_id, direction, grade, seen):
    message_id = (cq.get("message") or {}).get("message_id")
    word = repo.get_word(chat_id, word_id)
    if not word or not word.get(direction) or word[direction].get("seen", 0) != seen:
        # Deleted meanwhile, or the same button pressed twice: do not grade again.
        telegram.answer_callback(cq["id"])
        return

    today = dates.today_kyiv()
    word = core.apply_review(word, direction, grade, today, time.time())
    repo.put_word(chat_id, word)

    state = db.get_state(chat_id)
    db.set_state(chat_id, vocab_day=dates.key(today), vocab_reviewed=_reviewed_today(state, today) + 1)
    telegram.answer_callback(cq["id"])

    if not _show_next(chat_id, message_id, repo.list_words(chat_id), today):
        modules.emit(chat_id, "vocab.session_done", {"reviewed": _reviewed_today(state, today) + 1})


# ---------- commands ----------

def cmd_quiz(chat_id, args):
    start_quiz(chat_id)


def cmd_words(chat_id, args):
    words = repo.list_words(chat_id)
    telegram.send_message(chat_id, *views.words_view(words, core.stats(words, dates.today_kyiv())))


def cmd_del(chat_id, args):
    if not args:
        telegram.send_message(chat_id, "Формат: /del &lt;слово&gt;")
        return
    word = core.find_word(repo.list_words(chat_id), args)
    if not word:
        telegram.send_message(chat_id, "Такого слова немає в словнику 🤷")
        return
    repo.delete_word(chat_id, word["id"])
    telegram.send_message(chat_id, *views.deleted_view(word["word"]))


def cmd_skip(chat_id, args):
    db.set_state(chat_id, vocab_pending=None)
    telegram.send_message(chat_id, views.ASK_SKIPPED)


# ---------- scheduler ----------

def job_reminder(chat_id):
    words = repo.list_words(chat_id)
    st = core.stats(words, dates.today_kyiv())
    if not st["due"]:
        return 0
    telegram.send_message(chat_id, *views.reminder_view(st))
    return 1


# ---------- the module ----------

class VocabModule(modules.Module):
    name = "vocab"
    help = views.HELP
    callback_prefix = "v"
    commands = {
        "/quiz": (cmd_quiz, "Повторити слова"),
        "/words": (cmd_words, "Мої слова і статистика"),
        "/del": (cmd_del, "Видалити слово: /del ephemeral"),
        "/skip": (cmd_skip, None),
    }
    jobs = {"reminder": job_reminder}

    def handle_pending_text(self, chat_id, text, state):
        """The translation for a word sent alone. A full "word — translation" is a new word instead."""
        word_id = state.get("vocab_pending")
        if not word_id:
            return False
        if core.has_separator(text) or "\n" in text:
            db.set_state(chat_id, vocab_pending=None)
            return False
        word = repo.get_word(chat_id, word_id)
        if not word:
            db.set_state(chat_id, vocab_pending=None)
            return False
        word["translation"] = text.strip()[: core.MAX_TRANSLATION]
        word["ai_translation"] = False
        repo.put_word(chat_id, word)
        db.set_state(chat_id, vocab_pending=None)
        word, _ = enrich(chat_id, word)  # transcription and examples, if still missing
        telegram.send_message(chat_id, *views.added_view(word))
        return True

    def handle_text(self, chat_id, text, state):
        entry = core.parse_entry(text)
        if entry is None:
            return False
        if not entry["translation"] and core.looks_like_sentence(entry["word"]):
            if ai.enabled():
                offer_candidates(chat_id, entry)
            else:
                telegram.send_message(chat_id, views.FORMAT_HINT)
            return True
        word, updated = add_or_update(chat_id, entry)
        word, ok = enrich(chat_id, word)
        _reply_saved(chat_id, word, updated, ai_failed=ai.enabled() and not ok)
        return True

    def handle_callback(self, chat_id, cq):
        parts = (cq.get("data") or "").split(":")
        message_id = (cq.get("message") or {}).get("message_id")
        try:
            action = parts[1]
            if action == "q":
                telegram.answer_callback(cq["id"])
                start_quiz(chat_id, message_id)
            elif action == "s" and parts[3] in core.DIRECTIONS:
                show_answer(chat_id, cq, parts[2], parts[3])
            elif action == "g" and parts[3] in core.DIRECTIONS:
                grade_card(chat_id, cq, parts[2], parts[3], int(parts[4]), int(parts[5]))
            elif action == "d":
                self._delete(chat_id, cq, parts[2], message_id)
            elif action == "e":
                ask_own_translation(chat_id, cq, parts[2])
            elif action == "a":
                add_candidate(chat_id, cq, int(parts[2]))
            else:
                raise ValueError
        except (IndexError, ValueError):
            telegram.answer_callback(cq["id"])

    def _delete(self, chat_id, cq, word_id, message_id):
        word = repo.get_word(chat_id, word_id)
        if word:
            repo.delete_word(chat_id, word_id)
            if db.get_state(chat_id).get("vocab_pending") == word_id:
                db.set_state(chat_id, vocab_pending=None)
            if message_id:
                telegram.edit_message(chat_id, message_id, *views.deleted_view(word["word"]))
        telegram.answer_callback(cq["id"], None if word else "Цього слова вже немає")

    def export(self, chat_id):
        return {"words": repo.list_words(chat_id)}


MODULE = VocabModule()
