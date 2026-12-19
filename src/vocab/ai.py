"""Gemini helper for the vocab module: fill in a word, or pick words worth learning from a line.

Optional: without GEMINI_API_KEY the bot works as before (asks for the translation).
REST on urllib, no SDK, so the Lambda package stays dependency-free.

Conventions (same as PhotoScanBot's recognizer):
- structured output: responseMimeType=application/json + responseJsonSchema,
  parsed with json.loads, never string-matched;
- the schemas have no nullable fields (empty string / empty list instead);
- the key goes in the x-goog-api-key header, so it never ends up in a URL or a log;
- every failure becomes AiError with a short reason; callers fall back to manual input;
- the model is GEMINI_MODEL with a hardcoded fallback. A model name can be
  retired for new keys without notice: a 404 message names the replacement.
"""

import json
import logging
import os
import urllib.error
import urllib.request

logger = logging.getLogger()

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # fast, no thinking overhead; verified in PhotoScanBot
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TIMEOUT = 12  # the webhook Lambda has 20 s in total
MAX_OUTPUT_TOKENS = 1024
MAX_CANDIDATES = 5


class AiError(Exception):
    pass


def enabled():
    return bool(os.environ.get("GEMINI_API_KEY"))


def model():
    return os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL


# ---------- schemas and prompts ----------

WORD_SCHEMA = {
    "type": "object",
    "properties": {
        "translation": {
            "type": "string",
            "description": "Ukrainian translation for the meaning used in the context (or the most common one): 1-3 short variants separated by commas",
        },
        "transcription": {"type": "string", "description": "IPA transcription without slashes or brackets"},
        "part_of_speech": {
            "type": "string",
            "description": "Short Ukrainian label: ім., дієсл., прикм., присл., фраза, ідіома or інше",
        },
        "examples": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Two short natural English example sentences (max 12 words each) using the word",
        },
    },
    "required": ["translation", "transcription", "part_of_speech", "examples"],
}

CANDIDATES_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "word": {
                        "type": "string",
                        "description": "A word or set phrase from the text, in dictionary form (infinitive, singular)",
                    },
                    "translation": {"type": "string", "description": "Short Ukrainian translation for this context"},
                },
                "required": ["word", "translation"],
            },
        }
    },
    "required": ["items"],
}


def word_prompt(word, context="", translation=""):
    lines = [
        "You help a Ukrainian speaker (around B1) learn English vocabulary.",
        f'English word or phrase: "{word}"',
    ]
    if context:
        lines.append(f'It was met in this context: "{context}"')
    if translation:
        lines.append(f'The learner already chose this Ukrainian translation, keep it as is: "{translation}"')
    lines.append("Fill in the fields of the schema. Do not add any commentary.")
    return "\n".join(lines)


def candidates_prompt(text):
    return "\n".join([
        "You help a Ukrainian speaker (around B1) learn English vocabulary.",
        f'Text they met (a song line, documentation, a film...): "{text}"',
        f"Pick up to {MAX_CANDIDATES} words or set phrases from it that are worth learning at that level:",
        "skip very basic words (the, go, love, I), names and numbers. Most useful first.",
        "If the text is not English, return an empty list.",
    ])


# ---------- request / response ----------

def build_request(prompt, schema):
    return {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "temperature": 0.2,
        },
    }


def parse_response(body):
    """generateContent response -> the JSON object the model produced."""
    candidates = body.get("candidates") or []
    if not candidates:
        reason = (body.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise AiError(f"empty answer ({reason})")
    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        raise AiError(f"empty answer ({candidate.get('finishReason', 'unknown')})")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise AiError(f"not JSON ({candidate.get('finishReason', 'unknown')})") from None


def _post(payload):
    req = urllib.request.Request(
        API_URL.format(model=model()),
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            message = (json.loads(e.read()).get("error") or {}).get("message", "")
        except Exception:
            message = ""
        if e.code == 429:
            raise AiError("rate limited (429)") from None
        raise AiError(f"HTTP {e.code} {message[:300]}") from None
    except urllib.error.URLError as e:
        raise AiError(f"network error {e.reason}") from None
    except (TimeoutError, OSError) as e:
        raise AiError(f"network error ({e.__class__.__name__})") from None
    except json.JSONDecodeError:
        raise AiError("response is not JSON") from None


def generate(prompt, schema):
    if not enabled():
        raise AiError("GEMINI_API_KEY is not set")
    body = _post(build_request(prompt, schema))
    usage = body.get("usageMetadata") or {}
    logger.info(
        "gemini usage: model=%s input=%s output=%s thoughts=%s",
        model(), usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), usage.get("thoughtsTokenCount"),
    )
    return parse_response(body)


# ---------- the two things the bot asks ----------

def _clean(value, limit):
    return " ".join(str(value or "").split())[:limit]


def describe_word(word, context="", translation=""):
    """-> {"translation", "transcription", "part_of_speech", "examples": [..]}. Raises AiError."""
    data = generate(word_prompt(word, context, translation), WORD_SCHEMA)
    if not isinstance(data, dict):
        raise AiError("unexpected answer shape")
    result = {
        "translation": _clean(data.get("translation"), 200),
        "transcription": _clean(data.get("transcription"), 80).strip("/[]"),
        "part_of_speech": _clean(data.get("part_of_speech"), 20),
        "examples": [_clean(e, 200) for e in (data.get("examples") or []) if _clean(e, 200)][:2],
    }
    if not result["translation"] and not translation:
        raise AiError("no translation in the answer")
    return result


def pick_words(text):
    """-> [{"word", "translation"}] worth learning from a line of text. Raises AiError."""
    data = generate(candidates_prompt(text), CANDIDATES_SCHEMA)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise AiError("unexpected answer shape")
    result, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            continue
        word, translation = _clean(item.get("word"), 80), _clean(item.get("translation"), 200)
        if word and translation and word.lower() not in seen:
            seen.add(word.lower())
            result.append({"word": word, "translation": translation})
    return result[:MAX_CANDIDATES]
