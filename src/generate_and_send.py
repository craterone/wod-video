#!/usr/bin/env python3
"""一键从 Twig 接口生成 Merriam-Webster WOD 视频，并依次发布到企业微信与 Bilibili。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from run import run
from send_video import send_video
from upload_bilibili import upload as upload_bilibili


def main() -> None:
    parser = argparse.ArgumentParser(
        description="从 Twig 接口生成 WOD 学习视频，并独立发布到企业微信与 Bilibili。"
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="覆盖环境变量 TWIG_API_URL 的接口地址",
    )
    parser.add_argument(
        "--refresh-vocab",
        action="store_true",
        help="强制 Groq 重新挑选 10 个词汇",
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
        "--allow-duplicate",
        action="store_true",
        help="允许重新生成已记录过的期次（默认重复即报错并微信通知）",
    )
    parser.add_argument(
        "--no-wecom-alert",
        action="store_true",
        help="发生重复或缺失错误时不发送企业微信告警（仅用于本地调试）",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="跳过 Twig API 请求，使用本地已准备的音频与元数据",
    )
    parser.add_argument("--audio", type=Path, default=None, help="配合 --skip-fetch 指定音频路径")
    parser.add_argument("--metadata", type=Path, default=None, help="配合 --skip-fetch 指定 metadata.json 路径")
    parser.add_argument("--word", default=None, help="配合 --skip-fetch 指定单词词头")
    parser.add_argument("--date", default=None, help="配合 --skip-fetch 指定日期（YYYY-MM-DD）")
    args = parser.parse_args()

    video_path = run(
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

    failures: list[str] = []
    print("\n========== SENDING TO WECOM ==========")
    try:
        send_video(video_path)
        print("WeCom delivery succeeded.")
    except Exception as exc:
        failures.append(f"WeCom: {type(exc).__name__}: {exc}")
        print(f"WeCom delivery FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    print("\n========== UPLOADING TO BILIBILI ==========")
    try:
        upload_bilibili(video_path)
        print("Bilibili publishing succeeded.")
    except Exception as exc:
        failures.append(f"Bilibili: {type(exc).__name__}: {exc}")
        print(f"Bilibili publishing FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    if failures:
        raise SystemExit("Publishing completed with errors: " + " | ".join(failures))
    print(f"\nAll done: generated and published {video_path.name}")


if __name__ == "__main__":
    main()
