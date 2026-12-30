#!/usr/bin/env python3
"""基于文件锁的生成去重记录与分渠道 SHA-256 幂等发布保护。"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / ".publish_state.json"
LOCK_PATH = ROOT / ".publish_state.lock"
XHS_DAY_START_ENV = "XHS_DAY_START"
DEFAULT_XHS_DAY_START = 1
T = TypeVar("T")


def _parse_positive_int(value: object, *, name: str) -> int:
    """将输入解析为正整数，非法值抛出 ValueError。"""
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须为正整数，收到布尔值: {value!r}")
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须为正整数，收到: {value!r}") from exc
    if parsed < 1:
        raise ValueError(f"{name} 必须大于等于 1，收到: {parsed}")
    return parsed


def resolve_xhs_day_start(default: int = DEFAULT_XHS_DAY_START) -> int:
    """解析小红书打卡起始天数（优先环境变量 XHS_DAY_START，未设置时返回默认值）。"""
    raw = os.environ.get(XHS_DAY_START_ENV, "").strip()
    if not raw:
        return _parse_positive_int(default, name="default")
    return _parse_positive_int(raw, name=XHS_DAY_START_ENV)


def resolve_xhs_day_count_from_state(
    state: dict,
    *,
    override: int | None = None,
    default_start: int | None = None,
) -> int:
    """结合状态文件、起始天数配置与显式覆盖值计算本次小红书打卡天数。"""
    if override is not None:
        return _parse_positive_int(override, name="day_count")

    start = (
        _parse_positive_int(default_start, name="default_start")
        if default_start is not None
        else resolve_xhs_day_start()
    )
    stored = state.get("xhs_day_count")
    if isinstance(stored, int) and not isinstance(stored, bool) and stored >= 1:
        return max(stored, start)
    return start


def get_next_xhs_day_count(*, default_start: int | None = None) -> int:
    """在共享锁保护下查询下一次发送将使用的小红书打卡天数。"""
    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
        try:
            state = _load_state_unlocked()
            return resolve_xhs_day_count_from_state(state, default_start=default_start)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def get_published_record(video_path: str | Path, destination: str) -> dict | None:
    """只读查询指定视频在指定渠道是否已存在发布记录（用于 dry-run 预览）。"""
    path = Path(video_path).expanduser().resolve()
    digest = _digest(path)
    key = f"{destination}:{digest}"

    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
        try:
            state = _load_state_unlocked()
            record = state.get("published", {}).get(key)
            return dict(record) if isinstance(record, dict) else None
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _digest(path: Path) -> str:
    """流式计算视频文件的 SHA-256 摘要。"""
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _load_state_unlocked() -> dict:
    """在已持有文件锁的前提下读取状态文件。"""
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "published": {}, "generated": {}}
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError(f"状态文件损坏，拒绝继续执行: {exc}") from exc
    if not isinstance(state, dict):
        raise RuntimeError("状态文件格式异常（根节点不是 JSON 对象），拒绝继续执行。")
    state.setdefault("version", 1)
    state.setdefault("published", {})
    state.setdefault("generated", {})
    return state


def _save_state_unlocked(state: dict) -> None:
    """在已持有文件锁的前提下原子写回状态文件。"""
    temporary = STATE_PATH.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, STATE_PATH)


def make_episode_key(
    *,
    episode_id: str = "",
    external_id: str = "",
    word: str = "",
    wod_date: str = "",
) -> str:
    """生成用于防重复生成的期次唯一标识键。"""
    ep_id = str(episode_id or "").strip()
    if ep_id:
        return f"episode:{ep_id}"
    ext_id = str(external_id or "").strip()
    if ext_id:
        return f"external:{ext_id}"
    slug = re.sub(r"[^a-z0-9]+", "_", str(word or "").lower()).strip("_")
    date_part = str(wod_date or "").strip()
    if slug and date_part:
        return f"word_date:{slug}_{date_part}"
    raise ValueError("Cannot build episode key: missing episode_id, external_id, and word/date.")


def get_generated_episode(episode_key: str) -> dict | None:
    """查询指定期次是否已生成过视频；若已生成返回历史记录，否则返回 None。"""
    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
        try:
            state = _load_state_unlocked()
            record = state.get("generated", {}).get(episode_key)
            return dict(record) if isinstance(record, dict) else None
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def record_generated_episode(
    episode_key: str,
    *,
    word: str,
    wod_date: str,
    video_name: str,
    episode_id: str = "",
    external_id: str = "",
) -> dict:
    """原子记录该期次已完成视频生成，后续重复拉取同一期次时触发防重告警。"""
    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = _load_state_unlocked()
            generated = state.setdefault("generated", {})
            entry = {
                "episode_key": episode_key,
                "episode_id": str(episode_id or ""),
                "external_id": str(external_id or ""),
                "word": word,
                "date": wod_date,
                "video": video_name,
                "generated_at": datetime.now().astimezone().isoformat(),
            }
            generated[episode_key] = entry
            _save_state_unlocked(state)
            return entry
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def publish_once(
    video_path: str | Path,
    destination: str,
    action: Callable[[], T],
    *,
    on_state: Callable[[dict], None] | None = None,
    on_success: Callable[[dict, T], None] | None = None,
) -> T | dict:
    """保证同一视频内容在同一发布渠道最多成功执行一次。

    文件锁覆盖远端请求与状态写回，防止并发进程对同一视频重复发布。
    可通过可选回调 `on_state` / `on_success` 在同一次持锁事务中读取或更新扩展状态字段。
    """
    path = Path(video_path).expanduser().resolve()
    digest = _digest(path)
    key = f"{destination}:{digest}"

    LOCK_PATH.touch(exist_ok=True)
    with LOCK_PATH.open("r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = _load_state_unlocked()
            published = state.setdefault("published", {})
            if key in published:
                info = published[key]
                print(f"[{destination}] 已发布过相同视频，跳过重复发布。")
                return {"success": True, "skipped": True, "previous": info}

            if on_state is not None:
                on_state(state)

            result = action()
            published[key] = {
                "video": path.name,
                "sha256": digest,
                "published_at": datetime.now().astimezone().isoformat(),
            }
            if on_success is not None:
                on_success(state, result)
            _save_state_unlocked(state)
            return result
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
