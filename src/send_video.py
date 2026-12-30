#!/usr/bin/env python3
"""Upload an MP4 file, send Xiaohongshu copy, or send alert messages to a WeCom group bot.

Configure the bot key without putting its secret in source control:
    export WECOM_WEBHOOK_KEY='your-wecom-bot-key'
    python src/send_video.py data/wod_video_small.mp4
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import requests

from env_loader import load_dotenv
from publish_state import (
    get_next_xhs_day_count,
    get_published_record,
    publish_once,
    resolve_xhs_day_count_from_state,
)
from xhs_copy import XhsCopy, build_xhs_copy_for_video

load_dotenv()

SEND_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
UPLOAD_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media"
WECOM_WEBHOOK_KEY_ENV = "WECOM_WEBHOOK_KEY"
MAX_FILE_SIZE = 20 * 1024 * 1024
MIN_FILE_SIZE = 6


def _resolve_wecom_key(webhook_key: str | None = None) -> str:
    """解析并校验企业微信机器人 key（仅支持纯 key，不接受完整 URL）。"""
    key = (webhook_key if webhook_key is not None else os.environ.get(WECOM_WEBHOOK_KEY_ENV, "")).strip()
    if not key:
        raise ValueError(f"请设置环境变量 {WECOM_WEBHOOK_KEY_ENV}")
    if "://" in key or any(char in key for char in "/?&#=<>:\r\n ") or any(ch.isspace() for ch in key):
        raise ValueError(f"{WECOM_WEBHOOK_KEY_ENV} 格式不正确，仅支持单独的机器人 key（不要填写完整 URL）")
    return key


def send_text(content: str, webhook_key: str | None = None) -> dict:
    """向企业微信群机器人发送纯文本消息（用于小红书文案与异常/重复/缺失告警通知）。"""
    key = _resolve_wecom_key(webhook_key)
    message = str(content or "").strip()
    if not message:
        raise ValueError("文本消息内容不能为空")

    response = requests.post(
        SEND_URL,
        params={"key": key},
        json={"msgtype": "text", "text": {"content": message}},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("errcode") != 0:
        raise RuntimeError(f"发送文本消息失败: {result}")
    return result


def notify_wecom_error(title: str, detail: str, webhook_key: str | None = None) -> bool:
    """发生重复或素材缺失等错误时发送企业微信告警；发送失败仅打印日志不掩盖原错误。"""
    content = f"[WOD 视频任务告警] {title}\n{detail}".strip()
    try:
        send_text(content, webhook_key=webhook_key)
        print(f"[WeCom] 已发送异常通知: {title}")
        return True
    except Exception as exc:
        print(
            f"[WeCom] 发送异常通知失败（不影响主异常抛出）: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return False


def send_video(
    video_path: str | Path,
    webhook_key: str | None = None,
    *,
    day_count: int | None = None,
    include_xhs: bool = True,
    metadata_path: Path | None = None,
    vocab_cache_path: Path | None = None,
    dry_run: bool = False,
) -> dict:
    """Publish the same video (and optional Xiaohongshu title/content) to WeCom at most once.

    当 `dry_run=True` 时，仅校验文件并打印将要发送的视频信息、小红书标题与正文，
    不调用企业微信接口，也不修改 `.publish_state.json`。
    """
    path = Path(video_path).expanduser()
    if dry_run:
        return _dry_run_send_video(
            path,
            day_count=day_count,
            include_xhs=include_xhs,
            metadata_path=metadata_path,
            vocab_cache_path=vocab_cache_path,
        )

    resolved_day: dict[str, int | None] = {"value": None}

    def _prepare_state(state: dict) -> None:
        if include_xhs:
            resolved_day["value"] = resolve_xhs_day_count_from_state(
                state,
                override=day_count,
            )

    def _commit_state(state: dict, _result: dict) -> None:
        used_day = resolved_day["value"]
        if include_xhs and used_day is not None:
            state["xhs_day_count"] = used_day + 1
            published = state.get("published")
            if isinstance(published, dict):
                for pub_key, entry in published.items():
                    if (
                        pub_key.startswith("wecom:")
                        and isinstance(entry, dict)
                        and entry.get("video") == path.name
                        and "xhs_day_count" not in entry
                    ):
                        entry["xhs_day_count"] = used_day

    return publish_once(
        path,
        "wecom",
        lambda: _send_video_once(
            path,
            webhook_key,
            day_count=resolved_day["value"],
            include_xhs=include_xhs,
            metadata_path=metadata_path,
            vocab_cache_path=vocab_cache_path,
        ),
        on_state=_prepare_state if include_xhs else None,
        on_success=_commit_state if include_xhs else None,
    )


def _dry_run_send_video(
    path: Path,
    *,
    day_count: int | None = None,
    include_xhs: bool = True,
    metadata_path: Path | None = None,
    vocab_cache_path: Path | None = None,
) -> dict:
    """本地预览模式：不发起 WeCom 请求、不写入状态文件，仅打印发送预览内容。"""
    if not path.is_file():
        raise FileNotFoundError(f"视频不存在: {path}")

    file_size = path.stat().st_size
    if not MIN_FILE_SIZE <= file_size <= MAX_FILE_SIZE:
        raise ValueError("文件大小必须大于 5 字节且不超过 20MB")

    previous = get_published_record(path, "wecom")
    print("[DRY-RUN] 仅预览，不会调用企业微信接口，也不会更新 .publish_state.json")
    print(f"[DRY-RUN] 视频文件: {path} ({file_size:,} bytes)")
    if previous is not None:
        print(
            f"[DRY-RUN] 发布状态: 已于 {previous.get('published_at', 'unknown')} 发布过相同视频"
            "（正式发送将因幂等保护跳过）"
        )
    else:
        print("[DRY-RUN] 发布状态: 未发布")

    result: dict = {
        "dry_run": True,
        "video": str(path),
        "file_size": file_size,
        "already_published": previous is not None,
    }

    if include_xhs:
        resolved_day = (
            resolve_xhs_day_count_from_state({}, override=day_count)
            if day_count is not None
            else get_next_xhs_day_count()
        )
        xhs_copy = build_xhs_copy_for_video(
            path,
            day_count=resolved_day,
            metadata_path=metadata_path,
            vocab_cache_path=vocab_cache_path,
        )
        content_bytes = len(xhs_copy.content.encode("utf-8"))
        print(f"\n[DRY-RUN] 小红书标题 (Title) [Day {xhs_copy.day_count}]:")
        print(xhs_copy.title)
        print(
            f"\n[DRY-RUN] 小红书正文 (Content) "
            f"({len(xhs_copy.content)} 字符 / {content_bytes} 字节):"
        )
        print(xhs_copy.content)
        result.update(
            {
                "xhs_day_count": xhs_copy.day_count,
                "xhs_title": xhs_copy.title,
                "xhs_content": xhs_copy.content,
            }
        )
    else:
        print("[DRY-RUN] 已启用 --no-xhs，跳过小红书标题与正文预览")

    return result


def _send_video_once(
    path: Path,
    webhook_key: str | None = None,
    *,
    day_count: int | None = None,
    include_xhs: bool = True,
    metadata_path: Path | None = None,
    vocab_cache_path: Path | None = None,
) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"视频不存在: {path}")

    file_size = path.stat().st_size
    if not MIN_FILE_SIZE <= file_size <= MAX_FILE_SIZE:
        raise ValueError("文件大小必须大于 5 字节且不超过 20MB")

    key = _resolve_wecom_key(webhook_key)

    xhs_copy: XhsCopy | None = None
    if include_xhs:
        resolved_day = day_count if day_count is not None else 1
        xhs_copy = build_xhs_copy_for_video(
            path,
            day_count=resolved_day,
            metadata_path=metadata_path,
            vocab_cache_path=vocab_cache_path,
        )

    total_steps = 4 if xhs_copy is not None else 2
    filename = path.name
    print(f"[1/{total_steps}] 正在上传视频: {filename} ({file_size:,} bytes)")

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

    print(f"[2/{total_steps}] 正在发送视频到微信群...")
    response = requests.post(
        SEND_URL,
        params={"key": key},
        json={"msgtype": "file", "file": {"media_id": media_id}},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("errcode") != 0:
        raise RuntimeError(f"发送失败: {result}")
    print("视频发送成功！")

    if xhs_copy is not None:
        print(f"[3/{total_steps}] 正在发送小红书标题 (Title) (Day {xhs_copy.day_count})...")
        send_text(xhs_copy.title, webhook_key=key)
        print(f"小红书标题发送成功: {xhs_copy.title}")

        print(
            f"[4/{total_steps}] 正在发送小红书正文 (Content) "
            f"({len(xhs_copy.content)} 字符)..."
        )
        send_text(xhs_copy.content, webhook_key=key)
        print("小红书正文发送成功！")

        result = {
            **result,
            "xhs_day_count": xhs_copy.day_count,
            "xhs_title": xhs_copy.title,
            "xhs_content": xhs_copy.content,
        }

    print("发送成功！")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="上传 MP4 并发送到企业微信群机器人（附带小红书标题与正文）")
    parser.add_argument(
        "video",
        nargs="?",
        default="data/wod_video_small.mp4",
        help="视频路径（默认: data/wod_video_small.mp4）",
    )
    parser.add_argument(
        "--day-count",
        type=int,
        default=None,
        help="手动指定本次小红书打卡天数（默认自动从 .publish_state.json 递增，可通过 XHS_DAY_START 设置起始值）",
    )
    parser.add_argument(
        "--no-xhs",
        action="store_true",
        help="仅发送视频文件，不附带发送小红书标题和正文",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅本地预览将发送的视频信息与小红书标题/正文，不调用企业微信接口也不修改状态文件",
    )
    args = parser.parse_args()
    send_video(
        args.video,
        day_count=args.day_count,
        include_xhs=not args.no_xhs,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
