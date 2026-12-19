"""Vocab module: message texts (HTML parse mode) and inline keyboards.

Every function returns (text, reply_markup_or_None).

Callback data (all well under Telegram's 64 bytes):
    v:q                               start / continue the review
    v:s:<id>:<f|r>                    show the answer
    v:g:<id>:<f|r>:<grade>:<seen>     answer; <seen> guards against double taps
    v:d:<id>                          delete the word
    v:e:<id>                          type your own translation (replaces Gemini's)
    v:a:<index>                       add a word Gemini picked from a line
"""

from html import escape

from dates import plural
from vocab import core

HELP = (
    "📚 <b>Словник</b>\n"
    "Просто надішли слово і переклад:\n"
    "<code>ephemeral — тимчасовий</code>\n"
    "Другим рядком можна додати фразу, де ти його зустрів, а #тегом — джерело (#song, #docs).\n"
    "Можна надіслати лише слово: переклад, транскрипцію і приклади підкаже Gemini "
    "(або я спитаю переклад, якщо Gemini не підключено). А цілий рядок з пісні — і я запропоную слова з нього.\n\n"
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

AI_FAILED = "🤖 Gemini зараз не відповідає."
NO_CANDIDATES = "Не знайшов тут слів, які варто вчити 🤷 Можеш надіслати конкретне слово."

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


def _word_line(word):
    """<b>word</b> [trænˈskrɪpʃn] · ім."""
    line = f"<b>{escape(word['word'])}</b>"
    if word.get("transcription"):
        line += f" [{escape(word['transcription'])}]"
    if word.get("part_of_speech"):
        line += f" · <i>{escape(word['part_of_speech'])}</i>"
    return line


def _translation(word):
    mark = " 🤖" if word.get("ai_translation") else ""
    return f"{escape(word['translation'])}{mark}"


# ---------- adding ----------

def added_view(word, updated=False):
    head = "✏️ Оновив" if updated else "✅ Записав"
    lines = [f"{head}: {_word_line(word)}{_source(word)}", f"🇺🇦 {_translation(word)}"]
    if word.get("context"):
        lines.append(f"\n<i>{_highlight(word['context'], word['word'])}</i>")
    examples = word.get("examples") or []
    if examples:
        lines.append("")
        lines += [f"• {_highlight(e, word['word'])}" for e in examples]
    row = []
    if word.get("ai_translation"):
        row.append({"text": "✏️ Свій переклад", "callback_data": f"v:e:{word['id']}"})
    row.append({"text": "🗑 Видалити", "callback_data": f"v:d:{word['id']}"})
    return "\n".join(lines), {"inline_keyboard": [row]}


def ask_translation_view(word, ai_failed=False):
    text = f"📝 Записав <b>{escape(word['word'])}</b>. Який переклад?\n(або /skip, щоб додати пізніше)"
    if ai_failed:
        text = AI_FAILED + "\n" + text
    keyboard = {"inline_keyboard": [[{"text": "🗑 Не треба", "callback_data": f"v:d:{word['id']}"}]]}
    return text, keyboard


def own_translation_prompt(word):
    return f"✏️ Надішли свій переклад для <b>{escape(word['word'])}</b>"


def candidates_view(items):
    text = "🤖 Що з цього варто вивчити? Тисни, щоб додати:"
    rows = [
        [{"text": f"➕ {item['word']} — {item['translation']}"[:60], "callback_data": f"v:a:{i}"}]
        for i, item in enumerate(items)
    ]
    return text, {"inline_keyboard": rows}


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
        for example in word.get("examples") or []:
            blanked = blanked or core.cloze(example, word["word"])
        if blanked:
            lines.append(f"<i>{escape(blanked)}</i>")
    keyboard = {"inline_keyboard": [[{"text": "👀 Показати відповідь", "callback_data": f"v:s:{word['id']}:{direction}"}]]}
    return "\n".join(lines), keyboard


def card_back(word, direction, left):
    """The answer side with the four grade buttons (each shows when the card comes back)."""
    lines = [f"<i>{_plural_cards(left)} на сьогодні</i>", ""]
    lines.append(f"{FLAGS['f']} {_word_line(word)}{_source(word)}")
    lines.append(f"{FLAGS['r']} {_translation(word)}")
    if word.get("context"):
        lines.append(f"\n<i>{_highlight(word['context'], word['word'])}</i>")
    elif word.get("examples"):
        lines.append(f"\n• {_highlight(word['examples'][0], word['word'])}")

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
