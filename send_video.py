#!/usr/bin/env python3
"""Upload an MP4 file and send it to a WeCom group bot.

Configure the webhook without putting its secret in source control:
    export WECOM_WEBHOOK_URL='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...'
    python send_video.py data/wod_video_small.mp4
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

from publish_state import publish_once

UPLOAD_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media"
MAX_FILE_SIZE = 20 * 1024 * 1024
MIN_FILE_SIZE = 6


def send_video(video_path: str | Path, webhook_url: str | None = None) -> dict:
    """Publish the same video to WeCom at most once."""
    path = Path(video_path).expanduser()
    return publish_once(path, "wecom", lambda: _send_video_once(path, webhook_url))


def _send_video_once(path: Path, webhook_url: str | None = None) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"视频不存在: {path}")

    file_size = path.stat().st_size
    if not MIN_FILE_SIZE <= file_size <= MAX_FILE_SIZE:
        raise ValueError("文件大小必须大于 5 字节且不超过 20MB")

    webhook_url = webhook_url or os.environ.get("WECOM_WEBHOOK_URL", "")
    if not webhook_url:
        raise ValueError("请设置环境变量 WECOM_WEBHOOK_URL")
    # Accept either the complete WeCom webhook URL or the bot key alone.
    # Box secrets are often stored as just the key; build the canonical URL
    # in that case without ever logging the secret.
    parsed = urlparse(webhook_url)
    if parsed.scheme or parsed.netloc:
        key = parse_qs(parsed.query).get("key", [None])[0]
        if (
            parsed.scheme != "https"
            or parsed.hostname != "qyapi.weixin.qq.com"
            or parsed.path.rstrip("/") != "/cgi-bin/webhook/send"
            or not key
        ):
            raise ValueError(
                "WECOM_WEBHOOK_URL 必须是完整的企业微信 webhook URL，或单独的机器人 key"
            )
        webhook_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + key
    else:
        key = webhook_url.strip()
        if not key or any(char in key for char in "/?&#=<>\\r\\n"):
            raise ValueError("WECOM_WEBHOOK_URL 中的机器人 key 格式不正确")
        webhook_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + key

    filename = path.name
    print(f"[1/2] 正在上传视频: {filename} ({file_size:,} bytes)")

    with path.open("rb") as media_file:
        response = requests.post(
            UPLOAD_URL,
            params={"key": key, "type": "file"},
            files={"media": (filename, media_file, "video/mp4")},
            timeout=120,
        )
    response.raise_for_status()
    result = response.json()
    if result.get("errcode") != 0:
        raise RuntimeError(f"上传失败: {result}")

    media_id = result.get("media_id")
    if not media_id:
        raise RuntimeError(f"上传响应缺少 media_id: {result}")
    print(f"上传成功，media_id: {media_id}")

    print("[2/2] 正在发送到微信群...")
    response = requests.post(
        webhook_url,
        json={"msgtype": "file", "file": {"media_id": media_id}},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("errcode") != 0:
        raise RuntimeError(f"发送失败: {result}")

    print("发送成功！")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="上传 MP4 并发送到企业微信群机器人")
    parser.add_argument(
        "video",
        nargs="?",
        default="data/wod_video_small.mp4",
        help="视频路径（默认: data/wod_video_small.mp4）",
    )
    args = parser.parse_args()
    send_video(args.video)


if __name__ == "__main__":
    main()
