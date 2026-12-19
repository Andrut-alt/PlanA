"""Gemini client (vocab/ai.py) with a fake network, and the bot flows that use it."""

import io
import json
import urllib.error

import pytest

from conftest import call, msg, tap
from vocab import ai, views

KEY = "test-key-123"


def gemini_body(obj, finish="STOP"):
    return {
        "candidates": [{"content": {"parts": [{"text": json.dumps(obj, ensure_ascii=False)}]}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 40},
    }


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def net(monkeypatch):
    """Replace urlopen; tests set net.reply (a dict body) or net.error (an exception)."""
    class Net:
        reply = None
        error = None
        requests = []

    def fake_urlopen(req, timeout=None):
        Net.requests.append(req)
        if Net.error:
            raise Net.error
        return FakeResponse(json.dumps(Net.reply).encode())

    Net.requests = []
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_urlopen)
    return Net


# ---------- client ----------

def test_enabled_follows_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert not ai.enabled()
    with pytest.raises(ai.AiError):
        ai.describe_word("x")
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    assert ai.enabled()


def test_request_shape_and_key_in_header(net, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    net.reply = gemini_body({"translation": "т", "transcription": "t", "part_of_speech": "ім.", "examples": []})
    ai.describe_word("ephemeral", context="ephemeral storage")
    req = net.requests[0]
    assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent"
    assert KEY not in req.full_url and req.get_header("X-goog-api-key") == KEY
    body = json.loads(req.data)
    cfg = body["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["responseJsonSchema"] == ai.WORD_SCHEMA
    prompt = body["contents"][0]["parts"][0]["text"]
    assert '"ephemeral"' in prompt and "ephemeral storage" in prompt


def test_default_model(net):
    net.reply = gemini_body({"items": []})
    ai.pick_words("some line")
    assert f"/models/{ai.DEFAULT_MODEL}:" in net.requests[0].full_url


def test_describe_word_cleans_answer(net):
    net.reply = gemini_body({
        "translation": "  тимчасовий,  швидкоплинний ",
        "transcription": "/ɪˈfem(ə)rəl/",
        "part_of_speech": "прикм.",
        "examples": ["Fame is ephemeral.", "", "Ephemeral storage is lost.", "A third one."],
    })
    assert ai.describe_word("ephemeral") == {
        "translation": "тимчасовий, швидкоплинний",
        "transcription": "ɪˈfem(ə)rəl",
        "part_of_speech": "прикм.",
        "examples": ["Fame is ephemeral.", "Ephemeral storage is lost."],
    }


def test_user_translation_goes_into_prompt(net):
    net.reply = gemini_body({"translation": "", "transcription": "x", "part_of_speech": "", "examples": []})
    assert ai.describe_word("w", translation="моє")["transcription"] == "x"  # empty translation is fine here
    assert '"моє"' in json.loads(net.requests[0].data)["contents"][0]["parts"][0]["text"]


def test_pick_words_dedupes_and_limits(net):
    items = [{"word": "wander", "translation": "блукати"}, {"word": "Wander", "translation": "x"},
             {"word": "", "translation": "y"}, "junk"] + [{"word": f"w{i}", "translation": "t"} for i in range(10)]
    net.reply = gemini_body({"items": items})
    got = ai.pick_words("We wander through the night")
    assert got[0] == {"word": "wander", "translation": "блукати"} and len(got) == ai.MAX_CANDIDATES


@pytest.mark.parametrize("body,reason", [
    ({"candidates": []}, "no candidates"),
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "SAFETY"),
    ({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}, "MAX_TOKENS"),
    ({"candidates": [{"content": {"parts": [{"text": "{oops"}]}, "finishReason": "MAX_TOKENS"}]}, "not JSON"),
])
def test_bad_answers(body, reason):
    with pytest.raises(ai.AiError, match=reason):
        ai.parse_response(body)


def test_thought_parts_are_ignored():
    body = {"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": '{"a": 1}'}]}}]}
    assert ai.parse_response(body) == {"a": 1}


def http_error(code, message):
    body = json.dumps({"error": {"message": message}}).encode()
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(body))


@pytest.mark.parametrize("error,reason", [
    (http_error(429, "quota"), "rate limited"),
    (http_error(404, "models/x is no longer available, use models/y"), "HTTP 404 models/x is no longer available"),
    (urllib.error.URLError("no route"), "network error"),
    (TimeoutError(), "network error"),
])
def test_network_errors_become_ai_errors(net, error, reason):
    net.error = error
    with pytest.raises(ai.AiError, match=reason) as e:
        ai.describe_word("w")
    assert KEY not in str(e.value)


def test_missing_translation_is_an_error(net):
    net.reply = gemini_body({"translation": "", "transcription": "", "part_of_speech": "", "examples": []})
    with pytest.raises(ai.AiError):
        ai.describe_word("w")


# ---------- bot flows ----------

INFO = {"translation": "жага мандрів", "transcription": "ˈwɒndəlʌst", "part_of_speech": "ім.",
        "examples": ["Her wanderlust took her to Asia.", "I have wanderlust."]}


@pytest.fixture
def env(make_env, monkeypatch):
    store, tg = make_env("vocab")
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    return store, tg


def only_word(store):
    assert len(store.words) == 1
    return next(iter(store.words.values()))


