from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import requests

MODEL = "openai/gpt-oss-120b"
API_URL = "https://api.groq.com/openai/v1/chat/completions"
CACHE_FILE = Path(__file__).resolve().parent / "data" / "vocabulary_cache.json"


def _transcript_text(words: list[dict]) -> str:
    return " ".join(str(item.get("word", "")).strip() for item in words if str(item.get("word", "")).strip())


def select_vocabulary(words: list[dict], headword: str, refresh: bool = False) -> list[dict]:
    """Select and cache ten intermediate-frequency advanced-learning words."""
    transcript = _transcript_text(words)
    digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
    if CACHE_FILE.exists() and not refresh:
        cached = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if cached.get("transcript_sha256") == digest and cached.get("model") == MODEL:
            entries = cached.get("words", [])
            if len(entries) == 10:
                print(f"[Groq] Using cached vocabulary ({CACHE_FILE})")
                return entries

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured; cannot select vocabulary.")

    prompt = f'''You are an expert English vocabulary teacher for advanced English learners (CEFR B2-C1).
Analyze the transcript below and select exactly 10 useful SINGLE-WORD vocabulary items that occur verbatim in it.
Choose medium-frequency words: not basic/high-frequency beginner words and not obscure/technical rarities. Prefer useful academic, journalistic, nuanced, or broadly transferable vocabulary suitable for advanced learners.
Do NOT select the Word of the Day headword: {headword!r}, including capitalization variants or inflections of that headword.
For each item return:
- lemma: dictionary base form (lowercase)
- text: the exact surface form as it appears in the transcript (preserve spelling/case)
- zh_meaning: concise Chinese meaning, starting with a Chinese part-of-speech label such as "adj. 开心；愉快" or "n. 嘲弄；滑稽模仿". Use semicolons to separate senses.
Return ONLY valid JSON in this exact shape: {{"words":[{{"lemma":"...","text":"...","zh_meaning":"..."}}]}}.
Do not add markdown fences or commentary.

TRANSCRIPT:
{transcript}'''
    request_headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    request_body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "Return only the requested JSON object. Do not include markdown or explanatory prose."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    response = None
    for attempt in range(4):
        response = requests.post(API_URL, headers=request_headers, json=request_body, timeout=90)
        if response.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
            break
        delay = 2 ** (attempt + 1)
        print(f"[Groq] Temporary HTTP {response.status_code}; retrying in {delay}s")
        time.sleep(delay)
    if not response.ok:
        try:
            detail = response.json().get("error", {}).get("message", "Unknown Groq API error")
        except ValueError:
            detail = f"Groq API returned HTTP {response.status_code}"
        raise RuntimeError(f"Groq API request failed (HTTP {response.status_code}): {detail}")
    payload = response.json()
    try:
        answer = payload["choices"][0]["message"]["content"]
        parsed = json.loads(answer)
        entries = parsed["words"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Groq returned an invalid vocabulary response; expected JSON with a words array.") from exc

    if not isinstance(entries, list) or len(entries) != 10:
        raise RuntimeError(f"Groq must return exactly 10 words; received {len(entries) if isinstance(entries, list) else 'invalid'}")

    # Validate that each selected surface form occurs as an exact transcript token,
    # and that the headword itself is excluded. Keep the exact word index for rendering.
    transcript_tokens = [str(item.get("word", "")).strip() for item in words]
    seen: set[str] = set()
    validated: list[dict] = []
    for item in entries:
        if not isinstance(item, dict):
            raise RuntimeError("Groq vocabulary entry is not an object")
        lemma = str(item.get("lemma", "")).strip().lower()
        surface = str(item.get("text", "")).strip()
        meaning = str(item.get("zh_meaning", "")).strip()
        key = surface.casefold()
        if not lemma or not surface or not meaning or key in seen:
            raise RuntimeError(f"Groq returned an incomplete or duplicate vocabulary item: {item}")
        if lemma.casefold() == headword.casefold() or surface.casefold() == headword.casefold():
            raise RuntimeError(f"Groq selected the Word of the Day headword: {surface}")
        if not re.fullmatch(r"[A-Za-z][A-Za-z'-]*[A-Za-z]", surface):
            raise RuntimeError(f"Selected text must be one English word: {surface}")
        if not any(token.strip(".,!?;:()[]{}\"'“”‘’").casefold() == key for token in transcript_tokens):
            raise RuntimeError(f"Selected surface form does not occur in transcript: {surface}")
        seen.add(key)
        validated.append({"lemma": lemma, "text": surface, "zh_meaning": meaning})

    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps({
        "model": MODEL,
        "transcript_sha256": digest,
        "headword_excluded": headword,
        "words": validated,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Groq] Selected and cached 10 vocabulary items: {CACHE_FILE}")
    return validated


def add_dictionary_meanings(entries: list[dict]) -> list[dict]:
    """Query Youdao for each AI-selected word; fall back to the AI meaning."""
    import html
    import sys
    from pathlib import Path

    source_dir = Path('/workspace/wod')
    if str(source_dir) not in sys.path:
        sys.path.insert(0, str(source_dir))
    try:
        from youdao import explain
    except Exception as exc:
        print(f"[Youdao] Dictionary module unavailable: {exc}")
        for item in entries:
            item['display_meaning'] = item.get('zh_meaning', '')
            item['meaning_source'] = 'AI fallback'
        return entries

    for item in entries:
        fallback = str(item.get('zh_meaning', '')).strip()
        queried = ''
        try:
            result = explain(str(item.get('lemma') or item.get('text') or '').strip())
            explanations = result.get('explains', []) if isinstance(result, dict) else []
            if explanations:
                queried = str(explanations[0].get('meaning', '')).strip()
                queried = html.unescape(re.sub(r'<[^>]+>', '', queried)).replace('&nbsp;', ' ').strip()
                queried = re.sub(r'\s+', ' ', queried)
        except Exception as exc:
            print(f"[Youdao] {item.get('text')}: lookup failed ({exc}); use AI meaning")

        if queried:
            item['display_meaning'] = queried
            item['meaning_source'] = 'Youdao'
            print(f"[Youdao] {item.get('text')}: {queried}")
        else:
            item['display_meaning'] = fallback
            item['meaning_source'] = 'AI fallback'
            print(f"[Youdao] {item.get('text')}: no result; fallback AI meaning: {fallback}")
    return entries

def vocabulary_word_indices(words: list[dict], entries: list[dict]) -> set[int]:
    """Map selected surface forms to their exact transcript word indices."""
    selected = {str(item["text"]).casefold() for item in entries}
    result: set[int] = set()
    for index, item in enumerate(words):
        token = str(item.get("word", "")).strip().strip(".,!?;:()[]{}\"'“”‘’")
        if token.casefold() in selected:
            result.add(index)
    return result
