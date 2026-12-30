"""Groq AI 词汇精选、中文释义生成、缓存与字幕索引映射模块。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

MODEL = "openai/gpt-oss-120b"
API_URL = "https://api.groq.com/openai/v1/chat/completions"
CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "vocabulary_cache.json"
PUNCTUATION_STRIP = ".,!?;:()[]{}\"'“”‘’"


def normalize_token(token: str) -> str:
    """去除单词首尾常见标点并保留内部连字符/撇号。"""
    return str(token or "").strip().strip(PUNCTUATION_STRIP)


def _transcript_text(words: list[dict]) -> str:
    return " ".join(
        str(item.get("word", "")).strip()
        for item in words
        if str(item.get("word", "")).strip()
    )


def select_vocabulary(
    words: list[dict],
    headword: str,
    refresh: bool = False,
    *,
    cache_file: Path = CACHE_FILE,
) -> list[dict]:
    """调用 Groq 模型精选 10 个中高级学习词汇与中文释义，并按文本摘要缓存。"""
    transcript = _transcript_text(words)
    digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
    if cache_file.exists() and not refresh:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("transcript_sha256") == digest and cached.get("model") == MODEL:
            entries = cached.get("words", [])
            if len(entries) == 10:
                print(f"[Groq] Using cached vocabulary ({cache_file})")
                return entries

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured; cannot select vocabulary.")

    import requests

    prompt = f"""You are an expert English vocabulary teacher for advanced English learners (CEFR B2-C1).
Analyze the transcript below and select exactly 10 useful SINGLE-WORD vocabulary items that occur verbatim in it.
Choose medium-frequency words: not basic/high-frequency beginner words and not obscure/technical rarities. Prefer useful academic, journalistic, nuanced, or broadly transferable vocabulary suitable for advanced learners.
Do NOT select the Word of the Day headword: {headword!r}, including capitalization variants or inflections of that headword.
For each item return:
- lemma: dictionary base form (lowercase)
- text: the surface form as it appears in the transcript, containing only the word itself (no surrounding punctuation; preserve spelling/case)
- zh_meaning: concise Chinese meaning, starting with a Chinese part-of-speech label such as "adj. 开心；愉快" or "n. 嘲弄；滑稽模仿". Use semicolons to separate senses.
Return ONLY valid JSON in this exact shape: {{"words":[{{"lemma":"...","text":"...","zh_meaning":"..."}}]}}.
Do not add markdown fences or commentary.

TRANSCRIPT:
{transcript}"""

    request_headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    request_body = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": "Return only the requested JSON object. Do not include markdown or explanatory prose.",
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }

    response = None
    for attempt in range(4):
        response = requests.post(
            API_URL,
            headers=request_headers,
            json=request_body,
            timeout=90,
        )
        if response.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
            break
        delay = 2 ** (attempt + 1)
        print(f"[Groq] Temporary HTTP {response.status_code}; retrying in {delay}s")
        time.sleep(delay)

    if response is None or not response.ok:
        status_code = response.status_code if response is not None else "unknown"
        try:
            detail = response.json().get("error", {}).get("message", "Unknown Groq API error")
        except (AttributeError, ValueError):
            detail = f"Groq API returned HTTP {status_code}"
        raise RuntimeError(f"Groq API request failed (HTTP {status_code}): {detail}")

    payload = response.json()
    try:
        answer = payload["choices"][0]["message"]["content"]
        parsed = json.loads(answer)
        entries = parsed["words"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "Groq returned an invalid vocabulary response; expected JSON with a words array."
        ) from exc

    if not isinstance(entries, list) or len(entries) != 10:
        received = len(entries) if isinstance(entries, list) else "invalid"
        raise RuntimeError(f"Groq must return exactly 10 words; received {received}")

    # 校验每个选词均真实出现在字幕词表中，且排除当期主词条
    normalized_tokens = {normalize_token(item.get("word", "")).casefold() for item in words}
    seen: set[str] = set()
    validated: list[dict] = []
    for item in entries:
        if not isinstance(item, dict):
            raise RuntimeError("Groq vocabulary entry is not an object")
        lemma = str(item.get("lemma", "")).strip().lower()
        surface = normalize_token(str(item.get("text", "")).strip("\\"))
        meaning = str(item.get("zh_meaning", "")).strip()
        key = surface.casefold()
        if not lemma or not surface or not meaning or key in seen:
            raise RuntimeError(f"Groq returned an incomplete or duplicate vocabulary item: {item}")
        if headword and (
            lemma.casefold() == headword.casefold()
            or surface.casefold() == headword.casefold()
        ):
            raise RuntimeError(f"Groq selected the Word of the Day headword: {surface}")
        if not re.fullmatch(r"[A-Za-z][A-Za-z'-]*[A-Za-z]", surface):
            raise RuntimeError(f"Selected text must be one English word: {surface}")
        if key not in normalized_tokens:
            raise RuntimeError(f"Selected surface form does not occur in transcript: {surface}")
        seen.add(key)
        validated.append({"lemma": lemma, "text": surface, "zh_meaning": meaning})

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(
            {
                "model": MODEL,
                "transcript_sha256": digest,
                "headword_excluded": headword,
                "words": validated,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[Groq] Selected and cached 10 vocabulary items: {cache_file}")
    return validated


def vocabulary_word_indices(words: list[dict], entries: list[dict]) -> set[int]:
    """将精选词表映射为字幕词列表中的全部命中索引。"""
    selected = {normalize_token(str(item["text"])).casefold() for item in entries}
    return {
        index
        for index, item in enumerate(words)
        if normalize_token(str(item.get("word", ""))).casefold() in selected
    }


def build_word_meanings(words: list[dict], entries: list[dict]) -> dict[int, str]:
    """为每个命中精选词的字幕索引构建对应的中文释义映射。"""
    meaning_by_token = {
        normalize_token(str(item["text"])).casefold(): str(item["zh_meaning"])
        for item in entries
    }
    meanings: dict[int, str] = {}
    for index, item in enumerate(words):
        key = normalize_token(str(item.get("word", ""))).casefold()
        if key in meaning_by_token:
            meanings[index] = meaning_by_token[key]
    return meanings
