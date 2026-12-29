"""独立执行 Merriam-Webster WOD 网页抓取与音频下载的 CLI 入口。

实际网页抓取与解析逻辑已收拢至 `wod_source.py`，本文件保留原公开函数与
`wod-fetch` 命令入口以保持完全向后兼容。
"""
from __future__ import annotations

import argparse

from wod_source import (
    AUDIO_FILE,
    DATA,
    DEFAULT_WOD_URL as DEFAULT_URL,
    HEADERS,
    HTML_FILE,
    ROOT,
    MerriamWebsterSource,
    download_audio,
    download_html,
    extract_word_and_audio,
)

__all__ = [
    "AUDIO_FILE",
    "DATA",
    "DEFAULT_URL",
    "HEADERS",
    "HTML_FILE",
    "ROOT",
    "download_audio",
    "download_html",
    "extract_word_and_audio",
    "main",
]


def main() -> None:
    """抓取指定或当日 WOTD 页面并下载发音播客音频。"""
    parser = argparse.ArgumentParser(
        description="抓取 Merriam-Webster 每日一词页面并下载播客音频。"
    )
    parser.add_argument("--wod-url", default=DEFAULT_URL, help="Merriam-Webster WOTD 页面 URL")
    parser.add_argument(
        "--verify-date",
        action="store_true",
        help="开启页面日期与目标日期一致性的强校验",
    )
    args = parser.parse_args()

    source = MerriamWebsterSource(
        wod_url=args.wod_url,
        verify_date=args.verify_date,
        bust_cache=args.verify_date,
    )
    episode = source.fetch()
    print("\nCrawl/download complete.")
    print(f"Word: {episode.word}")
    print(f"Date: {episode.date}")
    print(f"Audio: {episode.audio_path}")


if __name__ == "__main__":
    main()