def test_word_alone_is_filled_by_gemini(env, monkeypatch):
    store, tg = env
    monkeypatch.setattr(ai, "describe_word", lambda word, context="", translation="": dict(INFO))
    call(msg("wanderlust #song"))
    w = only_word(store)
    assert w["translation"] == "жага мандрів" and w["ai_translation"] is True
    assert w["transcription"] == "ˈwɒndəlʌst" and len(w["examples"]) == 2
    assert store.data["state"]["vocab_pending"] is None and tg.actions == ["typing"]
    text, kb = tg.sent[-1][1], tg.sent[-1][2]
    assert "[ˈwɒndəlʌst]" in text and "жага мандрів 🤖" in text and "<b>wanderlust</b> took" in text
    assert [b["callback_data"] for b in kb["inline_keyboard"][0]] == [f"v:e:{w['id']}", f"v:d:{w['id']}"]


def test_own_translation_is_kept(env, monkeypatch):
    store, tg = env
    seen = {}

    def fake(word, context="", translation=""):
        seen["translation"] = translation
        return {**INFO, "translation": "інше"}

    monkeypatch.setattr(ai, "describe_word", fake)
    call(msg("wanderlust — потяг до подорожей"))
    w = only_word(store)
    assert w["translation"] == "потяг до подорожей" and not w.get("ai_translation")
    assert w["transcription"] == "ˈwɒndəlʌst" and seen["translation"] == "потяг до подорожей"
    assert "🤖" not in tg.last_text and "v:e:" not in json.dumps(tg.sent[-1][2])


def test_no_second_call_when_nothing_is_missing(env, monkeypatch):
    store, tg = env
    calls = []
    monkeypatch.setattr(ai, "describe_word", lambda *a, **k: calls.append(1) or dict(INFO))
    call(msg("wanderlust"))
    call(msg("wanderlust\nnew context line"))  # update: translation and transcription are there already
    assert len(calls) == 1


def test_gemini_failure_falls_back_to_asking(env, monkeypatch):
    store, tg = env

    def boom(*a, **k):
        raise ai.AiError("HTTP 500")

    monkeypatch.setattr(ai, "describe_word", boom)
    call(msg("wanderlust"))
    w = only_word(store)
    assert w["translation"] == "" and store.data["state"]["vocab_pending"] == w["id"]
    assert views.AI_FAILED in tg.last_text and "Який переклад" in tg.last_text


def test_edit_translation_button(env, monkeypatch):
    store, tg = env
    monkeypatch.setattr(ai, "describe_word", lambda *a, **k: dict(INFO))
    call(msg("wanderlust"))
    w = only_word(store)
    call(tap(f"v:e:{w['id']}"))
    assert "Надішли свій переклад" in tg.last_text
    call(msg("потяг до подорожей"))
    w = only_word(store)
    assert w["translation"] == "потяг до подорожей" and w["ai_translation"] is False
    assert "🤖" not in tg.last_text


def test_line_offers_candidates_and_adds_one(env, monkeypatch):
    store, tg = env
    monkeypatch.setattr(ai, "pick_words", lambda text: [
        {"word": "wander", "translation": "блукати"}, {"word": "restless", "translation": "неспокійний"},
    ])
    monkeypatch.setattr(ai, "describe_word", lambda *a, **k: {**INFO, "translation": "ignored"})
    line = "We wander restless through the endless night of the city #song"
    call(msg(line))
    assert store.words == {}
    labels = [r[0]["text"] for r in tg.sent[-1][2]["inline_keyboard"]]
    assert labels == ["➕ wander — блукати", "➕ restless — неспокійний"]

    call(tap("v:a:1"))
    w = only_word(store)
    assert (w["word"], w["translation"], w["source"]) == ("restless", "неспокійний", "song")
    assert w["context"].startswith("We wander restless") and w["ai_translation"] is True
    assert w["transcription"] == "ˈwɒndəlʌst"  # filled by the follow-up describe call
    assert tg.answer_texts[-1] == "Додав: restless"

    call(tap("v:a:1"))  # already there
    assert len(store.words) == 1 and "уже є" in tg.answer_texts[-1]
    call(tap("v:a:9"))  # stale / out of range
    assert "застаріли" in tg.answer_texts[-1]


def test_line_without_gemini_or_with_failure(env, make_env, monkeypatch):
    store, tg = env

    def boom(text):
        raise ai.AiError("rate limited (429)")

    monkeypatch.setattr(ai, "pick_words", boom)
    line = "We wander restless through the endless night of the city"
    call(msg(line))
    assert views.AI_FAILED in tg.last_text and store.words == {}

    monkeypatch.setattr(ai, "pick_words", lambda text: [])
    call(msg(line))
    assert tg.last_text == views.NO_CANDIDATES

    monkeypatch.delenv("GEMINI_API_KEY")
    call(msg(line))
    assert tg.last_text == views.FORMAT_HINT


def test_reverse_card_uses_example_when_no_context(env, monkeypatch):
    from datetime import date

    import dates

    store, tg = env
    monkeypatch.setattr(ai, "describe_word", lambda *a, **k: dict(INFO))
    call(msg("wanderlust"))
    w = only_word(store)
    call(tap(f"v:g:{w['id']}:f:2:0"))
    monkeypatch.setattr(dates, "today_kyiv", lambda now=None: date(2026, 11, 27))
    call(msg("/quiz"))
    call(tap(f"v:g:{w['id']}:f:2:1"))
    assert "Her ____ took her to Asia." in tg.edited[-1][1]
