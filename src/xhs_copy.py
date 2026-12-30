"""小红书标题（Title）与正文（Content）文案生成模块。

参考兄弟项目 `../wod/run.py` 的小红书打卡文案模板与 1000 字三级降级策略，
结合本项目的 `metadata.json`（Twig RSS 简介）与 `vocabulary_cache.json`
（Groq 主词条中文释义），生成可直接复制发布到小红书的纯文本标题与正文。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from vocabulary import CACHE_FILE as DEFAULT_VOCAB_CACHE
from vocabulary import explain_headword, get_cached_headword_meaning
from wod_source import DATA, METADATA_FILE, load_episode_metadata

XHS_MAX_CONTENT_LEN = 1000
# 企业微信 text.content 上限为 2048 字节（UTF-8），留出少量余量防止超限
WECOM_TEXT_MAX_BYTES = 2000
XHS_HASHTAGS = (
    "#每日一词[话题]# #学习英语[话题]# "
    "#英语打卡[话题]# #精听按句[话题]# "
    "#twig[话题]# #mirra[话题]# #背单词[话题]#"
)

_DEFINITION_HEADING_RE = re.compile(
    r"^(?:what\s+it\s+means|definition)\s*[:：?]?\s*(.*)$",
    re.IGNORECASE,
)
_EXAMPLES_INLINE_RE = re.compile(
    r"^examples?(?:\s+in\s+context)?\s*[:：]\s*(.+)$",
    re.IGNORECASE,
)
_EXAMPLES_HEADING_ONLY_RE = re.compile(
    r"^(?:examples?(?:\s+in\s+context)?|(?:.+\s+)?in\s+context)\s*[:：?]?\s*$",
    re.IGNORECASE,
)
_DYK_HEADING_RE = re.compile(
    r"^did\s+you\s+know\??\s*[:：]?\s*(.*)$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class XhsCopy:
    """单期小红书打卡文案结果。"""

    word: str
    day_count: int
    title: str
    content: str
    meaning: str = ""
    definition: str = ""
    examples: str = ""
    did_you_know: str = ""


def _fits_limits(text: str) -> bool:
    """校验正文同时满足小红书 1000 字符限制与企业微信文本字节上限。"""
    return (
        len(text) <= XHS_MAX_CONTENT_LEN
        and len(text.encode("utf-8")) <= WECOM_TEXT_MAX_BYTES
    )


def _truncate_utf8(text: str, max_chars: int, max_bytes: int) -> str:
    """在极端超长场景下按字符数与 UTF-8 字节数安全截断。"""
    trimmed = text[:max_chars]
    encoded = trimmed.encode("utf-8")
    if len(encoded) <= max_bytes:
        return trimmed
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def split_rss_description(description: str) -> dict[str, str]:
    """将清洗后的 Merriam-Webster RSS 简介智能拆分为 definition / examples / did_you_know。

    若文本未包含显式小节标题，则完整保留在 `definition` 中。
    """
    raw = str(description or "").strip()
    if not raw:
        return {"definition": "", "examples": "", "did_you_know": ""}

    sections: dict[str, list[str]] = {
        "definition": [],
        "examples": [],
        "did_you_know": [],
    }
    current = "definition"

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # 优先匹配独立小节标题（也兼容 "Examples: ..." / "Did You Know? ..." 同行起头）
        if match := _DYK_HEADING_RE.match(line):
            current = "did_you_know"
            remainder = match.group(1).strip()
            if remainder:
                sections[current].append(remainder)
            continue

        # 匹配 "Examples: <内容>" 同行起头，不受整行长度限制
        if match := _EXAMPLES_INLINE_RE.match(line):
            current = "examples"
            remainder = match.group(1).strip()
            if remainder:
                sections[current].append(remainder)
            continue

        # 避免把正常含 "in context" 的长英文句子误判为标题：独立标题行通常较短
        if len(line) <= 60 and _EXAMPLES_HEADING_ONLY_RE.match(line):
            current = "examples"
            continue

        if len(line) <= 40 and (match := _DEFINITION_HEADING_RE.match(line)):
            current = "definition"
            remainder = match.group(1).strip()
            if remainder:
                sections[current].append(remainder)
            continue

        sections[current].append(line)

    return {
        key: "\n".join(lines).strip()
        for key, lines in sections.items()
    }


def generate_xhs_text(
    word: str,
    meaning: str = "",
    definition: str = "",
    examples: str = "",
    did_you_know: str = "",
    day_count: int = 1,
) -> tuple[str, str]:
    """生成小红书标题（Title）与正文（Content），与 `../wod/run.py` 格式一致。"""
    cleaned_word = str(word or "").strip()
    cleaned_meaning = str(meaning or "").strip()
    cleaned_definition = str(definition or "").strip()
    cleaned_examples = str(examples or "").strip()
    cleaned_dyk = str(did_you_know or "").strip()

    title = f"📝单词打卡{day_count} Word of the day"

    def build_content(
        *,
        include_dyk: bool = True,
        include_ex: bool = True,
        include_def: bool = True,
    ) -> str:
        content_parts = [
            f"📝 单词打卡 Day {day_count} | {cleaned_word}",
        ]
        if cleaned_meaning:
            content_parts.append(f"💡 释义：{cleaned_meaning}")
        if include_def and cleaned_definition:
            content_parts.append(f"\n📖 英文释义：\n{cleaned_definition}")
        if include_ex and cleaned_examples:
            content_parts.append(f"\n💬 语境例句：\n{cleaned_examples}")
        if include_dyk and cleaned_dyk:
            content_parts.append(f"\n💡 背景知识：\n{cleaned_dyk}")
        content_parts.append(f"\n{XHS_HASHTAGS}")
        return "\n".join(content_parts)

    content = build_content()
    if not _fits_limits(content):
        content = build_content(include_dyk=False)
    if not _fits_limits(content):
        content = build_content(include_dyk=False, include_ex=False)
    if not _fits_limits(content):
        content = build_content(include_dyk=False, include_ex=False, include_def=False)
    if not _fits_limits(content):
        content = _truncate_utf8(content, XHS_MAX_CONTENT_LEN, WECOM_TEXT_MAX_BYTES)

    return title, content


def _word_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def _parse_word_from_video_path(video_path: Path) -> str:
    """从视频文件名（优先 `<word>_YYYY_MM_DD.mp4`）推断英文单词词头。"""
    match = re.match(
        r"^(?P<word>.+)_(?P<year>\d{4})_(?P<month>\d{2})_(?P<day>\d{2})$",
        video_path.stem,
    )
    if match:
        return match.group("word").replace("_", " ").strip()
    return video_path.stem.replace("_", " ").strip()


def build_xhs_copy_for_video(
    video_path: str | Path,
    *,
    day_count: int = 1,
    metadata_path: Path | None = None,
    vocab_cache_path: Path | None = None,
    allow_groq_fallback: bool = True,
) -> XhsCopy:
    """根据待发送的视频路径、本地 metadata.json 与词汇缓存构造小红书标题与正文。"""
    path = Path(video_path).expanduser()
    meta_file = Path(metadata_path) if metadata_path is not None else METADATA_FILE
    cache_file = Path(vocab_cache_path) if vocab_cache_path is not None else DEFAULT_VOCAB_CACHE

    inferred_word = _parse_word_from_video_path(path)
    metadata = load_episode_metadata(meta_file)
    meta_word = str(metadata.get("word", "")).strip()

    # 仅在 metadata.json 与当前视频对应同一词条时采用其简介与扩展字段，
    # 若视频文件名并非 <word>_YYYY_MM_DD.mp4（如默认的 wod_video_small.mp4），则兼容直接读取 metadata.json。
    video_matches_standard_name = bool(
        re.match(r"^.+\_\d{4}_\d{2}_\d{2}$", path.stem)
    )
    meta_matches_video = bool(
        meta_word
        and (
            _word_slug(meta_word) == _word_slug(inferred_word)
            or not video_matches_standard_name
        )
    )

    word = meta_word if meta_matches_video else (inferred_word or meta_word or "Word of the Day")

    definition = ""
    examples = ""
    did_you_know = ""
    meaning = ""

    if meta_matches_video:
        raw_desc = str(metadata.get("definition") or metadata.get("description") or "").strip()
        explicit_examples = str(metadata.get("examples", "")).strip()
        explicit_dyk = str(metadata.get("did_you_know", "")).strip()

        if explicit_examples or explicit_dyk:
            definition = raw_desc
            examples = explicit_examples
            did_you_know = explicit_dyk
        else:
            parsed_sections = split_rss_description(raw_desc)
            definition = parsed_sections["definition"]
            examples = parsed_sections["examples"]
            did_you_know = parsed_sections["did_you_know"]

        meaning = str(metadata.get("meaning") or metadata.get("headword_meaning") or "").strip()

    if not meaning and word:
        meaning = get_cached_headword_meaning(word, cache_file=cache_file)

    if not meaning and word and allow_groq_fallback and os.environ.get("GROQ_API_KEY", "").strip():
        try:
            meaning = explain_headword(word, context=definition)
        except Exception as exc:
            print(f"[XHS] Groq 获取主词条中文释义失败，将省略中文释义: {type(exc).__name__}: {exc}")
            meaning = ""

    title, content = generate_xhs_text(
        word=word,
        meaning=meaning,
        definition=definition,
        examples=examples,
        did_you_know=did_you_know,
        day_count=day_count,
    )
    return XhsCopy(
        word=word,
        day_count=day_count,
        title=title,
        content=content,
        meaning=meaning,
        definition=definition,
        examples=examples,
        did_you_know=did_you_know,
    )


__all__ = [
    "DATA",
    "WECOM_TEXT_MAX_BYTES",
    "XHS_HASHTAGS",
    "XHS_MAX_CONTENT_LEN",
    "XhsCopy",
    "build_xhs_copy_for_video",
    "generate_xhs_text",
    "split_rss_description",
]
