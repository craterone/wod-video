"""Groq AI 词汇精选、中文释义生成、缓存与字幕索引映射模块。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from env_loader import load_dotenv

load_dotenv()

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


def _post_groq_json(
    system_prompt: str,
    user_prompt: str,
    *,
    timeout: float = 90.0,
    temperature: float = 0.2,
    missing_key_message: str = "GROQ_API_KEY is not configured.",
) -> dict:
    """调用 Groq Chat Completions API（JSON 模式）并带 429/5xx 指数退避重试。"""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(missing_key_message)

    import requests

    request_headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    request_body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }

    response = None
    for attempt in range(4):
        response = requests.post(
            API_URL,
            headers=request_headers,
            json=request_body,
            timeout=timeout,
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
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Groq returned an invalid JSON response.") from exc

    if not isinstance(parsed, dict):
        raise RuntimeError("Groq returned a non-object JSON payload.")
    return parsed


def _normalize_meaning(text: str) -> str:
    """规范化中文释义文本，统一使用中文分号并压缩多余空白。"""
    meaning = str(text or "").strip()
    if not meaning:
        return ""
    meaning = re.sub(r"\s*;\s*", "；", meaning)
    meaning = re.sub(r"\s{2,}", " ", meaning)
    return meaning


def get_cached_headword_meaning(
    headword: str,
    *,
    cache_file: Path = CACHE_FILE,
) -> str:
    """若本地词汇缓存与目标主词条匹配，直接返回已缓存的主词条中文释义。"""
    cleaned = str(headword or "").strip()
    if not cleaned or not cache_file.is_file():
        return ""
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(cached, dict):
        return ""
    cached_headword = str(cached.get("headword_excluded", "")).strip()
    if cached_headword.casefold() != cleaned.casefold():
        return ""
    return _normalize_meaning(str(cached.get("headword_meaning", "")))


def explain_headword(
    word: str,
    *,
    context: str = "",
    timeout: float = 45.0,
) -> str:
    """调用 Groq 模型为每日一词主词条生成适合封面展示的简洁中文释义（独立兜底入口）。"""
    cleaned = str(word or "").strip()
    if not cleaned:
        raise ValueError("Headword is empty; cannot query Groq meaning.")

    context_block = ""
    cleaned_context = str(context or "").strip()
    if cleaned_context:
        context_block = (
            f"\nReference Merriam-Webster definition/context:\n{cleaned_context[:600]}\n"
            "Align the Chinese meaning closely with this context."
        )

    prompt = (
        f"Provide a concise Chinese dictionary meaning for the English word: {cleaned!r}.\n"
        "Requirements:\n"
        "- Start with a standard English part-of-speech abbreviation (e.g. 'n. ', 'v. ', 'adj. ', 'adv. ').\n"
        "- Use Chinese semicolons ('；') to separate senses or parts of speech.\n"
        "- Keep the total length under 55 Chinese characters so it fits cleanly on a poster cover.\n"
        "- Return ONLY valid JSON in the exact shape: {\"meaning\": \"...\"}.\n"
        "- Do not include markdown fences, phonetic symbols, example sentences, or extra commentary."
        f"{context_block}"
    )

    parsed = _post_groq_json(
        "You are a concise English-Chinese dictionary editor. Return only the requested JSON object.",
        prompt,
        timeout=timeout,
        temperature=0.1,
        missing_key_message="GROQ_API_KEY is not configured; cannot fetch headword meaning.",
    )
    meaning = _normalize_meaning(str(parsed.get("meaning", "")))
    if not meaning:
        raise RuntimeError("Groq returned an empty headword meaning.")
    return meaning


def select_vocabulary_with_headword(
    words: list[dict],
    headword: str,
    refresh: bool = False,
    *,
    cache_file: Path = CACHE_FILE,
) -> tuple[list[dict], str]:
    """单次调用 Groq 模型，同时精选 10 个中高级词汇并生成当期主词条的封面中文释义。"""
    cleaned_headword = str(headword or "").strip()
    transcript = _transcript_text(words)
    digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()

    if cache_file.exists() and not refresh:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("transcript_sha256") == digest and cached.get("model") == MODEL:
            entries = cached.get("words", [])
            cached_headword = str(cached.get("headword_excluded", "")).strip()
            cached_meaning = _normalize_meaning(str(cached.get("headword_meaning", "")))
            headword_ready = (
                not cleaned_headword
                or (
                    cached_headword.casefold() == cleaned_headword.casefold()
                    and bool(cached_meaning)
                )
            )
            if len(entries) == 10 and headword_ready:
                print(f"[Groq] Using cached vocabulary and headword meaning ({cache_file})")
                return entries, cached_meaning

    if cleaned_headword:
        headword_instruction = (
            f"Also provide `headword_meaning`: a concise Chinese dictionary meaning for the Word of the Day headword "
            f"{cleaned_headword!r} based on the transcript context, suitable for a poster cover. "
            "Start with a standard English part-of-speech abbreviation (e.g. 'adj. 付出极大代价的；皮洛士式的'), "
            "use Chinese semicolons ('；') to separate senses, and keep it under 55 Chinese characters.\n"
            'Return ONLY valid JSON in this exact shape: '
            '{"headword_meaning":"...","words":[{"lemma":"...","text":"...","zh_meaning":"..."}]}.'
        )
    else:
        headword_instruction = (
            'Return ONLY valid JSON in this exact shape: '
            '{"headword_meaning":"","words":[{"lemma":"...","text":"...","zh_meaning":"..."}]}.'
        )

    prompt = f"""You are an expert English vocabulary teacher for advanced English learners (CEFR B2-C1).
