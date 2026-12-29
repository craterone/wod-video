"""WOD 三阶段视频生成主流水线。

流水线明确分为四个解耦阶段：
1. 素材获取（`WodSource`）：默认抓取 Merriam-Webster 页面并下载音频，也可切换为本地/外部预置素材。
2. 词级字幕（`TranscriptSource`）：默认执行 Whisper 转录，也可直接下载或读取外部字幕 JSON（参考 `data/episode_7151_subtitle.json`）。
3. 三阶段视频编排（`build_three_stage_video`）：AI 选词 → 单词海报 → Stage 1–4 渲染拼接。
4. 成品压缩（`compress_final_video`）：输出 `data/<word>_YYYY_MM_DD.mp4`。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from build_three_stage import build_three_stage_video
from media import compress_final_video
from transcript import (
    SubtitleJsonTranscriptSource,
    TranscriptSource,
    WhisperTranscriptSource,
)
from wod_source import (
    AUDIO_FILE,
    DATA,
    DEFAULT_WOD_URL,
    METADATA_FILE,
    LocalWodSource,
    MerriamWebsterSource,
    WodSource,
    date_from_url,
    validate_wod_url,
)

ROOT = Path(__file__).resolve().parent

__all__ = [
    "DATA",
    "DEFAULT_WOD_URL",
    "ROOT",
    "date_from_url",
    "main",
    "run",
    "validate_wod_url",
]


def _resolve_wod_source(
    *,
    wod_source: WodSource | None,
    wod_url: str,
    skip_fetch: bool,
    audio_path: Path | None,
    metadata_path: Path | None,
    word: str | None,
    wod_date: str | None,
) -> WodSource:
    """根据调用参数构建 WOD 素材来源实现。"""
    if wod_source is not None:
        return wod_source
    if skip_fetch:
        return LocalWodSource(
            metadata_path=metadata_path or METADATA_FILE,
            audio_path=audio_path or AUDIO_FILE,
            word=word,
            wod_date=wod_date,
        )
    return MerriamWebsterSource(wod_url=wod_url, data_dir=DATA)


def _resolve_transcript_source(
    *,
    transcript_source: TranscriptSource | None,
    subtitle_json: str | Path | None,
    subtitle_time_unit: str,
    model: str,
) -> TranscriptSource:
    """根据调用参数构建词级字幕来源实现。"""
    if transcript_source is not None:
        return transcript_source
    if subtitle_json is not None:
        return SubtitleJsonTranscriptSource(
            subtitle_json,
            time_unit=subtitle_time_unit,
        )
    return WhisperTranscriptSource(model_name=model)


def run(
    model: str = "small",
    refresh_vocab: bool = False,
    wod_url: str = DEFAULT_WOD_URL,
    *,
    subtitle_json: str | Path | None = None,
    subtitle_time_unit: str = "ms",
    skip_fetch: bool = False,
    audio_path: Path | None = None,
    metadata_path: Path | None = None,
    word: str | None = None,
    wod_date: str | None = None,
    wod_source: WodSource | None = None,
    transcript_source: TranscriptSource | None = None,
) -> Path:
    """执行端到端 WOD 学习视频生成流水线并返回最终压缩后的 MP4 路径。"""
    resolved_wod_source = _resolve_wod_source(
        wod_source=wod_source,
        wod_url=wod_url,
        skip_fetch=skip_fetch,
        audio_path=audio_path,
        metadata_path=metadata_path,
        word=word,
        wod_date=wod_date,
    )
    resolved_transcript_source = _resolve_transcript_source(
        transcript_source=transcript_source,
        subtitle_json=subtitle_json,
        subtitle_time_unit=subtitle_time_unit,
        model=model,
    )

    print("\n========== WOD VIDEO PIPELINE ==========")
    print("\n[1/4] Prepare Word of the Day episode metadata and audio")
    episode = resolved_wod_source.fetch()
    output = DATA / episode.output_filename
    print(f"Word:    {episode.word}")
    print(f"Date:    {episode.date}")
    print(f"Audio:   {episode.audio_path}")
    print(f"Output:  {output}")

    print("\n[2/4] Acquire normalized word-level transcript")
    transcript = resolved_transcript_source.load(
        audio_path=episode.audio_path,
        headword=episode.word,
    )
    if not transcript.words:
        raise RuntimeError("Transcript source returned no word-level timestamps; refusing to render.")

    print("\n[3/4] Render the three-stage learning video")
    raw_video = build_three_stage_video(
        words=transcript.words,
        headword=episode.word,
        audio_path=episode.audio_path,
        refresh_vocab=refresh_vocab,
        data_dir=DATA,
    )

    print("\n[4/4] Compress final deliverable MP4")
    compress_final_video(raw_video, output)

    print("\n========== PIPELINE COMPLETE ==========")
    print(f"Word:   {episode.word}")
    print(f"Date:   {episode.date}")
    print(f"Audio:  {episode.audio_path}")
    print(f"Video:  {output} ({output.stat().st_size:,} bytes)")
    print(f"Words:  {len(transcript.words)} ({transcript.source})")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="生成三阶段 Merriam-Webster Word of the Day 学习视频。"
    )
    parser.add_argument(
        "--wod-url",
        default=DEFAULT_WOD_URL,
        help="Merriam-Webster WOTD 页面 URL；输出命名为 <word>_YYYY_MM_DD.mp4",
    )
    parser.add_argument(
        "--model",
        default="small",
        choices=["tiny", "base", "small", "medium", "large"],
        help="未指定 --subtitle-json 时使用的 Whisper 模型",
    )
    parser.add_argument(
        "--refresh-vocab",
        action="store_true",
        help="强制 Groq 重新挑选 10 个学习词汇",
    )
    parser.add_argument(
        "--subtitle-json",
        default=None,
        help="外部字幕 JSON 路径或 URL（参考 data/episode_7151_subtitle.json）；指定后跳过 Whisper 转录",
    )
    parser.add_argument(
        "--subtitle-time-unit",
        default="ms",
        choices=["ms", "s"],
        help="外部段式字幕 JSON 的时间戳单位（默认 ms）",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="跳过 WOD 网页抓取，直接使用本地已有音频与元数据（解耦网页请求）",
    )
    parser.add_argument("--audio", type=Path, default=None, help="配合 --skip-fetch 指定音频文件路径")
    parser.add_argument("--metadata", type=Path, default=None, help="配合 --skip-fetch 指定 metadata.json 路径")
    parser.add_argument("--word", default=None, help="配合 --skip-fetch 手动覆盖单词词头")
    parser.add_argument("--date", default=None, help="配合 --skip-fetch 手动覆盖日期（YYYY-MM-DD）")
    args = parser.parse_args()

    run(
        model=args.model,
        refresh_vocab=args.refresh_vocab,
        wod_url=args.wod_url,
        subtitle_json=args.subtitle_json,
        subtitle_time_unit=args.subtitle_time_unit,
        skip_fetch=args.skip_fetch,
        audio_path=args.audio,
        metadata_path=args.metadata,
        word=args.word,
        wod_date=args.date,
    )


if __name__ == "__main__":
    main()
