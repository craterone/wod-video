"""WOD 三阶段视频生成主流水线。

流水线分为四个清晰阶段：
1. 素材获取（`TwigApiSource` / `LocalWodSource`）：从 Twig 最新期次接口获取词头、日期、
   音频、字幕直链与 RSS `description`，并校验必要素材无缺失且未重复生成。
2. 词级字幕（`SubtitleJsonTranscriptSource`）：下载或读取外部字幕 JSON 并标准化为秒级 `data/words.json`。
3. 三阶段视频编排（`build_three_stage_video`）：AI 选词 → 单词海报 → Stage 1–4 渲染拼接。
4. 成品压缩与生成登记（`compress_final_video` + `record_generated_episode`）：输出 `data/<word>_YYYY_MM_DD.mp4`
   并记录已生成期次；若检测到重复或素材/字幕缺失，则报错并通过企业微信告警。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from build_three_stage import build_three_stage_video
from media import compress_final_video
from publish_state import get_generated_episode, record_generated_episode
from send_video import notify_wecom_error
from transcript import (
    WORDS_JSON,
    SubtitleJsonTranscriptSource,
    TranscriptSource,
)
from wod_source import (
    AUDIO_FILE,
    DATA,
    DEFAULT_TWIG_API_URL,
    METADATA_FILE,
    DuplicateEpisodeError,
    LocalWodSource,
    TwigApiSource,
    WodDataMissingError,
    WodSource,
)

ROOT = Path(__file__).resolve().parent.parent

__all__ = [
    "DATA",
    "DEFAULT_TWIG_API_URL",
    "ROOT",
    "main",
    "run",
]


def _resolve_wod_source(
    *,
    wod_source: WodSource | None,
    api_url: str | None,
    api_key: str | None,
    skip_fetch: bool,
    audio_path: Path | None,
    metadata_path: Path | None,
    word: str | None,
    wod_date: str | None,
    allow_duplicate: bool,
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
    return TwigApiSource(
        api_url=api_url,
        api_key=api_key,
        data_dir=DATA,
        check_duplicate=not allow_duplicate,
    )


def _resolve_transcript_source(
    *,
    transcript_source: TranscriptSource | None,
    subtitle_json: str | Path | None,
    episode_subtitle_url: str,
    subtitle_time_unit: str,
) -> TranscriptSource:
    """根据调用参数与期次元数据构建词级字幕来源实现。"""
    if transcript_source is not None:
        return transcript_source
    if subtitle_json is not None:
        return SubtitleJsonTranscriptSource(
            subtitle_json,
            time_unit=subtitle_time_unit,
        )
    if episode_subtitle_url:
        return SubtitleJsonTranscriptSource(
            episode_subtitle_url,
            time_unit=subtitle_time_unit,
        )
    if WORDS_JSON.is_file():
        return SubtitleJsonTranscriptSource(
            WORDS_JSON,
            raw_save_path=None,
            time_unit=subtitle_time_unit,
        )
    raise WodDataMissingError(
        "No subtitle source available: Twig API did not return subtitle.url and no local subtitle JSON was provided."
    )


def run(
    refresh_vocab: bool = False,
    *,
    api_url: str | None = None,
    api_key: str | None = None,
    subtitle_json: str | Path | None = None,
    subtitle_time_unit: str = "ms",
    skip_fetch: bool = False,
    audio_path: Path | None = None,
    metadata_path: Path | None = None,
    word: str | None = None,
    wod_date: str | None = None,
    allow_duplicate: bool = False,
    force: bool = False,
    notify_on_error: bool = True,
    wod_source: WodSource | None = None,
    transcript_source: TranscriptSource | None = None,
) -> Path:
    """执行端到端 WOD 学习视频生成流水线并返回最终压缩后的 MP4 路径。"""
    skip_duplicate_check = allow_duplicate or force
    try:
        resolved_wod_source = _resolve_wod_source(
            wod_source=wod_source,
            api_url=api_url,
            api_key=api_key,
            skip_fetch=skip_fetch,
            audio_path=audio_path,
            metadata_path=metadata_path,
            word=word,
            wod_date=wod_date,
            allow_duplicate=skip_duplicate_check,
        )

        print("\n========== WOD VIDEO PIPELINE ==========")
        print("\n[1/4] Prepare Word of the Day episode metadata and audio")
        episode = resolved_wod_source.fetch()

        # 对于 LocalWodSource 或自定义 wod_source，同样执行防重复生成校验
        if not skip_duplicate_check:
            previous = get_generated_episode(episode.episode_key)
            if previous is not None:
                prev_time = previous.get("generated_at", "unknown time")
                prev_video = previous.get("video", "")
                raise DuplicateEpisodeError(
                    f"Duplicate WOD episode: {episode.word} ({episode.date}, {episode.episode_key}) "
                    f"was already generated at {prev_time} ({prev_video}). "
                    "Pass --force (or --allow-duplicate) to regenerate."
                )

        output = DATA / episode.output_filename
        print(f"Episode: {episode.episode_id or '-'} ({episode.episode_key})")
        print(f"Word:    {episode.word}")
        print(f"Date:    {episode.date}")
        print(f"Audio:   {episode.audio_path}")
        print(f"Output:  {output}")

        print("\n[2/4] Acquire normalized word-level transcript")
        resolved_transcript_source = _resolve_transcript_source(
            transcript_source=transcript_source,
            subtitle_json=subtitle_json,
            episode_subtitle_url=episode.subtitle_url,
            subtitle_time_unit=subtitle_time_unit,
        )
        transcript = resolved_transcript_source.load(
            audio_path=episode.audio_path,
            headword=episode.word,
        )
        if not transcript.words:
            raise WodDataMissingError(
                "Transcript source returned no word-level timestamps; refusing to render."
            )
    except DuplicateEpisodeError as exc:
        if notify_on_error:
            notify_wecom_error("检测到重复期次，已中止生成", str(exc))
        raise
    except WodDataMissingError as exc:
        if notify_on_error:
            notify_wecom_error("WOD 素材或字幕缺失，已中止生成", str(exc))
        raise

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
    record_generated_episode(
        episode.episode_key,
        word=episode.word,
        wod_date=episode.date,
        video_name=output.name,
        episode_id=episode.episode_id,
        external_id=episode.external_id,
    )

    print("\n========== PIPELINE COMPLETE ==========")
    print(f"Episode: {episode.episode_key}")
    print(f"Word:    {episode.word}")
    print(f"Date:    {episode.date}")
    print(f"Audio:   {episode.audio_path}")
    print(f"Video:   {output} ({output.stat().st_size:,} bytes)")
    print(f"Words:   {len(transcript.words)} ({transcript.source})")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="从 Twig 接口获取最新 WOD 素材并生成三阶段学习视频。"
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="覆盖环境变量 TWIG_API_URL 的接口地址",
    )
    parser.add_argument(
        "--refresh-vocab",
        action="store_true",
        help="强制 Groq 重新挑选 10 个学习词汇",
    )
    parser.add_argument(
        "--subtitle-json",
        default=None,
        help="覆盖接口返回的字幕地址，直接指定外部字幕 JSON 路径或 URL",
    )
    parser.add_argument(
        "--subtitle-time-unit",
        default="ms",
        choices=["ms", "s"],
        help="段式字幕 JSON 的时间戳单位（默认 ms）",
    )
    parser.add_argument(
        "-f",
        "--force",
        "--allow-duplicate",
        dest="allow_duplicate",
        action="store_true",
        help="强制重新生成已记录过的期次（跳过重复检查；默认重复即报错并微信通知）",
    )
    parser.add_argument(
        "--no-wecom-alert",
        action="store_true",
        help="发生重复或缺失错误时不发送企业微信告警（仅用于本地调试）",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="跳过 Twig API 请求，直接使用本地已有音频与元数据",
    )
    parser.add_argument("--audio", type=Path, default=None, help="配合 --skip-fetch 指定音频文件路径")
    parser.add_argument("--metadata", type=Path, default=None, help="配合 --skip-fetch 指定 metadata.json 路径")
    parser.add_argument("--word", default=None, help="配合 --skip-fetch 手动覆盖单词词头")
    parser.add_argument("--date", default=None, help="配合 --skip-fetch 手动覆盖日期（YYYY-MM-DD）")
    args = parser.parse_args()

    run(
        refresh_vocab=args.refresh_vocab,
        api_url=args.api_url,
        subtitle_json=args.subtitle_json,
        subtitle_time_unit=args.subtitle_time_unit,
        skip_fetch=args.skip_fetch,
        audio_path=args.audio,
        metadata_path=args.metadata,
        word=args.word,
        wod_date=args.date,
        allow_duplicate=args.allow_duplicate,
        notify_on_error=not args.no_wecom_alert,
    )


if __name__ == "__main__":
    main()
