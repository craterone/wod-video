"""单阶段视频合成入口与公共渲染门面。

底层实现分布在独立模块中：
- `transcript.py`：外部字幕 JSON 加载与标准化
- `subtitles.py`：ASS 滚动字幕、释义槽位与底部进度条
- `cards.py`：开场单词海报与结尾 10 词复盘卡片
- `media.py`：FFmpeg / FFprobe 音视频渲染封装
"""
from __future__ import annotations

import argparse
from pathlib import Path

from cards import (
    WORD_CARD,
    WOD_SOURCE_DIR,
    generate_vocabulary_end_card,
    generate_word_poster,
)
from media import probe_duration, render_stage1_video
from subtitles import (
    ASS_FILE,
    ass_escape,
    ass_time,
    ends_segment,
    split_segments,
    write_ass,
)
from transcript import WORDS_JSON, SubtitleJsonTranscriptSource
from vocabulary import select_vocabulary_with_headword, vocabulary_word_indices
from wod_source import load_episode_metadata

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
AUDIO = DATA / "audio.mp3"
BACKGROUND = DATA / "input.png"
OUTPUT = DATA / "wod_video.mp4"
INTRO_AUDIO = DATA / "1.m4a"

__all__ = [
    "ASS_FILE",
    "AUDIO",
    "BACKGROUND",
    "DATA",
    "INTRO_AUDIO",
    "OUTPUT",
    "ROOT",
    "WOD_SOURCE_DIR",
    "WORD_CARD",
    "WORDS_JSON",
    "ass_escape",
    "ass_time",
    "ends_segment",
    "generate_vocabulary_end_card",
    "generate_word_poster",
    "make_video",
    "split_segments",
    "write_ass",
]


def make_video(
    words: list[dict],
    background: Path,
    audio: Path,
    output: Path,
    intro_audio: Path | None = INTRO_AUDIO,
    poster_path: Path | None = None,
    vocabulary_refresh: bool = False,
    progress_phase: str | None = None,
    progress_total_duration: float | None = None,
    progress_offset: float = 0.0,
    progress_boundary: float | None = None,
    *,
    masked_indices: set[int] | None = None,
    headword: str | None = None,
    ass_path: Path = ASS_FILE,
) -> None:
    """渲染带开场单词海报、难词挖空字幕与提示音混音的单阶段视频。"""
    if not background.exists():
        raise FileNotFoundError(
            f"Background image missing: {background}. Put the uploaded image at data/input.png."
        )
    if not words:
        raise RuntimeError("No word timestamps provided.")
    if not audio.exists():
        raise FileNotFoundError(f"WOD audio missing: {audio}")
    if intro_audio is not None and not intro_audio.exists():
        raise FileNotFoundError(f"Intro audio missing: {intro_audio}")

    valid_starts = [float(item["start"]) for item in words if item.get("start") is not None]
    if not valid_starts:
        raise RuntimeError("No valid word start timestamps; cannot determine poster duration.")
    poster_duration = max(0.0, min(valid_starts))

    resolved_headword = (headword or "").strip()
    if not resolved_headword:
        metadata = load_episode_metadata(DATA / "metadata.json")
        resolved_headword = str(metadata.get("word", "")).strip()

    # 若上游（如 build_three_stage.py）未传入挖空词索引，单次 Groq 请求同时拿齐选词与主词条释义
    headword_meaning = ""
    if masked_indices is None:
        vocab, headword_meaning = select_vocabulary_with_headword(
            words,
            resolved_headword,
            refresh=vocabulary_refresh,
        )
        masked_indices = vocabulary_word_indices(words, vocab)
        if len(masked_indices) < 10:
            raise RuntimeError(
                f"Only {len(masked_indices)} selected word occurrences could be mapped to subtitle timestamps."
            )
        if resolved_headword and headword_meaning:
            print(f"[Vocabulary] Headword meaning: {resolved_headword} | {headword_meaning}")
        print("[Vocabulary] Omitting selected words from captions:")
        for item in vocab:
            print(f"  {item['lemma']} | {item['text']} | {item['zh_meaning']}")

    if poster_path is None and poster_duration > 0:
        poster_path = generate_word_poster(
            word=resolved_headword,
            meaning=headword_meaning or None,
        )
    if poster_path is not None and not poster_path.exists():
        raise FileNotFoundError(f"WOD poster missing: {poster_path}")

    audio_duration = probe_duration(audio)

    write_ass(
        words,
        path=ass_path,
        masked_indices=masked_indices,
        progress_phase=progress_phase,
        progress_total_duration=progress_total_duration,
        progress_offset=progress_offset,
        progress_boundary=progress_boundary,
    )

    render_stage1_video(
        background=background,
        audio=audio,
        ass_path=ass_path,
        output=output,
        duration=audio_duration,
        poster_path=poster_path,
        poster_duration=poster_duration,
        intro_audio=intro_audio,
    )
    print(f"[Done] {output} ({output.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="从字幕 JSON 与音频渲染单阶段 WOD 视频。")
    parser.add_argument(
        "--subtitle-json",
        default=str(WORDS_JSON),
        help="字幕 JSON 路径或 URL（默认: data/words.json，兼容 episode_*_subtitle.json）",
    )
    parser.add_argument("--background", type=Path, default=BACKGROUND)
    parser.add_argument("--audio", type=Path, default=AUDIO)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--refresh-vocab", action="store_true", help="强制 Groq 重新挑选 10 个词汇")
    args = parser.parse_args()

    transcript = SubtitleJsonTranscriptSource(args.subtitle_json).load()
    print("[Transcript]", transcript.text)
    for word in transcript.words:
        print(f'{word["start"]:7.3f} --> {word["end"]:7.3f}  {word["word"]}')
    make_video(
        transcript.words,
        args.background,
        args.audio,
        args.output,
        vocabulary_refresh=args.refresh_vocab,
    )


if __name__ == "__main__":
    main()
