#!/usr/bin/env python3
"""一键从 Twig 接口生成 Merriam-Webster WOD 视频，并依次发布到企业微信与 Bilibili（支持仅发送微信）。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from env_loader import env_flag, load_dotenv
from run import run
from send_video import send_video
from upload_bilibili import upload as upload_bilibili

load_dotenv()


def generate_and_send(
    *,
    refresh_vocab: bool = False,
    api_url: str | None = None,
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
    wecom_only: bool = False,
    day_count: int | None = None,
) -> Path:
    """生成视频并按配置发布到企业微信（默认同时投稿 Bilibili，wecom_only=True 时仅发送企业微信）。"""
    skip_duplicate_check = allow_duplicate or force
    video_path = run(
        refresh_vocab=refresh_vocab,
        api_url=api_url,
        subtitle_json=subtitle_json,
        subtitle_time_unit=subtitle_time_unit,
        skip_fetch=skip_fetch,
        audio_path=audio_path,
        metadata_path=metadata_path,
        word=word,
        wod_date=wod_date,
        allow_duplicate=skip_duplicate_check,
        notify_on_error=notify_on_error,
    )

    failures: list[str] = []
    print("\n========== SENDING TO WECOM ==========")
    try:
        if day_count is not None:
            send_video(video_path, day_count=day_count)
        else:
            send_video(video_path)
        print("WeCom delivery succeeded.")
    except Exception as exc:
        failures.append(f"WeCom: {type(exc).__name__}: {exc}")
        print(f"WeCom delivery FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    if wecom_only:
        print("\n========== SKIPPING BILIBILI (--wecom-only) ==========")
    else:
        print("\n========== UPLOADING TO BILIBILI ==========")
        try:
            upload_bilibili(video_path)
            print("Bilibili publishing succeeded.")
        except Exception as exc:
            failures.append(f"Bilibili: {type(exc).__name__}: {exc}")
            print(f"Bilibili publishing FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    if failures:
        raise SystemExit("Publishing completed with errors: " + " | ".join(failures))
    if wecom_only:
        print(f"\nAll done: generated and sent to WeCom only: {video_path.name}")
    else:
        print(f"\nAll done: generated and published {video_path.name}")
    return video_path


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="从 Twig 接口生成 WOD 学习视频，并独立发布到企业微信与 Bilibili（支持 --wecom-only 仅发送微信）。"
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
        "--wecom-only",
        action="store_true",
        help="仅发送到企业微信，跳过 Bilibili 投稿（也可通过环境变量 WECOM_ONLY=true 开启）",
    )
    parser.add_argument(
        "--day-count",
        type=int,
        default=None,
        help="可选：手动指定本次企业微信附带的小红书打卡天数（默认自动递增）",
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

    wecom_only = args.wecom_only or env_flag("WECOM_ONLY", default=False)
    generate_and_send(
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
        wecom_only=wecom_only,
        day_count=args.day_count,
    )


if __name__ == "__main__":
    main()
