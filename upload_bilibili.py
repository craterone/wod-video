#!/usr/bin/env python3
"""Upload a generated Merriam-Webster WOD video to Bilibili."""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

import requests
from PIL import Image

from publish_state import publish_once

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
UPLOAD_URL = "https://yt.crater.one/api/bilibili/upload"
SEASON_ID = "9714858"
PARTITION_ID = "208"


def video_metadata(video_path: Path) -> tuple[str, str, str]:
    match = re.match(r"(?P<word>.+)_(?P<year>\d{4})_(?P<month>\d{2})_(?P<day>\d{2})$", video_path.stem)
    if not match:
        raise ValueError(f"视频文件名不符合 <word>_YYYY_MM_DD.mp4 格式: {video_path.name}")
    word = match.group("word").replace("_", " ").strip()
    date = f"{match.group('year')}-{match.group('month')}-{match.group('day')}"

    # The latest WOD article can be dated one day behind the server's local date.
    # Prefer the article's own og:url / data-wotd-slug over the output filename date.
    html_path = DATA / "word_of_the_day.html"
    if html_path.is_file():
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
        og_url = soup.select_one('meta[property="og:url"]')
        slug_node = soup.select_one("[data-wotd-slug]")
        article_slug = (
            og_url.get("content", "").rstrip("/").rsplit("/", 1)[-1]
            if og_url and og_url.get("content")
            else (slug_node.get("data-wotd-slug", "") if slug_node else "")
        )
        article_match = re.match(r"(?P<slug>.+)-(?P<date>\d{4}-\d{2}-\d{2})$", article_slug)
        if article_match:
            article_word = article_match.group("slug").replace("-", " ").strip()
            if article_word:
                word = article_word
            date = article_match.group("date")

    slug = word.lower().replace(" ", "-")
    source_url = f"https://www.merriam-webster.com/word-of-the-day/{slug}-{date}"
    return word, date, source_url


def make_cover(output_path: Path) -> Path:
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
    html_path = DATA / "word_of_the_day.html"
    if not html_path.is_file():
        return ""
    import sys
    sys.path.insert(0, "/workspace/wod")
    try:
        from get_content import parse_html_content
        from bs4 import BeautifulSoup

        parsed = parse_html_content(html_path.read_text(encoding="utf-8"))
        definition = parsed.get("definition", "").strip()
        return definition[:1000]
    except Exception as exc:
        print(f"Warning: unable to parse WOD description ({type(exc).__name__}).")
        return ""


def upload(video_path: str | Path) -> dict:
    path = Path(video_path).expanduser().resolve()
    return publish_once(path, "bilibili", lambda: _upload_once(path))


def _upload_once(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"视频不存在: {path}")
    token = os.environ.get("YT_CRATER_ONE", "").strip()
    if not token:
        raise RuntimeError("环境变量 YT_CRATER_ONE 未设置")

    word, date, source_url = video_metadata(path)
    cover_path = make_cover(DATA / f"{path.stem}_cover.jpg")
    title = f"每日一词 - {word} {date}"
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
    print(f"Season added: {data.get('season_added')}; season: {data.get('season_id')}; {data.get('season_message', '')}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload a WOD video to Bilibili.")
    parser.add_argument("video", help="Generated MP4 path")
    args = parser.parse_args()
    upload(args.video)


if __name__ == "__main__":
    main()
