"""独立执行 Twig 最新 WOD 素材（元数据、音频、XML 与词级字幕）拉取的 CLI 入口。"""
from __future__ import annotations

import argparse

from transcript import SubtitleJsonTranscriptSource
from wod_source import (
    AUDIO_FILE,
    DATA,
    DEFAULT_TWIG_API_URL,
    EPISODE_XML_FILE,
    ROOT,
    TwigApiSource,
    download_audio,
)

__all__ = [
    "AUDIO_FILE",
    "DATA",
    "DEFAULT_TWIG_API_URL",
    "EPISODE_XML_FILE",
    "ROOT",
    "download_audio",
    "main",
]


def main() -> None:
    """从 Twig 接口拉取最新一期 WOD 音频、XML 元数据并标准化词级字幕。"""
    parser = argparse.ArgumentParser(
        description="从 Twig 接口拉取最新一期 Merriam-Webster WOD 音频、字幕与元数据。"
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="覆盖环境变量 TWIG_API_URL 的接口地址",
    )
    parser.add_argument(
        "-f",
        "--force",
        "--allow-duplicate",
        dest="allow_duplicate",
        action="store_true",
        help="强制拉取并跳过已生成期次的重复检查",
    )
    args = parser.parse_args()

    source = TwigApiSource(
        api_url=args.api_url,
        check_duplicate=not args.allow_duplicate,
    )
    episode = source.fetch()
    transcript = SubtitleJsonTranscriptSource(episode.subtitle_url).load()

    print("\nTwig fetch complete.")
    print(f"Episode: {episode.episode_id or '-'} ({episode.episode_key})")
    print(f"Word:    {episode.word}")
    print(f"Date:    {episode.date}")
    print(f"Audio:   {episode.audio_path}")
    print(f"Words:   {len(transcript.words)}")


if __name__ == "__main__":
    main()
