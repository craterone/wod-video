#!/usr/bin/env python3
"""Persistent, per-destination idempotency for publishing a video file."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
from typing import Callable, TypeVar

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / ".publish_state.json"
LOCK_PATH = ROOT / ".publish_state.lock"
T = TypeVar("T")


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def publish_once(video_path: str | Path, destination: str, action: Callable[[], T]) -> T | dict:
    """Run action once per exact video content and destination.

    The lock covers both the remote request and state update, preventing two
    local processes from publishing the same video concurrently.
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
                "published_at": __import__("datetime").datetime.now().astimezone().isoformat(),
            }
            temporary = STATE_PATH.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, STATE_PATH)
            return result
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
