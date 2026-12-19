"""Vocab module: message texts (HTML parse mode) and inline keyboards.

Every function returns (text, reply_markup_or_None).

Callback data (all well under Telegram's 64 bytes):
    v:q                               start / continue the review
    v:s:<id>:<f|r>                    show the answer
    v:g:<id>:<f|r>:<grade>:<seen>     answer; <seen> guards against double taps
    v:d:<id>                          delete the word
"""

from html import escape

from dates import plural
from vocab import core

HELP = (
    "📚 <b>Словник</b>\n"
    "Просто надішли слово і переклад:\n"
    "<code>ephemeral — тимчасовий</code>\n"
    "Другим рядком можна додати фразу, де ти його зустрів, а #тегом — джерело (#song, #docs).\n"
    "Можна надіслати лише слово, і я спитаю переклад.\n\n"
    "/quiz — повторити картки\n"
    "/words — мої слова і статистика\n"
    "/del &lt;слово&gt; — видалити слово"
)

ASK_SKIPPED = "Добре, слово лишилось без перекладу. Додаси пізніше: просто надішли його ще раз з перекладом."
FORMAT_HINT = (
    "Схоже на ціле речення 🤔 Формат такий:\n"
    "<code>слово — переклад</code>\n"
    "а речення — другим рядком."
)

GRADE_LABELS = {core.AGAIN: "😵 Знову", core.HARD: "😓 Важко", core.GOOD: "🙂 Добре", core.EASY: "😎 Легко"}
FLAGS = {"f": "🇬🇧", "r": "🇺🇦"}


def _plural_words(n):
    return plural(n, "слово", "слова", "слів")


def _plural_cards(n):
    return plural(n, "картка", "картки", "карток")


def _highlight(context, word):
    """Escape the context and make the word bold in it."""
    safe = escape(context)
    return core.word_pattern(escape(word)).sub(lambda m: f"<b>{m.group(0)}</b>", safe)


def _source(word):
    return f" #{escape(word['source'])}" if word.get("source") else ""


# ---------- adding ----------

def added_view(word, updated=False):
    head = "✏️ Оновив" if updated else "✅ Записав"
    lines = [f"{head}: <b>{escape(word['word'])}</b> — {escape(word['translation'])}{_source(word)}"]
    if word.get("context"):
        lines.append(f"<i>{_highlight(word['context'], word['word'])}</i>")
    keyboard = {"inline_keyboard": [[{"text": "🗑 Видалити", "callback_data": f"v:d:{word['id']}"}]]}
    return "\n".join(lines), keyboard


def ask_translation_view(word):
    text = f"📝 Записав <b>{escape(word['word'])}</b>. Який переклад?\n(або /skip, щоб додати пізніше)"
    keyboard = {"inline_keyboard": [[{"text": "🗑 Не треба", "callback_data": f"v:d:{word['id']}"}]]}
    return text, keyboard


def deleted_view(word_text):
    return f"🗑 Видалив: <s>{escape(word_text)}</s>", None


# ---------- review ----------

def card_front(word, direction, left):
    """The question side. `left` = cards due including this one."""
    lines = [f"<i>{_plural_cards(left)} на сьогодні</i>", ""]
    if direction == "f":
        lines.append(f"{FLAGS['f']} <b>{escape(word['word'])}</b>")
        if word.get("context"):
            lines.append(f"<i>{_highlight(word['context'], word['word'])}</i>")
    else:
        lines.append(f"{FLAGS['r']} <b>{escape(word['translation'])}</b>")
        blanked = core.cloze(word.get("context"), word["word"])
        if blanked:
            lines.append(f"<i>{escape(blanked)}</i>")
    keyboard = {"inline_keyboard": [[{"text": "👀 Показати відповідь", "callback_data": f"v:s:{word['id']}:{direction}"}]]}
    return "\n".join(lines), keyboard


def card_back(word, direction, left):
    """The answer side with the four grade buttons (each shows when the card comes back)."""
    lines = [f"<i>{_plural_cards(left)} на сьогодні</i>", ""]
    lines.append(f"{FLAGS['f']} <b>{escape(word['word'])}</b>{_source(word)}")
    lines.append(f"{FLAGS['r']} {escape(word['translation'])}")
    if word.get("context"):
        lines.append(f"\n<i>{_highlight(word['context'], word['word'])}</i>")

    card = word[direction]
    intervals = core.next_intervals(card)
    buttons = []
    for grade in core.GRADES:
        label = GRADE_LABELS[grade]
        if grade != core.AGAIN:
            label += f" · {core.fmt_interval(intervals[grade])}"
        data = f"v:g:{word['id']}:{direction}:{grade}:{card.get('seen', 0)}"
        buttons.append({"text": label, "callback_data": data})
    return "\n".join(lines), {"inline_keyboard": [buttons[:2], buttons[2:]]}


def done_view(reviewed_today, st):
    lines = ["🎉 <b>На сьогодні все!</b>"]
    if reviewed_today:
        lines.append(f"Сьогодні повторено: {_plural_cards(reviewed_today)}.")
    if st["due_tomorrow"]:
        lines.append(f"Завтра чекає: {_plural_cards(st['due_tomorrow'])}.")
    lines.append("\nЗустрів нове слово — просто надішли його сюди.")
    return "\n".join(lines), None


def nothing_due_view(st):
    if not st["total"]:
        return "Словник поки порожній. Надішли перше слово, наприклад:\n<code>ephemeral — тимчасовий</code>", None
    lines = ["✨ Зараз повторювати нічого."]
    if st["due_tomorrow"]:
        lines.append(f"Завтра чекає: {_plural_cards(st['due_tomorrow'])}.")
    if st["untranslated"]:
        lines.append(f"Без перекладу: {_plural_words(st['untranslated'])} (/words).")
    return "\n".join(lines), None


def reminder_view(st):
    text = f"🔁 Час повторити слова: {_plural_cards(st['due'])} чекають."
    if st["new"]:
        text += f"\nНових серед них: {st['new']}."
    keyboard = {"inline_keyboard": [[{"text": "▶️ Почати", "callback_data": "v:q"}]]}
    return text, keyboard


# ---------- list ----------

def words_view(words, st, limit=20):
    if not words:
        return nothing_due_view(st)
    lines = [
        "📚 <b>Мій словник</b>",
        f"Усього: {_plural_words(st['total'])} · вивчено: {st['learned']} · нових: {st['new']}",
        f"На сьогодні: {_plural_cards(st['due'])}",
    ]
    if st["untranslated"]:
        lines.append(f"Без перекладу: {st['untranslated']}")
    lines.append("")
    recent = sorted(words, key=lambda w: (w.get("created", ""), w["id"]), reverse=True)[:limit]
    for w in recent:
        translation = escape(w["translation"]) if w.get("translation") else "<i>без перекладу</i>"
        lines.append(f"• <b>{escape(w['word'])}</b> — {translation}{_source(w)}")
    if len(words) > limit:
        lines.append(f"\n…і ще {len(words) - limit}. Повний список — у /export.")
    if st["due"]:
        return "\n".join(lines), {"inline_keyboard": [[{"text": "▶️ Повторити", "callback_data": "v:q"}]]}
    return "\n".join(lines), None