Analyze the transcript below and select exactly 10 useful SINGLE-WORD vocabulary items that occur verbatim in it.
Choose medium-frequency words: not basic/high-frequency beginner words and not obscure/technical rarities. Prefer useful academic, journalistic, nuanced, or broadly transferable vocabulary suitable for advanced learners.
Do NOT select the Word of the Day headword: {cleaned_headword!r}, including capitalization variants or inflections of that headword.
For each item in `words` return:
- lemma: dictionary base form (lowercase)
- text: the surface form as it appears in the transcript, containing only the word itself (no surrounding punctuation; preserve spelling/case)
- zh_meaning: concise Chinese meaning, starting with a Chinese part-of-speech label such as "adj. 开心；愉快" or "n. 嘲弄；滑稽模仿". Use semicolons to separate senses.
{headword_instruction}
Do not add markdown fences or commentary.

TRANSCRIPT:
{transcript}"""

    parsed = _post_groq_json(
        "Return only the requested JSON object. Do not include markdown or explanatory prose.",
        prompt,
        timeout=90.0,
        temperature=0.2,
        missing_key_message="GROQ_API_KEY is not configured; cannot select vocabulary.",
    )
    entries = parsed.get("words")
    headword_meaning = _normalize_meaning(str(parsed.get("headword_meaning", "")))

    if cleaned_headword and not headword_meaning:
        raise RuntimeError(
            f"Groq returned an empty headword_meaning for {cleaned_headword!r}."
        )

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
        meaning = _normalize_meaning(str(item.get("zh_meaning", "")))
        key = surface.casefold()
        if not lemma or not surface or not meaning or key in seen:
            raise RuntimeError(f"Groq returned an incomplete or duplicate vocabulary item: {item}")
        if cleaned_headword and (
            lemma.casefold() == cleaned_headword.casefold()
            or surface.casefold() == cleaned_headword.casefold()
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
                "headword_excluded": cleaned_headword,
                "headword_meaning": headword_meaning,
                "words": validated,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[Groq] Selected and cached 10 vocabulary items + headword meaning: {cache_file}")
    return validated, headword_meaning


def select_vocabulary(
    words: list[dict],
    headword: str,
    refresh: bool = False,
    *,
    cache_file: Path = CACHE_FILE,
) -> list[dict]:
    """向后兼容封装：仅返回 10 个精选词汇列表（同时写入主词条释义缓存）。"""
    entries, _ = select_vocabulary_with_headword(
        words,
        headword,
        refresh=refresh,
        cache_file=cache_file,
    )
    return entries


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
