#!/usr/bin/env python3
"""基于文件锁与内容 SHA-256 的分渠道幂等发布保护。"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / ".publish_state.json"
LOCK_PATH = ROOT / ".publish_state.lock"
T = TypeVar("T")


def _digest(path: Path) -> str:
    """流式计算视频文件的 SHA-256 摘要。"""
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def publish_once(video_path: str | Path, destination: str, action: Callable[[], T]) -> T | dict:
    """保证同一视频内容在同一发布渠道最多成功执行一次。

    文件锁覆盖远端请求与状态写回，防止并发进程对同一视频重复发布。
    """
    path = Path(video_path).expanduser().resolve()
    digest = _digest(path)
    key = f"{destination}:{digest}"

    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            try:
                state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = {"version": 1, "published": {}}
            except (json.JSONDecodeError, OSError) as exc:
                raise RuntimeError(f"发布状态文件损坏，拒绝重复发布: {exc}") from exc

            published = state.setdefault("published", {})
            if key in published:
                info = published[key]
                print(f"[{destination}] 已发布过相同视频，跳过重复发布。")
                return {"success": True, "skipped": True, "previous": info}

            result = action()
            published[key] = {
                "video": path.name,
                "sha256": digest,
                "published_at": datetime.now().astimezone().isoformat(),
            }
            temporary = STATE_PATH.with_suffix(".json.tmp")
            temporary.write_text(
                json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, STATE_PATH)
            return result
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
