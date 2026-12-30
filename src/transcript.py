"""词级字幕获取与标准化模块。

从本地文件或 Twig 提供的远程字幕 JSON 地址加载词级字幕，统一输出标准秒级
`data/words.json` 结构（字段包含 `start`、`end`、`word`）：
- 原生支持 `episode_*_subtitle.json`（分句 + 毫秒级 token 格式，自动合并连字符与标点）
- 兼容已标准化的 `words.json` 格式
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from wod_source import WodDataMissingError, strip_url_query

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WORDS_JSON = DATA / "words.json"
RAW_SUBTITLE_JSON = DATA / "subtitle_raw.json"
DEFAULT_MIN_WORD_DURATION = 0.08


@dataclass(slots=True)
class Transcript:
    """标准化的词级转录结果（时间戳单位：秒）。"""

    text: str
    words: list[dict]
    source: str = ""

    def to_payload(self) -> dict:
        """导出为与 data/words.json 完全一致的字典结构。"""
        return {"text": self.text, "words": self.words}


class TranscriptSource(Protocol):
    """词级字幕来源抽象协议。"""

    def load(self, audio_path: Path | None = None, headword: str = "") -> Transcript:
        """获取并持久化标准化词级时间戳。"""
        ...


def is_http_url(value: str | Path) -> bool:
    """判断字符串是否为 HTTP/HTTPS 地址。"""
    text = str(value).strip().lower()
    return text.startswith("http://") or text.startswith("https://")


def _parse_normalized_words(
    raw_words: list[dict],
    *,
    text: str = "",
    min_word_duration: float = DEFAULT_MIN_WORD_DURATION,
) -> Transcript:
    """解析标准 words.json 格式（秒级词表）。"""
    words: list[dict] = []
    for item in raw_words:
        if not isinstance(item, dict):
            continue
        token = str(item.get("word", "")).strip()
        if not token or item.get("start") is None or item.get("end") is None:
            continue
        start = float(item["start"])
        end = max(float(item["end"]), start + min_word_duration)
        entry: dict[str, Any] = {
            "start": round(start, 3),
            "end": round(end, 3),
            "word": token,
        }
        if item.get("probability") is not None:
            entry["probability"] = round(float(item["probability"]), 4)
        words.append(entry)

    if not words:
        raise WodDataMissingError("Normalized subtitle JSON contains no valid word timestamps.")
    resolved_text = text.strip() or " ".join(item["word"] for item in words)
    return Transcript(text=resolved_text, words=words, source="words_json")


def _parse_segmented_subtitle_json(
    segments: list[dict],
    *,
    time_unit: str = "ms",
    min_word_duration: float = DEFAULT_MIN_WORD_DURATION,
) -> Transcript:
    """解析 episode_*_subtitle.json 格式的分句 token 字幕列表。

    格式特征（参考 data/episode_7151_subtitle.json）：
    - 顶层为数组，每个元素含 `sequence`、`type`、`start`、`end`、`text`、`tokens`
    - 时间戳默认为毫秒（ms）
    - 新单词的 token 以空格开头（如 `" self"`）；连字符后缀或标点无前导空格
      （如 `"-control"`、`"-T"`、`","`、`"."`），需合并回前一个单词并顺延 `end`
    """
    if time_unit not in {"ms", "s"}:
        raise ValueError(f"Unsupported subtitle time_unit: {time_unit!r}")
    scale = 1000.0 if time_unit == "ms" else 1.0

    words: list[dict] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        seg_type = str(segment.get("type", "")).strip()
        if seg_type and seg_type.lower() != "speech":
            continue

        tokens = segment.get("tokens")
        if not isinstance(tokens, list) or not tokens:
            continue

        segment_words: list[dict] = []
        for token in tokens:
            if not isinstance(token, dict):
                continue
            raw_text = str(token.get("text", ""))
            clean_text = raw_text.strip()
            if not clean_text or token.get("start") is None or token.get("end") is None:
                continue

            start_s = float(token["start"]) / scale
            end_s = float(token["end"]) / scale
            has_leading_space = raw_text[0].isspace()

            if has_leading_space:
                segment_words.append(
                    {
                        "start": round(start_s, 3),
                        "end": round(max(end_s, start_s + min_word_duration), 3),
                        "word": clean_text,
                    }
                )
            elif segment_words:
                # 合并到句内前一个词（如 "self" + "-control" + "," -> "self-control,"）
                previous = segment_words[-1]
                previous["word"] = f"{previous['word']}{clean_text}"
                previous["end"] = round(max(previous["end"], end_s), 3)
            elif words and (clean_text.startswith("-") or not any(ch.isalnum() for ch in clean_text)):
                # 极少数跨句孤立标点或连字符后缀，附着到上一句末尾单词
                previous = words[-1]
                previous["word"] = f"{previous['word']}{clean_text}"
                previous["end"] = round(max(previous["end"], end_s), 3)
            else:
                segment_words.append(
                    {
                        "start": round(start_s, 3),
                        "end": round(max(end_s, start_s + min_word_duration), 3),
                        "word": clean_text,
                    }
                )

        words.extend(segment_words)

    if not words:
        raise WodDataMissingError("Segmented subtitle JSON contains no valid speech tokens.")

    resolved_text = " ".join(item["word"] for item in words)
    return Transcript(text=resolved_text, words=words, source="subtitle_json")


def parse_subtitle_json(
    raw_data: Any,
    *,
    time_unit: str = "ms",
    min_word_duration: float = DEFAULT_MIN_WORD_DURATION,
) -> Transcript:
    """自动识别并解析外部字幕 JSON 或标准 words.json 数据。"""
    if isinstance(raw_data, list):
        return _parse_segmented_subtitle_json(
            raw_data,
            time_unit=time_unit,
            min_word_duration=min_word_duration,
        )

    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("words"), list):
            return _parse_normalized_words(
                raw_data["words"],
                text=str(raw_data.get("text", "")),
                min_word_duration=min_word_duration,
            )
        for key in ("segments", "subtitles", "items", "data"):
            candidate = raw_data.get(key)
            if isinstance(candidate, list):
                return _parse_segmented_subtitle_json(
                    candidate,
                    time_unit=time_unit,
                    min_word_duration=min_word_duration,
                )

    raise WodDataMissingError(
        "Unsupported subtitle JSON structure: expected a list of token segments "
        "(like episode_*_subtitle.json) or an object with a 'words' list."
    )


def save_transcript(transcript: Transcript, output_path: Path = WORDS_JSON) -> Path:
    """将标准化字幕写入 data/words.json。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(transcript.to_payload(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return output_path


def load_transcript(path: Path = WORDS_JSON) -> Transcript:
    """从本地 JSON 文件加载并标准化字幕（支持 words.json 与 episode 字幕 JSON）。"""
    if not path.is_file():
        raise WodDataMissingError(f"Transcript file not found: {path}")
    raw_data = json.loads(path.read_text(encoding="utf-8"))
    return parse_subtitle_json(raw_data)


def _download_json_text(
    url: str,
    *,
    timeout: int = 45,
    headers: dict[str, str] | None = None,
) -> str:
    """下载远程字幕 JSON 文本，优先使用 requests 以复用系统代理与 CA 配置。"""
    merged_headers = {"Accept": "application/json", **(headers or {})}
    try:
        import requests

        response = requests.get(url, headers=merged_headers, timeout=timeout)
        response.raise_for_status()
        return response.text
    except ImportError:
        request = urllib.request.Request(url, headers=merged_headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except Exception as exc:
        raise WodDataMissingError(
            f"Failed to download subtitle JSON from {strip_url_query(url)}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc


class SubtitleJsonTranscriptSource:
    """外部字幕 JSON 来源：支持本地文件路径或远程 HTTP(S) JSON 下载。"""

    def __init__(
        self,
        source: str | Path,
        *,
        output_path: Path = WORDS_JSON,
        raw_save_path: Path | None = RAW_SUBTITLE_JSON,
        time_unit: str = "ms",
        timeout: int = 45,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.source = str(source).strip()
        self.output_path = Path(output_path)
        self.raw_save_path = Path(raw_save_path) if raw_save_path is not None else None
        self.time_unit = time_unit
        self.timeout = timeout
        self.headers = headers

    def load(self, audio_path: Path | None = None, headword: str = "") -> Transcript:
        del audio_path, headword
        if not self.source:
            raise WodDataMissingError("Subtitle source is empty.")

        if is_http_url(self.source):
            safe_source = strip_url_query(self.source)
            print(f"[Subtitle] Downloading subtitle JSON: {safe_source}")
            raw_text = _download_json_text(
                self.source,
                timeout=self.timeout,
                headers=self.headers,
            )
            if not raw_text.strip():
                raise WodDataMissingError(f"Downloaded subtitle JSON is empty: {safe_source}")
            if self.raw_save_path is not None:
                self.raw_save_path.parent.mkdir(parents=True, exist_ok=True)
                self.raw_save_path.write_text(raw_text, encoding="utf-8")
                print(f"[Subtitle] Saved raw subtitle JSON: {self.raw_save_path}")
        else:
            source_path = Path(self.source).expanduser()
            if not source_path.is_file():
                raise WodDataMissingError(f"Subtitle JSON not found: {source_path}")
            print(f"[Subtitle] Loading local subtitle JSON: {source_path}")
            raw_text = source_path.read_text(encoding="utf-8")

        try:
            raw_data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise WodDataMissingError(
                f"Invalid subtitle JSON from {strip_url_query(self.source)}: {exc}"
            ) from exc

        transcript = parse_subtitle_json(raw_data, time_unit=self.time_unit)
        save_transcript(transcript, self.output_path)
        print(f"[Subtitle] Normalized {len(transcript.words)} words -> {self.output_path}")
        return transcript
