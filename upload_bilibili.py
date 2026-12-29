#!/usr/bin/env python3
"""将生成的 Merriam-Webster WOD 视频投稿到 Bilibili。"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from publish_state import publish_once
from wod_source import build_source_url, load_episode_metadata, parse_article_slug_info

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
UPLOAD_URL = "https://yt.crater.one/api/bilibili/upload"
SEASON_ID = "9714858"
PARTITION_ID = "208"


def video_metadata(video_path: Path) -> tuple[str, str, str]:
    """解析投稿所需的单词、日期与来源链接（优先消费 metadata.json，缺失时回退 HTML）。"""
    match = re.match(
        r"(?P<word>.+)_(?P<year>\d{4})_(?P<month>\d{2})_(?P<day>\d{2})$",
        video_path.stem,
    )
    if not match:
        raise ValueError(f"视频文件名不符合 <word>_YYYY_MM_DD.mp4 格式: {video_path.name}")
    word = match.group("word").replace("_", " ").strip()
    wod_date = f"{match.group('year')}-{match.group('month')}-{match.group('day')}"

    metadata = load_episode_metadata(DATA / "metadata.json")
    meta_word = str(metadata.get("word", "")).strip()
    meta_date = str(metadata.get("date", "")).strip()
    source_url = ""

    # 仅在 metadata.json 与当前视频对应同一词条时采用其中记录的日期与来源链接，
    # 避免手动补发历史视频时误读当日元数据。
    meta_matches_video = bool(
        meta_word and re.sub(r"[^a-z0-9]+", "_", meta_word.lower()).strip("_") == match.group("word").lower()
    )
    if meta_matches_video:
        word = meta_word
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta_date):
            wod_date = meta_date
        source_url = str(metadata.get("source_url", "")).strip()

    # 兼容未携带 source_url 的旧元数据：若本地存在 WOD HTML 则提取文章规范 slug 与日期
    if not source_url:
        html_path = DATA / "word_of_the_day.html"
        if html_path.is_file():
            article_word, article_date = parse_article_slug_info(
                html_path.read_text(encoding="utf-8")
            )
            if article_word:
                word = article_word
            if article_date:
                wod_date = article_date
        source_url = build_source_url(word, wod_date)

    return word, wod_date, source_url


def make_cover(output_path: Path) -> Path:
    """从 data/word_card.png 顶部裁切 4:3 JPEG 封面。"""
    from PIL import Image

    card_path = DATA / "word_card.png"
    if not card_path.is_file():
        raise FileNotFoundError(f"封面源文件不存在: {card_path}")
    with Image.open(card_path) as image:
        image = image.convert("RGB")
        width, height = image.size
        crop_height = round(width * 3 / 4)
        if height < crop_height:
            raise ValueError(f"单词卡片高度不足以裁切 4:3 封面: {image.size}")
        image.crop((0, 0, width, crop_height)).save(
            output_path, "JPEG", quality=94, optimize=True, progressive=True
        )
    return output_path


def get_description() -> str:
    """获取视频简介：优先读取 metadata.json 中的 definition，缺失时回退解析本地 HTML。"""
    metadata = load_episode_metadata(DATA / "metadata.json")
    meta_desc = str(metadata.get("definition") or metadata.get("description") or "").strip()
    if meta_desc:
        return meta_desc[:1000]

    html_path = DATA / "word_of_the_day.html"
    if not html_path.is_file():
        return ""
    if "/workspace/wod" not in sys.path:
        sys.path.insert(0, "/workspace/wod")
    try:
        from get_content import parse_html_content

        parsed = parse_html_content(html_path.read_text(encoding="utf-8"))
        definition = parsed.get("definition", "").strip()
        return definition[:1000]
    except Exception as exc:
        print(f"Warning: unable to parse WOD description ({type(exc).__name__}).")
        return ""


def upload(video_path: str | Path) -> dict:
    """带 SHA-256 幂等保护的 Bilibili 投稿入口。"""
    path = Path(video_path).expanduser().resolve()
    return publish_once(path, "bilibili", lambda: _upload_once(path))


def _upload_once(path: Path) -> dict:
    import requests

    if not path.is_file():
        raise FileNotFoundError(f"视频不存在: {path}")
    token = os.environ.get("YT_CRATER_ONE", "").strip()
    if not token:
        raise RuntimeError("环境变量 YT_CRATER_ONE 未设置")

    word, wod_date, source_url = video_metadata(path)
    cover_path = make_cover(DATA / f"{path.stem}_cover.jpg")
    title = f"每日一词 - {word} {wod_date}"
    description = get_description()
    tags = "背单词,英语学习,英语听力"

    print(f"Uploading to Bilibili: {title}")
    with path.open("rb") as video_file, cover_path.open("rb") as cover_file:
        response = requests.post(
            UPLOAD_URL,
            headers={"Authorization": f"Bearer {token}"},
            files={
                "video": (path.name, video_file, "video/mp4"),
                "cover": (cover_path.name, cover_file, "image/jpeg"),
            },
            data={
                "title": title,
                "partition_id": PARTITION_ID,
                "description": description,
                "tags": tags,
                "source": source_url,
                "season_id": SEASON_ID,
            },
            timeout=(30, 900),
        )
    response.raise_for_status()
    result = response.json()
    if not result.get("success"):
        raise RuntimeError(f"Bilibili 投稿失败: {result.get('message', 'unknown error')}")
    data = result.get("data") or {}
    bvid = data.get("bvid")
    if not bvid:
        raise RuntimeError(f"Bilibili 返回成功但缺少 BV 号: {result}")
    print(f"Bilibili upload succeeded: https://www.bilibili.com/video/{bvid}")
    print(
        f"Season added: {data.get('season_added')}; "
        f"season: {data.get('season_id')}; {data.get('season_message', '')}"
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="将 WOD 视频投稿到 Bilibili。")
    parser.add_argument("video", help="已生成的 MP4 文件路径")
    args = parser.parse_args()
    upload(args.video)


if __name__ == "__main__":
    main()
